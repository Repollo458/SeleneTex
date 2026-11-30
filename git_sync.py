# This Python file uses the following encoding: utf-8
"""Sincronización integrada con Git / GitHub / GitLab para proyectos LaTeX en SeleneTeX."""

from __future__ import annotations

import datetime
import os
import pathlib
import platform
import shutil
import subprocess
import sys

from PySide6.QtCore import QSize, QThread, Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from highlighter import SEMANTIC_TOKENS
from icons import svg_icon

LATEX_GITIGNORE = """# Archivos auxiliares y compilación LaTeX (SeleneTeX)
.tex_builds/
*.aux
*.bbl
*.bcf
*.blg
*.fdb_latexmk
*.fls
*.idx
*.ilg
*.ind
*.lof
*.log
*.lot
*.nav
*.out
*.run.xml
*.snm
*.synctex.gz
*.toc
*.vrb
*.xdv
"""


def find_git_binary() -> str | None:
    """Localiza el ejecutable de Git en Windows, macOS o Linux."""
    found = shutil.which("git")
    if found:
        return found

    sys_name = platform.system()
    candidates: list[str] = []
    if sys_name == "Windows":
        local_app = os.environ.get("LOCALAPPDATA", "")
        prog_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        prog_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        candidates = [
            os.path.join(prog_files, "Git", "cmd", "git.exe"),
            os.path.join(prog_files, "Git", "bin", "git.exe"),
            os.path.join(prog_x86, "Git", "cmd", "git.exe"),
            os.path.join(local_app, "Programs", "Git", "cmd", "git.exe"),
        ]
    elif sys_name == "Darwin":
        candidates = ["/opt/homebrew/bin/git", "/usr/local/bin/git", "/usr/bin/git"]
    else:
        candidates = ["/usr/bin/git", "/usr/local/bin/git"]

    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


def _run_git(
    args: list[str],
    cwd: pathlib.Path | None = None,
    timeout: float = 30.0,
) -> tuple[bool, str]:
    """Ejecuta un comando git sin abrir ventana de consola en Windows."""
    git_bin = find_git_binary()
    if not git_bin:
        return (
            False,
            "No se encontró Git instalado en el sistema. Instálalo desde https://git-scm.com/",
        )
    env = os.environ.copy()
    # Evitar que git se quede colgado pidiendo credenciales interactivas en terminal oculta
    env.setdefault("GIT_TERMINAL_PROMPT", "0")
    try:
        proc = subprocess.run(
            [git_bin, *args],
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        combined = "\n".join(p for p in (out, err) if p)
        return proc.returncode == 0, combined
    except subprocess.TimeoutExpired:
        return False, "Tiempo agotado al ejecutar Git. Comprueba tu conexión o credenciales."
    except OSError as exc:
        return False, f"Error al ejecutar Git: {exc}"


def is_git_repo(folder: pathlib.Path | None) -> bool:
    if folder is None or not folder.is_dir():
        return False
    ok, out = _run_git(["rev-parse", "--is-inside-work-tree"], cwd=folder, timeout=3.0)
    return ok and out.strip().lower() == "true"


def get_repo_status(folder: pathlib.Path | None) -> dict:
    """Devuelve información resumida del repositorio Git de la carpeta."""
    info = {
        "git_installed": find_git_binary() is not None,
        "is_repo": False,
        "branch": "",
        "remote_url": "",
        "changed_count": 0,
        "has_conflicts": False,
        "root": None,
    }
    if not info["git_installed"] or folder is None or not folder.is_dir():
        return info

    ok_root, root_out = _run_git(["rev-parse", "--show-toplevel"], cwd=folder, timeout=3.0)
    if not ok_root or not root_out:
        return info

    repo_root = pathlib.Path(root_out.splitlines()[0].strip())
    info["is_repo"] = True
    info["root"] = repo_root

    ok_br, br_out = _run_git(["symbolic-ref", "--short", "HEAD"], cwd=repo_root, timeout=3.0)
    if ok_br and br_out:
        info["branch"] = br_out.splitlines()[0].strip()
    else:
        ok_br2, br_out2 = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root, timeout=3.0)
        info["branch"] = br_out2.splitlines()[0].strip() if ok_br2 and br_out2 else "main"

    ok_rem, rem_out = _run_git(["remote", "get-url", "origin"], cwd=repo_root, timeout=3.0)
    if ok_rem and rem_out:
        info["remote_url"] = rem_out.splitlines()[0].strip()

    ok_st, st_out = _run_git(["status", "--porcelain"], cwd=repo_root, timeout=4.0)
    if ok_st and st_out:
        lines = [ln for ln in st_out.splitlines() if ln.strip()]
        info["changed_count"] = len(lines)
        for ln in lines:
            code = ln[:2]
            if "U" in code or code in ("AA", "DD"):
                info["has_conflicts"] = True
                break
    return info


