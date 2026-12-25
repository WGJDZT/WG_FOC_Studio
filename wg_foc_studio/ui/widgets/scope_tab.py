"""高速双源实时示波器、测量游标、实时 FFT 频谱与阶跃响应指标分析页签。"""

from __future__ import annotations

import csv
import time
from collections import deque

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.analysis import analyze_step_response, compute_fft_spectrum
from wg_foc_studio.protocol import KPCD_STATE_SPEED, RAD_TO_COUNTS, TelemetrySnapshot
from wg_foc_studio.ui.session_controller import StudioSession
from wg_foc_studio.ui.theme import SCOPE_COLORS

VOFA_DEFAULT_NAMES = ("CH0: Id (A)", "CH1: Iq (A)", "CH2: 电角度 (rad)", "CH3: 转速 (rad/s)", "CH4", "CH5", "CH6", "CH7")
KPCD_TEL_NAMES = ("Iq (A)", "Id (A)", "转速 (rad/s)", "位置 (rev)", "母线电压 (V)", "电机温度 (°C)")


class ScopeTab(QWidget):
    """硬件加速 8 通道实时示波器 + 十字测量游标 + 实时 FFT/陷波联动 + 一键阶跃自测。"""

    applyNotchFrequencyRequested = Signal(float)

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._paused = False
        self._max_pts = 4000
        self._t0 = time.monotonic()
        self._t_buf: deque[float] = deque(maxlen=self._max_pts)
        self._ch_bufs: list[deque[float]] = [deque(maxlen=self._max_pts) for _ in range(8)]
        self._est_fs_hz = 200.0
        self._last_fft_peak_hz: float | None = None
        self._step_test_active = False

        self._build_ui()

        self._render_timer = QTimer(self)
        self._render_timer.setInterval(33)  # ~30 FPS 平滑刷新，极低 CPU 占用
        self._render_timer.timeout.connect(self._refresh_plots)
        self._render_timer.start()

        self.session.scopeSamplesBatch.connect(self._on_vofa_batch)
        self.session.telemetryUpdated.connect(self._on_kpcd_telemetry)
        self.session.emergencyStopTriggered.connect(self._abort_auto_step)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(8)

        # ---- 顶部示波器控制栏 ----
        bar = QHBoxLayout()
        bar.addWidget(QLabel("数据源:"))
        self.src_combo = QComboBox()
        self.src_combo.addItem("PB10 DBG_TX (VOFA+ JustFloat 高速流)", "vofa")
        self.src_combo.addItem("KPCD 实时遥测 (6 通道全量监控)", "kpcd")
        self.src_combo.currentIndexChanged.connect(self._on_source_changed)
        bar.addWidget(self.src_combo)

        bar.addWidget(QLabel("显示窗长:"))
        self.win_combo = QComboBox()
        for sec in (2, 5, 10, 20):
            self.win_combo.addItem(f"{sec} s", float(sec))
        self.win_combo.setCurrentIndex(1)
        bar.addWidget(self.win_combo)

        self.btn_pause = QPushButton("暂停采集")
        self.btn_pause.setCheckable(True)
        self.btn_pause.toggled.connect(self._toggle_pause)
        bar.addWidget(self.btn_pause)

        self.btn_clear = QPushButton("清空波形")
        self.btn_clear.clicked.connect(self.clear_buffers)
        bar.addWidget(self.btn_clear)

        self.chk_cursor = QCheckBox("测量游标 (Δt/Δy)")
        self.chk_cursor.toggled.connect(self._toggle_cursors)
        bar.addWidget(self.chk_cursor)

        self.btn_export = QPushButton("导出 CSV")
        self.btn_export.clicked.connect(self._export_csv)
        bar.addWidget(self.btn_export)

        bar.addStretch(1)
        self.lbl_rate = QLabel("采样率: -- Hz")
        self.lbl_rate.setStyleSheet("color: #93C5FD; font-weight: 600;")
        bar.addWidget(self.lbl_rate)
        root.addLayout(bar)

        # ---- 通道开关行 ----
        ch_row = QHBoxLayout()
        self.ch_checks: list[QCheckBox] = []
        for i in range(8):
            cb = QCheckBox(VOFA_DEFAULT_NAMES[i])
            cb.setChecked(i < 4)
            cb.setStyleSheet(f"color: {SCOPE_COLORS[i]}; font-weight: 600;")
            ch_row.addWidget(cb)
            self.ch_checks.append(cb)
        ch_row.addStretch(1)
        root.addLayout(ch_row)

        # ---- 主绘图区 + 底部 DSP 分析分割区 ----
        splitter = QSplitter(Qt.Orientation.Vertical)

        # 上半区：主时域示波器
        self.plot = pg.PlotWidget(title="实时时域波形示波器")
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.addLegend(offset=(10, 10))
        self.plot.setLabel("bottom", "时间", units="s")
        self.plot.setLabel("left", "物理量")
        self.curves: list[pg.PlotDataItem] = []
        for i in range(8):
            pen = pg.mkPen(color=SCOPE_COLORS[i], width=2)
            self.curves.append(self.plot.plot([], [], pen=pen, name=VOFA_DEFAULT_NAMES[i]))

        # 可拖拽双竖直测量游标 + 阶跃目标水平虚线
        self.cursor_a = pg.InfiniteLine(pos=0.0, angle=90, movable=True, pen=pg.mkPen("#FACC15", style=Qt.PenStyle.DashLine))
        self.cursor_b = pg.InfiniteLine(pos=1.0, angle=90, movable=True, pen=pg.mkPen("#F472B6", style=Qt.PenStyle.DashLine))
        self.step_ref_line = pg.InfiniteLine(
            pos=0.0, angle=0, movable=False, pen=pg.mkPen("#4ADE80", width=1.5, style=Qt.PenStyle.DotLine)
        )
        self.cursor_a.setVisible(False)
        self.cursor_b.setVisible(False)
        self.step_ref_line.setVisible(False)
        self.cursor_a.sigPositionChanged.connect(self._update_cursor_readout)
        self.cursor_b.sigPositionChanged.connect(self._update_cursor_readout)
        self.plot.addItem(self.cursor_a)
        self.plot.addItem(self.cursor_b)
        self.plot.addItem(self.step_ref_line)
        splitter.addWidget(self.plot)

        # 下半区：实时 FFT 频谱与阶跃指标分析（开发者调试利器）
        dsp_box = QGroupBox("开发者信号分析仪（FFT 共振峰/6次谐波检测 && 阶跃响应指标评估）")
        dsp_lay = QVBoxLayout(dsp_box)

        dsp_ctrl = QHBoxLayout()
        dsp_ctrl.addWidget(QLabel("分析通道:"))
        self.dsp_ch_combo = QComboBox()
        for i in range(8):
            self.dsp_ch_combo.addItem(VOFA_DEFAULT_NAMES[i], i)
        self.dsp_ch_combo.setCurrentIndex(3)
        dsp_ctrl.addWidget(self.dsp_ch_combo)

        btn_fft = QPushButton("计算 FFT 频谱")
        btn_fft.setObjectName("primaryBtn")
        btn_fft.clicked.connect(self.run_fft_analysis)
        dsp_ctrl.addWidget(btn_fft)

        self.btn_apply_notch = QPushButton("一键填入陷波器")
        self.btn_apply_notch.setEnabled(False)
        self.btn_apply_notch.clicked.connect(self._emit_apply_notch)
        dsp_ctrl.addWidget(self.btn_apply_notch)

        dsp_ctrl.addWidget(QLabel("阶跃目标:"))
        self.step_target_spin = QDoubleSpinBox()
        self.step_target_spin.setRange(-1000.0, 1000.0)
        self.step_target_spin.setValue(12.0)
        dsp_ctrl.addWidget(self.step_target_spin)

        btn_step = QPushButton("评估阶跃指标")
        btn_step.setObjectName("successBtn")
        btn_step.clicked.connect(self.run_step_analysis)
        dsp_ctrl.addWidget(btn_step)

        self.btn_auto_step = QPushButton("一键速度阶跃自测")
        self.btn_auto_step.setObjectName("warnBtn")
        self.btn_auto_step.clicked.connect(self.run_auto_speed_step_test)
        dsp_ctrl.addWidget(self.btn_auto_step)

        dsp_ctrl.addStretch(1)
        self.lbl_cursor = QLabel("游标: 未启用")
        self.lbl_cursor.setStyleSheet("color: #FDE047; font-weight: 600;")
        dsp_ctrl.addWidget(self.lbl_cursor)
        dsp_lay.addLayout(dsp_ctrl)

        self.lbl_dsp_result = QLabel("提示：点击【计算 FFT 频谱】可快速定位机械谐振峰（填至二阶陷波器）或 6 次电谐波频率。")
        self.lbl_dsp_result.setStyleSheet("color: #CBD5E1;")
        dsp_lay.addWidget(self.lbl_dsp_result)

        self.fft_plot = pg.PlotWidget()
        self.fft_plot.setMinimumHeight(140)
        self.fft_plot.showGrid(x=True, y=True, alpha=0.25)
        self.fft_plot.setLabel("bottom", "频率", units="Hz")
        self.fft_plot.setLabel("left", "幅值", units="dB")
        self.fft_curve = self.fft_plot.plot([], [], pen=pg.mkPen("#38BDF8", width=1.8))
        dsp_lay.addWidget(self.fft_plot, 1)

        splitter.addWidget(dsp_box)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([450, 260])
        root.addWidget(splitter, 1)

    def _on_source_changed(self) -> None:
        self.clear_buffers()
        mode = self.src_combo.currentData()
        names = VOFA_DEFAULT_NAMES if mode == "vofa" else KPCD_TEL_NAMES
        for i in range(8):
            lbl = names[i] if i < len(names) else f"CH{i}"
            self.ch_checks[i].setText(lbl)
            self.ch_checks[i].setVisible(i < len(names))
            self.dsp_ch_combo.setItemText(i, lbl)

    def _toggle_pause(self, checked: bool) -> None:
        self._paused = checked
        self.btn_pause.setText("恢复采集" if checked else "暂停采集")

    def clear_buffers(self) -> None:
        self._t0 = time.monotonic()
        self._t_buf.clear()
        for b in self._ch_bufs:
            b.clear()
        for c in self.curves:
            c.setData([], [])
        self.fft_curve.setData([], [])

    def _on_vofa_batch(self, batch: list[tuple[float, ...]]) -> None:
        if self._paused or self.src_combo.currentData() != "vofa" or not batch:
            return
        now = time.monotonic() - self._t0
        n = len(batch)
        if not self._t_buf:
            dt = 1.0 / max(self._est_fs_hz, 20.0)
            t_start = max(0.0, now - n * dt)
            t_end = max(now, t_start + n * 1e-4)
        else:
            t_start = self._t_buf[-1]
            t_end = max(now, t_start + n * 1e-4)
        step = (t_end - t_start) / n
        for idx, vals in enumerate(batch, start=1):
            self._t_buf.append(t_start + idx * step)
            for ch in range(8):
                self._ch_bufs[ch].append(float(vals[ch]) if ch < len(vals) else 0.0)

    def _on_kpcd_telemetry(self, tel: TelemetrySnapshot) -> None:
        if self._paused or self.src_combo.currentData() != "kpcd":
            return
        t_sample = time.monotonic() - self._t0
        self._t_buf.append(t_sample)
        vals = (tel.iq_a, tel.id_a, tel.speed_rad_s, tel.pos_rev, tel.vbus_v, tel.temp_motor_c)
        for ch in range(8):
            self._ch_bufs[ch].append(vals[ch] if ch < len(vals) else 0.0)

    def _refresh_plots(self) -> None:
        if not self._t_buf:
            return
        t_arr = np.fromiter(self._t_buf, dtype=np.float64)
        if t_arr.size >= 10:
            span = t_arr[-1] - t_arr[0]
            if span > 0.05:
                self._est_fs_hz = (t_arr.size - 1) / span
                self.lbl_rate.setText(f"采样率: {self._est_fs_hz:.1f} Hz ({t_arr.size} pts)")

        win_s = float(self.win_combo.currentData() or 5.0)
        t_end = float(t_arr[-1])
        mask = t_arr >= (t_end - win_s)
        t_view = t_arr[mask]

        for i, curve in enumerate(self.curves):
            if self.ch_checks[i].isVisible() and self.ch_checks[i].isChecked():
                y_arr = np.fromiter(self._ch_bufs[i], dtype=np.float64)
                curve.setData(t_view, y_arr[mask])
            else:
                curve.setData([], [])

    def _toggle_cursors(self, enabled: bool) -> None:
        self.cursor_a.setVisible(enabled)
        self.cursor_b.setVisible(enabled)
        if enabled and self._t_buf:
            t_end = self._t_buf[-1]
            self.cursor_a.setPos(max(0.0, t_end - 1.5))
            self.cursor_b.setPos(max(0.0, t_end - 0.5))
            self._update_cursor_readout()
        else:
            self.lbl_cursor.setText("游标: 未启用")

    def _update_cursor_readout(self) -> None:
        if not self.chk_cursor.isChecked() or not self._t_buf:
            return
        ta = float(self.cursor_a.value())
        tb = float(self.cursor_b.value())
        dt = abs(tb - ta)
        ch = int(self.dsp_ch_combo.currentData() or 0)
        t_arr = np.fromiter(self._t_buf, dtype=np.float64)
        y_arr = np.fromiter(self._ch_bufs[ch], dtype=np.float64)
        ia = int(np.argmin(np.abs(t_arr - ta)))
        ib = int(np.argmin(np.abs(t_arr - tb)))
        dy = float(y_arr[ib] - y_arr[ia])
        freq_hint = f" ({1.0 / dt:.1f} Hz)" if dt > 1e-4 else ""
        self.lbl_cursor.setText(f"Δt = {dt * 1000.0:.1f} ms{freq_hint} | Δy(CH{ch}) = {dy:+.4f}")

    def run_fft_analysis(self) -> None:
        ch = int(self.dsp_ch_combo.currentData() or 0)
        if len(self._ch_bufs[ch]) < 16:
            self.lbl_dsp_result.setText("采样点数不足，请先连接设备采集至少 16 点。")
            self._last_fft_peak_hz = None
            self.btn_apply_notch.setEnabled(False)
            return
        y = np.fromiter(self._ch_bufs[ch], dtype=np.float64)
        spec = compute_fft_spectrum(y, self._est_fs_hz)
        self.fft_curve.setData(spec.freqs_hz, spec.mag_db)
        if spec.peaks:
            # 优先选取 >= 3 Hz 的非低频漂移机械谐振峰作为陷波推荐频率，无则取第一峰值
            notch_cand = next((f for f, _ in spec.peaks if f >= 3.0), spec.peaks[0][0])
            self._last_fft_peak_hz = notch_cand
            self.btn_apply_notch.setEnabled(True)
            self.btn_apply_notch.setText(f"填入陷波 ({notch_cand:.1f} Hz)")
            pk_txt = " | ".join(f"Peak{i + 1}: {f:.2f} Hz ({m:.3f})" for i, (f, m) in enumerate(spec.peaks))
            self.lbl_dsp_result.setText(f"FFT 频谱峰值（fs≈{self._est_fs_hz:.1f} Hz）→ {pk_txt}")
        else:
            self._last_fft_peak_hz = None
            self.btn_apply_notch.setEnabled(False)
            self.lbl_dsp_result.setText("未检测到明显交流频谱峰值（信号近直流）。")

    def _emit_apply_notch(self) -> None:
        if self._last_fft_peak_hz is not None:
            self.applyNotchFrequencyRequested.emit(self._last_fft_peak_hz)

    def run_step_analysis(self) -> None:
        ch = int(self.dsp_ch_combo.currentData() or 0)
        if len(self._t_buf) < 8:
            self.lbl_dsp_result.setText("采样点数不足，无法评估阶跃响应。")
            return
        t = np.fromiter(self._t_buf, dtype=np.float64)
        y = np.fromiter(self._ch_bufs[ch], dtype=np.float64)
        target = self.step_target_spin.value()
        self.step_ref_line.setPos(target)
        self.step_ref_line.setVisible(True)
        m = analyze_step_response(t, y, target)
        rt = f"{m.rise_time_ms:.1f} ms" if m.rise_time_ms is not None else "--"
        st = f"{m.settling_time_ms:.1f} ms" if m.settling_time_ms is not None else "未收敛"
        self.lbl_dsp_result.setText(
            f"阶跃评估 (目标={m.target_val:.2f}) → 上升时间 t_r={rt} | 超调={m.overshoot_pct:.2f}% | "
            f"±2% 调节时间 t_s={st} | 稳态误差={m.steady_state_err:+.4f}"
        )

    def run_auto_speed_step_test(self) -> None:
        """一键非阻塞速度阶跃自测：清缓存 -> 速度模式阶跃给定 -> 550 ms 后自动评估指标 -> 安全归零。"""
        if not self.session.is_connected or self.session.client is None:
            self.lbl_dsp_result.setText("⚠ 请先连接驱动板或虚拟仿真后端再执行一键阶跃自测。")
            return
        if self._step_test_active:
            return
        target = self.step_target_spin.value()
        if abs(target) < 0.5:
            target = 12.0
            self.step_target_spin.setValue(target)

        self._step_test_active = True
        self.btn_auto_step.setEnabled(False)
        if self._paused:
            self.btn_pause.setChecked(False)
        self.clear_buffers()
        # 自动选中转速通道（VOFA 模式为 CH3，KPCD 模式为 CH2）
        spd_ch = 3 if self.src_combo.currentData() == "vofa" else 2
        self.dsp_ch_combo.setCurrentIndex(spd_ch)
        self.step_ref_line.setPos(target)
        self.step_ref_line.setVisible(True)

        try:
            self.session.client.write_register("state", KPCD_STATE_SPEED)
            self.session.client.write_register("tgt_speed", 0)
            self.lbl_dsp_result.setText(f"▶ 正在执行速度阶跃自测 (0 → {target:+.1f} rad/s)...")
        except Exception as exc:
            self._abort_auto_step()
            self.session.errorOccurred.emit(f"阶跃自测启动失败: {exc}")
            return

        QTimer.singleShot(80, lambda: self._apply_auto_step_target(target))

    def _apply_auto_step_target(self, target: float) -> None:
        if not self._step_test_active or self.session.client is None:
            return
        try:
            self.session.client.write_register("tgt_speed", int(round(target * RAD_TO_COUNTS)))
        except Exception as exc:
            self._abort_auto_step()
            self.session.errorOccurred.emit(f"阶跃给定下发失败: {exc}")
            return
        QTimer.singleShot(520, self._finish_auto_step)

    def _finish_auto_step(self) -> None:
        if not self._step_test_active:
            return
        self._step_test_active = False
        self.btn_auto_step.setEnabled(True)
        self.run_step_analysis()
        if self.session.client is not None and self.session.is_connected:
            try:
                self.session.client.write_register("tgt_speed", 0, no_reply=True)
            except Exception:
                pass

    def _abort_auto_step(self) -> None:
        self._step_test_active = False
        self.btn_auto_step.setEnabled(True)

    def _export_csv(self) -> None:
        if not self._t_buf:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出示波器录波 CSV", "wg_foc_scope.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fp:
            writer = csv.writer(fp)
            writer.writerow(["time_s"] + [cb.text() for cb in self.ch_checks])
            for idx, t_val in enumerate(self._t_buf):
                writer.writerow([f"{t_val:.6f}"] + [f"{self._ch_bufs[c][idx]:.6f}" for c in range(8)])
        self.session.statusMessage.emit(f"示波器数据已导出至 {path}")
