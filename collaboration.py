# This Python file uses the following encoding: utf-8
"""Edición colaborativa en tiempo real para SeleneTeX (pycrdt + QtWebSockets)."""

from __future__ import annotations

import base64
import getpass
import json
import secrets
import socket
import string
import urllib.parse
import uuid
from typing import TYPE_CHECKING

from pycrdt import Doc, Text
from PySide6.QtCore import QObject, QSettings, QSize, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QTextCursor
from PySide6.QtNetwork import QHostAddress
from PySide6.QtWebSockets import QWebSocket, QWebSocketServer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from highlighter import SEMANTIC_TOKENS
from icons import svg_icon

if TYPE_CHECKING:
    from code_editor import CodeEditor

MAX_MESSAGE_BYTES = 10 * 1024 * 1024  # 10 MB

COLLAB_COLORS: list[tuple[str, str]] = [
    ("Cian", "#38bdf8"),
    ("Esmeralda", "#34d399"),
    ("Ámbar", "#fbbf24"),
    ("Rosa", "#f472b6"),
    ("Violeta", "#a78bfa"),
    ("Coral", "#fb7185"),
    ("Naranja", "#fb923c"),
    ("Lima", "#a3e635"),
]


def _color_dot_icon(hex_color: str, size: int = 12) -> QIcon:
    """Genera un icono circular relleno con el color real del usuario."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(hex_color or "#38bdf8"))
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.end()
    return QIcon(pm)


def _qt_pos_to_utf8_offset(text: str, qt_pos: int) -> int:
    """Convierte un desplazamiento UTF-16 de QTextDocument a desplazamiento en bytes UTF-8."""
    if qt_pos <= 0 or not text:
        return 0
    raw_u16 = text.encode("utf-16-le")
    byte_idx = min(qt_pos * 2, len(raw_u16))
    prefix = raw_u16[:byte_idx].decode("utf-16-le")
    return len(prefix.encode("utf-8"))


def _utf8_bytes_to_qt_pos(raw_utf8: bytes | bytearray, utf8_offset: int) -> int:
    """Convierte un desplazamiento en bytes UTF-8 a desplazamiento UTF-16 de QTextDocument."""
    if utf8_offset <= 0 or not raw_utf8:
        return 0
    clamped = min(utf8_offset, len(raw_utf8))
    prefix = bytes(raw_utf8[:clamped]).decode("utf-8")
    return len(prefix.encode("utf-16-le")) // 2


def _get_local_lan_ip() -> str:
    """Obtiene la IP LAN activa del equipo (o 127.0.0.1 si no hay red)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        return ip or "127.0.0.1"
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def _generate_room_token(length: int = 6) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def parse_collab_url(raw_url: str) -> tuple[str, str]:
    """Normaliza una URL de invitación (ws:// o wss://) y extrae el token de sala."""
    cleaned = raw_url.strip()
    if not cleaned:
        return "", ""
    if "://" not in cleaned:
        cleaned = "ws://" + cleaned
    parsed = urllib.parse.urlsplit(cleaned)
    query = urllib.parse.parse_qs(parsed.query)
    token = (query.get("token") or [""])[0].strip()
    ws_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "/", "", ""))
    return ws_url, token


