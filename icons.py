# This Python file uses the following encoding: utf-8
"""Iconos vectoriales SVG uniformes (trazo 1.8px) coloreados dinámicamente por tema."""

from functools import lru_cache
from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QFileIconProvider

# Biblioteca de iconos minimalistas (viewBox 0 0 24 24, estilo Lucide)
_ICON_SVGS: dict[str, str] = {
    "sidebar": (
        '<rect x="3" y="4" width="18" height="16" rx="2.5"/>'
        '<line x1="9" y1="4" x2="9" y2="20"/>'
    ),
    "file_plus": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/>'
        '<line x1="12" y1="18" x2="12" y2="12"/>'
        '<line x1="9" y1="15" x2="15" y2="15"/>'
    ),
    "folder_open": (
        '<path d="M2 7a2 2 0 0 1 2-2h4.2a2 2 0 0 1 1.6.8l1.2 1.6a2 2 0 0 0 1.6.8H20a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2z"/>'
    ),
    "save": (
        '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/>'
        '<polyline points="17 21 17 13 7 13 7 21"/>'
        '<polyline points="7 3 7 8 15 8"/>'
    ),
    "play": (
        '<polygon points="7 4 20 12 7 20 7 4" fill="{color}" stroke="{color}" stroke-linejoin="round"/>'
    ),
    "loader": (
        '<path d="M21 12a9 9 0 1 1-6.219-8.56"/>'
    ),
    "minus": (
        '<line x1="5" y1="12" x2="19" y2="12"/>'
    ),
    "plus": (
        '<line x1="12" y1="5" x2="12" y2="19"/>'
        '<line x1="5" y1="12" x2="19" y2="12"/>'
    ),
    "sync": (
        '<path d="M7 16l-4-4 4-4"/>'
        '<path d="M3 12h18"/>'
        '<path d="M17 8l4 4-4 4"/>'
    ),
    "moon": (
        '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>'
    ),
    "sun": (
        '<circle cx="12" cy="12" r="4"/>'
        '<line x1="12" y1="2" x2="12" y2="4.5"/>'
        '<line x1="12" y1="19.5" x2="12" y2="22"/>'
        '<line x1="4.93" y1="4.93" x2="6.7" y2="6.7"/>'
        '<line x1="17.3" y1="17.3" x2="19.07" y2="19.07"/>'
        '<line x1="2" y1="12" x2="4.5" y2="12"/>'
        '<line x1="19.5" y1="12" x2="22" y2="12"/>'
        '<line x1="4.93" y1="19.07" x2="6.7" y2="17.3"/>'
        '<line x1="17.3" y1="6.7" x2="19.07" y2="4.93"/>'
    ),
    "sparkles": (
        '<path d="M12 3l1.6 4.4L18 9l-4.4 1.6L12 15l-1.6-4.4L6 9l4.4-1.6z"/>'
        '<path d="M19 14l.8 2.2L22 17l-2.2.8L19 20l-.8-2.2L16 17l2.2-.8z"/>'
    ),
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.604.852.997 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>'
    ),
    "close": (
        '<line x1="18" y1="6" x2="6" y2="18"/>'
        '<line x1="6" y1="6" x2="18" y2="18"/>'
    ),
    "chevron_right": '<polyline points="9 18 15 12 9 6"/>',
    "chevron_down": '<polyline points="6 9 12 15 18 9"/>',
    "chevron_up": '<polyline points="18 15 12 9 6 15"/>',
    "arrow_up": (
        '<line x1="12" y1="19" x2="12" y2="5"/>'
        '<polyline points="5 12 12 5 19 12"/>'
    ),
    "arrow_down": (
        '<line x1="12" y1="5" x2="12" y2="19"/>'
        '<polyline points="19 12 12 19 5 12"/>'
    ),
    "terminal": (
        '<polyline points="4 17 10 11 4 5"/>'
        '<line x1="12" y1="19" x2="20" y2="19"/>'
    ),
    "trash": (
        '<polyline points="3 6 5 6 21 6"/>'
        '<path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>'
        '<path d="M10 11v6"/>'
        '<path d="M14 11v6"/>'
        '<path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/>'
    ),
    "alert": (
        '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/>'
        '<line x1="12" y1="9" x2="12" y2="13"/>'
        '<line x1="12" y1="17" x2="12.01" y2="17"/>'
    ),
    "refresh": (
        '<polyline points="23 4 23 10 17 10"/>'
        '<path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>'
    ),
    "eye": (
        '<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/>'
        '<circle cx="12" cy="12" r="3"/>'
    ),
    "eye_off": (
        '<path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/>'
        '<path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19"/>'
        '<line x1="1" y1="1" x2="23" y2="23"/>'
    ),
    "folder": (
        '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
    ),
    "file_text": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/>'
        '<line x1="8" y1="13" x2="16" y2="13"/>'
        '<line x1="8" y1="17" x2="13" y2="17"/>'
    ),
    "file_pdf": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/>'
        '<circle cx="12" cy="15" r="2.2"/>'
    ),
    "file_image": (
        '<rect x="3" y="3" width="18" height="18" rx="2"/>'
        '<circle cx="8.5" cy="8.5" r="1.5"/>'
        '<polyline points="21 15 16 10 5 21"/>'
    ),
    "file": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/>'
    ),
    "outline": (
        '<line x1="4" y1="6" x2="20" y2="6"/>'
        '<line x1="8" y1="12" x2="20" y2="12"/>'
        '<line x1="8" y1="18" x2="16" y2="18"/>'
    ),
    "copy": (
        '<rect x="9" y="9" width="13" height="13" rx="2"/>'
        '<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
    ),
    "new_chat": (
        '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>'
        '<line x1="12" y1="7" x2="12" y2="13"/>'
        '<line x1="9" y1="10" x2="15" y2="10"/>'
    ),
    "package": (
        '<path d="M16.5 9.4l-9-5.19"/>'
        '<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/>'
        '<polyline points="3.27 6.96 12 12.01 20.73 6.96"/>'
        '<line x1="12" y1="22.08" x2="12" y2="12"/>'
    ),
    "search": (
        '<circle cx="11" cy="11" r="7"/>'
        '<line x1="21" y1="21" x2="16.65" y2="16.65"/>'
    ),
    "fit_width": (
        '<polyline points="7 8 3 12 7 16"/>'
        '<polyline points="17 8 21 12 17 16"/>'
        '<line x1="3" y1="12" x2="21" y2="12"/>'
    ),
    "fit_page": (
        '<rect x="4" y="3" width="16" height="18" rx="2"/>'
        '<polyline points="9 8 12 5 15 8"/>'
        '<polyline points="9 16 12 19 15 16"/>'
    ),
    "book_open": (
        '<path d="M2 5h6a4 4 0 0 1 4 4v11a3 3 0 0 0-3-3H2z"/>'
        '<path d="M22 5h-6a4 4 0 0 0-4 4v11a3 3 0 0 1 3-3h7z"/>'
    ),
    "rotate_cw": (
        '<polyline points="21 4 21 10 15 10"/>'
        '<path d="M20.49 14a9 9 0 1 1-2.12-8.36L21 10"/>'
    ),
    "stop": (
        '<rect x="6" y="6" width="12" height="12" rx="2" fill="{color}" stroke="{color}"/>'
    ),
    "table": (
        '<rect x="3" y="4" width="18" height="16" rx="2"/>'
        '<line x1="3" y1="10" x2="21" y2="10"/>'
        '<line x1="3" y1="15" x2="21" y2="15"/>'
        '<line x1="9" y1="4" x2="9" y2="20"/>'
        '<line x1="15" y1="4" x2="15" y2="20"/>'
    ),
    "sigma": (
        '<polyline points="18 5 6 5 13 12 6 19 18 19"/>'
    ),
    "book": (
        '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/>'
        '<path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>'
    ),
    "check": (
        '<polyline points="20 6 9 17 4 12"/>'
    ),
    "maximize": (
        '<polyline points="15 3 21 3 21 9"/>'
        '<polyline points="9 21 3 21 3 15"/>'
        '<line x1="21" y1="3" x2="14" y2="10"/>'
        '<line x1="3" y1="21" x2="10" y2="14"/>'
    ),
    "minimize": (
        '<polyline points="4 14 10 14 10 20"/>'
        '<polyline points="20 10 14 10 14 4"/>'
        '<line x1="14" y1="10" x2="21" y2="3"/>'
        '<line x1="3" y1="21" x2="10" y2="14"/>'
    ),
    "info": (
        '<circle cx="12" cy="12" r="9"/>'
        '<line x1="12" y1="16" x2="12" y2="12"/>'
        '<line x1="12" y1="8" x2="12.01" y2="8"/>'
    ),
    "users": (
        '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/>'
        '<circle cx="9" cy="7" r="4"/>'
        '<path d="M22 21v-2a4 4 0 0 0-3-3.87"/>'
        '<path d="M16 3.13a4 4 0 0 1 0 7.75"/>'
    ),
    "git_branch": (
        '<line x1="6" y1="3" x2="6" y2="15"/>'
        '<circle cx="18" cy="6" r="3"/>'
        '<circle cx="6" cy="18" r="3"/>'
        '<path d="M18 9a9 9 0 0 1-9 9"/>'
    ),
}


