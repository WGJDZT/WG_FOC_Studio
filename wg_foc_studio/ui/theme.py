"""WG_FOC Studio 精密工业仪表盘视觉系统（Obsidian Dark 深海曜石 + Studio Light 精密浅银双主题）。"""

from __future__ import annotations

from pathlib import Path

import pyqtgraph as pg
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QApplication

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"

# 荧光示波器 8 通道高对比精密色板
SCOPE_COLORS: tuple[str, ...] = (
    "#00E5FF",  # CH0: 电光青 (Id)
    "#10F5A0",  # CH1: 翡翠绿 (Iq)
    "#FFB020",  # CH2: 琥珀金 (电角度)
    "#FF4D8D",  # CH3: 霓虹玫红 (转速)
    "#A78BFA",  # CH4: 紫罗兰 (Vbus)
    "#2DD4BF",  # CH5: 蓝青 (速度)
    "#FB923C",  # CH6: 炽橙 (温度)
    "#E2E8F0",  # CH7: 亮银
)


def _asset_url(filename: str) -> str:
    """返回 Qt QSS 跨平台兼容的正斜杠资源路径。"""
    return (_ASSETS_DIR / filename).as_posix()


def build_dark_qss() -> str:
    """生成深海曜石（Obsidian Precision Dark）完整样式表。"""
    chev_down = _asset_url("chevron_down.svg")
    chev_up = _asset_url("chevron_up.svg")
    chk_mark = _asset_url("check_mark.svg")

    return f"""
/* ================= 全局基底 ================= */
QMainWindow, QWidget {{
    background-color: #080C15;
    color: #E2E8F0;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", "Segoe UI", sans-serif;
    font-size: 12.5px;
}}

QLabel {{
    background: transparent;
}}

/* ================= 左侧现代导航轨 ================= */
QFrame#sidebarFrame {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #0C1322, stop:1 #090E1A);
    border-right: 1px solid #1B2740;
}}

QLabel#brandTitle {{
    color: #F8FAFC;
    font-size: 15px;
    font-weight: 800;
    letter-spacing: 0.5px;
}}

QLabel#brandSub {{
    color: #38BDF8;
    background-color: rgba(14, 165, 233, 0.14);
    border: 1px solid rgba(56, 189, 248, 0.32);
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 10px;
    font-weight: 700;
}}

QLabel#navSectionTitle {{
    color: #64748B;
    font-size: 10.5px;
    font-weight: 700;
    padding: 8px 12px 3px 12px;
    letter-spacing: 1px;
}}

QPushButton[navItem="true"] {{
    background-color: transparent;
    color: #94A3B8;
    border: 1px solid transparent;
    border-left: 3px solid transparent;
    border-radius: 7px;
    padding: 8px 10px 8px 11px;
    text-align: left;
    font-size: 12.5px;
    font-weight: 600;
}}

QPushButton[navItem="true"]:hover {{
    background-color: rgba(30, 45, 72, 0.70);
    color: #F1F5F9;
}}

QPushButton[navItem="true"]:checked {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 rgba(14, 165, 233, 0.24), stop:1 rgba(14, 165, 233, 0.05));
    color: #E0F2FE;
    border: 1px solid rgba(56, 189, 248, 0.28);
    border-left: 3px solid #22D3EE;
    font-weight: 700;
}}

QFrame#sidebarStatusCard {{
    background-color: #0E172A;
    border: 1px solid #1E2E4A;
    border-radius: 9px;
}}

/* ================= 顶部命令连接栏 ================= */
QFrame#topHeaderBar {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #0F172A, stop:1 #0B1220);
    border-bottom: 1px solid #1C2942;
}}

QFrame#headerGroup {{
    background-color: rgba(15, 23, 42, 0.85);
    border: 1px solid #1E2C45;
    border-radius: 8px;
}}

QLabel#headerTag {{
    color: #7C92B0;
    font-size: 11px;
    font-weight: 600;
}}

/* ================= 卡片与分组容器 ================= */
QGroupBox {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #121C30, stop:1 #0E1627);
    border: 1px solid #1E2D47;
    border-radius: 10px;
    margin-top: 15px;
    padding: 13px 12px 11px 12px;
    font-weight: 700;
    color: #7DD3FC;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 1px 8px;
    background-color: #132038;
    border: 1px solid #223554;
    border-radius: 5px;
    color: #93C5FD;
    font-size: 11.5px;
}}

QFrame#surfaceCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #121C30, stop:1 #0D1525);
    border: 1px solid #1E2D47;
    border-radius: 10px;
}}

/* ================= 内嵌次级页签（示波器/调参/抓包） ================= */
QTabWidget#mainContentTabs::pane {{
    border: none;
    background-color: transparent;
}}

QTabWidget::pane {{
    border: 1px solid #1E2D47;
    border-radius: 9px;
    background-color: #0B111E;
    top: -1px;
}}

QTabBar::tab {{
    background-color: #10192B;
    color: #8BA0BC;
    border: 1px solid #1E2D47;
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 6px 14px;
    margin-right: 4px;
    font-weight: 600;
    font-size: 12px;
}}

QTabBar::tab:selected {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #0EA5E9, stop:1 #0284C7);
    color: #FFFFFF;
    border-color: #38BDF8;
    font-weight: 700;
}}

QTabBar::tab:hover:!selected {{
    background-color: #192640;
    color: #E2E8F0;
}}

/* ================= 按钮体系 ================= */
QPushButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #1B2942, stop:1 #142035);
    color: #E2E8F0;
    border: 1px solid #2A3C5C;
    border-radius: 7px;
    padding: 5px 12px;
    font-weight: 600;
}}

QPushButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #233554, stop:1 #1A2943);
    border-color: #38BDF8;
    color: #FFFFFF;
}}

QPushButton:pressed {{
    background-color: #0369A1;
    border-color: #7DD3FC;
}}

QPushButton:checked {{
    background-color: rgba(14, 165, 233, 0.25);
    border-color: #22D3EE;
    color: #E0F2FE;
}}

QPushButton:disabled {{
    background-color: #101726;
    color: #475569;
    border-color: #1B263B;
}}

QPushButton#primaryBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #0284C7, stop:1 #0891B2);
    border: 1px solid #38BDF8;
    color: #FFFFFF;
    font-weight: 700;
}}

QPushButton#primaryBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #0EA5E9, stop:1 #06B6D4);
    border-color: #7DD3FC;
}}

QPushButton#successBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #059669, stop:1 #10B981);
    border: 1px solid #34D399;
    color: #FFFFFF;
    font-weight: 700;
}}

QPushButton#successBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #10B981, stop:1 #34D399);
}}

QPushButton#warnBtn {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #B45309, stop:1 #D97706);
    border: 1px solid #FBBF24;
    color: #FFFFFF;
    font-weight: 700;
}}

QPushButton#warnBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #D97706, stop:1 #F59E0B);
}}

QPushButton#estopBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #EF4444, stop:1 #B91C1C);
    border: 2px solid #FCA5A5;
    color: #FFFFFF;
    font-size: 13px;
    font-weight: 800;
    padding: 6px 16px;
    border-radius: 8px;
    letter-spacing: 0.4px;
}}

QPushButton#estopBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #F87171, stop:1 #DC2626);
    border-color: #FEE2E2;
}}

QPushButton#pillBtn {{
    background-color: #101A2E;
    color: #CBD5E1;
    border: 1px solid #243654;
    border-radius: 12px;
    padding: 3px 10px;
    font-size: 11.5px;
    font-weight: 600;
}}

QPushButton#pillBtn:hover {{
    background-color: #1A2B48;
    border-color: #38BDF8;
    color: #FFFFFF;
}}

/* ================= 输入框 / 下拉框 / 数值微调框 ================= */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background-color: #070C17;
    color: #F1F5F9;
    border: 1px solid #23334E;
    border-radius: 7px;
    padding: 4px 8px;
    selection-background-color: #0284C7;
}}

QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{
    border-color: #365078;
}}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{
    border: 1px solid #22D3EE;
    background-color: #091121;
}}

QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QLineEdit:disabled {{
    background-color: #0B101C;
    color: #4B5C74;
    border-color: #182336;
}}

QComboBox {{
    padding-right: 24px;
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 22px;
    border-left: 1px solid #1C2A42;
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
    background-color: rgba(30, 45, 72, 0.35);
}}

QComboBox::down-arrow {{
    image: url("{chev_down}");
    width: 11px;
    height: 11px;
}}

QComboBox QAbstractItemView {{
    background-color: #0E1729;
    color: #E2E8F0;
    border: 1px solid #2C4166;
    border-radius: 6px;
    selection-background-color: #0369A1;
    selection-color: #FFFFFF;
    padding: 4px;
    outline: none;
}}

QSpinBox, QDoubleSpinBox {{
    padding-right: 22px;
}}

QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 20px;
    border-left: 1px solid #1E2D45;
    border-bottom: 1px solid #1E2D45;
    border-top-right-radius: 6px;
    background-color: #111C30;
}}

QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 20px;
    border-left: 1px solid #1E2D45;
    border-bottom-right-radius: 6px;
    background-color: #111C30;
}}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: #1D304F;
}}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url("{chev_up}");
    width: 10px;
    height: 10px;
}}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url("{chev_down}");
    width: 10px;
    height: 10px;
}}

/* ================= 复选框 & 现代发光滑块 ================= */
QCheckBox {{
    spacing: 6px;
    color: #CBD5E1;
}}

QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1.5px solid #354D73;
    background-color: #080E1A;
}}

QCheckBox::indicator:hover {{
    border-color: #22D3EE;
}}

QCheckBox::indicator:checked {{
    background-color: #22D3EE;
    border-color: #67E8F9;
    image: url("{chk_mark}");
}}

QSlider::groove:horizontal {{
    height: 6px;
    background: #132036;
    border: 1px solid #223452;
    border-radius: 3px;
}}

QSlider::sub-page:horizontal {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #0284C7, stop:1 #22D3EE);
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background: #F8FAFC;
    border: 2.5px solid #22D3EE;
    width: 15px;
    height: 15px;
    margin: -6px 0;
    border-radius: 9px;
}}

QSlider::handle:horizontal:hover {{
    background: #E0F2FE;
    border-color: #67E8F9;
}}

/* ================= 表格与表头 ================= */
QTableWidget {{
    background-color: #080D18;
    alternate-background-color: #0E1627;
    color: #E2E8F0;
    gridline-color: #172338;
    border: 1px solid #1E2D47;
    border-radius: 8px;
    selection-background-color: rgba(14, 165, 233, 0.30);
    selection-color: #FFFFFF;
    outline: none;
}}

QTableWidget::item {{
    padding: 3px 6px;
}}

QHeaderView::section {{
    background-color: #111B2E;
    color: #8FB8E8;
    padding: 6px 8px;
    border: none;
    border-right: 1px solid #1D2C45;
    border-bottom: 1px solid #243757;
    font-weight: 700;
    font-size: 11.5px;
}}

QTableCornerButton::section {{
    background-color: #111B2E;
    border: none;
    border-right: 1px solid #1D2C45;
    border-bottom: 1px solid #243757;
}}

/* ================= 极简暗色悬浮滚动条 ================= */
QScrollArea {{
    border: none;
    background-color: transparent;
}}

QScrollBar:vertical {{
    background: #0A101D;
    width: 8px;
    margin: 2px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical {{
    background: #233654;
    min-height: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical:hover {{
    background: #38BDF8;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: #0A101D;
    height: 8px;
    margin: 2px;
    border-radius: 4px;
}}

QScrollBar::handle:horizontal {{
    background: #233654;
    min-width: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:horizontal:hover {{
    background: #38BDF8;
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: none;
    width: 0px;
}}

/* ================= 分割条与菜单 ================= */
QSplitter::handle {{
    background-color: #19263D;
    border-radius: 2px;
}}

QSplitter::handle:vertical {{
    height: 4px;
    margin: 2px 40px;
}}

QSplitter::handle:horizontal {{
    width: 4px;
    margin: 40px 2px;
}}

QSplitter::handle:hover {{
    background-color: #22D3EE;
}}

QMenu {{
    background-color: #0E1729;
    color: #E2E8F0;
    border: 1px solid #2A3F63;
    border-radius: 8px;
    padding: 5px;
}}

QMenu::item {{
    padding: 6px 14px;
    border-radius: 5px;
}}

QMenu::item:selected {{
    background-color: #0284C7;
    color: #FFFFFF;
}}

/* ================= 进度条与状态栏 ================= */
QProgressBar {{
    background-color: #09101E;
    border: 1px solid #1E2E4A;
    border-radius: 6px;
    text-align: center;
    color: #F8FAFC;
    font-weight: 700;
    font-size: 11px;
    height: 18px;
}}

QProgressBar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #0284C7, stop:1 #22D3EE);
    border-radius: 5px;
}}

QStatusBar {{
    background-color: #0B1220;
    color: #94A3B8;
    border-top: 1px solid #1B2840;
    padding: 2px 8px;
}}

QStatusBar::item {{
    border: none;
}}

QLabel#statusPill {{
    background-color: #111C31;
    border: 1px solid #223452;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 11.5px;
    font-weight: 600;
    color: #93C5FD;
}}
"""