def get_recent_commits(folder: pathlib.Path, limit: int = 12) -> list[tuple[str, str, str, str]]:
    """Devuelve lista de (hash_corto, autor, fecha_relativa, mensaje)."""
    ok, out = _run_git(
        ["log", f"-n{limit}", "--pretty=format:%h\t%an\t%ar\t%s"],
        cwd=folder,
        timeout=4.0,
    )
    if not ok or not out:
        return []
    commits: list[tuple[str, str, str, str]] = []
    for line in out.splitlines():
        parts = line.split("\t", 3)
        if len(parts) == 4:
            commits.append((parts[0], parts[1], parts[2], parts[3]))
    return commits


def ensure_latex_gitignore(folder: pathlib.Path) -> None:
    """Crea un .gitignore adecuado para LaTeX si no existe."""
    gi = folder / ".gitignore"
    if not gi.exists():
        gi.write_text(LATEX_GITIGNORE, encoding="utf-8")


def set_remote_origin(folder: pathlib.Path, remote_url: str) -> tuple[bool, str]:
    url = remote_url.strip()
    if not url:
        return False, "Introduce una URL de repositorio válida (GitHub / GitLab)."
    ok_get, _ = _run_git(["remote", "get-url", "origin"], cwd=folder, timeout=3.0)
    if ok_get:
        ok, out = _run_git(["remote", "set-url", "origin", url], cwd=folder, timeout=5.0)
    else:
        ok, out = _run_git(["remote", "add", "origin", url], cwd=folder, timeout=5.0)
    if ok:
        return True, f"Remoto origin configurado: {url}"
    return False, out or "No se pudo configurar el remoto origin."


def init_git_repo(folder: pathlib.Path, remote_url: str = "") -> tuple[bool, str]:
    """Inicializa un repositorio Git con rama 'main', .gitignore LaTeX y remoto opcional."""
    ok, out = _run_git(["init", "-b", "main"], cwd=folder, timeout=8.0)
    if not ok:
        ok, out = _run_git(["init"], cwd=folder, timeout=8.0)
        if not ok:
            return False, out or "No se pudo inicializar el repositorio Git."
    ensure_latex_gitignore(folder)
    if remote_url.strip():
        ok_r, msg_r = set_remote_origin(folder, remote_url)
        if not ok_r:
            return False, msg_r
    return True, "Repositorio Git inicializado con .gitignore para LaTeX."


def _ensure_git_identity(folder: pathlib.Path) -> tuple[bool, str]:
    ok_n, name = _run_git(["config", "user.name"], cwd=folder, timeout=3.0)
    ok_e, email = _run_git(["config", "user.email"], cwd=folder, timeout=3.0)
    if ok_n and name.strip() and ok_e and email.strip():
        return True, ""
    return (
        False,
        "Git necesita tu nombre y correo antes del primer commit.\n"
        'Ejecuta una vez en terminal:\n'
        '  git config --global user.name "Tu Nombre"\n'
        '  git config --global user.email "tu@correo.com"',
    )


def pull_changes(folder: pathlib.Path) -> tuple[bool, str]:
    """Baja los últimos cambios del remoto usando pull --rebase --autostash."""
    st = get_repo_status(folder)
    if not st["is_repo"]:
        return False, "Esta carpeta no es un repositorio Git."
    if not st["remote_url"]:
        return False, "No hay ningún remoto 'origin' configurado."
    branch = st["branch"] or "main"
    repo_root = st["root"] or folder

    ok, out = _run_git(
        ["pull", "--rebase", "--autostash", "origin", branch],
        cwd=repo_root,
        timeout=45.0,
    )
    if ok:
        return True, "Cambios descargados y actualizados correctamente."
    low = out.lower()
    if "couldn't find remote ref" in low or "no such ref" in low:
        return True, "El repositorio remoto aún está vacío (sin commits previos)."
    if "conflict" in low or "merge conflict" in low:
        return (
            False,
            "Se detectó un conflicto al combinar cambios en la misma línea.\n"
            "Abre el archivo marcado con <<<<<<< / >>>>>>>, resuélvelo y vuelve a sincronizar.",
        )
    return False, out or "Error al descargar cambios del remoto."


