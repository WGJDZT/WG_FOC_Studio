"""总控仪表盘页签：Sparkline 实时 KPI 卡片、FOC 转子矢量罗盘、7 模式控制与 DRV8323RS 位级芯片灯阵。"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSlider,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.analysis import SIGNAL_WAVEFORMS, SignalGenConfig, eval_signal_sample
from wg_foc_studio.protocol import (
    COUNTS_PER_REV,
    KPCD_STATE_CURRENT,
    KPCD_STATE_IMPEDANCE,
    KPCD_STATE_LABELS,
    KPCD_STATE_OPENLOOP_V,
    KPCD_STATE_POSITION,
    KPCD_STATE_SPEED,
    KPCD_STATE_TP_PROFILE,
    RAD_TO_COUNTS,
    DeviceCapability,
    DiagSnapshot,
    TelemetrySnapshot,
    WgR5BoardDiagnosis,
    decode_drv8323_status,
    decode_hw_driver_status,
    decode_kpcd_status_flags,
    decode_wg_r5_board_status,
)
from wg_foc_studio.ui.session_controller import StudioSession
from wg_foc_studio.ui.widgets.motor_gauges import (
    Drv8323BitMatrix,
    FocVectorCompass,
    SparkKpiCard,
)


class DashboardTab(QWidget):
    """面向现场操作与研发激励验证的主控仪表盘（含实时矢量罗盘、扫频激励与硬件驱动位级诊断）。"""

    exportReportRequested = Signal()

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._last_tel: TelemetrySnapshot | None = None
        self._last_diag_drv: tuple[int, int] = (-1, -1)
        self._had_active_fault = False
        self._sync_seq = 0
        self._sig_t0 = 0.0
        self._sig_timer = QTimer(self)
        self._sig_timer.setInterval(25)  # 40 Hz 平滑闭环激励下发
        self._sig_timer.timeout.connect(self._on_siggen_tick)

        self._build_ui()
        self.session.telemetryUpdated.connect(self.on_telemetry)
        self.session.diagUpdated.connect(self.on_diag)
        self.session.capabilityUpdated.connect(self._on_capability)
        self.session.connectedChanged.connect(self._on_conn_changed)
        self.session.emergencyStopTriggered.connect(self.stop_signal_generator)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(10)

        # ---- 1. 顶部 6 张带实时 Sparkline 趋势微图的工业 KPI 卡片 ----
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(9)
        self.card_vbus = SparkKpiCard("母线电压 (Vbus)", "-- V", "#00E5FF")
        self.card_curr = SparkKpiCard("q / d 轴电流 (Iq / Id)", "-- A", "#10F5A0")
        self.card_spd = SparkKpiCard("实时转速 (Speed)", "-- RPM", "#FFB020")
        self.card_pos = SparkKpiCard("多圈机械位置 (Pos)", "-- rev", "#A78BFA")
        self.card_temp = SparkKpiCard("电机温度 (NTC)", "-- °C", "#FB923C")
        self.card_state = SparkKpiCard("运行状态 (State)", "未连接", "#E2E8F0", show_sparkline=False)

        self.v_vbus, self.s_vbus = self.card_vbus.lbl_value, self.card_vbus.lbl_sub
        self.v_curr, self.s_curr = self.card_curr.lbl_value, self.card_curr.lbl_sub
        self.v_spd, self.s_spd = self.card_spd.lbl_value, self.card_spd.lbl_sub
        self.v_pos, self.s_pos = self.card_pos.lbl_value, self.card_pos.lbl_sub
        self.v_temp, self.s_temp = self.card_temp.lbl_value, self.card_temp.lbl_sub
        self.v_state, self.s_state = self.card_state.lbl_value, self.card_state.lbl_sub

        for idx, card in enumerate(
            (self.card_vbus, self.card_curr, self.card_spd, self.card_pos, self.card_temp, self.card_state)
        ):
            kpi_grid.addWidget(card, 0, idx)
        root.addLayout(kpi_grid)

        # ---- 2. 主体两栏：左侧 FOC 矢量罗盘 + 运动激励控制台 | 右侧安全诊断 + DRV8323RS 芯片灯阵 ----
        body = QHBoxLayout()
        body.setSpacing(10)

        # === 左侧主控区 ===
        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        # 左上横排：FOC 实时转子矢量罗盘 + 运动模式与目标指令
        top_left = QHBoxLayout()
        top_left.setSpacing(10)

        self.rotor_compass = FocVectorCompass()
        self.rotor_compass.setFixedWidth(268)
        top_left.addWidget(self.rotor_compass)

        ctrl_box = QGroupBox("运动模式切换与目标指令下发")
        ctrl_lay = QVBoxLayout(ctrl_box)
        ctrl_lay.setSpacing(9)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("控制模式:"))
        self.mode_combo = QComboBox()
        for code, label in KPCD_STATE_LABELS.items():
            self.mode_combo.addItem(label, code)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_ui_changed)
        mode_row.addWidget(self.mode_combo, 1)

        self.btn_apply_mode = QPushButton("使能 / 切换")
        self.btn_apply_mode.setObjectName("primaryBtn")
        self.btn_apply_mode.clicked.connect(self._apply_mode)
        mode_row.addWidget(self.btn_apply_mode)

        self.btn_idle = QPushButton("悬空 (IDLE)")
        self.btn_idle.clicked.connect(self._set_idle)
        mode_row.addWidget(self.btn_idle)
        ctrl_lay.addLayout(mode_row)

        # 目标值输入 + 下发按钮
        tgt_row = QHBoxLayout()
        self.lbl_target = QLabel("目标转速 (rad/s):")
        tgt_row.addWidget(self.lbl_target)
        self.target_spin = QDoubleSpinBox()
        self.target_spin.setRange(-200.0, 200.0)
        self.target_spin.setDecimals(3)
        self.target_spin.setSingleStep(1.0)
        self.target_spin.valueChanged.connect(self._sync_slider_from_spin)
        tgt_row.addWidget(self.target_spin, 1)

        self.btn_send_target = QPushButton("下发目标")
        self.btn_send_target.setObjectName("successBtn")
        self.btn_send_target.setMinimumWidth(96)
        self.btn_send_target.clicked.connect(self._send_target)
        tgt_row.addWidget(self.btn_send_target)
        ctrl_lay.addLayout(tgt_row)

        self.target_slider = QSlider(Qt.Orientation.Horizontal)
        self.target_slider.setRange(-500, 500)
        self.target_slider.setValue(0)
        self.target_slider.valueChanged.connect(self._sync_spin_from_slider)
        self.target_slider.sliderReleased.connect(self._send_target)
        ctrl_lay.addWidget(self.target_slider)

        # 快捷阶跃胶囊按钮行
        quick_row = QHBoxLayout()
        quick_row.setSpacing(5)
        quick_row.addWidget(QLabel("快捷阶跃:"))
        for label, val in (
            ("清零", 0.0),
            ("+5", 5.0),
            ("-5", -5.0),
            ("+15", 15.0),
            ("-15", -15.0),
            ("+0.25圈", 0.25),
            ("+1圈", 1.0),
        ):
            btn = QPushButton(label)
            btn.setObjectName("pillBtn")
            btn.clicked.connect(lambda _=False, v=val: self._quick_step(v))
            quick_row.addWidget(btn)
        ctrl_lay.addLayout(quick_row)

        # 阻抗前馈 + 常用工程动作
        aux_row = QHBoxLayout()
        aux_row.setSpacing(6)
        aux_row.addWidget(QLabel("前馈 Iq_ff:"))
        self.iq_ff_spin = QDoubleSpinBox()
        self.iq_ff_spin.setRange(-20.0, 20.0)
        self.iq_ff_spin.setDecimals(3)
        self.iq_ff_spin.setSingleStep(0.1)
        self.iq_ff_spin.setMaximumWidth(84)
        aux_row.addWidget(self.iq_ff_spin)

        self.btn_set_zero = QPushButton("设为零点")
        self.btn_set_zero.clicked.connect(self._on_set_zero)
        aux_row.addWidget(self.btn_set_zero)

        self.btn_save_flash = QPushButton("保存 Flash")
        self.btn_save_flash.setObjectName("warnBtn")
        self.btn_save_flash.clicked.connect(self._on_save_flash)
        aux_row.addWidget(self.btn_save_flash)

        self.btn_export_report = QPushButton("导出验收 HTML")
        self.btn_export_report.setObjectName("primaryBtn")
        self.btn_export_report.clicked.connect(lambda _=False: self.exportReportRequested.emit())
        aux_row.addWidget(self.btn_export_report)
        ctrl_lay.addLayout(aux_row)

        top_left.addWidget(ctrl_box, 1)
        left_col.addLayout(top_left, 4)

        # 左下：实时闭环信号 & 扫频激励发生器
        sig_box = QGroupBox("实时闭环信号 && 扫频激励发生器（搭配示波器 FFT / Bode 快速定位带宽与机械谐振）")
        sg_lay = QVBoxLayout(sig_box)
        sg_lay.setSpacing(8)
        sg_r1 = QHBoxLayout()
        sg_r1.addWidget(QLabel("激励波形:"))
        self.sig_wave_combo = QComboBox()
        for code, label in SIGNAL_WAVEFORMS:
            self.sig_wave_combo.addItem(label, code)
        sg_r1.addWidget(self.sig_wave_combo, 1)

        sg_r1.addWidget(QLabel("幅值:"))
        self.sig_amp_spin = QDoubleSpinBox()
        self.sig_amp_spin.setRange(0.0, 100.0)
        self.sig_amp_spin.setDecimals(2)
        self.sig_amp_spin.setValue(8.0)
        sg_r1.addWidget(self.sig_amp_spin)

        sg_r1.addWidget(QLabel("偏置:"))
        self.sig_off_spin = QDoubleSpinBox()
        self.sig_off_spin.setRange(-100.0, 100.0)
        self.sig_off_spin.setDecimals(2)
        self.sig_off_spin.setValue(0.0)
        sg_r1.addWidget(self.sig_off_spin)
        sg_lay.addLayout(sg_r1)

        sg_r2 = QHBoxLayout()
        sg_r2.addWidget(QLabel("起始频率 (Hz):"))
        self.sig_f0_spin = QDoubleSpinBox()
        self.sig_f0_spin.setRange(0.05, 50.0)
        self.sig_f0_spin.setDecimals(2)
        self.sig_f0_spin.setValue(1.0)
        sg_r2.addWidget(self.sig_f0_spin)

        sg_r2.addWidget(QLabel("扫频终止 (Hz):"))
        self.sig_f1_spin = QDoubleSpinBox()
        self.sig_f1_spin.setRange(0.1, 100.0)
        self.sig_f1_spin.setDecimals(1)
        self.sig_f1_spin.setValue(20.0)
        sg_r2.addWidget(self.sig_f1_spin)

        self.btn_sig_run = QPushButton("▶ 启动激励")
        self.btn_sig_run.setObjectName("primaryBtn")
        self.btn_sig_run.setCheckable(True)
        self.btn_sig_run.setMinimumWidth(116)
        self.btn_sig_run.toggled.connect(self._toggle_signal_generator)
        sg_r2.addWidget(self.btn_sig_run)
        sg_lay.addLayout(sg_r2)

        self.lbl_sig_status = QLabel("● 激励器待机 — 选择速度/电流/位置闭环后点击启动，按 Esc 急停将立即中止。")
        self.lbl_sig_status.setFixedHeight(30)
        self.lbl_sig_status.setStyleSheet(
            "background-color: #080E1B; border: 1px solid #1C2B45; border-radius: 6px; "
            "padding: 4px 10px; color: #8BA4C4; font-size: 11.5px;"
        )
        sg_lay.addWidget(self.lbl_sig_status)
        left_col.addWidget(sig_box, 0)

        # 双轴 0x14 SYNC 同步齐发控制台（连接 WG Dual FOC R5 或多轴总线时自动呈现）
        self.dual_sync_box = QGroupBox("双轴同步齐发 (0x14 SYNC · 单边沿 PC9 ARM 齐发轴 A=0x01 & 轴 B=0x02)")
        ds_lay = QVBoxLayout(self.dual_sync_box)
        ds_lay.setSpacing(6)
        ds_row = QHBoxLayout()
        ds_row.setSpacing(6)

        ds_row.addWidget(QLabel("模式:"))
        self.sync_mode_combo = QComboBox()
        for code, lbl in (
            (KPCD_STATE_SPEED, "速度 (rad/s)"),
            (KPCD_STATE_CURRENT, "电流 Iq (A)"),
            (KPCD_STATE_POSITION, "位置 (rad)"),
            (KPCD_STATE_TP_PROFILE, "规划位置 (rad)"),
        ):
            self.sync_mode_combo.addItem(lbl, code)
        self.sync_mode_combo.setMaximumWidth(122)
        ds_row.addWidget(self.sync_mode_combo)

        ds_row.addWidget(QLabel("轴 A:"))
        self.sync_target_a_spin = QDoubleSpinBox()
        self.sync_target_a_spin.setRange(-200.0, 200.0)
        self.sync_target_a_spin.setDecimals(2)
        self.sync_target_a_spin.setValue(15.0)
        self.sync_target_a_spin.setMaximumWidth(78)
        ds_row.addWidget(self.sync_target_a_spin)

        ds_row.addWidget(QLabel("轴 B:"))
        self.sync_target_b_spin = QDoubleSpinBox()
        self.sync_target_b_spin.setRange(-200.0, 200.0)
        self.sync_target_b_spin.setDecimals(2)
        self.sync_target_b_spin.setValue(-15.0)
        self.sync_target_b_spin.setMaximumWidth(78)
        ds_row.addWidget(self.sync_target_b_spin)

        self.btn_dual_sync_exec = QPushButton("⚡ 预装并 0xFF 齐发")
        self.btn_dual_sync_exec.setObjectName("successBtn")
        self.btn_dual_sync_exec.setToolTip(
            "向 0x01 / 0x02 分别发送 0x14 ARM_TARGET 预装目标，随后以 0xFF 广播 EXEC_SYNC 单边沿同步武装两轴"
        )
        self.btn_dual_sync_exec.clicked.connect(lambda _=False: self.execute_dual_sync())
        ds_row.addWidget(self.btn_dual_sync_exec, 1)

        self.btn_dual_sync_stop = QPushButton("⏹ 双轴急停")
        self.btn_dual_sync_stop.setObjectName("warnBtn")
        self.btn_dual_sync_stop.clicked.connect(self.stop_dual_sync)
        ds_row.addWidget(self.btn_dual_sync_stop)
        ds_lay.addLayout(ds_row)

        self.lbl_dual_sync_status = QLabel(
            "● 双轴 SYNC 就绪 — R5 要求双轴均已完成 1024 帧零偏后，方可用单次 PC9 ARM 边沿同时武装。"
        )
        self.lbl_dual_sync_status.setStyleSheet(
            "background-color: #080E1B; border: 1px solid #1C2B45; border-radius: 6px; "
            "padding: 4px 10px; color: #7DD3FC; font-size: 11px;"
        )
        ds_lay.addWidget(self.lbl_dual_sync_status)
        self.dual_sync_box.setVisible(False)
        left_col.addWidget(self.dual_sync_box, 0)

        body.addLayout(left_col, 11)

        # === 右侧安全监控、DRV8323RS 位级芯片灯阵 / R5 联锁诊断与故障注入 ===
        self._fault_box = QGroupBox("安全状态监控与 DRV8323RS 位级故障诊断")
        fault_lay = QVBoxLayout(self._fault_box)
        fault_lay.setSpacing(8)

        self.lbl_fault_banner = QLabel("● 系统就绪 — 无活动故障")
        self.lbl_fault_banner.setStyleSheet(
            "background-color: rgba(16, 185, 129, 0.16); color: #6EE7B7; "
            "border: 1px solid #10B981; border-left: 4px solid #34D399; "
            "padding: 7px 10px; border-radius: 7px; font-weight: 700;"
        )
        fault_lay.addWidget(self.lbl_fault_banner)

        # TI DRV8323RS 12 颗核心位级芯片指示灯矩阵（CDFOC v4.3.1 显示）
        self.drv_bit_matrix = Drv8323BitMatrix()
        fault_lay.addWidget(self.drv_bit_matrix)

        # WG Dual FOC R5 (0x0500) 板级安全联锁状态栏（连接 R5 时自动替换 DRV8323 灯阵）
        self.lbl_r5_interlock = QLabel("● R5 安全联锁：待机（等待 0x13 诊断快照）")
        self.lbl_r5_interlock.setWordWrap(True)
        self.lbl_r5_interlock.setStyleSheet(
            "background-color: rgba(14, 165, 233, 0.14); color: #BAE6FD; "
            "border: 1px solid rgba(56, 189, 248, 0.45); border-radius: 7px; "
            "padding: 8px 10px; font-size: 11.5px; font-weight: 700;"
        )
        self.lbl_r5_interlock.setVisible(False)
        fault_lay.addWidget(self.lbl_r5_interlock)

        self.fault_detail = QTextEdit()
        self.fault_detail.setReadOnly(True)
        self.fault_detail.setPlaceholderText("发生保护停机或执行硬件状态字解码时，此处显示逐位中文排障指引...")
        fault_lay.addWidget(self.fault_detail, 1)

        # DRV8323RS / R5 状态字解码条 + 清除故障
        drv_row = QHBoxLayout()
        drv_row.setSpacing(6)
        self.lbl_drv_r0 = QLabel("0x00:")
        drv_row.addWidget(self.lbl_drv_r0)
        self.drv_r0_edit = QLineEdit("0x0601")
        self.drv_r0_edit.setMaximumWidth(74)
        drv_row.addWidget(self.drv_r0_edit)
        self.lbl_drv_r1 = QLabel("0x01:")
        drv_row.addWidget(self.lbl_drv_r1)
        self.drv_r1_edit = QLineEdit("0x0040")
        self.drv_r1_edit.setMaximumWidth(74)
        drv_row.addWidget(self.drv_r1_edit)
        btn_drv_dec = QPushButton("位级解码")
        btn_drv_dec.setObjectName("primaryBtn")
        btn_drv_dec.clicked.connect(self.decode_drv8323_inputs)
        drv_row.addWidget(btn_drv_dec)

        self.btn_clear_fault = QPushButton("清除锁存故障")
        self.btn_clear_fault.clicked.connect(self._on_clear_fault)
        drv_row.addWidget(self.btn_clear_fault)
        fault_lay.addLayout(drv_row)

        # 离线仿真专属故障注入区（演示 64 帧故障黑匣子自动捕获回放）
        self.sim_inject_box = QGroupBox("虚拟仿真实验室：一键故障注入（触发 64 帧黑匣子）")
        sim_lay = QHBoxLayout(self.sim_inject_box)
        sim_lay.setSpacing(6)
        btn_inj_drv = QPushButton("注入驱动保护故障")
        btn_inj_drv.setObjectName("warnBtn")
        btn_inj_drv.clicked.connect(lambda: self._inject_sim_fault(1 << 11, "硬件栅驱/联锁保护故障"))
        btn_inj_ocp = QPushButton("注入瞬时过流 OCP")
        btn_inj_ocp.setObjectName("warnBtn")
        btn_inj_ocp.clicked.connect(lambda: self._inject_sim_fault(1 << 0, "瞬时快速过流"))
        btn_inj_ovp = QPushButton("注入过压 OVP")
        btn_inj_ovp.clicked.connect(lambda: self._inject_sim_fault(1 << 2, "母线过压保护"))
        sim_lay.addWidget(btn_inj_drv)
        sim_lay.addWidget(btn_inj_ocp)
        sim_lay.addWidget(btn_inj_ovp)
        fault_lay.addWidget(self.sim_inject_box)

        body.addWidget(self._fault_box, 8)
        root.addLayout(body, 1)
        self._on_mode_ui_changed()

    def _is_r5_board(self) -> bool:
        cap = self.session.capability
        return cap is not None and cap.is_wg_dual_r5

    def _on_capability(self, cap: DeviceCapability | None) -> None:
        is_r5 = cap is not None and cap.is_wg_dual_r5
        show_dual_sync = (cap is not None and (cap.is_wg_dual_r5 or cap.axis_count >= 2)) or (
            len(self.session.discovered_devices) >= 2
        )
        self._last_diag_drv = (-1, -1)
        self.drv_bit_matrix.setVisible(not is_r5)
        self.lbl_r5_interlock.setVisible(is_r5)
        self.dual_sync_box.setVisible(show_dual_sync)
        if is_r5:
            self._fault_box.setTitle("安全状态监控与 WG Dual FOC R5 板级联锁诊断")
            self.lbl_drv_r0.setText("错误码:")
            self.lbl_drv_r1.setText("联锁位:")
            self.drv_r0_edit.setText("0x0000")
            self.drv_r1_edit.setText("0x000D")
        else:
            self._fault_box.setTitle("安全状态监控与 DRV8323RS 位级故障诊断")
            self.lbl_drv_r0.setText("0x00:")
            self.lbl_drv_r1.setText("0x01:")
            self.drv_r0_edit.setText("0x0601")
            self.drv_r1_edit.setText("0x0040")

    def _on_conn_changed(self, connected: bool, info: str) -> None:
        self.sim_inject_box.setVisible(self.session.is_simulated)
        if not connected:
            self._on_capability(None)
            self.dual_sync_box.setVisible(False)
            self.v_state.setText("未连接")
            self.s_state.setText("")
            self.rotor_compass.update_state(
                elec_angle_deg=0.0,
                speed_rpm=0.0,
                id_a=0.0,
                iq_a=0.0,
                power_w=0.0,
                state_text="离线待机",
                connected=False,
            )
        else:
            if len(self.session.discovered_devices) >= 2:
                self.dual_sync_box.setVisible(True)
            self.s_state.setText(info[:34])

    def _on_mode_ui_changed(self) -> None:
        code = int(self.mode_combo.currentData() or 0)
        if code == KPCD_STATE_OPENLOOP_V:
            self.lbl_target.setText("目标 q 轴电压 Vq (V):")
            self.target_spin.setRange(-24.0, 24.0)
            self.target_spin.setSingleStep(0.5)
        elif code == KPCD_STATE_CURRENT:
            self.lbl_target.setText("目标转矩电流 Iq (A):")
            self.target_spin.setRange(-20.0, 20.0)
            self.target_spin.setSingleStep(0.2)
        elif code == KPCD_STATE_SPEED:
            self.lbl_target.setText("目标转速 (rad/s):")
            self.target_spin.setRange(-200.0, 200.0)
            self.target_spin.setSingleStep(1.0)
        elif code in (KPCD_STATE_POSITION, KPCD_STATE_TP_PROFILE, KPCD_STATE_IMPEDANCE):
            self.lbl_target.setText("目标多圈位置 (rev):")
            self.target_spin.setRange(-500.0, 500.0)
            self.target_spin.setSingleStep(0.25)
        else:
            self.lbl_target.setText("目标值 (当前悬空):")

    def _sync_slider_from_spin(self, val: float) -> None:
        self.target_slider.blockSignals(True)
        self.target_slider.setValue(max(-500, min(500, int(round(val * 10.0)))))
        self.target_slider.blockSignals(False)

    def _sync_spin_from_slider(self, sval: int) -> None:
        self.target_spin.blockSignals(True)
        self.target_spin.setValue(sval / 10.0)
        self.target_spin.blockSignals(False)

    def _quick_step(self, val: float) -> None:
        self.target_spin.setValue(val)
        self._send_target()

    def _apply_mode(self) -> None:
        if not self.session.is_connected or self.session.client is None:
            return
        code = int(self.mode_combo.currentData() or 0)
        try:
            self.session.client.write_register("state", code)
            self.session.statusMessage.emit(f"已切换模式 -> {KPCD_STATE_LABELS.get(code, code)}")
        except Exception as exc:
            self.session.errorOccurred.emit(f"模式切换失败: {exc}")

    def _set_idle(self) -> None:
        self.stop_signal_generator()
        self.mode_combo.setCurrentIndex(0)
        self._apply_mode()

    def execute_dual_sync(
        self,
        *,
        mode_code: int | None = None,
        target_a: float | None = None,
        target_b: float | None = None,
        mac_a: int = 0x01,
        mac_b: int = 0x02,
    ) -> bool:
        """经端口 0x14 向轴 A/B 预装目标并以 0xFF 广播单边沿 PC9 ARM 同步齐发双轴。"""
        if not self.session.is_connected or self.session.client is None:
            self.session.errorOccurred.emit("请先连接 WG Dual FOC R5 或多轴总线。")
            return False
        client = self.session.client
        code = int(self.sync_mode_combo.currentData() or KPCD_STATE_SPEED) if mode_code is None else int(mode_code)
        ta = float(self.sync_target_a_spin.value()) if target_a is None else float(target_a)
        tb = float(self.sync_target_b_spin.value()) if target_b is None else float(target_b)
        self._sync_seq = (self._sync_seq + 1) & 0xFFFF
        try:
            with self.session.suspend_polling():
                ok_a = client.sync_arm_target(code, ta, mac=mac_a)
                ok_b = client.sync_arm_target(code, tb, mac=mac_b)
                if not (ok_a and ok_b):
                    raise RuntimeError("节点拒绝 SYNC 预装")
                client.sync_exec(seq=self._sync_seq, broadcast=True)
            msg = (
                f"✅ [0x14 SYNC #{self._sync_seq}] 已向 0x{mac_a:02X}({ta:+.2f}) & "
                f"0x{mac_b:02X}({tb:+.2f}) 广播单边沿同步齐发 (mode={code})"
            )
            self.lbl_dual_sync_status.setText(msg)
            self.session.statusMessage.emit(msg)
            return True
        except Exception as exc:
            err_msg = f"❌ 双轴 SYNC 齐发失败: {exc}"
            self.lbl_dual_sync_status.setText(err_msg)
            self.session.errorOccurred.emit(err_msg)
            return False

    def stop_dual_sync(self, *, mac_a: int = 0x01, mac_b: int = 0x02) -> None:
        """撤销 0x14 SYNC 预装并立即将双轴切回 IDLE 停机态。"""
        self.stop_signal_generator()
        if not self.session.is_connected or self.session.client is None:
            return
        client = self.session.client
        try:
            with self.session.suspend_polling():
                client.sync_disarm(broadcast=True)
                client.write_register("state", 0, mac=mac_a)
                client.write_register("state", 0, mac=mac_b)
            self.lbl_dual_sync_status.setText("⏹ 已广播撤销 SYNC 预装并将 0x01 / 0x02 双轴安全切回 IDLE。")
            self.session.statusMessage.emit("双轴已安全急停回 IDLE")
        except Exception as exc:
            self.session.errorOccurred.emit(f"双轴急停异常: {exc}")

    def _toggle_signal_generator(self, enabled: bool) -> None:
        if enabled:
            if not self.session.is_connected:
                self.btn_sig_run.blockSignals(True)
                self.btn_sig_run.setChecked(False)
                self.btn_sig_run.blockSignals(False)
                self.session.errorOccurred.emit("请先连接驱动板或虚拟仿真后端再启动实时激励。")
                return
            code = int(self.mode_combo.currentData() or 0)
            if code == 0:
                self.mode_combo.setCurrentIndex(3)
                self._apply_mode()
            self._sig_t0 = time.monotonic()
            self._sig_timer.start()
            self.btn_sig_run.setText("⏹ 停止激励")
            self.btn_sig_run.setObjectName("warnBtn")
        else:
            self._sig_timer.stop()
            self.btn_sig_run.setText("▶ 启动激励")
            self.btn_sig_run.setObjectName("primaryBtn")
            self.lbl_sig_status.setText("激励器已停止。")
        self.btn_sig_run.style().unpolish(self.btn_sig_run)
        self.btn_sig_run.style().polish(self.btn_sig_run)

    def stop_signal_generator(self) -> None:
        if self._sig_timer.isActive() or self.btn_sig_run.isChecked():
            self.btn_sig_run.setChecked(False)

    def _on_siggen_tick(self) -> None:
        if not self.session.is_connected or self.session.client is None:
            self.stop_signal_generator()
            return
        cfg = SignalGenConfig(
            waveform=str(self.sig_wave_combo.currentData() or "sine"),
            amplitude=self.sig_amp_spin.value(),
            offset=self.sig_off_spin.value(),
            freq_hz=self.sig_f0_spin.value(),
            chirp_end_hz=self.sig_f1_spin.value(),
            chirp_duration_s=6.0,
            clamp_abs=abs(self.target_spin.maximum()),
        )
        val, inst_f = eval_signal_sample(cfg, time.monotonic() - self._sig_t0)
        self.target_spin.blockSignals(True)
        self.target_spin.setValue(val)
        self.target_spin.blockSignals(False)
        self._send_target_value(val, silent=True)
        self.lbl_sig_status.setText(f"● 实时激励中：{cfg.waveform}  |  f = {inst_f:.2f} Hz  |  给定 = {val:+.3f}")

    def decode_drv8323_inputs(self) -> None:
        """解码输入框中的硬件驱动状态字（CDFOC v4 走 DRV8323RS SPI 0x00/0x01，R5 走板级联锁解码）。"""
        try:
            r0 = int(self.drv_r0_edit.text().strip() or "0", 0)
            r1 = int(self.drv_r1_edit.text().strip() or "0", 0)
        except ValueError as exc:
            self.session.errorOccurred.emit(f"状态字十六进制格式无效: {exc}")
            return
        if self._is_r5_board():
            r5_diag = decode_wg_r5_board_status(r0, r1)
            self._apply_r5_interlock_banner(r5_diag)
            self.fault_detail.setPlainText(r5_diag.format_report_zh())
            self.session.statusMessage.emit(
                f"已完成 WG Dual R5 板级状态字解码 (err={r5_diag.err_code}, status=0x{r5_diag.status_mask:04X})"
            )
            return
        self.drv_bit_matrix.update_regs(r0, r1)
        diag = decode_drv8323_status(r0, r1)
        self.fault_detail.setPlainText(diag.format_report_zh())
        self.session.statusMessage.emit(f"已完成 DRV8323RS 故障寄存器解码 (0x00=0x{r0 & 0x7FF:03X}, 0x01=0x{r1 & 0x7FF:03X})")

    def _apply_r5_interlock_banner(self, r5_diag: WgR5BoardDiagnosis) -> None:
        """刷新 WG Dual FOC R5 板级安全联锁状态徽章栏。"""
        tags = [
            f"零偏:{'已校准' if r5_diag.calibrated else '待校准'}",
            f"功率级:{'运行中' if r5_diag.running else '停机'}",
            f"NTC:{'正常' if r5_diag.ntc_ok else '异常'}",
            f"母线:{'正常' if r5_diag.bus_ok else '异常'}",
        ]
        if r5_diag.can_locked:
            tags.append("CAN2:ES0003锁死")
        if r5_diag.has_fault:
            self.lbl_r5_interlock.setText(f"🔥 R5 联锁异常 [{r5_diag.err_symbol}] · {' | '.join(tags)}")
            self.lbl_r5_interlock.setStyleSheet(
                "background-color: rgba(239, 68, 68, 0.20); color: #FCA5A5; "
                "border: 1px solid #EF4444; border-radius: 7px; padding: 8px 10px; font-size: 11.5px; font-weight: 700;"
            )
        elif r5_diag.is_ready_to_arm:
            self.lbl_r5_interlock.setText(f"● R5 联锁就绪 (OK) · {' | '.join(tags)}")
            self.lbl_r5_interlock.setStyleSheet(
                "background-color: rgba(16, 185, 129, 0.16); color: #6EE7B7; "
                "border: 1px solid #10B981; border-radius: 7px; padding: 8px 10px; font-size: 11.5px; font-weight: 700;"
            )
        else:
            self.lbl_r5_interlock.setText(f"▲ R5 待就绪 (OK) · {' | '.join(tags)}")
            self.lbl_r5_interlock.setStyleSheet(
                "background-color: rgba(245, 158, 11, 0.16); color: #FDE68A; "
                "border: 1px solid #F59E0B; border-radius: 7px; padding: 8px 10px; font-size: 11.5px; font-weight: 700;"
            )

    def _send_target(self) -> None:
        self._send_target_value(self.target_spin.value(), silent=False)

    def _send_target_value(self, val: float, *, silent: bool = False) -> None:
        if not self.session.is_connected or self.session.client is None:
            return
        client = self.session.client
        code = int(self.mode_combo.currentData() or 0)
        try:
            if code == KPCD_STATE_OPENLOOP_V:
                vbus = self._last_tel.vbus_v if (self._last_tel and self._last_tel.vbus_v > 1.0) else 24.0
                vq_cnt = int(round((val / vbus) * 32768.0))
                client.write_register("tgt_vq", max(-32768, min(32767, vq_cnt)), no_reply=silent)
            elif code == KPCD_STATE_CURRENT:
                iq_cnt = int(round(val / client.cur_scale))
                client.write_register("tgt_iq", max(-32768, min(32767, iq_cnt)), no_reply=silent)
            elif code == KPCD_STATE_SPEED:
                client.write_register("tgt_speed", int(round(val * RAD_TO_COUNTS)), no_reply=silent)
            elif code == KPCD_STATE_POSITION:
                client.write_register("tgt_pos", int(round(val * COUNTS_PER_REV)), no_reply=silent)
            elif code == KPCD_STATE_TP_PROFILE:
                client.write_register("tp_pos", int(round(val * COUNTS_PER_REV)), no_reply=silent)
            elif code == KPCD_STATE_IMPEDANCE:
                client.write_register("tgt_pos", int(round(val * COUNTS_PER_REV)), no_reply=silent)
                ff_cnt = int(round(self.iq_ff_spin.value() / client.cur_scale))
                client.write_register("tgt_iq_ff", max(-32768, min(32767, ff_cnt)), no_reply=silent)
            if not silent:
                self.session.statusMessage.emit(f"已下发目标值: {val:.3f}")
        except Exception as exc:
            if not silent:
                self.session.errorOccurred.emit(f"目标值下发失败: {exc}")

    def _on_set_zero(self) -> None:
        if self.session.client is None:
            return
        try:
            self.session.client.set_zero_position()
            self.session.statusMessage.emit("已将当前机械角度设为输出轴零点")
        except Exception as exc:
            self.session.errorOccurred.emit(f"设零失败: {exc}")

    def _on_save_flash(self) -> None:
        if self.session.client is None:
            return
        try:
            self.session.client.save_conf()
            self.session.statusMessage.emit("已发送保存指令 (save_conf=1)，参数与查找表写入 A/B 乒乓 Flash")
        except Exception as exc:
            self.session.errorOccurred.emit(f"保存 Flash 失败: {exc}")

    def _on_clear_fault(self) -> None:
        if self.session.client is None:
            return
        try:
            self.session.client.clear_fault()
            self.drv_bit_matrix.update_regs(0, 0)
            self.session.statusMessage.emit("已发送清除锁存故障指令 (error_flag=0)")
        except Exception as exc:
            self.session.errorOccurred.emit(f"清除故障失败: {exc}")

    def _inject_sim_fault(self, mask: int, label: str) -> None:
        if self.session.virtual_sim is None:
            return
        self.session.virtual_sim.inject_fault(mask)
        self.session.statusMessage.emit(f"已向虚拟驱动板注入故障 [{label}]，64 帧黑匣子将自动捕获！")

    def on_telemetry(self, tel: TelemetrySnapshot) -> None:
        self._last_tel = tel
        self.v_vbus.setText(f"{tel.vbus_v:.2f} V")
        self.s_vbus.setText(f"Ibus {tel.ibus_a:+.2f} A")
        self.card_vbus.push_sample(tel.vbus_v)

        self.v_curr.setText(f"{tel.iq_a:+.2f} A")
        self.s_curr.setText(f"Id {tel.id_a:+.2f} A · θe {tel.elec_angle_deg:.0f}°")
        self.card_curr.push_sample(tel.iq_a)

        self.v_spd.setText(f"{tel.speed_rpm:+.1f} RPM")
        self.s_spd.setText(f"{tel.speed_rad_s:+.2f} rad/s")
        self.card_spd.push_sample(tel.speed_rpm)

        self.v_pos.setText(f"{tel.pos_rev:+.4f} rev")
        self.s_pos.setText(f"单圈 {tel.enc_single_deg:.1f}° · TP {tel.tp_state}")
        self.card_pos.push_sample(tel.pos_rev)

        self.v_temp.setText(f"{tel.temp_motor_c:.1f} °C")
        self.s_temp.setText("高温软降额告警！" if (tel.warn_flag & 0x80) else "绕组温度正常")
        self.card_temp.push_sample(tel.temp_motor_c)

        st_label = KPCD_STATE_LABELS.get(tel.state, f"STATE={tel.state}")
        parts = st_label.split(" ")
        short_state = f"{parts[0].rstrip(':')} {parts[1]}" if len(parts) >= 2 else st_label
        self.v_state.setText(short_state)

        self.rotor_compass.update_state(
            elec_angle_deg=tel.elec_angle_deg,
            speed_rpm=tel.speed_rpm,
            id_a=tel.id_a,
            iq_a=tel.iq_a,
            power_w=abs(tel.vbus_v * tel.ibus_a),
            state_text=short_state,
            connected=True,
        )

        errors, warns = decode_kpcd_status_flags(tel.error_flag, tel.error_flag2, tel.warn_flag)
        if errors:
            self._had_active_fault = True
            self.lbl_fault_banner.setText(f"⚠ 保护触发：{'; '.join(errors)}")
            self.lbl_fault_banner.setStyleSheet(
                "background-color: rgba(239, 68, 68, 0.20); color: #FCA5A5; "
                "border: 1px solid #EF4444; border-left: 4px solid #F87171; "
                "padding: 7px 10px; border-radius: 7px; font-weight: 700;"
            )
            self.fault_detail.setPlainText(
                f"error_flag=0x{tel.error_flag:02X}, error_flag2=0x{tel.error_flag2:02X}, warn_flag=0x{tel.warn_flag:02X}\n"
                + "\n".join(f"• {e}" for e in errors)
                + "\n\n建议：请切换至左侧【故障黑匣子】查看事故前后 64 帧录波，或用下方 DRV8323RS 解码器定位桥臂。"
            )
        elif warns:
            self.lbl_fault_banner.setText(f"▲ 系统预警：{'; '.join(warns)}")
            self.lbl_fault_banner.setStyleSheet(
                "background-color: rgba(245, 158, 11, 0.18); color: #FDE68A; "
                "border: 1px solid #F59E0B; border-left: 4px solid #FBBF24; "
                "padding: 7px 10px; border-radius: 7px; font-weight: 700;"
            )
        else:
            self.lbl_fault_banner.setText("● 系统正常 — 无锁存故障")
            self.lbl_fault_banner.setStyleSheet(
                "background-color: rgba(16, 185, 129, 0.16); color: #6EE7B7; "
                "border: 1px solid #10B981; border-left: 4px solid #34D399; "
                "padding: 7px 10px; border-radius: 7px; font-weight: 700;"
            )
            if self._had_active_fault:
                self._had_active_fault = False
                self.fault_detail.clear()

    def on_diag(self, diag: DiagSnapshot) -> None:
        """响应 WG-CDNP v2 端口 0x13 硬件诊断快照：自动区分 DRV8323RS 灯阵与 R5 联锁状态并刷新 ISR 耗时。"""
        derate_pct = int(round(diag.thermal_derate * 100.0))
        bb_tag = f"BB 冻结({diag.bb_valid_frames}帧)" if diag.bb_state == 2 else f"BB {diag.bb_valid_frames}帧"
        self.s_state.setText(f"ISR {diag.isr_avg_us}/{diag.isr_max_us}μs · {bb_tag} · 降额 {derate_pct}%")

        hw_rev = self.session.capability.hw_rev if self.session.capability is not None else None
        drv_pair = (diag.drv8323_reg0, diag.drv8323_reg1)
        if drv_pair != self._last_diag_drv:
            self._last_diag_drv = drv_pair
            parsed = decode_hw_driver_status(hw_rev, diag.drv8323_reg0, diag.drv8323_reg1)
            if isinstance(parsed, WgR5BoardDiagnosis):
                self.drv_r0_edit.setText(f"0x{diag.drv8323_reg0:04X}")
                self.drv_r1_edit.setText(f"0x{diag.drv8323_reg1:04X}")
                self._apply_r5_interlock_banner(parsed)
                self.fault_detail.setPlainText(
                    f"[WG-CDNP 0x13 WG Dual FOC R5 实时板级联锁快照]\n{parsed.format_report_zh()}"
                )
            elif diag.drv8323_reg0 or diag.drv8323_reg1:
                self.drv_r0_edit.setText(f"0x{diag.drv8323_reg0:04X}")
                self.drv_r1_edit.setText(f"0x{diag.drv8323_reg1:04X}")
                self.drv_bit_matrix.update_regs(diag.drv8323_reg0, diag.drv8323_reg1)
                self.fault_detail.setPlainText(
                    f"[WG-CDNP 0x13 硬件实时回传 DRV8323RS SPI 状态字]\n{parsed.format_report_zh()}"
                )
            elif diag.latched_faults == 0:
                self.drv_bit_matrix.update_regs(0, 0)
