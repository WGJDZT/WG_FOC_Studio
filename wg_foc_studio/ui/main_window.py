"""WG_FOC Studio 主窗口：左侧现代导航轨、分舱连接顶栏、多轴节点快切、胶囊状态栏与昼夜双主题。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio import __version__
from wg_foc_studio.config import StudioSettings, load_studio_settings, save_studio_settings
from wg_foc_studio.protocol import (
    KPCD_REGISTERS,
    BlackboxCapture,
    DeviceCapability,
    DiagSnapshot,
)
from wg_foc_studio.reports import save_commissioning_report
from wg_foc_studio.transport import DiscoveredDevice, KpcdProtocolError, list_serial_ports
from wg_foc_studio.ui.icons import make_svg_icon, render_svg_pixmap
from wg_foc_studio.ui.session_controller import SessionLinkHealth, StudioSession
from wg_foc_studio.ui.theme import apply_studio_theme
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
    """WG_FOC Studio 顶层主窗口（左侧品牌导航轨 + 顶部分舱命令条 + 9 大专业调试工作台）。"""

    def __init__(
        self,
        *,
        auto_sim: bool = False,
        settings_path: Path | None = None,
        macros_dir: Path | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle(f"WG_FOC Studio v{__version__} — 永磁同步电机全栈调试与协议分析平台")
        self.resize(1460, 890)

        self._settings_path = settings_path
        self._macros_dir = macros_dir
        self._discovered_nodes: list[DiscoveredDevice] = []
        self._theme_mode = "dark"
        self.session = StudioSession(self)
        self._dev_tabs: list[tuple[QWidget, str]] = []
        self._nav_buttons: dict[QWidget, QPushButton] = {}
        self._dev_nav_widgets: list[QWidget] = []

        self._build_shell()
        self._build_statusbar()
        self._wire_signals()

        # 全局 Esc 快捷键一键急停（中止激励/测试宏 + 单播与 0xFF 广播封波）
        self._estop_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._estop_shortcut.activated.connect(self.session.emergency_stop)

        self.refresh_ports()
        self._restore_user_settings()
        if auto_sim:
            self.conn_mode_combo.setCurrentIndex(0)
            self._toggle_connect()

    def _build_shell(self) -> None:
        """构建左右双栏主框架：左侧品牌导航轨 + 右侧顶栏与内容区。"""
        shell = QWidget()
        shell_lay = QHBoxLayout(shell)
        shell_lay.setContentsMargins(0, 0, 0, 0)
        shell_lay.setSpacing(0)

        # 实例化 9 大调试页签（保持与 self.tabs 100% API 兼容）
        self.tabs = QTabWidget()
        self.tabs.setObjectName("mainContentTabs")
        self.tabs.tabBar().hide()  # 由左侧现代导航轨驱动切换，界面更简洁宽敞

        self.dashboard_tab = DashboardTab(self.session)
        self.scope_tab = ScopeTab(self.session)
        self.tuning_tab = TuningTab(self.session)
        self.calib_tab = CalibTab(self.session)
        self.blackbox_tab = BlackboxTab(self.session)
        self.regmap_tab = RegmapTab(self.session)
        self.can_mit_tab = CanMitTab()
        self.iap_tab = IapTab(self.session)
        self.inspector_tab = InspectorTab(self.session, macros_dir=self._macros_dir)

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

        # 左侧导航轨
        sidebar = self._build_sidebar()
        shell_lay.addWidget(sidebar)

        # 右侧主区域：顶部连接命令条 + 页面工作台
        right_col = QWidget()
        right_lay = QVBoxLayout(right_col)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)

        header = self._build_header_bar()
        right_lay.addWidget(header)

        content_wrap = QWidget()
        cw_lay = QVBoxLayout(content_wrap)
        cw_lay.setContentsMargins(10, 8, 10, 6)
        cw_lay.setSpacing(0)
        cw_lay.addWidget(self.tabs)
        right_lay.addWidget(content_wrap, 1)

        shell_lay.addWidget(right_col, 1)
        self.setCentralWidget(shell)
        self._sync_sidebar_selection(0)

    def _build_sidebar(self) -> QFrame:
        sb = QFrame()
        sb.setObjectName("sidebarFrame")
        sb.setFixedWidth(202)
        lay = QVBoxLayout(sb)
        lay.setContentsMargins(10, 12, 10, 10)
        lay.setSpacing(4)

        # ---- 品牌徽标区 ----
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 2, 4, 8)
        brand_row.setSpacing(9)
        logo = QLabel()
        logo.setPixmap(render_svg_pixmap("brand_motor", size=30))
        logo.setFixedSize(32, 32)
        brand_row.addWidget(logo)

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        lbl_brand = QLabel("WG_FOC")
        lbl_brand.setObjectName("brandTitle")
        title_col.addWidget(lbl_brand)

        sub_row = QHBoxLayout()
        sub_row.setContentsMargins(0, 0, 0, 0)
        lbl_ver = QLabel(f"Studio v{__version__}")
        lbl_ver.setObjectName("brandSub")
        sub_row.addWidget(lbl_ver)
        sub_row.addStretch(1)
        title_col.addLayout(sub_row)
        brand_row.addLayout(title_col, 1)
        lay.addLayout(brand_row)

        # 顶部分隔线
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("background-color: #1A273E; max-height: 1px; border: none;")
        lay.addWidget(sep)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)

        def _add_section(title: str, *, dev_only: bool = False) -> QLabel:
            lbl = QLabel(title)
            lbl.setObjectName("navSectionTitle")
            lay.addWidget(lbl)
            if dev_only:
                self._dev_nav_widgets.append(lbl)
            return lbl

        def _add_nav(widget: QWidget, label: str, icon_name: str, *, dev_only: bool = False) -> QPushButton:
            btn = QPushButton(f"  {label}")
            btn.setCheckable(True)
            btn.setProperty("navItem", True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIcon(make_svg_icon(icon_name, size=17, color="#8BA2C2", active_color="#22D3EE"))
            btn.setIconSize(QSize(17, 17))
            btn.clicked.connect(lambda _=False, w=widget: self._select_tab_widget(w))
            self._nav_group.addButton(btn)
            self._nav_buttons[widget] = btn
            lay.addWidget(btn)
            if dev_only:
                self._dev_nav_widgets.append(btn)
            return btn

        _add_section("核心监控")
        _add_nav(self.dashboard_tab, "总控仪表盘", "dashboard")
        _add_nav(self.scope_tab, "高速示波器 && FFT", "scope")

        _add_section("整定与标定")
        _add_nav(self.tuning_tab, "多路径调参台", "tuning")
        _add_nav(self.calib_tab, "六步自校准 && 补偿", "calib")
        self._btn_nav_blackbox = _add_nav(self.blackbox_tab, "故障黑匣子 (64帧)", "blackbox")

        _add_section("协议与研发", dev_only=True)
        _add_nav(self.regmap_tab, "全量寄存器表", "regmap", dev_only=True)
        _add_nav(self.can_mit_tab, "CAN MIT 关节", "can_mit", dev_only=True)
        _add_nav(self.iap_tab, "IAP 固件升级", "iap", dev_only=True)
        _add_nav(self.inspector_tab, "协议抓包 && 宏脚本", "inspector", dev_only=True)

        lay.addStretch(1)

        # ---- 底部设备在线状态卡片 ----
        status_card = QFrame()
        status_card.setObjectName("sidebarStatusCard")
        sc_lay = QVBoxLayout(status_card)
        sc_lay.setContentsMargins(10, 8, 10, 8)
        sc_lay.setSpacing(4)

        self._lbl_side_conn = QLabel("● 未连接设备")
        self._lbl_side_conn.setStyleSheet("color: #94A3B8; font-size: 11.5px; font-weight: 700;")
        sc_lay.addWidget(self._lbl_side_conn)

        self._lbl_side_hw = QLabel("支持 KPCD Rev4.4 / WG-CDNP v2 / CAN")
        self._lbl_side_hw.setWordWrap(True)
        self._lbl_side_hw.setStyleSheet("color: #64748B; font-size: 10.5px;")
        sc_lay.addWidget(self._lbl_side_hw)

        hint = QLabel("全局急停快捷键：Esc")
        hint.setStyleSheet("color: #FB7185; font-size: 10px; font-weight: 600;")
        sc_lay.addWidget(hint)
        lay.addWidget(status_card)

        return sb

    def _build_header_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("topHeaderBar")
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(12, 7, 12, 7)
        lay.setSpacing(8)

        # ---- 分舱 1：传输后端与串口配置 ----
        g_conn = QFrame()
        g_conn.setObjectName("headerGroup")
        gl1 = QHBoxLayout(g_conn)
        gl1.setContentsMargins(8, 4, 8, 4)
        gl1.setSpacing(6)

        t1 = QLabel("模式")
        t1.setObjectName("headerTag")
        gl1.addWidget(t1)
        self.conn_mode_combo = QComboBox()
        self.conn_mode_combo.addItem("虚拟单轴 CDFOC", "sim")
        self.conn_mode_combo.addItem("虚拟 3 轴 RS-485", "sim_multi")
        self.conn_mode_combo.addItem("虚拟 WG Dual R5 双轴", "sim_r5")
        self.conn_mode_combo.addItem("串口 / RS-485", "serial")
        self.conn_mode_combo.currentIndexChanged.connect(self._on_conn_mode_changed)
        gl1.addWidget(self.conn_mode_combo)

        t2 = QLabel("主口")
        t2.setObjectName("headerTag")
        gl1.addWidget(t2)
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(104)
        self.port_combo.setMaximumWidth(132)
        gl1.addWidget(self.port_combo)

        self.baud_combo = QComboBox()
        for b in (115200, 500000, 1000000, 2000000, 5000000):
            self.baud_combo.addItem(f"{b}", b)
        self.baud_combo.setCurrentIndex(2)
        self.baud_combo.setMinimumWidth(100)
        gl1.addWidget(self.baud_combo)

        t3 = QLabel("DBG_TX")
        t3.setObjectName("headerTag")
        gl1.addWidget(t3)
        self.scope_port_combo = QComboBox()
        self.scope_port_combo.setMinimumWidth(92)
        self.scope_port_combo.setMaximumWidth(116)
        gl1.addWidget(self.scope_port_combo)

        btn_ref = QPushButton("")
        btn_ref.setToolTip("刷新系统串口列表")
        btn_ref.setIcon(make_svg_icon("refresh", size=14, color="#94A3B8"))
        btn_ref.setFixedWidth(30)
        btn_ref.clicked.connect(self.refresh_ports)
        gl1.addWidget(btn_ref)
        lay.addWidget(g_conn)

        # ---- 分舱 2：MAC 寻址与多轴节点快切 ----
        g_bus = QFrame()
        g_bus.setObjectName("headerGroup")
        gl2 = QHBoxLayout(g_bus)
        gl2.setContentsMargins(8, 4, 8, 4)
        gl2.setSpacing(6)

        t4 = QLabel("MAC")
        t4.setObjectName("headerTag")
        gl2.addWidget(t4)
        self.mac_spin = QSpinBox()
        self.mac_spin.setRange(0, 254)
        self.mac_spin.setValue(0xFE)
        self.mac_spin.setDisplayIntegerBase(16)
        self.mac_spin.setPrefix("0x")
        self.mac_spin.setFixedWidth(72)
        self.mac_spin.valueChanged.connect(self._on_mac_changed)
        gl2.addWidget(self.mac_spin)

        self.btn_connect = QPushButton(" 连接设备")
        self.btn_connect.setObjectName("primaryBtn")
        self.btn_connect.setIcon(make_svg_icon("plug", size=14, color="#FFFFFF"))
        self.btn_connect.clicked.connect(self._toggle_connect)
        gl2.addWidget(self.btn_connect)

        self.btn_scan = QPushButton(" 扫描")
        self.btn_scan.setToolTip("扫描 RS-485 / CDBUS 总线上全部在线 WG_FOC 节点")
        self.btn_scan.setIcon(make_svg_icon("radar", size=14, color="#7DD3FC"))
        self.btn_scan.clicked.connect(lambda _=False: self._on_scan_bus(show_dialog=True))
        gl2.addWidget(self.btn_scan)

        self.btn_nodes = QPushButton(" 节点 ▾")
        self.btn_nodes.setToolTip("查看或一键切换 RS-485/CDBUS 总线上已扫描发现的电机节点")
        self.btn_nodes.setIcon(make_svg_icon("nodes", size=14, color="#34D399"))
        self.nodes_menu = QMenu(self)
        self.btn_nodes.setMenu(self.nodes_menu)
        self._rebuild_nodes_menu()
        gl2.addWidget(self.btn_nodes)
        lay.addWidget(g_bus)

        # ---- 分舱 3：工作台视角 + 昼夜主题切换 ----
        g_view = QFrame()
        g_view.setObjectName("headerGroup")
        gl3 = QHBoxLayout(g_view)
        gl3.setContentsMargins(8, 4, 8, 4)
        gl3.setSpacing(6)

        self.view_combo = QComboBox()
        self.view_combo.addItem("开发者 (9 页)", "dev")
        self.view_combo.addItem("使用者 (5 页)", "user")
        self.view_combo.currentIndexChanged.connect(self._on_view_mode_changed)
        gl3.addWidget(self.view_combo)

        self.btn_theme = QPushButton("")
        self.btn_theme.setToolTip("一键切换 深海曜石 (Dark) / 精密浅银 (Light) 主题")
        self.btn_theme.setIcon(make_svg_icon("sun", size=15, color="#FBBF24"))
        self.btn_theme.setFixedWidth(30)
        self.btn_theme.clicked.connect(self.toggle_theme)
        gl3.addWidget(self.btn_theme)
        lay.addWidget(g_view)

        lay.addStretch(1)

        # ---- 右侧工业级急停按钮 ----
        self.btn_estop = QPushButton(" 急停 E-STOP (Esc)")
        self.btn_estop.setObjectName("estopBtn")
        self.btn_estop.setIcon(make_svg_icon("estop", size=16, color="#FFFFFF"))
        self.btn_estop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_estop.clicked.connect(lambda _=False: self.session.emergency_stop())
        lay.addWidget(self.btn_estop)

        self._on_conn_mode_changed()
        return bar

    def _build_statusbar(self) -> None:
        sb = QStatusBar(self)
        self.setStatusBar(sb)

        self.lbl_link_health = QLabel("链路: 待机")
        self.lbl_link_health.setObjectName("statusPill")
        sb.addPermanentWidget(self.lbl_link_health)

        self.lbl_conn_badge = QLabel("● 未连接")
        self.lbl_conn_badge.setObjectName("statusPill")
        self.lbl_conn_badge.setStyleSheet(
            "background-color: #111C31; border: 1px solid #243654; border-radius: 10px; "
            "padding: 2px 11px; color: #94A3B8; font-weight: 700;"
        )
        sb.addPermanentWidget(self.lbl_conn_badge)
        sb.showMessage("就绪 — 可直接选择【虚拟 3 轴 RS-485】或【虚拟单轴 CDFOC】免硬件体验全部功能，或选择真实串口连接驱动板。")

    def _wire_signals(self) -> None:
        self.tabs.currentChanged.connect(self._sync_sidebar_selection)
        self.session.connectedChanged.connect(self._on_connected_changed)
        self.session.capabilityUpdated.connect(self._on_capability_updated)
        self.session.diagUpdated.connect(self._on_diag_updated)
        self.session.linkHealthUpdated.connect(self._on_link_health_updated)
        self.session.statusMessage.connect(lambda m: self.statusBar().showMessage(m, 8000))
        self.session.errorOccurred.connect(self._on_error)
        self.session.blackboxCaptured.connect(self._on_blackbox_captured)
        self.scope_tab.applyNotchFrequencyRequested.connect(self._on_apply_notch_from_scope)
        self.dashboard_tab.exportReportRequested.connect(lambda: self.export_commissioning_report())

    def _select_tab_widget(self, widget: QWidget) -> None:
        idx = self.tabs.indexOf(widget)
        if idx != -1:
            self.tabs.setCurrentIndex(idx)

    def _sync_sidebar_selection(self, idx: int) -> None:
        w = self.tabs.widget(idx)
        btn = self._nav_buttons.get(w)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)

    def toggle_theme(self) -> None:
        """一键切换深海曜石 Dark / 精密浅银 Light 主题并刷新按钮图标。"""
        self._theme_mode = "light" if self._theme_mode == "dark" else "dark"
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_studio_theme(app, mode=self._theme_mode)
        if self._theme_mode == "dark":
            self.btn_theme.setIcon(make_svg_icon("sun", size=15, color="#FBBF24"))
        else:
            self.btn_theme.setIcon(make_svg_icon("moon", size=15, color="#0369A1"))

    def _restore_user_settings(self) -> None:
        cfg = load_studio_settings(self._settings_path)
        idx_mode = self.conn_mode_combo.findData(cfg.conn_mode)
        if idx_mode >= 0:
            self.conn_mode_combo.setCurrentIndex(idx_mode)
        idx_baud = self.baud_combo.findData(cfg.baudrate)
        if idx_baud >= 0:
            self.baud_combo.setCurrentIndex(idx_baud)
        if cfg.main_port:
            idx_p = self.port_combo.findData(cfg.main_port)
            if idx_p >= 0:
                self.port_combo.setCurrentIndex(idx_p)
        if cfg.scope_port:
            idx_sp = self.scope_port_combo.findData(cfg.scope_port)
            if idx_sp >= 0:
                self.scope_port_combo.setCurrentIndex(idx_sp)
        self.mac_spin.setValue(cfg.target_mac)
        idx_view = self.view_combo.findData(cfg.view_mode)
        if idx_view >= 0:
            self.view_combo.setCurrentIndex(idx_view)
        self.session.set_poll_interval_ms(cfg.poll_interval_ms)
        if 0 <= cfg.ctrl_path_idx < self.tuning_tab.path_combo.count():
            self.tuning_tab.path_combo.setCurrentIndex(cfg.ctrl_path_idx)
        idx_win = self.scope_tab.win_combo.findData(cfg.scope_window_s)
        if idx_win >= 0:
            self.scope_tab.win_combo.setCurrentIndex(idx_win)

    def save_user_settings(self) -> None:
        """将当前端口、波特率、MAC、视角与示波器窗口偏好落盘至 JSON。"""
        cfg = StudioSettings(
            conn_mode=str(self.conn_mode_combo.currentData() or "sim"),
            main_port=str(self.port_combo.currentData() or ""),
            baudrate=int(self.baud_combo.currentData() or 1_000_000),
            scope_port=str(self.scope_port_combo.currentData() or ""),
            target_mac=int(self.mac_spin.value()) & 0xFF,
            view_mode=str(self.view_combo.currentData() or "dev"),
            poll_interval_ms=self.session.poll_interval_ms,
            ctrl_path_idx=self.tuning_tab.path_combo.currentIndex(),
            scope_window_s=float(self.scope_tab.win_combo.currentData() or 5.0),
        )
        try:
            save_studio_settings(cfg, self._settings_path)
        except Exception:
            pass

    def _on_conn_mode_changed(self) -> None:
        is_serial = self.conn_mode_combo.currentData() == "serial"
        self.port_combo.setEnabled(is_serial)
        self.baud_combo.setEnabled(is_serial)
        self.scope_port_combo.setEnabled(is_serial)

    def _conn_mode_tag(self) -> str:
        from wg_foc_studio.transport import VirtualWgDualR5Transport

        if isinstance(self.session.virtual_bus, VirtualWgDualR5Transport):
            return "[R5双轴仿真]"
        if self.session.virtual_bus is not None:
            return "[3轴仿真]"
        if self.session.is_simulated:
            return "[仿真]"
        if self.session.capability is not None and self.session.capability.is_wg_dual_r5:
            return "[R5实机]"
        return "[实机]"

    def _on_mac_changed(self, mac: int) -> None:
        self.session.set_target_mac(mac)
        if self.session.is_connected:
            self.session.refresh_capability()
            tag = self._conn_mode_tag()
            self.lbl_conn_badge.setText(f"● 已连接 {tag} 0x{mac:02X}")
            self._lbl_side_conn.setText(f"● 在线 {tag} · 0x{mac:02X}")

    def refresh_ports(self) -> None:
        ports = list_serial_ports()
        self.port_combo.clear()
        self.scope_port_combo.clear()
        self.scope_port_combo.addItem("不启用", "")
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
            elif mode == "sim_r5":
                self.mac_spin.blockSignals(True)
                self.mac_spin.setValue(0x01)
                self.mac_spin.blockSignals(False)
                self.session.connect_virtual_r5()
            elif mode == "sim_multi":
                self.mac_spin.blockSignals(True)
                self.mac_spin.setValue(0x01)
                self.mac_spin.blockSignals(False)
                self.session.connect_virtual_multi()
            else:
                port = str(self.port_combo.currentData() or "")
                if not port:
                    self._on_error("未检测到可用串口，请插入 USB-RS485/串口模块后点击刷新，或切换至虚拟仿真模式。")
                    return
                baud = int(self.baud_combo.currentData() or 1000000)
                sport = str(self.scope_port_combo.currentData() or "")
                self.session.connect_serial(port, baud, mac, scope_port=sport, scope_baud=baud)
        except Exception as exc:
            self._on_error(f"连接失败: {exc}")

    def _on_connected_changed(self, connected: bool, info: str) -> None:
        if connected:
            self.btn_connect.setText(" 断开连接")
            self.btn_connect.setObjectName("warnBtn")
            tag = self._conn_mode_tag()
            mac = self.mac_spin.value()
            self.lbl_conn_badge.setText(f"● 已连接 {tag} 0x{mac:02X}")
            self.lbl_conn_badge.setStyleSheet(
                "background-color: rgba(16, 185, 129, 0.16); border: 1px solid #10B981; border-radius: 10px; "
                "padding: 2px 11px; color: #34D399; font-weight: 700;"
            )
            self._lbl_side_conn.setText(f"● 在线 {tag} · 0x{mac:02X}")
            self._lbl_side_conn.setStyleSheet("color: #34D399; font-size: 11.5px; font-weight: 700;")
            if self.session.capability is None:
                self._lbl_side_hw.setText(info[:52] if info else "CDFOC v4.3.1 驱动器")

            if self.session.virtual_bus is not None:
                self._discovered_nodes = self.session.scan_bus()
            else:
                self._discovered_nodes = [DiscoveredDevice(mac=mac, info=info)]
            self._rebuild_nodes_menu()
            # 连接成功后自动同步一次调参页参数
            self.tuning_tab.read_all_from_device()
        else:
            self.btn_connect.setText(" 连接设备")
            self.btn_connect.setObjectName("primaryBtn")
            self.lbl_conn_badge.setText("● 未连接")
            self.lbl_conn_badge.setStyleSheet(
                "background-color: #111C31; border: 1px solid #243654; border-radius: 10px; "
                "padding: 2px 11px; color: #94A3B8; font-weight: 700;"
            )
            self.lbl_link_health.setText("链路: 待机")
            self.lbl_link_health.setStyleSheet(
                "background-color: #111C31; border: 1px solid #223452; border-radius: 10px; "
                "padding: 2px 10px; color: #94A3B8; font-weight: 600;"
            )
            self._lbl_side_conn.setText("● 未连接设备")
            self._lbl_side_conn.setStyleSheet("color: #94A3B8; font-size: 11.5px; font-weight: 700;")
            self._lbl_side_hw.setText("支持 KPCD Rev4.4 / WG-CDNP v2 / CAN")
        self.btn_connect.style().unpolish(self.btn_connect)
        self.btn_connect.style().polish(self.btn_connect)

    def _on_capability_updated(self, cap: DeviceCapability | None) -> None:
        """响应 WG-CDNP v2 端口 0x10 设备能力自发现：自动切换控制路径标签并刷新侧边栏能力徽章。"""
        self.tuning_tab.apply_capability(cap)
        if cap is None:
            return
        idx = self.tuning_tab.path_combo.findData(cap.ctrl_path_name)
        if idx >= 0 and self.tuning_tab.path_combo.currentIndex() != idx:
            self.tuning_tab.path_combo.setCurrentIndex(idx)
        khz = f"{cap.fast_loop_hz // 1000}kHz" if cap.fast_loop_hz >= 1000 else f"{cap.fast_loop_hz}Hz"
        s_tag = "Schema ✓" if cap.schema_matches else "Schema ⚠"
        self._lbl_side_hw.setText(
            f"WG-CDNP {cap.proto_ver_str} · {cap.ctrl_path_name}\n"
            f"{cap.precision_label} · {khz} · {s_tag}"
        )

    def _on_diag_updated(self, diag: DiagSnapshot) -> None:
        """同步 0x13 实时快环 ISR 耗时至侧边栏在线卡片。"""
        cap = self.session.capability
        if cap is None:
            return
        khz = f"{cap.fast_loop_hz // 1000}kHz" if cap.fast_loop_hz >= 1000 else f"{cap.fast_loop_hz}Hz"
        self._lbl_side_hw.setText(
            f"WG-CDNP {cap.proto_ver_str} · {cap.ctrl_path_name}\n"
            f"{cap.precision_label} · {khz} · ISR {diag.isr_avg_us}/{diag.isr_max_us}μs"
        )

    def export_commissioning_report(self, output_path: Path | None = None) -> Path | None:
        """采集当前遥测、全量寄存器 Diff、齿槽曲线与最近黑匣子快照，生成单文件 HTML 调试验收报告。"""
        if output_path is None:
            path_str, _ = QFileDialog.getSaveFileName(
                self, "导出 WG_FOC 调试验收报告 (HTML)", "wg_foc_commissioning_report.html", "HTML (*.html)"
            )
            if not path_str:
                return None
            target = Path(path_str)
        else:
            target = Path(output_path)

        live_regs: dict[str, int | float] = {}
        dft_regs: dict[str, int | float] = {}
        cur_scale = 10.0 / 32768.0
        link_stats = None
        lut = self.calib_tab._current_lut or None
        if self.session.client is not None and self.session.is_connected:
            c = self.session.client
            try:
                with self.session.suspend_polling():
                    cur_scale = c.refresh_cur_scale()
                    for r in KPCD_REGISTERS:
                        try:
                            live_regs[r.name] = c.read_register(r, read_default=False)
                            dft_regs[r.name] = c.read_register(r, read_default=True)
                        except KpcdProtocolError:
                            continue
                    if lut is None and self.session.capability is not None:
                        try:
                            lut, _ = c.read_anticog_lut()
                        except Exception:
                            pass
                link_stats = c.get_link_stats()
            except Exception as exc:
                self._on_error(f"采集报告寄存器快照失败: {exc}")

        saved = save_commissioning_report(
            target,
            device_info=self.session.device_info,
            target_mac=self.mac_spin.value(),
            telemetry=self.dashboard_tab._last_tel,
            link_stats=link_stats,
            live_regs=live_regs or None,
            default_regs=dft_regs or None,
            cur_scale=cur_scale,
            anticog_lut=lut,
            blackbox=self.blackbox_tab._capture,
        )
        self.statusBar().showMessage(f"✅ 已导出单文件 HTML 调试验收报告：{saved}", 8000)
        return saved

    def _on_link_health_updated(self, health: SessionLinkHealth) -> None:
        st = health.stats
        err_total = st.timeout_count + st.crc_errors
        self.lbl_link_health.setText(
            f"RTT: {st.avg_rtt_ms:.1f} ms  ·  轮询: {health.poll_hz:.1f} Hz  ·  "
            f"VOFA+: {health.vofa_hz:.0f} Hz  ·  误码: {err_total}"
        )
        if err_total > 0:
            self.lbl_link_health.setStyleSheet(
                "background-color: rgba(245, 158, 11, 0.14); border: 1px solid #F59E0B; border-radius: 10px; "
                "padding: 2px 10px; color: #FBBF24; font-weight: 700;"
            )
        else:
            self.lbl_link_health.setStyleSheet(
                "background-color: #111C31; border: 1px solid #223759; border-radius: 10px; "
                "padding: 2px 10px; color: #7DD3FC; font-weight: 600;"
            )

    def _rebuild_nodes_menu(self) -> None:
        self.nodes_menu.clear()
        if not self._discovered_nodes:
            act = QAction("(点击【扫描】发现总线节点)", self)
            act.setEnabled(False)
            self.nodes_menu.addAction(act)
            self.btn_nodes.setText(" 节点 ▾")
            return
        self.btn_nodes.setText(f" 节点({len(self._discovered_nodes)}) ▾")
        for dev in self._discovered_nodes:
            short_info = dev.info[:44] + ("…" if len(dev.info) > 44 else "")
            act = QAction(f"MAC 0x{dev.mac:02X} — {short_info}", self)
            act.triggered.connect(lambda _=False, m=dev.mac: self._select_bus_node(m))
            self.nodes_menu.addAction(act)

    def _select_bus_node(self, mac: int) -> None:
        self.mac_spin.setValue(mac)
        if self.session.is_connected and self.session.client is not None:
            try:
                info = self.session.client.query_info(mac=mac)
                self.session.client.refresh_cur_scale()
                cap = self.session.refresh_capability()
                self.tuning_tab.read_all_from_device()
                if cap is None:
                    self._lbl_side_hw.setText(info[:52])
                cap_txt = f" [{cap.ctrl_path_name}/{cap.precision_label}]" if cap is not None else ""
                self.statusBar().showMessage(f"已切换至总线节点 0x{mac:02X}{cap_txt} | {info}", 6000)
            except Exception as exc:
                self._on_error(f"切换节点 0x{mac:02X} 失败: {exc}")

    def _on_scan_bus(self, *, show_dialog: bool = True) -> list[DiscoveredDevice]:
        if not self.session.is_connected:
            self._on_error("请先连接串口或虚拟仿真后端再扫描总线节点。")
            return []
        devices = self.session.scan_bus()
        self._discovered_nodes = devices
        self._rebuild_nodes_menu()
        if not devices:
            self.statusBar().showMessage("总线扫描完成：未发现应答节点。", 5000)
            return []
        summary = "\n".join(f"• MAC 0x{d.mac:02X}: {d.info}" for d in devices)
        self.mac_spin.setValue(devices[0].mac)
        self.statusBar().showMessage(f"扫描发现 {len(devices)} 个 WG_FOC 节点，已选中 0x{devices[0].mac:02X}", 6000)
        if show_dialog:
            QMessageBox.information(self, "KPCD 总线扫描结果", f"共发现 {len(devices)} 个节点：\n\n{summary}")
        return devices

    def _on_apply_notch_from_scope(self, freq_hz: float) -> None:
        idx = self.tabs.indexOf(self.tuning_tab)
        if idx != -1:
            self.tabs.setCurrentIndex(idx)
        self.tuning_tab.apply_notch_frequency(freq_hz)

    def _on_view_mode_changed(self) -> None:
        is_dev = self.view_combo.currentData() == "dev"
        for w, title in self._dev_tabs:
            idx = self.tabs.indexOf(w)
            if is_dev and idx == -1:
                self.tabs.addTab(w, title)
            elif not is_dev and idx != -1:
                self.tabs.removeTab(idx)
        for nw in self._dev_nav_widgets:
            nw.setVisible(is_dev)
        self._sync_sidebar_selection(self.tabs.currentIndex())

    def _on_blackbox_captured(self, cap: BlackboxCapture) -> None:
        cnt = self.blackbox_tab.history_count
        idx = self.tabs.indexOf(self.blackbox_tab)
        if idx != -1:
            self.tabs.setTabText(idx, f"🔥 故障黑匣子 ({cnt}次)")
        self._btn_nav_blackbox.setText(f"  故障黑匣子  [{cnt}]")
        self._btn_nav_blackbox.setIcon(make_svg_icon("blackbox", size=17, color="#FB7185", active_color="#FCA5A5"))
        self.statusBar().showMessage(
            f"🔥 已自动捕获 {len(cap.frames)} 帧故障黑匣子录波！点击左侧【故障黑匣子】查看事故回放。",
            10000,
        )

    def _on_error(self, msg: str) -> None:
        self.statusBar().showMessage(f"❌ {msg}", 8000)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.save_user_settings()
        self.dashboard_tab.stop_signal_generator()
        if self.session.is_connected:
            try:
                self.session.emergency_stop()
            except Exception:
                pass
            self.session.disconnect()
        self.can_mit_tab.can_session.disconnect()
        super().closeEvent(event)
