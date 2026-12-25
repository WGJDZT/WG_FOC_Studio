"""WG_FOC Studio 专业深色工业仪表盘主题与高对比示波器色板。"""

from __future__ import annotations

import pyqtgraph as pg
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

# 高对比 8 通道示波器曲线色板
SCOPE_COLORS: tuple[str, ...] = (
    "#38BDF8",  # CH0: 天蓝 (Id / Iq)
    "#22C55E",  # CH1: 翠绿 (Iq / Speed)
    "#F59E0B",  # CH2: 琥珀 (电角度 / Pos)
    "#F43F5E",  # CH3: 玫瑰红 (转速 / Vbus)
    "#A855F7",  # CH4: 紫罗兰
    "#14B8A6",  # CH5: 青绿
    "#FB923C",  # CH6: 橙色
    "#E2E8F0",  # CH7: 银白
)

DARK_QSS = """
QMainWindow, QWidget {
    background-color: #0F172A;
    color: #E2E8F0;
    font-family: "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", "Segoe UI", sans-serif;
    font-size: 13px;
}

QToolBar {
    background-color: #1E293B;
    border-bottom: 1px solid #334155;
    spacing: 8px;
    padding: 6px 10px;
}

QGroupBox {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
    margin-top: 14px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: #93C5FD;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    background-color: #1E293B;
}

QTabWidget::pane {
    border: 1px solid #334155;
    border-radius: 6px;
    background-color: #0F172A;
    top: -1px;
}

QTabBar::tab {
    background-color: #1E293B;
    color: #94A3B8;
    border: 1px solid #334155;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 8px 14px;
    margin-right: 3px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #0EA5E9;
    color: #0B1120;
    border-color: #38BDF8;
}

QTabBar::tab:hover:!selected {
    background-color: #273549;
    color: #F8FAFC;
}

QPushButton {
    background-color: #273549;
    color: #F8FAFC;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #334155;
    border-color: #38BDF8;
}

QPushButton:pressed {
    background-color: #0284C7;
}

QPushButton:disabled {
    background-color: #1E293B;
    color: #64748B;
    border-color: #334155;
}

QPushButton#primaryBtn {
    background-color: #0284C7;
    border-color: #38BDF8;
    color: #FFFFFF;
}

QPushButton#primaryBtn:hover {
    background-color: #0EA5E9;
}

QPushButton#successBtn {
    background-color: #15803D;
    border-color: #22C55E;
    color: #FFFFFF;
}

QPushButton#successBtn:hover {
    background-color: #16A34A;
}

QPushButton#estopBtn {
    background-color: #DC2626;
    border: 2px solid #FCA5A5;
    color: #FFFFFF;
    font-size: 14px;
    font-weight: 800;
    padding: 6px 18px;
    border-radius: 6px;
}

QPushButton#estopBtn:hover {
    background-color: #EF4444;
}

QPushButton#warnBtn {
    background-color: #B45309;
    border-color: #F59E0B;
    color: #FFFFFF;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background-color: #0B1120;
    color: #F8FAFC;
    border: 1px solid #334155;
    border-radius: 5px;
    padding: 4px 8px;
}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border-color: #38BDF8;
}

QTableWidget {
    background-color: #0B1120;
    alternate-background-color: #131D31;
    color: #E2E8F0;
    gridline-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 5px;
    selection-background-color: #0369A1;
}

QHeaderView::section {
    background-color: #1E293B;
    color: #93C5FD;
    padding: 6px;
    border: none;
    border-right: 1px solid #334155;
    border-bottom: 1px solid #334155;
    font-weight: 600;
}

QProgressBar {
    background-color: #0B1120;
    border: 1px solid #334155;
    border-radius: 5px;
    text-align: center;
    color: #F8FAFC;
    height: 18px;
}

QProgressBar::chunk {
    background-color: #0EA5E9;
    border-radius: 4px;
}

QFrame#kpiCard {
    background-color: #1E293B;
    border: 1px solid #334155;
    border-radius: 8px;
}

QLabel#kpiTitle {
    color: #94A3B8;
    font-size: 11px;
    font-weight: 600;
}

QLabel#kpiValue {
    color: #38BDF8;
    font-size: 20px;
    font-weight: 700;
}

QStatusBar {
    background-color: #1E293B;
    color: #CBD5E1;
    border-top: 1px solid #334155;
}
"""


def apply_studio_theme(app: QApplication) -> None:
    """应用深色工业主题并配置 pyqtgraph 全局渲染选项。"""
    app.setStyle("Fusion")
    app.setFont(QFont("Sans Serif", 10))
    app.setStyleSheet(DARK_QSS)
    pg.setConfigOptions(antialias=True, background="#0B1120", foreground="#CBD5E1")
