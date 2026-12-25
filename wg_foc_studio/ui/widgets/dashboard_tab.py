"""总控仪表盘页签：实时 KPI 大卡片、7 模式切换、快捷阶跃给定与中文故障诊断。"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFrame,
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
    TelemetrySnapshot,
    decode_drv8323_status,
    decode_kpcd_status_flags,
)
from wg_foc_studio.ui.session_controller import StudioSession


def _make_kpi_card(title: str, init_val: str = "--", accent: str = "#38BDF8") -> tuple[QFrame, QLabel, QLabel]:
    card = QFrame()
    card.setObjectName("kpiCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(12, 8, 12, 8)
    lay.setSpacing(2)
    lbl_t = QLabel(title)
    lbl_t.setObjectName("kpiTitle")
    lbl_v = QLabel(init_val)
    lbl_v.setObjectName("kpiValue")
    lbl_v.setStyleSheet(f"color: {accent}; font-size: 20px; font-weight: 700;")
    lbl_sub = QLabel("")
    lbl_sub.setStyleSheet("color: #94A3B8; font-size: 11px;")
    lay.addWidget(lbl_t)
    lay.addWidget(lbl_v)
    lay.addWidget(lbl_sub)
    return card, lbl_v, lbl_sub


class DashboardTab(QWidget):
    """面向现场操作与研发激励验证的主控仪表盘（含实时扫频激励与 DRV8323RS 位级诊断）。"""

    exportReportRequested = Signal()

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._last_tel: TelemetrySnapshot | None = None
        self._had_active_fault = False
        self._sig_t0 = 0.0
        self._sig_timer = QTimer(self)
        self._sig_timer.setInterval(25)  # 40 Hz 平滑闭环激励下发
        self._sig_timer.timeout.connect(self._on_siggen_tick)

        self._build_ui()
        self.session.telemetryUpdated.connect(self.on_telemetry)
        self.session.connectedChanged.connect(self._on_conn_changed)
        self.session.emergencyStopTriggered.connect(self.stop_signal_generator)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        # ---- 1. 顶部 6 个实时 KPI 卡片 ----
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(10)
        c1, self.v_vbus, self.s_vbus = _make_kpi_card("母线电压 (Vbus)", "-- V", "#38BDF8")
        c2, self.v_curr, self.s_curr = _make_kpi_card("q / d 轴电流 (Iq / Id)", "-- A", "#22C55E")
        c3, self.v_spd, self.s_spd = _make_kpi_card("实时转速 (Speed)", "-- RPM", "#F59E0B")
        c4, self.v_pos, self.s_pos = _make_kpi_card("多圈机械位置 (Pos)", "-- rev", "#A855F7")
        c5, self.v_temp, self.s_temp = _make_kpi_card("电机温度 (NTC)", "-- °C", "#FB923C")
        c6, self.v_state, self.s_state = _make_kpi_card("运行状态 (State)", "未连接", "#E2E8F0")
        for idx, card in enumerate((c1, c2, c3, c4, c5, c6)):
            kpi_grid.addWidget(card, 0, idx)
        root.addLayout(kpi_grid)

        # ---- 2. 主体两栏：左侧运动指令控制 + 右侧故障安全诊断 ----
        body = QHBoxLayout()
        body.setSpacing(12)

        # 左栏：模式切换与运动给定
        ctrl_box = QGroupBox("运动模式切换与目标指令下发")
        ctrl_lay = QVBoxLayout(ctrl_box)
        ctrl_lay.setSpacing(10)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("目标控制模式:"))
        self.mode_combo = QComboBox()
        for code, label in KPCD_STATE_LABELS.items():
            self.mode_combo.addItem(label, code)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_ui_changed)
        mode_row.addWidget(self.mode_combo, 1)

        self.btn_apply_mode = QPushButton("使能 / 切换模式")
        self.btn_apply_mode.setObjectName("primaryBtn")
        self.btn_apply_mode.clicked.connect(self._apply_mode)
        mode_row.addWidget(self.btn_apply_mode)

        self.btn_idle = QPushButton("悬空失能 (IDLE)")
        self.btn_idle.clicked.connect(self._set_idle)
        mode_row.addWidget(self.btn_idle)
        ctrl_lay.addLayout(mode_row)

        # 目标值输入 + 滑块
        tgt_row = QHBoxLayout()
        self.lbl_target = QLabel("目标转速 (rad/s):")
        tgt_row.addWidget(self.lbl_target)
        self.target_spin = QDoubleSpinBox()
        self.target_spin.setRange(-200.0, 200.0)
        self.target_spin.setDecimals(3)
        self.target_spin.setSingleStep(1.0)
        self.target_spin.valueChanged.connect(self._sync_slider_from_spin)
        tgt_row.addWidget(self.target_spin)

        self.btn_send_target = QPushButton("下发目标")
        self.btn_send_target.setObjectName("successBtn")
        self.btn_send_target.clicked.connect(self._send_target)
        tgt_row.addWidget(self.btn_send_target)
        ctrl_lay.addLayout(tgt_row)

        self.target_slider = QSlider(Qt.Orientation.Horizontal)
        self.target_slider.setRange(-500, 500)
        self.target_slider.setValue(0)
        self.target_slider.valueChanged.connect(self._sync_spin_from_slider)
        self.target_slider.sliderReleased.connect(self._send_target)
        ctrl_lay.addWidget(self.target_slider)

        # 快捷阶跃按钮行（面向调参测试）
        quick_row = QHBoxLayout()
        quick_row.addWidget(QLabel("快捷阶跃:"))
        for label, val in (
            ("清零 (0)", 0.0),
            ("+5", 5.0),
            ("-5", -5.0),
            ("+15", 15.0),
            ("-15", -15.0),
            ("+0.25 圈", 0.25),
            ("+1.0 圈", 1.0),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, v=val: self._quick_step(v))
            quick_row.addWidget(btn)
        ctrl_lay.addLayout(quick_row)

        # 阻抗模式前馈与常用系统动作
        aux_row = QHBoxLayout()
        aux_row.addWidget(QLabel("阻抗前馈 Iq_ff (A):"))
        self.iq_ff_spin = QDoubleSpinBox()
        self.iq_ff_spin.setRange(-20.0, 20.0)
        self.iq_ff_spin.setDecimals(3)
        self.iq_ff_spin.setSingleStep(0.1)
        aux_row.addWidget(self.iq_ff_spin)

        self.btn_set_zero = QPushButton("设为零点 (0x80)")
        self.btn_set_zero.clicked.connect(self._on_set_zero)
        aux_row.addWidget(self.btn_set_zero)

        self.btn_save_flash = QPushButton("保存至 Flash")
        self.btn_save_flash.setObjectName("warnBtn")
        self.btn_save_flash.clicked.connect(self._on_save_flash)
        aux_row.addWidget(self.btn_save_flash)

        self.btn_export_report = QPushButton("导出验收报告 HTML")
        self.btn_export_report.setObjectName("primaryBtn")
        self.btn_export_report.clicked.connect(lambda _=False: self.exportReportRequested.emit())
        aux_row.addWidget(self.btn_export_report)
        ctrl_lay.addLayout(aux_row)

        # ---- 实时闭环激励与扫频信号发生器（研发调参 & 谐振扫频利器） ----
        sig_box = QGroupBox("实时闭环信号 && 扫频激励发生器（搭配示波器 FFT 快速定位带宽与机械谐振）")
        sg_lay = QVBoxLayout(sig_box)
        sg_r1 = QHBoxLayout()
        sg_r1.addWidget(QLabel("波形:"))
        self.sig_wave_combo = QComboBox()
        for code, label in SIGNAL_WAVEFORMS:
            self.sig_wave_combo.addItem(label, code)
        sg_r1.addWidget(self.sig_wave_combo)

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
        self.btn_sig_run.toggled.connect(self._toggle_signal_generator)
        sg_r2.addWidget(self.btn_sig_run)
        sg_lay.addLayout(sg_r2)

        self.lbl_sig_status = QLabel("激励器待机（选择速度/电流/位置模式后启动，按 Esc 急停将立即中止）。")
        self.lbl_sig_status.setStyleSheet("color: #94A3B8; font-size: 11px;")
        sg_lay.addWidget(self.lbl_sig_status)

        ctrl_lay.addWidget(sig_box)
        ctrl_lay.addStretch(1)
        body.addWidget(ctrl_box, 3)

        # 右栏：实时安全监控、DRV8323RS 解码与仿真故障注入
        fault_box = QGroupBox("安全状态监控与故障诊断")
        fault_lay = QVBoxLayout(fault_box)

        self.lbl_fault_banner = QLabel("● 系统就绪 — 无活动故障")
        self.lbl_fault_banner.setStyleSheet(
            "background-color: #14532D; color: #BBF7D0; padding: 8px; border-radius: 6px; font-weight: 700;"
        )
        fault_lay.addWidget(self.lbl_fault_banner)

        self.fault_detail = QTextEdit()
        self.fault_detail.setReadOnly(True)
        self.fault_detail.setPlaceholderText("发生保护停机或执行 DRV8323RS 寄存器解码时，此处显示逐位中文排障指引...")
        fault_lay.addWidget(self.fault_detail, 1)

        flt_btn_row = QHBoxLayout()
        self.btn_clear_fault = QPushButton("清除锁存故障 (error_flag=0)")
        self.btn_clear_fault.setObjectName("primaryBtn")
        self.btn_clear_fault.clicked.connect(self._on_clear_fault)
        flt_btn_row.addWidget(self.btn_clear_fault)
        fault_lay.addLayout(flt_btn_row)

        # TI DRV8323RS 预驱 SPI 0x00 / 0x01 位级诊断条
        drv_box = QGroupBox("DRV8323RS 预驱故障寄存器解码器 (0x00 Fault1 / 0x01 VGS2)")
        drv_lay = QHBoxLayout(drv_box)
        drv_lay.addWidget(QLabel("0x00:"))
        self.drv_r0_edit = QLineEdit("0x0601")
        self.drv_r0_edit.setMaximumWidth(78)
        drv_lay.addWidget(self.drv_r0_edit)
        drv_lay.addWidget(QLabel("0x01:"))
        self.drv_r1_edit = QLineEdit("0x0040")
        self.drv_r1_edit.setMaximumWidth(78)
        drv_lay.addWidget(self.drv_r1_edit)
        btn_drv_dec = QPushButton("位级解码")
        btn_drv_dec.setObjectName("primaryBtn")
        btn_drv_dec.clicked.connect(self.decode_drv8323_inputs)
        drv_lay.addWidget(btn_drv_dec)
        fault_lay.addWidget(drv_box)

        # 离线仿真专属故障注入区（演示 64 帧故障黑匣子自动捕获回放）
        self.sim_inject_box = QGroupBox("虚拟仿真实验室：一键故障注入（自动触发 64 帧黑匣子回放）")
        sim_lay = QHBoxLayout(self.sim_inject_box)
        btn_inj_drv = QPushButton("注入 DRV8323RS nFAULT")
        btn_inj_drv.setObjectName("warnBtn")
        btn_inj_drv.clicked.connect(lambda: self._inject_sim_fault(1 << 11, "DRV8323RS 预驱故障"))
        btn_inj_ocp = QPushButton("注入瞬时过流 OCP")
        btn_inj_ocp.setObjectName("warnBtn")
        btn_inj_ocp.clicked.connect(lambda: self._inject_sim_fault(1 << 0, "瞬时快速过流"))
        btn_inj_ovp = QPushButton("注入母线过压 OVP")
        btn_inj_ovp.clicked.connect(lambda: self._inject_sim_fault(1 << 2, "母线过压保护"))
        sim_lay.addWidget(btn_inj_drv)
        sim_lay.addWidget(btn_inj_ocp)
        sim_lay.addWidget(btn_inj_ovp)
        fault_lay.addWidget(self.sim_inject_box)

        body.addWidget(fault_box, 2)
        root.addLayout(body, 1)
        self._on_mode_ui_changed()

    def _on_conn_changed(self, connected: bool, info: str) -> None:
        self.sim_inject_box.setVisible(self.session.is_simulated)
        if not connected:
            self.v_state.setText("未连接")
            self.s_state.setText("")
        else:
            self.s_state.setText(info[:36])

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
            self.lbl_target.setText("目标机械转速 (rad/s):")
            self.target_spin.setRange(-200.0, 200.0)
            self.target_spin.setSingleStep(1.0)
        elif code in (KPCD_STATE_POSITION, KPCD_STATE_TP_PROFILE, KPCD_STATE_IMPEDANCE):
            self.lbl_target.setText("目标多圈位置 (rev):")
            self.target_spin.setRange(-500.0, 500.0)
            self.target_spin.setSingleStep(0.25)
        else:
            self.lbl_target.setText("目标值 (当前为悬空模式):")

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
                # 若当前为 IDLE，自动切入速度闭环方便立即体验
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
        self.lbl_sig_status.setText(f"实时激励中：{cfg.waveform} | f={inst_f:.2f} Hz | 给定={val:+.3f}")

    def decode_drv8323_inputs(self) -> None:
        """解码输入框中的 TI DRV8323RS SPI 0x00 / 0x01 故障状态字并展示逐位中文排障指引。"""
        try:
            r0 = int(self.drv_r0_edit.text().strip() or "0", 0)
            r1 = int(self.drv_r1_edit.text().strip() or "0", 0)
        except ValueError as exc:
            self.session.errorOccurred.emit(f"DRV8323RS 寄存器十六进制格式无效: {exc}")
            return
        diag = decode_drv8323_status(r0, r1)
        self.fault_detail.setPlainText(diag.format_report_zh())
        self.session.statusMessage.emit(f"已完成 DRV8323RS 故障寄存器解码 (0x00=0x{r0 & 0x7FF:03X}, 0x01=0x{r1 & 0x7FF:03X})")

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
        self.s_vbus.setText(f"估算母线电流 Ibus: {tel.ibus_a:+.2f} A")

        self.v_curr.setText(f"{tel.iq_a:+.2f} A")
        self.s_curr.setText(f"Id: {tel.id_a:+.2f} A | 电角: {tel.elec_angle_deg:.1f}°")

        self.v_spd.setText(f"{tel.speed_rpm:+.1f} RPM")
        self.s_spd.setText(f"{tel.speed_rad_s:+.2f} rad/s")

        self.v_pos.setText(f"{tel.pos_rev:+.4f} rev")
        self.s_pos.setText(f"单圈角: {tel.enc_single_deg:.1f}° | 规划态: {tel.tp_state}")

        self.v_temp.setText(f"{tel.temp_motor_c:.1f} °C")
        self.s_temp.setText("高温软降额告警！" if (tel.warn_flag & 0x80) else "绕组温度正常")

        st_label = KPCD_STATE_LABELS.get(tel.state, f"STATE={tel.state}")
        self.v_state.setText(st_label.split(" ")[0].rstrip(":") + " " + st_label.split(" ")[1])

        errors, warns = decode_kpcd_status_flags(tel.error_flag, tel.error_flag2, tel.warn_flag)
        if errors:
            self._had_active_fault = True
            self.lbl_fault_banner.setText(f"⚠ 保护触发：{'; '.join(errors)}")
            self.lbl_fault_banner.setStyleSheet(
                "background-color: #7F1D1D; color: #FECACA; padding: 8px; border-radius: 6px; font-weight: 700;"
            )
            self.fault_detail.setPlainText(
                f"error_flag=0x{tel.error_flag:02X}, error_flag2=0x{tel.error_flag2:02X}, warn_flag=0x{tel.warn_flag:02X}\n"
                + "\n".join(f"• {e}" for e in errors)
                + "\n\n建议：请先切换至【故障黑匣子】页签查看事故前后 64 帧电流/母线录波，或用上方 DRV8323RS 解码器定位桥臂。"
            )
        elif warns:
            self.lbl_fault_banner.setText(f"▲ 系统预警：{'; '.join(warns)}")
            self.lbl_fault_banner.setStyleSheet(
                "background-color: #78350F; color: #FDE68A; padding: 8px; border-radius: 6px; font-weight: 700;"
            )
        else:
            self.lbl_fault_banner.setText("● 系统正常 — 无锁存故障")
            self.lbl_fault_banner.setStyleSheet(
                "background-color: #14532D; color: #BBF7D0; padding: 8px; border-radius: 6px; font-weight: 700;"
            )
            if self._had_active_fault:
                self._had_active_fault = False
                self.fault_detail.clear()