def _build_svg_bytes(name: str, color: str, stroke_width: float = 1.85) -> bytes:
    body = _ICON_SVGS.get(name, _ICON_SVGS["file"]).replace("{color}", color)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" '
        f'fill="none" stroke="{color}" stroke-width="{stroke_width}" '
        f'stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )
    return svg.encode("utf-8")


@lru_cache(maxsize=256)
def svg_pixmap(name: str, color: str, size: int = 16, stroke_width: float = 1.85) -> QPixmap:
    dpr = 2.0
    px_size = int(round(size * dpr))
    pixmap = QPixmap(px_size, px_size)
    pixmap.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(_build_svg_bytes(name, color, stroke_width)))
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, px_size, px_size))
    painter.end()
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def svg_icon(
    name: str,
    color: str,
    size: int = 16,
    active_color: str | None = None,
    disabled_color: str | None = None,
    stroke_width: float = 1.85,
) -> QIcon:
    icon = QIcon()
    normal_pm = svg_pixmap(name, color, size, stroke_width)
    icon.addPixmap(normal_pm, QIcon.Mode.Normal, QIcon.State.Off)
    if active_color:
        active_pm = svg_pixmap(name, active_color, size, stroke_width)
        icon.addPixmap(active_pm, QIcon.Mode.Normal, QIcon.State.On)
        icon.addPixmap(active_pm, QIcon.Mode.Active, QIcon.State.On)
    if disabled_color:
        dis_pm = svg_pixmap(name, disabled_color, size, stroke_width)
        icon.addPixmap(dis_pm, QIcon.Mode.Disabled, QIcon.State.Off)
    return icon