class CollabSession(QObject):
    """Gestiona una sesión colaborativa (anfitrión o invitado) sobre un CodeEditor."""

    state_changed = Signal(bool, str)  # (active, summary_label)
    peers_changed = Signal(list)  # list[dict] con {client_id, name, color}
    error_occurred = Signal(str)
    info_message = Signal(str)
    guest_document_ready = Signal(str, str)  # (filename, initial_text)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.mode: str = "idle"  # "idle" | "host" | "guest"
        self.client_id: str = uuid.uuid4().hex[:12]
        self.user_name: str = getpass.getuser() or "Usuario"
        self.user_color: str = COLLAB_COLORS[0][1]
        self.token: str = ""
        self.port: int = 8765
        self.share_url: str = ""
        self.filename: str = "Sin título.tex"

        self.editor: CodeEditor | None = None
        self._doc: Doc | None = None
        self._ytext: Text | None = None
        self._doc_sub = None
        self._ytext_sub = None
        self._applying_remote: bool = False

        self._server: QWebSocketServer | None = None
        self._clients: dict[QWebSocket, dict] = {}
        self._socket: QWebSocket | None = None
        self._peers: dict[str, dict] = {}
        self._pending_token: str = ""

        self._cursor_timer = QTimer(self)
        self._cursor_timer.setSingleShot(True)
        self._cursor_timer.setInterval(60)
        self._cursor_timer.timeout.connect(self._broadcast_local_cursor)

    # ------------------------------------------------------------------
    # Propiedades de estado
    # ------------------------------------------------------------------
    @property
    def is_active(self) -> bool:
        return self.mode in ("host", "guest")

    def participant_count(self) -> int:
        if not self.is_active:
            return 0
        return 1 + len(self._peers)

    def get_participants(self) -> list[dict]:
        if not self.is_active:
            return []
        result = [
            {
                "client_id": self.client_id,
                "name": f"{self.user_name} (tú)",
                "color": self.user_color,
            }
        ]
        for cid, info in self._peers.items():
            result.append(
                {
                    "client_id": cid,
                    "name": info["name"],
                    "color": info["color"],
                }
            )
        return result

    def _emit_state(self):
        if not self.is_active:
            self.state_changed.emit(False, "Colaborar")
        else:
            count = self.participant_count()
            self.state_changed.emit(True, f"En vivo ({count})")
        self.peers_changed.emit(self.get_participants())

    # ------------------------------------------------------------------
    # Inicio en modo Anfitrión
    # ------------------------------------------------------------------
    def start_host(
        self,
        editor: CodeEditor,
        filename: str,
        user_name: str,
        color: str,
        port: int = 8765,
        token: str | None = None,
    ) -> bool:
        self.stop()

        server = QWebSocketServer(
            "SeleneTeX-Collab",
            QWebSocketServer.SslMode.NonSecureMode,
            self,
        )
        if not server.listen(QHostAddress.SpecialAddress.Any, port):
            err = server.errorString() or f"No se pudo abrir el puerto {port}."
            server.deleteLater()
            self.error_occurred.emit(f"Error al iniciar anfitrión: {err}")
            return False

        self.mode = "host"
        self.user_name = user_name.strip() or "Anfitrión"
        self.user_color = color or COLLAB_COLORS[0][1]
        self.port = server.serverPort()
        self.token = (token or _generate_room_token()).strip()
        self.filename = filename or "Sin título.tex"
        self._server = server
        self._server.newConnection.connect(self._on_new_client_connection)

        lan_ip = _get_local_lan_ip()
        self.share_url = f"ws://{lan_ip}:{self.port}/?token={self.token}"

        # Inicializar CRDT con el contenido actual del editor
        self._doc = Doc()
        self._ytext = self._doc.get("content", type=Text)
        initial_text = editor.toPlainText()
        if initial_text:
            with self._doc.transaction():
                self._ytext += initial_text

        self._bind_editor(editor)
        self._emit_state()
        self.info_message.emit(f"Sesión iniciada en puerto {self.port}")
        return True

    # ------------------------------------------------------------------
    # Inicio en modo Invitado
    # ------------------------------------------------------------------
    def join_session(self, raw_url: str, user_name: str, color: str) -> bool:
        ws_url, token = parse_collab_url(raw_url)
        if not ws_url:
            self.error_occurred.emit("Introduce una dirección válida (ws://... o wss://...).")
            return False
        if not token:
            self.error_occurred.emit("La URL debe incluir el parámetro ?token=...")
            return False

        self.stop()
        self.mode = "guest"
        self.user_name = user_name.strip() or "Invitado"
        self.user_color = color or COLLAB_COLORS[1][1]
        self.token = token
        self._pending_token = token
        self.share_url = raw_url.strip()

        sock = QWebSocket()
        sock.setParent(self)
        sock.connected.connect(self._on_guest_connected)
        sock.disconnected.connect(self._on_guest_disconnected)
        sock.textMessageReceived.connect(self._on_guest_message)
        sock.errorOccurred.connect(self._on_guest_socket_error)
        self._socket = sock

        self._emit_state()
        self.info_message.emit(f"Conectando a {ws_url}...")
        sock.open(QUrl(ws_url))
        return True

    def attach_guest_editor(self, editor: CodeEditor):
        """Enlaza el editor recién creado por MainWindow tras recibir el estado inicial."""
        if self.mode != "guest" or self._doc is None or self._ytext is None:
            return
        self._bind_editor(editor)
        self._schedule_cursor_broadcast()

    # ------------------------------------------------------------------
    # Detener sesión y limpieza
    # ------------------------------------------------------------------
    def stop(self):
        was_active = self.is_active
        self._cursor_timer.stop()

        self._unbind_editor()

        if self._doc_sub is not None and self._doc is not None:
            try:
                self._doc.unobserve(self._doc_sub)
            except Exception:
                pass
        if self._ytext_sub is not None and self._ytext is not None:
            try:
                self._ytext.unobserve(self._ytext_sub)
            except Exception:
                pass
        self._doc_sub = None
        self._ytext_sub = None
        self._doc = None
        self._ytext = None

        for sock in list(self._clients.keys()):
            try:
                sock.disconnected.disconnect()
            except Exception:
                pass
            sock.close()
            sock.deleteLater()
        self._clients.clear()

        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None

        if self._socket is not None:
            try:
                self._socket.disconnected.disconnect()
                self._socket.errorOccurred.disconnect()
            except Exception:
                pass
            self._socket.close()
            self._socket.deleteLater()
            self._socket = None

        self._peers.clear()
        self.mode = "idle"
        self.share_url = ""
        self._applying_remote = False

        if was_active:
            self._emit_state()
            self.info_message.emit("Sesión colaborativa finalizada.")

    # ------------------------------------------------------------------
    # Enlace con CodeEditor + observadores CRDT
    # ------------------------------------------------------------------
    def _bind_editor(self, editor: CodeEditor):
        self._unbind_editor()
        self.editor = editor
        editor.document().contentsChange.connect(self._on_editor_contents_change)
        editor.cursorPositionChanged.connect(self._schedule_cursor_broadcast)
        editor.selectionChanged.connect(self._schedule_cursor_broadcast)

        if self._doc is not None and self._ytext is not None:
            self._doc_sub = self._doc.observe(self._on_doc_update)
            self._ytext_sub = self._ytext.observe(self._on_ytext_change)

    def _unbind_editor(self):
        if self.editor is None:
            return
        try:
            self.editor.document().contentsChange.disconnect(self._on_editor_contents_change)
        except Exception:
            pass
        try:
            self.editor.cursorPositionChanged.disconnect(self._schedule_cursor_broadcast)
        except Exception:
            pass
        try:
            self.editor.selectionChanged.disconnect(self._schedule_cursor_broadcast)
        except Exception:
            pass
        try:
            self.editor.clear_remote_cursors()
        except Exception:
            pass
        self.editor = None

    # ------------------------------------------------------------------
    # Puente Local -> CRDT -> Red
    # ------------------------------------------------------------------
    def _on_editor_contents_change(self, position: int, chars_removed: int, chars_added: int):
        if self._applying_remote or self.editor is None or self._doc is None or self._ytext is None:
            return
        if chars_removed == 0 and chars_added == 0:
            return

        old_text = str(self._ytext)
        utf8_start = _qt_pos_to_utf8_offset(old_text, position)
        utf8_end = (
            _qt_pos_to_utf8_offset(old_text, position + chars_removed)
            if chars_removed > 0
            else utf8_start
        )

        inserted = ""
        if chars_added > 0:
            doc = self.editor.document()
            c = QTextCursor(doc)
            c.setPosition(position)
            c.setPosition(position + chars_added, QTextCursor.MoveMode.KeepAnchor)
            inserted = c.selectedText().replace("\u2029", "\n")

        # Ignorar eventos espurios de QSyntaxHighlighter donde el texto no cambió
        old_slice = (
            old_text.encode("utf-8")[utf8_start:utf8_end].decode("utf-8")
            if chars_removed > 0
            else ""
        )
        if old_slice == inserted:
            return

        with self._doc.transaction():
            if utf8_end > utf8_start:
                del self._ytext[utf8_start:utf8_end]
            if inserted:
                self._ytext.insert(utf8_start, inserted)

        self._schedule_cursor_broadcast()

    def _on_doc_update(self, event):
        if self._applying_remote:
            return
        raw_update = event.update
        if not raw_update:
            return
        payload = {
            "type": "update",
            "client_id": self.client_id,
            "update_b64": base64.b64encode(raw_update).decode("ascii"),
        }
        self._send_to_network(payload)

    # ------------------------------------------------------------------
    # Puente Red -> CRDT -> Local
    # ------------------------------------------------------------------
    def _apply_remote_update(self, update_b64: str):
        if self._doc is None or not update_b64:
            return
        try:
            raw = base64.b64decode(update_b64)
        except Exception:
            return
        self._applying_remote = True
        try:
            self._doc.apply_update(raw)
        finally:
            self._applying_remote = False

    def _on_ytext_change(self, event):
        if not self._applying_remote or self.editor is None:
            return
        delta = event.delta
        if not delta:
            return

        doc = self.editor.document()
        raw_utf8 = bytearray(doc.toPlainText().encode("utf-8"))
        utf8_idx = 0

        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        try:
            for op in delta:
                if "retain" in op:
                    utf8_idx += int(op["retain"])
                elif "delete" in op:
                    n_bytes = int(op["delete"])
                    qt_start = _utf8_bytes_to_qt_pos(raw_utf8, utf8_idx)
                    qt_end = _utf8_bytes_to_qt_pos(raw_utf8, utf8_idx + n_bytes)
                    cursor.setPosition(qt_start)
                    cursor.setPosition(qt_end, QTextCursor.MoveMode.KeepAnchor)
                    cursor.removeSelectedText()
                    del raw_utf8[utf8_idx : utf8_idx + n_bytes]
                elif "insert" in op:
                    ins_text = str(op["insert"])
                    qt_pos = _utf8_bytes_to_qt_pos(raw_utf8, utf8_idx)
                    cursor.setPosition(qt_pos)
                    cursor.insertText(ins_text)
                    ins_bytes = ins_text.encode("utf-8")
                    raw_utf8[utf8_idx:utf8_idx] = ins_bytes
                    utf8_idx += len(ins_bytes)
        finally:
            cursor.endEditBlock()

    # ------------------------------------------------------------------
    # Cursores remotos (presencia)
    # ------------------------------------------------------------------
    def _schedule_cursor_broadcast(self):
        if self.is_active and self.editor is not None:
            if not self._cursor_timer.isActive():
                self._cursor_timer.start()

    def _broadcast_local_cursor(self):
        if not self.is_active or self.editor is None:
            return
        c = self.editor.textCursor()
        payload = {
            "type": "cursor",
            "client_id": self.client_id,
            "name": self.user_name,
            "color": self.user_color,
            "pos": c.position(),
            "anchor": c.anchor(),
        }
        self._send_to_network(payload)

    def _apply_remote_cursor(self, msg: dict):
        if self.editor is None:
            return
        cid = msg.get("client_id", "")
        if not cid or cid == self.client_id:
            return
        self.editor.set_remote_cursor(
            cid,
            msg.get("name", "Invitado"),
            msg.get("color", "#38bdf8"),
            int(msg.get("pos", 0)),
            int(msg.get("anchor", 0)),
        )

    # ------------------------------------------------------------------
    # Envío de mensajes por red
    # ------------------------------------------------------------------
    def _send_json(self, sock: QWebSocket, payload: dict):
        try:
            sock.sendTextMessage(json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

    def _broadcast_host(self, payload: dict, exclude: QWebSocket | None = None):
        raw = json.dumps(payload, ensure_ascii=False)
        for sock, meta in list(self._clients.items()):
            if sock is exclude or not meta.get("authed"):
                continue
            try:
                sock.sendTextMessage(raw)
            except Exception:
                pass

    def _send_to_network(self, payload: dict):
        if self.mode == "host":
            self._broadcast_host(payload)
        elif self.mode == "guest" and self._socket is not None:
            self._send_json(self._socket, payload)

    # ------------------------------------------------------------------
    # Eventos del servidor (Anfitrión)
    # ------------------------------------------------------------------
    def _on_new_client_connection(self):
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                continue
            self._clients[sock] = {"authed": False, "client_id": "", "name": "", "color": ""}
            sock.textMessageReceived.connect(
                lambda text, s=sock: self._on_host_message(s, text)
            )
            sock.disconnected.connect(
                lambda s=sock: self._on_host_client_disconnected(s)
            )

    def _on_host_message(self, sock: QWebSocket, text: str):
        if len(text.encode("utf-8")) > MAX_MESSAGE_BYTES:
            sock.close()
            return
        try:
            msg = json.loads(text)
        except json.JSONDecodeError:
            return

        meta = self._clients.get(sock)
        if meta is None:
            return

        mtype = msg.get("type")
        if not meta["authed"]:
            if mtype != "hello":
                sock.close()
                return
            supplied_token = str(msg.get("token", "")).strip()
            if not secrets.compare_digest(supplied_token, self.token):
                self._send_json(sock, {"type": "error", "message": "Token de sesión inválido."})
                sock.close()
                return

            cid = str(msg.get("client_id") or uuid.uuid4().hex[:12])
            name = str(msg.get("name") or "Invitado")[:32]
            color = str(msg.get("color") or COLLAB_COLORS[1][1])
            meta.update({"authed": True, "client_id": cid, "name": name, "color": color})
            self._peers[cid] = {"name": name, "color": color}

            # Enviar estado completo del CRDT y lista de participantes actuales
            state_b64 = (
                base64.b64encode(self._doc.get_update()).decode("ascii")
                if self._doc is not None
                else ""
            )
            peers_list = [
                {"client_id": self.client_id, "name": self.user_name, "color": self.user_color}
            ]
            for other_cid, other_info in self._peers.items():
                if other_cid != cid:
                    peers_list.append(
                        {
                            "client_id": other_cid,
                            "name": other_info["name"],
                            "color": other_info["color"],
                        }
                    )

            self._send_json(
                sock,
                {
                    "type": "init",
                    "filename": self.filename,
                    "state_b64": state_b64,
                    "peers": peers_list,
                },
            )

            # Avisar a los demás clientes
            self._broadcast_host(
                {"type": "peer_joined", "client_id": cid, "name": name, "color": color},
                exclude=sock,
            )
            self._emit_state()
            self.info_message.emit(f"{name} se ha unido a la sesión.")
            self._schedule_cursor_broadcast()
            return

        if mtype == "update":
            update_b64 = msg.get("update_b64", "")
            self._apply_remote_update(update_b64)
            self._broadcast_host(msg, exclude=sock)
        elif mtype == "cursor":
            msg["client_id"] = meta["client_id"]
            msg["name"] = meta["name"]
            msg["color"] = meta["color"]
            self._apply_remote_cursor(msg)
            self._broadcast_host(msg, exclude=sock)

    def _on_host_client_disconnected(self, sock: QWebSocket):
        meta = self._clients.pop(sock, None)
        sock.deleteLater()
        if not meta or not meta.get("authed"):
            return
        cid = meta["client_id"]
        name = meta["name"]
        self._peers.pop(cid, None)
        if self.editor is not None:
            self.editor.remove_remote_cursor(cid)
        self._broadcast_host({"type": "peer_left", "client_id": cid, "name": name})
        self._emit_state()
        self.info_message.emit(f"{name} salió de la sesión.")

    # ------------------------------------------------------------------
    # Eventos del cliente (Invitado)
    # ------------------------------------------------------------------
    def _on_guest_connected(self):
        if self._socket is None:
            return
        self._send_json(
            self._socket,
            {
                "type": "hello",
                "client_id": self.client_id,
                "name": self.user_name,
                "color": self.user_color,
                "token": self._pending_token,
            },
        )

    def _on_guest_message(self, text: str):
        if len(text.encode("utf-8")) > MAX_MESSAGE_BYTES:
            return
        try:
            msg = json.loads(text)
        except json.JSONDecodeError:
            return

        mtype = msg.get("type")
        if mtype == "error":
            err_msg = msg.get("message", "Error del anfitrión.")
            self.error_occurred.emit(err_msg)
            self.stop()
            return

        if mtype == "init":
            self.filename = str(msg.get("filename") or "Compartido.tex")
            state_b64 = msg.get("state_b64", "")
            self._doc = Doc()
            self._ytext = self._doc.get("content", type=Text)
            if state_b64:
                self._doc.apply_update(base64.b64decode(state_b64))
            self._peers.clear()
            for peer in msg.get("peers", []):
                cid = peer.get("client_id", "")
                if cid and cid != self.client_id:
                    self._peers[cid] = {
                        "name": peer.get("name", "Anfitrión"),
                        "color": peer.get("color", COLLAB_COLORS[0][1]),
                    }
            initial_text = str(self._ytext)
            self.guest_document_ready.emit(self.filename, initial_text)
            self._emit_state()
            self.info_message.emit(f"Conectado al documento «{self.filename}».")
            return

        if mtype == "update":
            if msg.get("client_id") == self.client_id:
                return
            self._apply_remote_update(msg.get("update_b64", ""))
        elif mtype == "cursor":
            self._apply_remote_cursor(msg)
        elif mtype == "peer_joined":
            cid = msg.get("client_id", "")
            if cid and cid != self.client_id:
                name = msg.get("name", "Invitado")
                self._peers[cid] = {"name": name, "color": msg.get("color", "#38bdf8")}
                self._emit_state()
                self.info_message.emit(f"{name} se ha unido a la sesión.")
                self._schedule_cursor_broadcast()
        elif mtype == "peer_left":
            cid = msg.get("client_id", "")
            name = msg.get("name", "Participante")
            if cid in self._peers:
                del self._peers[cid]
            if self.editor is not None:
                self.editor.remove_remote_cursor(cid)
            self._emit_state()
            self.info_message.emit(f"{name} salió de la sesión.")

    def _on_guest_disconnected(self):
        if self.mode == "guest":
            self.stop()

    def _on_guest_socket_error(self, _error):
        if self._socket is not None:
            err = self._socket.errorString() or "No se pudo conectar al anfitrión."
            self.error_occurred.emit(f"Error de conexión: {err}")
        self.stop()


# ======================================================================
# Diálogo de Colaboración en tiempo real
# ======================================================================
class CollabDialog(QDialog):
    """Diálogo para iniciar una sesión como anfitrión o unirse como invitado."""

    def __init__(
        self,
        session: CollabSession,
        active_editor: CodeEditor,
        active_filename: str,
        theme_name: str = "dark",
        parent=None,
    ):
        super().__init__(parent)
        self.session = session
        self.active_editor = active_editor
        self.active_filename = active_filename
        self._theme = theme_name
        self._settings = QSettings("SeleneTeX", "SeleneTeX")

        self.setWindowTitle("Colaboración en tiempo real — SeleneTeX")
        self.setMinimumWidth(540)

        t = SEMANTIC_TOKENS.get(theme_name, SEMANTIC_TOKENS["dark"])

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)

        title = QLabel("Edición colaborativa en tiempo real", self)
        title.setObjectName("dialogTitle")
        subtitle = QLabel(
            "Comparte el documento .tex actual con otra persona en tu red local (LAN) "
            "o por Internet usando Tailscale, ngrok o Cloudflare Tunnel.",
            self,
        )
        subtitle.setObjectName("dialogSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(subtitle)

        # Identidad del usuario (nombre + color)
        id_row = QHBoxLayout()
        id_row.setSpacing(10)

        lbl_name = QLabel("Tu nombre:", self)
        self.edit_name = QLineEdit(self)
        saved_name = self._settings.value("collab/user_name", getpass.getuser() or "Usuario", type=str)
        self.edit_name.setText(saved_name)
        self.edit_name.setPlaceholderText("Ej. Jorge")

        lbl_color = QLabel("Color:", self)
        self.combo_color = QComboBox(self)
        self.combo_color.setIconSize(QSize(12, 12))
        saved_color = self._settings.value("collab/user_color", COLLAB_COLORS[0][1], type=str)
        selected_idx = 0
        for i, (cname, chex) in enumerate(COLLAB_COLORS):
            self.combo_color.addItem(_color_dot_icon(chex, 12), cname, chex)
            if chex == saved_color:
                selected_idx = i
        self.combo_color.setCurrentIndex(selected_idx)

        id_row.addWidget(lbl_name)
        id_row.addWidget(self.edit_name, 1)
        id_row.addWidget(lbl_color)
        id_row.addWidget(self.combo_color)
        root.addLayout(id_row)

        # Pestañas Anfitrión / Invitado
        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs)

        # --- Tab 1: Anfitrión ---
        host_tab = QWidget(self)
        host_lay = QVBoxLayout(host_tab)
        host_lay.setContentsMargins(12, 12, 12, 12)
        host_lay.setSpacing(10)

        doc_lbl = QLabel(f"Documento a compartir: <b>{active_filename}</b>", host_tab)
        host_lay.addWidget(doc_lbl)

        port_row = QHBoxLayout()
        port_row.addWidget(QLabel("Puerto local:", host_tab))
        self.spin_port = QSpinBox(host_tab)
        self.spin_port.setRange(1024, 65535)
        self.spin_port.setValue(self._settings.value("collab/port", 8765, type=int))
        port_row.addWidget(self.spin_port)
        port_row.addStretch()
        self.btn_start_host = QPushButton(" Iniciar sesión", host_tab)
        self.btn_start_host.setObjectName("primaryBtn")
        self.btn_start_host.setIcon(svg_icon("users", "#ffffff", 14))
        self.btn_start_host.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start_host.clicked.connect(self._on_start_host)
        port_row.addWidget(self.btn_start_host)
        host_lay.addLayout(port_row)

        url_lbl = QLabel("Enlace de invitación (comparte esto con tu compañero):", host_tab)
        host_lay.addWidget(url_lbl)

        url_row = QHBoxLayout()
        self.edit_share_url = QLineEdit(host_tab)
        self.edit_share_url.setReadOnly(True)
        self.edit_share_url.setPlaceholderText("Inicia la sesión para generar el enlace...")
        self.edit_share_url.setStyleSheet(
            f"font-family:'JetBrains Mono','DejaVu Sans Mono',monospace;font-size:11.5px;"
        )
        self.btn_copy_url = QPushButton("Copiar", host_tab)
        self.btn_copy_url.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_url.clicked.connect(self._copy_share_url)
        url_row.addWidget(self.edit_share_url, 1)
        url_row.addWidget(self.btn_copy_url)
        host_lay.addLayout(url_row)

        hint = QLabel(
            "Para conectar fuera de tu Wi-Fi/LAN, usa Tailscale (IP de Tailscale) o expón el puerto con "
            "<code>ngrok tcp 8765</code> / <code>cloudflared tunnel --url http://localhost:8765</code>.",
            host_tab,
        )
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{t['text_muted']};font-size:11px;")
        host_lay.addWidget(hint)
        self.tabs.addTab(host_tab, "Crear sesión (Anfitrión)")

        # --- Tab 2: Invitado ---
        guest_tab = QWidget(self)
        guest_lay = QVBoxLayout(guest_tab)
        guest_lay.setContentsMargins(12, 12, 12, 12)
        guest_lay.setSpacing(10)

        guest_lay.addWidget(QLabel("Pega el enlace de invitación del anfitrión:", guest_tab))
        self.edit_join_url = QLineEdit(guest_tab)
        self.edit_join_url.setPlaceholderText("ws://192.168.1.42:8765/?token=ABC123")
        saved_url = self._settings.value("collab/last_url", "", type=str)
        if saved_url:
            self.edit_join_url.setText(saved_url)
        guest_lay.addWidget(self.edit_join_url)

        join_row = QHBoxLayout()
        join_row.addStretch()
        self.btn_join = QPushButton(" Unirse a la sesión", guest_tab)
        self.btn_join.setObjectName("primaryBtn")
        self.btn_join.setIcon(svg_icon("users", "#ffffff", 14))
        self.btn_join.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_join.clicked.connect(self._on_join)
        join_row.addWidget(self.btn_join)
        guest_lay.addLayout(join_row)
        guest_lay.addStretch()
        self.tabs.addTab(guest_tab, "Unirse a sesión (Invitado)")

        # Panel de participantes y estado activo
        peers_frame = QFrame(self)
        peers_frame.setObjectName("aiBubble")
        peers_lay = QVBoxLayout(peers_frame)
        peers_lay.setContentsMargins(12, 10, 12, 10)
        peers_lay.setSpacing(6)

        self.lbl_session_status = QLabel("Estado: Sin sesión activa", peers_frame)
        peers_lay.addWidget(self.lbl_session_status)

        self.list_peers = QListWidget(peers_frame)
        self.list_peers.setMaximumHeight(96)
        peers_lay.addWidget(self.list_peers)
        root.addWidget(peers_frame)

        # Botones inferiores
        footer = QHBoxLayout()
        self.btn_stop = QPushButton("Detener / Salir de la sesión", self)
        self.btn_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_stop.clicked.connect(self._on_stop)
        footer.addWidget(self.btn_stop)
        footer.addStretch()
        btn_close = QPushButton("Cerrar", self)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        footer.addWidget(btn_close)
        root.addLayout(footer)

        self.session.peers_changed.connect(self._refresh_ui)
        self.session.state_changed.connect(self._on_session_state_changed)
        self.session.error_occurred.connect(self._show_error)
        self.finished.connect(self._disconnect_session_signals)

        if self.session.mode == "guest":
            self.tabs.setCurrentIndex(1)
        self._refresh_ui()

    def _on_session_state_changed(self, _active: bool, _label: str):
        self._refresh_ui()

    def _disconnect_session_signals(self):
        for sig, slot in (
            (self.session.peers_changed, self._refresh_ui),
            (self.session.state_changed, self._on_session_state_changed),
            (self.session.error_occurred, self._show_error),
        ):
            try:
                sig.disconnect(slot)
            except Exception:
                pass

    def _save_identity(self):
        self._settings.setValue("collab/user_name", self.edit_name.text().strip() or "Usuario")
        self._settings.setValue("collab/user_color", self.combo_color.currentData())
        self._settings.setValue("collab/port", self.spin_port.value())

    def _on_start_host(self):
        self._save_identity()
        ok = self.session.start_host(
            editor=self.active_editor,
            filename=self.active_filename,
            user_name=self.edit_name.text().strip() or "Anfitrión",
            color=self.combo_color.currentData(),
            port=self.spin_port.value(),
        )
        if ok:
            self._refresh_ui()

    def _on_join(self):
        self._save_identity()
        url = self.edit_join_url.text().strip()
        if url:
            self._settings.setValue("collab/last_url", url)
        self.session.join_session(
            raw_url=url,
            user_name=self.edit_name.text().strip() or "Invitado",
            color=self.combo_color.currentData(),
        )
        self._refresh_ui()

    def _on_stop(self):
        self.session.stop()
        self._refresh_ui()

    def _copy_share_url(self):
        url = self.edit_share_url.text().strip()
        if url:
            QApplication.clipboard().setText(url)
            self.btn_copy_url.setText("¡Copiado!")
            QTimer.singleShot(1500, lambda: self.btn_copy_url.setText("Copiar"))

    def _show_error(self, msg: str):
        self.lbl_session_status.setText(f"<span style='color:#f87171;'>{msg}</span>")

    def _refresh_ui(self):
        active = self.session.is_active
        self.btn_start_host.setEnabled(not active)
        self.btn_join.setEnabled(not active)
        self.spin_port.setEnabled(not active)
        self.edit_name.setEnabled(not active)
        self.combo_color.setEnabled(not active)
        self.btn_stop.setEnabled(active)

        if self.session.mode == "host":
            self.edit_share_url.setText(self.session.share_url)
            self.btn_copy_url.setEnabled(True)
            self.lbl_session_status.setText(
                f"Estado: <b>Anfitrión activo</b> — {self.session.filename} "
                f"({self.session.participant_count()} participante(s))"
            )
        elif self.session.mode == "guest":
            self.edit_share_url.clear()
            self.btn_copy_url.setEnabled(False)
            self.lbl_session_status.setText(
                f"Estado: <b>Conectado como invitado</b> — {self.session.filename} "
                f"({self.session.participant_count()} participante(s))"
            )
        else:
            self.edit_share_url.clear()
            self.btn_copy_url.setEnabled(False)
            self.lbl_session_status.setText("Estado: Sin sesión activa")

        self.list_peers.clear()
        self.list_peers.setIconSize(QSize(11, 11))
        for p in self.session.get_participants():
            item = QListWidgetItem(_color_dot_icon(p.get("color", "#38bdf8"), 11), p["name"])
            self.list_peers.addItem(item)