def sync_project(folder: pathlib.Path, commit_message: str = "") -> tuple[bool, str]:
    """Sincroniza el proyecto completo: add -> commit -> pull --rebase -> push."""
    st = get_repo_status(folder)
    if not st["is_repo"]:
        return False, "Esta carpeta no es un repositorio Git."
    if st["has_conflicts"]:
        return (
            False,
            "Hay conflictos de Git sin resolver en este proyecto. Resuélvelos antes de sincronizar.",
        )

    repo_root = st["root"] or folder
    branch = st["branch"] or "main"

    # 1. Añadir cambios locales
    ok_add, out_add = _run_git(["add", "-A"], cwd=repo_root, timeout=15.0)
    if not ok_add:
        return False, out_add or "Error al preparar archivos (git add)."

    # 2. Commit si hay algo en staging
    ok_diff, _ = _run_git(["diff", "--cached", "--quiet"], cwd=repo_root, timeout=5.0)
    committed = False
    if not ok_diff:  # código 1 = hay cambios en staging
        ok_id, err_id = _ensure_git_identity(repo_root)
        if not ok_id:
            return False, err_id
        msg = commit_message.strip()
        if not msg:
            now_txt = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            msg = f"Actualización desde SeleneTeX ({now_txt})"
        ok_c, out_c = _run_git(["commit", "-m", msg], cwd=repo_root, timeout=15.0)
        if not ok_c:
            return False, out_c or "Error al crear commit."
        committed = True

    # 3. Si no hay remoto, informar de commit local
    if not st["remote_url"]:
        if committed:
            return True, "Cambios guardados en Git local (añade una URL de GitHub/GitLab para compartir)."
        return True, "No había cambios nuevos (sin remoto configurado)."

    # 4. Pull --rebase antes de subir
    ok_pull, out_pull = _run_git(
        ["pull", "--rebase", "--autostash", "origin", branch],
        cwd=repo_root,
        timeout=45.0,
    )
    if not ok_pull:
        low = out_pull.lower()
        if "couldn't find remote ref" not in low and "no such ref" not in low:
            if "conflict" in low:
                return (
                    False,
                    "Conflicto al combinar tus cambios con los de tu compañero.\n"
                    "Revisa los marcadores <<<<<<< / >>>>>>> en el editor.",
                )
            return False, out_pull or "Error al descargar cambios antes de subir."

    # 5. Push al remoto
    ok_push, out_push = _run_git(
        ["push", "-u", "origin", branch],
        cwd=repo_root,
        timeout=45.0,
    )
    if not ok_push:
        return False, out_push or "Error al subir cambios (comprueba tus credenciales de GitHub/GitLab)."

    if committed:
        return True, f"Sincronizado correctamente en la rama «{branch}»."
    return True, f"Repositorio al día en la rama «{branch}»."


def clone_git_repo(
    repo_url: str,
    dest_parent: pathlib.Path,
) -> tuple[bool, pathlib.Path | None, str]:
    """Clona un repositorio remoto dentro de dest_parent y devuelve la carpeta creada."""
    url = repo_url.strip()
    if not url:
        return False, None, "Introduce la URL del repositorio a clonar."
    if not dest_parent.is_dir():
        return False, None, "Selecciona una carpeta de destino válida."

    repo_name = url.rstrip("/").rsplit("/", 1)[-1]
    if repo_name.endswith(".git"):
        repo_name = repo_name[:-4]
    repo_name = repo_name or "proyecto_latex"
    target_dir = dest_parent / repo_name
    if target_dir.exists():
        return False, None, f"La carpeta «{target_dir.name}» ya existe en el destino."

    ok, out = _run_git(["clone", url, str(target_dir)], cwd=dest_parent, timeout=90.0)
    if not ok:
        return False, None, out or "No se pudo clonar el repositorio."
    return True, target_dir, f"Proyecto clonado en {target_dir}"