class SeleneFileIconProvider(QFileIconProvider):
    """Proveedor de iconos vectoriales minimalistas por tipo de archivo en el árbol."""

    def __init__(self, theme_name: str = "dark"):
        super().__init__()
        self._icons: dict[str, QIcon] = {}
        self.set_theme(theme_name)

    def set_theme(self, theme_name: str):
        if theme_name == "dark":
            palette = {
                "folder": "#818cf8",   # Índigo lunar suave
                "tex": "#7dd3fc",      # Azul cielo
                "pdf": "#fca5a5",      # Coral suave
                "image": "#6ee7b7",    # Menta lunar
                "bib": "#fde047",      # Estrella dorada
                "file": "#94a3b8",
            }
        else:
            palette = {
                "folder": "#4f46e5",
                "tex": "#2563eb",
                "pdf": "#dc2626",
                "image": "#059669",
                "bib": "#d97706",
                "file": "#64748b",
            }
        self._icons = {
            "folder": svg_icon("folder", palette["folder"], 15, stroke_width=1.8),
            "tex": svg_icon("file_text", palette["tex"], 15, stroke_width=1.8),
            "pdf": svg_icon("file_pdf", palette["pdf"], 15, stroke_width=1.8),
            "image": svg_icon("file_image", palette["image"], 15, stroke_width=1.8),
            "bib": svg_icon("file_text", palette["bib"], 15, stroke_width=1.8),
            "file": svg_icon("file", palette["file"], 15, stroke_width=1.8),
        }

    def icon(self, arg):
        if isinstance(arg, QFileIconProvider.IconType):
            if arg == QFileIconProvider.IconType.Folder:
                return self._icons["folder"]
            return self._icons["file"]
        # QFileInfo
        if arg.isDir():
            return self._icons["folder"]
        ext = arg.suffix().lower()
        if ext in ("tex", "sty", "cls"):
            return self._icons["tex"]
        if ext == "pdf":
            return self._icons["pdf"]
        if ext in ("png", "jpg", "jpeg", "svg", "eps", "webp"):
            return self._icons["image"]
        if ext in ("bib", "bst"):
            return self._icons["bib"]
        return self._icons["file"]