def build_light_qss() -> str:
    """生成精密浅银实验室（Studio Light）配色样式表，支持一键昼夜切换。"""
    chev_down = _asset_url("chevron_down_dark.svg")
    chev_up = _asset_url("chevron_up_dark.svg")
    chk_mark = _asset_url("check_mark.svg")

    return f"""
QMainWindow, QWidget {{
    background-color: #F1F5F9;
    color: #0F172A;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", "Segoe UI", sans-serif;
    font-size: 12.5px;
}}
QLabel {{ background: transparent; }}
QFrame#sidebarFrame {{
    background-color: #FFFFFF;
    border-right: 1px solid #CBD5E1;
}}
QLabel#brandTitle {{ color: #0F172A; font-size: 15px; font-weight: 800; }}
QLabel#brandSub {{
    color: #0284C7; background-color: #E0F2FE; border: 1px solid #7DD3FC;
    border-radius: 4px; padding: 1px 6px; font-size: 10px; font-weight: 700;
}}
QLabel#navSectionTitle {{ color: #64748B; font-size: 10.5px; font-weight: 700; padding: 8px 12px 3px 12px; }}
QPushButton[navItem="true"] {{
    background-color: transparent; color: #475569; border: 1px solid transparent;
    border-left: 3px solid transparent; border-radius: 7px; padding: 8px 10px 8px 11px;
    text-align: left; font-weight: 600;
}}
QPushButton[navItem="true"]:hover {{ background-color: #F1F5F9; color: #0F172A; }}
QPushButton[navItem="true"]:checked {{
    background-color: #E0F2FE; color: #0369A1; border: 1px solid #BAE6FD;
    border-left: 3px solid #0284C7; font-weight: 700;
}}
QFrame#sidebarStatusCard {{ background-color: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 9px; }}
QFrame#topHeaderBar {{ background-color: #FFFFFF; border-bottom: 1px solid #CBD5E1; }}
QFrame#headerGroup {{ background-color: #F8FAFC; border: 1px solid #CBD5E1; border-radius: 8px; }}
QLabel#headerTag {{ color: #475569; font-size: 11px; font-weight: 600; }}
QGroupBox {{
    background-color: #FFFFFF; border: 1px solid #CBD5E1; border-radius: 10px;
    margin-top: 15px; padding: 13px 12px 11px 12px; font-weight: 700; color: #0369A1;
}}
QGroupBox::title {{
    subcontrol-origin: margin; subcontrol-position: top left; left: 12px; padding: 1px 8px;
    background-color: #F0F9FF; border: 1px solid #BAE6FD; border-radius: 5px; color: #0369A1;
}}
QTabWidget#mainContentTabs::pane {{ border: none; background-color: transparent; }}
QTabWidget::pane {{ border: 1px solid #CBD5E1; border-radius: 9px; background-color: #FFFFFF; }}
QTabBar::tab {{
    background-color: #E2E8F0; color: #475569; border: 1px solid #CBD5E1; border-bottom: none;
    border-top-left-radius: 7px; border-top-right-radius: 7px; padding: 6px 14px; margin-right: 4px; font-weight: 600;
}}
QTabBar::tab:selected {{ background-color: #0284C7; color: #FFFFFF; border-color: #0284C7; }}
QPushButton {{
    background-color: #FFFFFF; color: #1E293B; border: 1px solid #CBD5E1;
    border-radius: 7px; padding: 5px 12px; font-weight: 600;
}}
QPushButton:hover {{ background-color: #F8FAFC; border-color: #0284C7; }}
QPushButton#primaryBtn {{ background-color: #0284C7; border-color: #0369A1; color: #FFFFFF; font-weight: 700; }}
QPushButton#successBtn {{ background-color: #059669; border-color: #047857; color: #FFFFFF; font-weight: 700; }}
QPushButton#warnBtn {{ background-color: #D97706; border-color: #B45309; color: #FFFFFF; font-weight: 700; }}
QPushButton#estopBtn {{
    background-color: #DC2626; border: 2px solid #FCA5A5; color: #FFFFFF;
    font-size: 13px; font-weight: 800; padding: 6px 16px; border-radius: 8px;
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background-color: #FFFFFF; color: #0F172A; border: 1px solid #CBD5E1; border-radius: 7px; padding: 4px 8px;
}}
QComboBox {{ padding-right: 24px; }}
QComboBox::drop-down {{ subcontrol-position: top right; width: 22px; border-left: 1px solid #CBD5E1; }}
QComboBox::down-arrow {{ image: url("{chev_down}"); width: 11px; height: 11px; }}
QSpinBox, QDoubleSpinBox {{ padding-right: 22px; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url("{chev_up}"); width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url("{chev_down}"); width: 10px; height: 10px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border-radius: 4px; border: 1.5px solid #94A3B8; background: #FFFFFF; }}
QCheckBox::indicator:checked {{ background: #0284C7; border-color: #0284C7; image: url("{chk_mark}"); }}
QTableWidget {{
    background-color: #FFFFFF; alternate-background-color: #F8FAFC; color: #0F172A;
    gridline-color: #E2E8F0; border: 1px solid #CBD5E1; border-radius: 8px;
}}
QHeaderView::section {{
    background-color: #F1F5F9; color: #0369A1; padding: 6px 8px;
    border: none; border-right: 1px solid #CBD5E1; border-bottom: 1px solid #CBD5E1; font-weight: 700;
}}
QStatusBar {{ background-color: #FFFFFF; color: #475569; border-top: 1px solid #CBD5E1; }}
QLabel#statusPill {{
    background-color: #F1F5F9; border: 1px solid #CBD5E1; border-radius: 10px;
    padding: 2px 10px; font-size: 11.5px; font-weight: 600; color: #0369A1;
}}
"""


