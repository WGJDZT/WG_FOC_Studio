"""WG_FOC Studio 主窗口：双通道连接、多轴节点快切、链路健康状态栏、偏好持久化与 9 大调试页签。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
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
from wg_foc_studio.config import StudioSettings, load_studio_settings, save_studio_settings
from wg_foc_studio.protocol import KPCD_REGISTERS, BlackboxCapture
from wg_foc_studio.reports import save_commissioning_report
from wg_foc_studio.transport import DiscoveredDevice, list_serial_ports
from wg_foc_studio.ui.session_controller import SessionLinkHealth, StudioSession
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

    def __init__(
        self,
        *,
        auto_sim: bool = False,
        settings_path: Path | None = None,
        macros_dir: Path | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle(f"WG_FOC Studio v{__version__} — 永磁同步电机全栈调试与协议分析平台")
        self.resize(1420, 880)

        self._settings_path = settings_path
        self._macros_dir = macros_dir
        self._discovered_nodes: list[DiscoveredDevice] = []
        self.session = StudioSession(self)
        self._dev_tabs: list[tuple[QWidget, str]] = []

        self._build_toolbar()
        self._build_central_tabs()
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

    def _build_toolbar(self) -> None:
        tb = QToolBar("设备连接与安全控制")
        tb.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)

        tb.addWidget(QLabel("模式:"))
        self.conn_mode_combo = QComboBox()
        self.conn_mode_combo.addItem("虚拟单轴 CDFOC", "sim")
        self.conn_mode_combo.addItem("虚拟 3 轴 RS-485", "sim_multi")
        self.conn_mode_combo.addItem("串口 / RS-485", "serial")
        self.conn_mode_combo.currentIndexChanged.connect(self._on_conn_mode_changed)
        tb.addWidget(self.conn_mode_combo)

        tb.addWidget(QLabel("主口:"))
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(105)
        self.port_combo.setMaximumWidth(140)
        tb.addWidget(self.port_combo)

        self.baud_combo = QComboBox()
        for b in (115200, 500000, 1000000, 2000000, 5000000):
            self.baud_combo.addItem(f"{b}", b)
        self.baud_combo.setCurrentIndex(2)
        tb.addWidget(self.baud_combo)

        tb.addWidget(QLabel("DBG_TX:"))
        self.scope_port_combo = QComboBox()
        self.scope_port_combo.setMinimumWidth(90)
        self.scope_port_combo.setMaximumWidth(125)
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
        self.mac_spin.valueChanged.connect(self._on_mac_changed)
        tb.addWidget(self.mac_spin)

        self.btn_connect = QPushButton("连接设备")
        self.btn_connect.setObjectName("primaryBtn")
        self.btn_connect.clicked.connect(self._toggle_connect)
        tb.addWidget(self.btn_connect)

        self.btn_scan = QPushButton("扫描总线")
        self.btn_scan.clicked.connect(lambda _=False: self._on_scan_bus(show_dialog=True))
        tb.addWidget(self.btn_scan)

        # 多轴节点快捷切换菜单按钮（扫描到多节点时高亮可用）
        self.btn_nodes = QPushButton("节点 ▾")
        self.btn_nodes.setToolTip("查看或一键切换 RS-485/CDBUS 总线上已扫描发现的电机节点")
        self.nodes_menu = QMenu(self)
        self.btn_nodes.setMenu(self.nodes_menu)
        self._rebuild_nodes_menu()
        tb.addWidget(self.btn_nodes)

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
        self.btn_estop.clicked.connect(lambda _=False: self.session.emergency_stop())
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

        lay.addWidget(self.tabs)
        self.setCentralWidget(container)

    def _build_statusbar(self) -> None:
        sb = QStatusBar(self)
        self.setStatusBar(sb)

        self.lbl_link_health = QLabel("链路: 待机")
        self.lbl_link_health.setStyleSheet("color: #94A3B8; padding-right: 14px;")
        sb.addPermanentWidget(self.lbl_link_health)

        self.lbl_conn_badge = QLabel("● 未连接")
        self.lbl_conn_badge.setStyleSheet("color: #94A3B8; font-weight: 700; padding-right: 12px;")
        sb.addPermanentWidget(self.lbl_conn_badge)
        sb.showMessage("就绪 — 可直接选择【虚拟 CDFOC 仿真】免硬件体验全部功能，或选择真实串口连接驱动板。")

    def _wire_signals(self) -> None:
        self.session.connectedChanged.connect(self._on_connected_changed)
        self.session.linkHealthUpdated.connect(self._on_link_health_updated)
        self.session.statusMessage.connect(lambda m: self.statusBar().showMessage(m, 8000))
        self.session.errorOccurred.connect(self._on_error)
        self.session.blackboxCaptured.connect(self._on_blackbox_captured)
        self.scope_tab.applyNotchFrequencyRequested.connect(self._on_apply_notch_from_scope)
        self.dashboard_tab.exportReportRequested.connect(lambda: self.export_commissioning_report())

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

    def _on_mac_changed(self, mac: int) -> None:
        self.session.set_target_mac(mac)
        if self.session.is_connected:
            tag = "[3轴仿真]" if self.session.virtual_bus is not None else ("[仿真]" if self.session.is_simulated else "[实机]")
            self.lbl_conn_badge.setText(f"● 已连接 {tag} 0x{mac:02X}")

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
            elif mode == "sim_multi":
                self.mac_spin.blockSignals(True)
                self.mac_spin.setValue(0x01)
                self.mac_spin.blockSignals(False)
                self.session.connect_virtual_multi()
            else:
                port = str(self.port_combo.currentData() or "")
                if not port:
                    self._on_error("未检测到可用串口，请插入 USB-RS485/串口模块后点击【刷新】，或切换至虚拟仿真模式。")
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
            tag = "[3轴仿真]" if self.session.virtual_bus is not None else ("[仿真]" if self.session.is_simulated else "[实机]")
            self.lbl_conn_badge.setText(f"● 已连接 {tag} 0x{self.mac_spin.value():02X}")
            self.lbl_conn_badge.setStyleSheet("color: #4ADE80; font-weight: 700; padding-right: 12px;")
            if self.session.virtual_bus is not None:
                self._discovered_nodes = self.session.scan_bus()
            else:
                self._discovered_nodes = [DiscoveredDevice(mac=self.mac_spin.value(), info=info)]
            self._rebuild_nodes_menu()
            # 连接成功后自动同步一次调参页参数
            self.tuning_tab.read_all_from_device()
        else:
            self.btn_connect.setText("连接设备")
            self.btn_connect.setObjectName("primaryBtn")
            self.lbl_conn_badge.setText("● 未连接")
            self.lbl_conn_badge.setStyleSheet("color: #94A3B8; font-weight: 700; padding-right: 12px;")
            self.lbl_link_health.setText("链路: 待机")
            self.lbl_link_health.setStyleSheet("color: #94A3B8; padding-right: 14px;")
        self.btn_connect.style().unpolish(self.btn_connect)
        self.btn_connect.style().polish(self.btn_connect)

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
        if self.session.client is not None and self.session.is_connected:
            c = self.session.client
            try:
                with self.session.suspend_polling():
                    cur_scale = c.refresh_cur_scale()
                    for r in KPCD_REGISTERS:
                        live_regs[r.name] = c.read_register(r, read_default=False)
                        dft_regs[r.name] = c.read_register(r, read_default=True)
                link_stats = c.get_link_stats()
            except Exception as exc:
                self._on_error(f"采集报告寄存器快照失败: {exc}")

        lut = self.calib_tab._current_lut or None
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
            f"RTT: {st.avg_rtt_ms:.1f} ms | 轮询: {health.poll_hz:.1f} Hz | "
            f"VOFA+: {health.vofa_hz:.0f} Hz | 误码/超时: {err_total}"
        )
        color = "#F59E0B" if err_total > 0 else "#93C5FD"
        self.lbl_link_health.setStyleSheet(f"color: {color}; font-weight: 600; padding-right: 14px;")

    def _rebuild_nodes_menu(self) -> None:
        self.nodes_menu.clear()
        if not self._discovered_nodes:
            act = QAction("(点击【扫描总线】发现节点)", self)
            act.setEnabled(False)
            self.nodes_menu.addAction(act)
            self.btn_nodes.setText("节点 ▾")
            return
        self.btn_nodes.setText(f"节点({len(self._discovered_nodes)}) ▾")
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
                self.tuning_tab.read_all_from_device()
                self.statusBar().showMessage(f"已切换至总线节点 0x{mac:02X} | {info}", 6000)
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

    def _on_blackbox_captured(self, cap: BlackboxCapture) -> None:
        idx = self.tabs.indexOf(self.blackbox_tab)
        if idx != -1:
            self.tabs.setTabText(idx, f"🔥 故障黑匣子 ({self.blackbox_tab.history_count}次)")
        self.statusBar().showMessage(
            f"🔥 已自动捕获 {len(cap.frames)} 帧故障黑匣子录波！点击【故障黑匣子】页签查看事故回放。",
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
