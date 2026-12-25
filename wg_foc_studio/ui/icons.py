"""WG_FOC Studio 纯矢量 SVG 图标引擎（零外部图片依赖，高 DPI 抗锯齿动态着色渲染）。"""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# 24x24 现代极简工业线框 SVG 路径定义（{color} 由渲染器按激活态动态注入）
_ICON_SVGS: dict[str, str] = {
    "brand_motor": """
        <svg viewBox="0 0 28 28" fill="none" xmlns="http://www.w3.org/2000/svg">
          <defs>
            <linearGradient id="g1" x1="2" y1="2" x2="26" y2="26" gradientUnits="userSpaceOnUse">
              <stop offset="0%" stop-color="#22D3EE"/>
              <stop offset="100%" stop-color="#3B82F6"/>
            </linearGradient>
          </defs>
          <rect x="1.5" y="1.5" width="25" height="25" rx="7" fill="#0B1526" stroke="url(#g1)" stroke-width="1.6"/>
          <circle cx="14" cy="14" r="7.5" stroke="#22D3EE" stroke-width="1.5" stroke-dasharray="3.2 2.2"/>
          <circle cx="14" cy="14" r="3.4" fill="#0EA5E9" fill-opacity="0.28" stroke="#38BDF8" stroke-width="1.6"/>
          <path d="M14 14L19.8 8.8" stroke="#34D399" stroke-width="2" stroke-linecap="round"/>
          <circle cx="19.8" cy="8.8" r="1.5" fill="#34D399"/>
        </svg>
    """,
    "dashboard": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 13l4-4"/>
          <path d="M3.34 19a10 10 0 1 1 17.32 0"/>
          <circle cx="12" cy="14" r="1.5" fill="{color}"/>
        </svg>
    """,
    "scope": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="2.5" y="4" width="19" height="16" rx="2.5"/>
          <path d="M5.5 13h2.8l2-5 3 8.5 2.1-3.5h3.1"/>
        </svg>
    """,
    "tuning": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <line x1="4" y1="6" x2="20" y2="6"/>
          <line x1="4" y1="12" x2="20" y2="12"/>
          <line x1="4" y1="18" x2="20" y2="18"/>
          <circle cx="9" cy="6" r="2.2" fill="#0C1322"/>
          <circle cx="15" cy="12" r="2.2" fill="#0C1322"/>
          <circle cx="10" cy="18" r="2.2" fill="#0C1322"/>
        </svg>
    """,
    "calib": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="7.5"/>
          <circle cx="12" cy="12" r="2.4"/>
          <line x1="12" y1="2" x2="12" y2="5.5"/>
          <line x1="12" y1="18.5" x2="12" y2="22"/>
          <line x1="2" y1="12" x2="5.5" y2="12"/>
          <line x1="18.5" y1="12" x2="22" y2="12"/>
        </svg>
    """,
    "blackbox": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 2.8l8.8 15.6a1.4 1.4 0 0 1-1.22 2.1H4.42A1.4 1.4 0 0 1 3.2 18.4L12 2.8z"/>
          <line x1="12" y1="9.2" x2="12" y2="13.8"/>
          <circle cx="12" cy="17" r="0.9" fill="{color}"/>
        </svg>
    """,
    "regmap": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="6" y="6" width="12" height="12" rx="2"/>
          <rect x="9.5" y="9.5" width="5" height="5" rx="0.8"/>
          <path d="M9 2.5V6M15 2.5V6M9 18v3.5M15 18v3.5M2.5 9H6M2.5 15H6M18 9h3.5M18 15h3.5"/>
        </svg>
    """,
    "can_mit": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="6" cy="18" r="2.5"/>
          <circle cx="13" cy="11" r="2.5"/>
          <circle cx="19" cy="6" r="2.2"/>
          <path d="M7.8 16.2l3.4-3.4M14.9 9.4l2.4-2"/>
          <path d="M3.5 20.5h7"/>
        </svg>
    """,
    "iap": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 3v12"/>
          <path d="M7.5 10.5L12 15l4.5-4.5"/>
          <path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>
        </svg>
    """,
    "inspector": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="4" width="18" height="16" rx="2.5"/>
          <path d="M7.5 9.5l3 2.5-3 2.5"/>
          <line x1="12.5" y1="14.5" x2="16.5" y2="14.5"/>
        </svg>
    """,
    "plug": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 22v-5"/>
          <path d="M9 8V2M15 8V2"/>
          <path d="M18 8v4a6 6 0 0 1-12 0V8z"/>
        </svg>
    """,
    "radar": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="9"/>
          <circle cx="12" cy="12" r="4.5"/>
          <path d="M12 12l6.2-6.2"/>
        </svg>
    """,
    "nodes": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="5" cy="12" r="2.5"/>
          <circle cx="19" cy="6" r="2.5"/>
          <circle cx="19" cy="18" r="2.5"/>
          <path d="M7.3 11l9.4-4M7.3 13l9.4 4"/>
        </svg>
    """,
    "refresh": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 12a9 9 0 1 1-2.64-6.36"/>
          <polyline points="21 3 21 9 15 9"/>
        </svg>
    """,
    "estop": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
          <polygon points="7.86 2 16.14 2 22 7.86 22 16.14 16.14 22 7.86 22 2 16.14 2 7.86 7.86 2"/>
          <line x1="12" y1="8" x2="12" y2="12.5"/>
          <circle cx="12" cy="16" r="0.9" fill="{color}"/>
        </svg>
    """,
    "sun": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <circle cx="12" cy="12" r="4"/>
          <path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>
        </svg>
    """,
    "moon": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>
        </svg>
    """,
}


@lru_cache(maxsize=128)
def render_svg_pixmap(name: str, size: int = 18, color: str = "#CBD5E1") -> QPixmap:
    """将内置 SVG 模板按指定像素尺寸与着色渲染为高清晰度透明 QPixmap。"""
    template = _ICON_SVGS.get(name, _ICON_SVGS["dashboard"])
    svg_xml = template.replace("{color}", color).encode("utf-8")
    renderer = QSvgRenderer(QByteArray(svg_xml))
    # 2x 过采样以保证高分屏及离屏抓图边缘丝滑锐利
    scale = 2
    px = QPixmap(size * scale, size * scale)
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    px.setDevicePixelRatio(scale)
    return px


@lru_cache(maxsize=128)
def make_svg_icon(name: str, size: int = 18, color: str = "#CBD5E1", active_color: str | None = None) -> QIcon:
    """构建支持常态/选中态双色自动切换的 QIcon。"""
    icon = QIcon()
    normal_px = render_svg_pixmap(name, size=size, color=color)
    icon.addPixmap(normal_px, QIcon.Mode.Normal, QIcon.State.Off)
    if active_color:
        active_px = render_svg_pixmap(name, size=size, color=active_color)
        icon.addPixmap(active_px, QIcon.Mode.Normal, QIcon.State.On)
        icon.addPixmap(active_px, QIcon.Mode.Active, QIcon.State.On)
        icon.addPixmap(active_px, QIcon.Mode.Selected, QIcon.State.On)
    return icon