# ======================================================================
# Worker en segundo plano para no bloquear la UI
# ======================================================================
class GitTaskWorker(QThread):
    finished_result = Signal(bool, str, object)  # (ok, message, extra_payload)

    def __init__(self, action: str, **kwargs):
        super().__init__()
        self.action = action
        self.kwargs = kwargs

    def run(self):
        try:
            if self.action == "sync":
                ok, msg = sync_project(
                    self.kwargs["folder"],
                    self.kwargs.get("commit_message", ""),
                )
                self.finished_result.emit(ok, msg, None)
            elif self.action == "pull":
                ok, msg = pull_changes(self.kwargs["folder"])
                self.finished_result.emit(ok, msg, None)
            elif self.action == "clone":
                ok, target_dir, msg = clone_git_repo(
                    self.kwargs["repo_url"],
                    self.kwargs["dest_parent"],
                )
                self.finished_result.emit(ok, msg, target_dir)
            else:
                self.finished_result.emit(False, "Acción Git desconocida.", None)
        except Exception as exc:
            self.finished_result.emit(False, str(exc), None)


# ======================================================================
# Diálogo principal de Sincronización Git / GitHub
# ======================================================================
class GitSyncDialog(QDialog):
    """Interfaz visual para inicializar, clonar y sincronizar proyectos LaTeX con Git."""

    sync_completed = Signal()
    repo_cloned = Signal(object)  # pathlib.Path

    def __init__(
        self,
        project_dir: pathlib.Path | None,
        save_before_sync_cb=None,
        theme_name: str = "dark",
        parent=None,
    ):
        super().__init__(parent)
        self.project_dir = project_dir
        self._save_before_sync_cb = save_before_sync_cb
        self._theme = theme_name
        self._worker: GitTaskWorker | None = None

        self.setWindowTitle("Sincronización Git / GitHub — SeleneTeX")
        self.setMinimumWidth(580)
        t = SEMANTIC_TOKENS.get(theme_name, SEMANTIC_TOKENS["dark"])

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(12)

        title = QLabel("Sincronización de proyecto con Git / GitHub", self)
        title.setObjectName("dialogTitle")
        subtitle = QLabel(
            "Trabaja en el mismo proyecto LaTeX con otra persona a cualquier hora. "
            "Sube tus cambios y baja los de tu compañero con un clic.",
            self,
        )
        subtitle.setObjectName("dialogSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(subtitle)

        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs)

        # --- Tab 1: Proyecto actual ---
        sync_tab = QWidget(self)
        sync_lay = QVBoxLayout(sync_tab)
        sync_lay.setContentsMargins(12, 12, 12, 12)
        sync_lay.setSpacing(10)

        folder_txt = str(project_dir) if project_dir is not None else "Ninguna carpeta abierta"
        self.lbl_folder = QLabel(f"Carpeta del proyecto: <b>{folder_txt}</b>", sync_tab)
        self.lbl_folder.setWordWrap(True)
        sync_lay.addWidget(self.lbl_folder)

        self.lbl_repo_info = QLabel("", sync_tab)
        self.lbl_repo_info.setWordWrap(True)
        sync_lay.addWidget(self.lbl_repo_info)

        # Bloque remoto (para init o cambiar origin)
        rem_row = QHBoxLayout()
        rem_row.addWidget(QLabel("URL remota (GitHub/GitLab):", sync_tab))
        self.edit_remote = QLineEdit(sync_tab)
        self.edit_remote.setPlaceholderText("https://github.com/usuario/mi-proyecto-latex.git")
        self.btn_remote_action = QPushButton("Guardar remoto", sync_tab)
        self.btn_remote_action.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_remote_action.clicked.connect(self._on_remote_or_init)
        rem_row.addWidget(self.edit_remote, 1)
        rem_row.addWidget(self.btn_remote_action)
        sync_lay.addLayout(rem_row)

        # Bloque commit + sincronizar
        msg_row = QHBoxLayout()
        self.edit_commit_msg = QLineEdit(sync_tab)
        self.edit_commit_msg.setPlaceholderText("Mensaje del cambio (opcional, ej. Añadida sección 2)")
        msg_row.addWidget(self.edit_commit_msg, 1)
        sync_lay.addLayout(msg_row)

        act_row = QHBoxLayout()
        self.btn_pull = QPushButton(" Bajar cambios (Pull)", sync_tab)
        self.btn_pull.setIcon(svg_icon("arrow_down", t["text_primary"], 14))
        self.btn_pull.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pull.clicked.connect(self._on_pull)

        self.btn_sync = QPushButton(" Sincronizar ahora", sync_tab)
        self.btn_sync.setObjectName("primaryBtn")
        self.btn_sync.setIcon(svg_icon("git_branch", "#ffffff", 14))
        self.btn_sync.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_sync.clicked.connect(self._on_sync)

        act_row.addWidget(self.btn_pull)
        act_row.addStretch()
        act_row.addWidget(self.btn_sync)
        sync_lay.addLayout(act_row)

        # Historial reciente
        hist_lbl = QLabel("Historial reciente de cambios:", sync_tab)
        hist_lbl.setStyleSheet(f"color:{t['text_muted']};font-size:11.5px;font-weight:600;")
        sync_lay.addWidget(hist_lbl)

        self.list_commits = QListWidget(sync_tab)
        self.list_commits.setMaximumHeight(130)
        sync_lay.addWidget(self.list_commits)

        self.tabs.addTab(sync_tab, "Proyecto actual")

        # --- Tab 2: Clonar proyecto compartido ---
        clone_tab = QWidget(self)
        clone_lay = QVBoxLayout(clone_tab)
        clone_lay.setContentsMargins(12, 12, 12, 12)
        clone_lay.setSpacing(10)

        clone_lay.addWidget(QLabel("URL del repositorio compartido (GitHub / GitLab):", clone_tab))
        self.edit_clone_url = QLineEdit(clone_tab)
        self.edit_clone_url.setPlaceholderText("https://github.com/compañero/proyecto-latex.git")
        clone_lay.addWidget(self.edit_clone_url)

        dest_row = QHBoxLayout()
        self.edit_clone_dest = QLineEdit(clone_tab)
        self.edit_clone_dest.setText(str(pathlib.Path.home()))
        btn_browse = QPushButton("Elegir carpeta...", clone_tab)
        btn_browse.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_browse.clicked.connect(self._browse_clone_dest)
        dest_row.addWidget(self.edit_clone_dest, 1)
        dest_row.addWidget(btn_browse)
        clone_lay.addWidget(QLabel("Guardar copia local en:", clone_tab))
        clone_lay.addLayout(dest_row)

        clone_btn_row = QHBoxLayout()
        clone_btn_row.addStretch()
        self.btn_clone = QPushButton(" Clonar y abrir proyecto", clone_tab)
        self.btn_clone.setObjectName("primaryBtn")
        self.btn_clone.setIcon(svg_icon("folder_open", "#ffffff", 14))
        self.btn_clone.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_clone.clicked.connect(self._on_clone)
        clone_btn_row.addWidget(self.btn_clone)
        clone_lay.addLayout(clone_btn_row)
        clone_lay.addStretch()

        self.tabs.addTab(clone_tab, "Clonar proyecto compartido")

        # Consola de estado
        status_frame = QFrame(self)
        status_frame.setObjectName("aiBubble")
        st_lay = QVBoxLayout(status_frame)
        st_lay.setContentsMargins(12, 8, 12, 8)
        self.lbl_feedback = QLabel("Listo.", status_frame)
        self.lbl_feedback.setWordWrap(True)
        st_lay.addWidget(self.lbl_feedback)
        root.addWidget(status_frame)

        # Pie
        footer = QHBoxLayout()
        footer.addStretch()
        btn_close = QPushButton("Cerrar", self)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.accept)
        footer.addWidget(btn_close)
        root.addLayout(footer)

        self._refresh_status()

    def _set_busy(self, busy: bool, msg: str = ""):
        self.btn_sync.setEnabled(not busy and self._can_sync)
        self.btn_pull.setEnabled(not busy and self._can_pull)
        self.btn_remote_action.setEnabled(not busy and self._git_ok and self.project_dir is not None)
        self.btn_clone.setEnabled(not busy and self._git_ok)
        if msg:
            self.lbl_feedback.setText(msg)

    def _refresh_status(self):
        st = get_repo_status(self.project_dir)
        self._git_ok = st["git_installed"]
        self._is_repo = st["is_repo"]
        self._can_sync = self._git_ok and self._is_repo
        self._can_pull = self._git_ok and self._is_repo and bool(st["remote_url"])

        if not self._git_ok:
            self.lbl_repo_info.setText(
                "<span style='color:#f87171;'>No se detectó Git en tu sistema. "
                "Instálalo desde <b>git-scm.com</b> y vuelve a abrir esta ventana.</span>"
            )
            self._set_busy(False)
            return

        if self.project_dir is None:
            self.lbl_repo_info.setText(
                "Abre primero una carpeta de proyecto (Archivo → Abrir carpeta de proyecto) "
                "o clona un repositorio compartido en la segunda pestaña."
            )
            self.btn_remote_action.setText("Inicializar Git")
            self._set_busy(False)
            return

        if not self._is_repo:
            self.lbl_repo_info.setText(
                "Esta carpeta todavía no usa Git. Pega opcionalmente la URL de un repositorio "
                "vacío de GitHub/GitLab y pulsa <b>Inicializar Git</b>."
            )
            self.btn_remote_action.setText("Inicializar Git")
            self.list_commits.clear()
        else:
            branch = st["branch"] or "main"
            changed = st["changed_count"]
            rem = st["remote_url"] or "Sin remoto configurado"
            conflict_note = " · <span style='color:#f87171;'><b>Conflictos pendientes</b></span>" if st["has_conflicts"] else ""
            self.lbl_repo_info.setText(
                f"Rama: <b>{branch}</b> · Archivos modificados: <b>{changed}</b>{conflict_note}<br>"
                f"<span style='font-size:11px;'>Remoto: {rem}</span>"
            )
            self.edit_remote.setText(st["remote_url"])
            self.btn_remote_action.setText("Guardar remoto")

            self.list_commits.clear()
            for h, author, rel, subj in get_recent_commits(st["root"] or self.project_dir):
                self.list_commits.addItem(QListWidgetItem(f"{h}  ·  {subj}  —  {author} ({rel})"))

        self._set_busy(False)

    def _on_remote_or_init(self):
        if self.project_dir is None:
            return
        url = self.edit_remote.text().strip()
        if not self._is_repo:
            ok, msg = init_git_repo(self.project_dir, url)
        else:
            ok, msg = set_remote_origin(self.project_dir, url)
        color = "#34d399" if ok else "#f87171"
        self.lbl_feedback.setText(f"<span style='color:{color};'>{msg}</span>")
        self._refresh_status()
        if ok:
            self.sync_completed.emit()

    def _start_worker(self, action: str, busy_msg: str, **kwargs):
        if self._worker is not None and self._worker.isRunning():
            return
        self._set_busy(True, busy_msg)
        self._worker = GitTaskWorker(action, **kwargs)
        self._worker.finished_result.connect(self._on_worker_finished)
        self._worker.start()

    def _on_sync(self):
        if self.project_dir is None:
            return
        if callable(self._save_before_sync_cb):
            self._save_before_sync_cb()
        self._start_worker(
            "sync",
            "Sincronizando con Git (guardando, bajando y subiendo cambios)...",
            folder=self.project_dir,
            commit_message=self.edit_commit_msg.text().strip(),
        )

    def _on_pull(self):
        if self.project_dir is None:
            return
        if callable(self._save_before_sync_cb):
            self._save_before_sync_cb()
        self._start_worker(
            "pull",
            "Descargando últimos cambios del repositorio remoto...",
            folder=self.project_dir,
        )

    def _browse_clone_dest(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Seleccionar carpeta de destino", self.edit_clone_dest.text().strip()
        )
        if folder:
            self.edit_clone_dest.setText(folder)

    def _on_clone(self):
        url = self.edit_clone_url.text().strip()
        dest = pathlib.Path(self.edit_clone_dest.text().strip())
        self._start_worker(
            "clone",
            f"Clonando repositorio desde {url}...",
            repo_url=url,
            dest_parent=dest,
        )

    def _on_worker_finished(self, ok: bool, msg: str, payload):
        color = "#34d399" if ok else "#f87171"
        self.lbl_feedback.setText(f"<span style='color:{color};'>{msg}</span>")
        if ok:
            self.edit_commit_msg.clear()
            if isinstance(payload, pathlib.Path):
                self.project_dir = payload
                self.repo_cloned.emit(payload)
            else:
                self.sync_completed.emit()
        self._refresh_status()
