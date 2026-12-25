"""WG_FOC Studio 主窗口：顶部连接与安全急停栏、双视角切换（使用者/开发者）与 9 大核心调试页签。"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio import __version__
from wg_foc_studio.protocol import BlackboxCapture
from wg_foc_studio.transport import list_serial_ports
from wg_foc_studio.ui.session_controller import StudioSession
from wg_foc_studio.ui.widgets.blackbox_tab import BlackboxTab
from wg_foc_studio.ui.widgets.calib_tab import CalibTab
from wg_foc_studio.ui.widgets.can_mit_tab import CanMitTab
from wg_foc_studio.ui.widgets.dashboard_tab import DashboardTab
from wg_foc_studio.ui.widgets.iap_tab import IapTab
from wg_foc_studio.ui.widgets.inspector_tab import InspectorTab
from wg_foc_studio.ui.widgets.regmap_tab import RegmapTab
from wg_foc_studio.ui.widgets.scope_tab import ScopeTab
from wg_foc_studio.ui.widgets.tuning_tab import TuningTab


class MainWindow(QMainWindow):
    """WG_FOC Studio 顶层主窗口。"""

    def __init__(self, *, auto_sim: bool = False) -> None:
        super().__init__()
        self.setWindowTitle(f"WG_FOC Studio v{__version__} — 永磁同步电机全栈调试与协议分析平台")
        self.resize(1420, 880)

        self.session = StudioSession(self)
        self._dev_tabs: list[tuple[QWidget, str]] = []

        self._build_toolbar()
        self._build_central_tabs()
        self._build_statusbar()
        self._wire_signals()

        # 全局 Esc 快捷键一键急停（任何页签下立即发 state=0）
        self._estop_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._estop_shortcut.activated.connect(self.session.emergency_stop)

        self.refresh_ports()
        if auto_sim:
            self.conn_mode_combo.setCurrentIndex(0)
            self._toggle_connect()

    def _build_toolbar(self) -> None:
        tb = QToolBar("设备连接与安全控制")
        tb.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)

        tb.addWidget(QLabel("模式:"))
        self.conn_mode_combo = QComboBox()
        self.conn_mode_combo.addItem("虚拟 CDFOC 仿真", "sim")
        self.conn_mode_combo.addItem("串口 / RS-485", "serial")
        self.conn_mode_combo.currentIndexChanged.connect(self._on_conn_mode_changed)
        tb.addWidget(self.conn_mode_combo)

        tb.addWidget(QLabel("主口:"))
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(110)
        self.port_combo.setMaximumWidth(145)
        tb.addWidget(self.port_combo)

        self.baud_combo = QComboBox()
        for b in (115200, 500000, 1000000, 2000000, 5000000):
            self.baud_combo.addItem(f"{b}", b)
        self.baud_combo.setCurrentIndex(2)
        tb.addWidget(self.baud_combo)

        tb.addWidget(QLabel("DBG_TX:"))
        self.scope_port_combo = QComboBox()
        self.scope_port_combo.setMinimumWidth(95)
        self.scope_port_combo.setMaximumWidth(130)
        tb.addWidget(self.scope_port_combo)

        btn_ref = QPushButton("刷新")
        btn_ref.clicked.connect(self.refresh_ports)
        tb.addWidget(btn_ref)

        tb.addWidget(QLabel("MAC:"))
        self.mac_spin = QSpinBox()
        self.mac_spin.setRange(0, 254)
        self.mac_spin.setValue(0xFE)
        self.mac_spin.setDisplayIntegerBase(16)
        self.mac_spin.setPrefix("0x")
        self.mac_spin.valueChanged.connect(self.session.set_target_mac)
        tb.addWidget(self.mac_spin)

        self.btn_connect = QPushButton("连接设备")
        self.btn_connect.setObjectName("primaryBtn")
        self.btn_connect.clicked.connect(self._toggle_connect)
        tb.addWidget(self.btn_connect)

        self.btn_scan = QPushButton("扫描总线")
        self.btn_scan.clicked.connect(self._on_scan_bus)
        tb.addWidget(self.btn_scan)

        tb.addSeparator()
        tb.addWidget(QLabel("视角:"))
        self.view_combo = QComboBox()
        self.view_combo.addItem("开发者 (9 页)", "dev")
        self.view_combo.addItem("使用者 (5 页)", "user")
        self.view_combo.currentIndexChanged.connect(self._on_view_mode_changed)
        tb.addWidget(self.view_combo)

        spacer = QWidget()
        spacer.setLayout(QHBoxLayout())
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        tb.addWidget(spacer)

        self.btn_estop = QPushButton("急停 E-STOP (Esc)")
        self.btn_estop.setObjectName("estopBtn")
        self.btn_estop.clicked.connect(self.session.emergency_stop)
        tb.addWidget(self.btn_estop)

        self._on_conn_mode_changed()

    def _build_central_tabs(self) -> None:
        container = QWidget()
        lay = QVBoxLayout(container)
        lay.setContentsMargins(8, 6, 8, 6)

        self.tabs = QTabWidget()
        self.dashboard_tab = DashboardTab(self.session)
        self.scope_tab = ScopeTab(self.session)
        self.tuning_tab = TuningTab(self.session)
        self.calib_tab = CalibTab(self.session)
        self.blackbox_tab = BlackboxTab(self.session)
        self.regmap_tab = RegmapTab(self.session)
        self.can_mit_tab = CanMitTab()
        self.iap_tab = IapTab(self.session)
        self.inspector_tab = InspectorTab(self.session)

        # 使用者核心 5 页签（常驻；Qt 标题中 && 用于显示字面 & 避免助记符下划线）
        self.tabs.addTab(self.dashboard_tab, "总控仪表盘")
        self.tabs.addTab(self.scope_tab, "高速示波器 && FFT")
        self.tabs.addTab(self.tuning_tab, "多路径调参台")
        self.tabs.addTab(self.calib_tab, "六步自校准 && 补偿")
        self.tabs.addTab(self.blackbox_tab, "故障黑匣子 (64帧)")

        # 开发者进阶 4 页签（可按视角一键显示/隐藏）
        self._dev_tabs = [
            (self.regmap_tab, "全量寄存器表"),
            (self.can_mit_tab, "CAN MIT 关节"),
            (self.iap_tab, "IAP 固件升级"),
            (self.inspector_tab, "协议抓包 && 宏脚本"),
        ]
        for w, title in self._dev_tabs:
            self.tabs.addTab(w, title)

        lay.addWidget(self.tabs)
        self.setCentralWidget(container)

    def _build_statusbar(self) -> None:
        sb = QStatusBar(self)
        self.setStatusBar(sb)
        self.lbl_conn_badge = QLabel("● 未连接")
        self.lbl_conn_badge.setStyleSheet("color: #94A3B8; font-weight: 700; padding-right: 12px;")
        sb.addPermanentWidget(self.lbl_conn_badge)
        sb.showMessage("就绪 — 可直接选择【虚拟 CDFOC 仿真】免硬件体验全部功能，或选择真实串口连接驱动板。")

    def _wire_signals(self) -> None:
        self.session.connectedChanged.connect(self._on_connected_changed)
        self.session.statusMessage.connect(lambda m: self.statusBar().showMessage(m, 8000))
        self.session.errorOccurred.connect(self._on_error)
        self.session.blackboxCaptured.connect(self._on_blackbox_captured)

    def _on_conn_mode_changed(self) -> None:
        is_serial = self.conn_mode_combo.currentData() == "serial"
        self.port_combo.setEnabled(is_serial)
        self.baud_combo.setEnabled(is_serial)
        self.scope_port_combo.setEnabled(is_serial)

    def refresh_ports(self) -> None:
        ports = list_serial_ports()
        self.port_combo.clear()
        self.scope_port_combo.clear()
        self.scope_port_combo.addItem("不使用独立副口", "")
        if not ports:
            self.port_combo.addItem("(未检测到串口)", "")
        else:
            for p in ports:
                self.port_combo.addItem(p.display_label, p.device)
                self.scope_port_combo.addItem(p.display_label, p.device)

    def _toggle_connect(self) -> None:
        if self.session.is_connected:
            self.session.disconnect()
            return
        mode = self.conn_mode_combo.currentData()
        mac = self.mac_spin.value()
        try:
            if mode == "sim":
                self.session.connect_virtual(mac=mac)
            else:
                port = str(self.port_combo.currentData() or "")
                if not port:
                    self._on_error("未检测到可用串口，请插入 USB-RS485/串口模块后点击【刷新端口】，或切换至【虚拟 CDFOC 仿真】。")
                    return
                baud = int(self.baud_combo.currentData() or 1000000)
                sport = str(self.scope_port_combo.currentData() or "")
                self.session.connect_serial(port, baud, mac, scope_port=sport, scope_baud=baud)
        except Exception as exc:
            self._on_error(f"连接失败: {exc}")

    def _on_connected_changed(self, connected: bool, info: str) -> None:
        if connected:
            self.btn_connect.setText("断开连接")
            self.btn_connect.setObjectName("warnBtn")
            self.lbl_conn_badge.setText(f"● 已连接 {'[仿真]' if self.session.is_simulated else '[实机]'} 0x{self.mac_spin.value():02X}")
            self.lbl_conn_badge.setStyleSheet("color: #4ADE80; font-weight: 700; padding-right: 12px;")
            # 连接成功后自动同步一次调参页参数
            self.tuning_tab.read_all_from_device()
        else:
            self.btn_connect.setText("连接设备")
            self.btn_connect.setObjectName("primaryBtn")
            self.lbl_conn_badge.setText("● 未连接")
            self.lbl_conn_badge.setStyleSheet("color: #94A3B8; font-weight: 700; padding-right: 12px;")
        self.btn_connect.style().unpolish(self.btn_connect)
        self.btn_connect.style().polish(self.btn_connect)
        del info

    def _on_scan_bus(self) -> None:
        if not self.session.is_connected:
            self._on_error("请先连接串口或虚拟仿真后端再扫描总线节点。")
            return
        devices = self.session.scan_bus()
        if not devices:
            self.statusBar().showMessage("总线扫描完成：未发现应答节点。", 5000)
            return
        summary = "\n".join(f"• MAC 0x{d.mac:02X}: {d.info}" for d in devices)
        self.mac_spin.setValue(devices[0].mac)
        self.statusBar().showMessage(f"扫描发现 {len(devices)} 个 WG_FOC 节点，已选中 0x{devices[0].mac:02X}", 6000)
        QMessageBox.information(self, "KPCD 总线扫描结果", f"共发现 {len(devices)} 个节点：\n\n{summary}")

    def _on_view_mode_changed(self) -> None:
        is_dev = self.view_combo.currentData() == "dev"
        for w, title in self._dev_tabs:
            idx = self.tabs.indexOf(w)
            if is_dev and idx == -1:
                self.tabs.addTab(w, title)
            elif not is_dev and idx != -1:
                self.tabs.removeTab(idx)

    def _on_blackbox_captured(self, cap: BlackboxCapture) -> None:
        idx = self.tabs.indexOf(self.blackbox_tab)
        if idx != -1:
            self.tabs.setTabText(idx, f"🔥 故障黑匣子 ({len(cap.frames)}帧)")
        self.statusBar().showMessage(
            f"🔥 已自动捕获 {len(cap.frames)} 帧故障黑匣子录波！点击【故障黑匣子】页签查看事故回放。",
            10000,
        )

    def _on_error(self, msg: str) -> None:
        self.statusBar().showMessage(f"❌ {msg}", 8000)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.session.is_connected:
            try:
                self.session.emergency_stop()
            except Exception:
                pass
            self.session.disconnect()
        self.can_mit_tab.can_session.disconnect()
        super().closeEvent(event)