DARK_QSS = build_dark_qss()


def style_plot_widget(plot: pg.PlotWidget, *, title: str | None = None, dark: bool = True) -> None:
    """统一美化 pyqtgraph 示波器/曲线控件：深海曜石画布、细微虚线网格、柔光坐标轴与圆角描边。"""
    bg = "#070C17" if dark else "#FFFFFF"
    fg = "#94A3B8" if dark else "#475569"
    border = "#1D2C46" if dark else "#CBD5E1"
    title_col = "#CBD5E1" if dark else "#0F172A"

    plot.setBackground(bg)
    plot.setStyleSheet(f"border: 1px solid {border}; border-radius: 8px;")
    if title is not None:
        plot.setTitle(title, color=title_col, size="10.5pt", bold=True)
    plot.showGrid(x=True, y=True, alpha=0.18 if dark else 0.25)

    pi = plot.getPlotItem()
    axis_pen = pg.mkPen(color="#243652" if dark else "#CBD5E1", width=1)
    tick_font = QFont("Sans Serif", 8)
    for side in ("left", "bottom"):
        ax = pi.getAxis(side)
        ax.setPen(axis_pen)
        ax.setTextPen(pg.mkPen(fg))
        ax.setTickFont(tick_font)
        ax.setStyle(tickLength=-5)


def make_area_brush(hex_color: str, alpha: int = 38) -> QColor:
    """生成带指定透明度的 QColor，用于曲线下方半透明霓虹渐晕填充。"""
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


def apply_studio_theme(app: QApplication, *, mode: str = "dark") -> None:
    """应用 WG_FOC Studio 视觉主题（默认 dark 深海曜石，可选 light 精密浅银）并配置 pyqtgraph。"""
    app.setStyle("Fusion")
    app.setFont(QFont("Sans Serif", 10))
    if mode == "light":
        app.setStyleSheet(build_light_qss())
        pg.setConfigOptions(antialias=True, background="#FFFFFF", foreground="#334155")
    else:
        app.setStyleSheet(build_dark_qss())
        pg.setConfigOptions(antialias=True, background="#070C17", foreground="#94A3B8")
