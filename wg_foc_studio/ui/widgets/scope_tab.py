"""专业级高速示波器页签：双源采集、边沿单次触发、FFT/阶跃自测、dq 矢量圆与闭环扫频实测 Bode。"""

from __future__ import annotations

import csv
import math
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
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.analysis import (
    SignalGenConfig,
    analyze_step_response,
    compute_empirical_bode,
    compute_fft_spectrum,
    eval_signal_sample,
)
from wg_foc_studio.protocol import KPCD_STATE_SPEED, RAD_TO_COUNTS, TelemetrySnapshot
from wg_foc_studio.ui.session_controller import StudioSession
from wg_foc_studio.ui.theme import SCOPE_COLORS, make_area_brush, style_plot_widget

VOFA_DEFAULT_NAMES = ("CH0: Id (A)", "CH1: Iq (A)", "CH2: 电角度 (rad)", "CH3: 转速 (rad/s)", "CH4", "CH5", "CH6", "CH7")
KPCD_TEL_NAMES = ("Iq (A)", "Id (A)", "转速 (rad/s)", "位置 (rev)", "母线电压 (V)", "电机温度 (°C)")


class ScopeTab(QWidget):
    """硬件加速 8 通道实时示波器 + 边沿触发 + FFT/阶跃自测 + dq/霍尔矢量圆 + 闭环扫频 Bode。"""

    applyNotchFrequencyRequested = Signal(float)

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._paused = False
        self._max_pts = 4000
        self._t0 = time.monotonic()
        self._t_buf: deque[float] = deque(maxlen=self._max_pts)
        self._ch_bufs: list[deque[float]] = [deque(maxlen=self._max_pts) for _ in range(8)]
        self._hall_alpha_buf: deque[float] = deque(maxlen=400)
        self._hall_beta_buf: deque[float] = deque(maxlen=400)
        self._est_fs_hz = 200.0
        self._last_fft_peak_hz: float | None = None

        # 边沿触发单次捕获状态
        self._trig_armed = False
        self._trig_fired = False
        self._trig_post_remaining = 0
        self._trig_prev_val: float | None = None

        # 阶跃自测与扫频 Bode 状态
        self._step_test_active = False
        self._bode_active = False
        self._bode_t0 = 0.0
        self._bode_cur_u = 0.0
        self._bode_vofa_fed = False
        self._bode_u_buf: list[float] = []
        self._bode_y_buf: list[float] = []
        self._bode_last_speed = 0.0
        self._bode_timer = QTimer(self)
        self._bode_timer.setInterval(20)  # 50 Hz 扫频同步激励下发
        self._bode_timer.timeout.connect(self._on_bode_tick)

        self._build_ui()

        self._render_timer = QTimer(self)
        self._render_timer.setInterval(33)  # ~30 FPS 平滑刷新
        self._render_timer.timeout.connect(self._refresh_plots)
        self._render_timer.start()

        self.session.scopeSamplesBatch.connect(self._on_vofa_batch)
        self.session.telemetryUpdated.connect(self._on_kpcd_telemetry)
        self.session.emergencyStopTriggered.connect(self._abort_all_active_tests)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(6)

        # ---- 1. 顶部紧凑工具条卡片（数据源 + 窗长 + 触发控制 + 采样率徽章） ----
        toolbar_card = QFrame()
        toolbar_card.setObjectName("surfaceCard")
        bar = QHBoxLayout(toolbar_card)
        bar.setContentsMargins(10, 6, 10, 6)
        bar.setSpacing(6)

        bar.addWidget(QLabel("数据源:"))
        self.src_combo = QComboBox()
        self.src_combo.addItem("PB10 DBG_TX (VOFA+ JustFloat)", "vofa")
        self.src_combo.addItem("KPCD 实时遥测 (6 通道)", "kpcd")
        self.src_combo.currentIndexChanged.connect(self._on_source_changed)
        bar.addWidget(self.src_combo)

        bar.addWidget(QLabel("窗长:"))
        self.win_combo = QComboBox()
        for sec in (2, 5, 10, 20):
            self.win_combo.addItem(f"{sec} s", float(sec))
        self.win_combo.setCurrentIndex(1)
        bar.addWidget(self.win_combo)

        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setCheckable(True)
        self.btn_pause.toggled.connect(self._toggle_pause)
        bar.addWidget(self.btn_pause)

        self.btn_clear = QPushButton("清空")
        self.btn_clear.clicked.connect(self.clear_buffers)
        bar.addWidget(self.btn_clear)

        self.chk_cursor = QCheckBox("游标 Δt/Δy")
        self.chk_cursor.toggled.connect(self._toggle_cursors)
        bar.addWidget(self.chk_cursor)

        bar.addWidget(QLabel("触发:"))
        self.trig_mode_combo = QComboBox()
        self.trig_mode_combo.addItem("自由连续 (Auto)", "auto")
        self.trig_mode_combo.addItem("单次上升沿 ↑", "rising")
        self.trig_mode_combo.addItem("单次下降沿 ↓", "falling")
        self.trig_mode_combo.currentIndexChanged.connect(self._on_trigger_cfg_changed)
        bar.addWidget(self.trig_mode_combo)

        self.trig_ch_combo = QComboBox()
        for i in range(4):
            self.trig_ch_combo.addItem(f"CH{i}", i)
        self.trig_ch_combo.setCurrentIndex(3)
        bar.addWidget(self.trig_ch_combo)

        self.trig_level_spin = QDoubleSpinBox()
        self.trig_level_spin.setRange(-500.0, 500.0)
        self.trig_level_spin.setDecimals(2)
        self.trig_level_spin.setValue(5.0)
        self.trig_level_spin.setMaximumWidth(74)
        bar.addWidget(self.trig_level_spin)

        self.btn_arm_trig = QPushButton("待命 Arm")
        self.btn_arm_trig.clicked.connect(self.arm_trigger)
        bar.addWidget(self.btn_arm_trig)

        self.lbl_trig_state = QLabel("AUTO")
        self.lbl_trig_state.setStyleSheet(
            "background-color: #111C31; border: 1px solid #243654; border-radius: 5px; "
            "padding: 2px 7px; color: #94A3B8; font-size: 11px; font-weight: 700;"
        )
        bar.addWidget(self.lbl_trig_state)

        self.btn_export = QPushButton("导出 CSV")
        self.btn_export.clicked.connect(self._export_csv)
        bar.addWidget(self.btn_export)

        bar.addStretch(1)
        self.lbl_rate = QLabel("采样率: -- Hz")
        self.lbl_rate.setStyleSheet(
            "background-color: rgba(0, 229, 255, 0.10); border: 1px solid rgba(0, 229, 255, 0.30); "
            "border-radius: 10px; padding: 2px 10px; color: #38BDF8; font-size: 11.5px; font-weight: 700;"
        )
        bar.addWidget(self.lbl_rate)
        root.addWidget(toolbar_card)

        # ---- 2. 通道开关胶囊行 ----
        ch_row = QHBoxLayout()
        ch_row.setSpacing(6)
        self.ch_checks: list[QCheckBox] = []
        for i in range(8):
            cb = QCheckBox(VOFA_DEFAULT_NAMES[i])
            cb.setChecked(i < 4)
            col = SCOPE_COLORS[i]
            cb.setStyleSheet(
                f"QCheckBox {{ color: {col}; font-weight: 700; font-size: 11.5px; "
                f"background-color: #0E172A; border: 1px solid #1E2E4A; border-radius: 6px; padding: 3px 8px; }}"
                f"QCheckBox:hover {{ border-color: {col}; }}"
            )
            ch_row.addWidget(cb)
            self.ch_checks.append(cb)
        ch_row.addStretch(1)
        root.addLayout(ch_row)

        # ---- 3. 上下分割区：实时时域波形 + 3 合 1 专业研发分析台 ----
        splitter = QSplitter(Qt.Orientation.Vertical)

        # 上半区：主时域示波器
        self.plot = pg.PlotWidget()
        style_plot_widget(self.plot, title="实时时域波形示波器（VOFA+ JustFloat 200 Hz / KPCD）")
        legend = self.plot.addLegend(offset=(12, 10), colCount=2)
        legend.setBrush(pg.mkBrush(10, 17, 32, 195))
        legend.setPen(pg.mkPen("#1F3252"))
        self.plot.setLabel("bottom", "时间", units="s")
        self.plot.setLabel("left", "物理量")
        self.curves: list[pg.PlotDataItem] = []
        for i in range(8):
            pen = pg.mkPen(color=SCOPE_COLORS[i], width=2.0)
            # 仅默认激活的前 4 通道注入图例，避免 8 条图例挡住波形起点
            name = VOFA_DEFAULT_NAMES[i] if i < 4 else None
            self.curves.append(self.plot.plot([], [], pen=pen, name=name))

        # 可拖拽测量游标 + 阶跃目标虚线 + 边沿触发定位线
        self.cursor_a = pg.InfiniteLine(pos=0.0, angle=90, movable=True, pen=pg.mkPen("#FACC15", width=1.6, style=Qt.PenStyle.DashLine))
        self.cursor_b = pg.InfiniteLine(pos=1.0, angle=90, movable=True, pen=pg.mkPen("#F472B6", width=1.6, style=Qt.PenStyle.DashLine))
        self.step_ref_line = pg.InfiniteLine(
            pos=0.0, angle=0, movable=False, pen=pg.mkPen("#10F5A0", width=1.5, style=Qt.PenStyle.DotLine)
        )
        self.trig_vline = pg.InfiniteLine(
            pos=0.0, angle=90, movable=False, pen=pg.mkPen("#C084FC", width=2.0, style=Qt.PenStyle.DashLine)
        )
        for ln in (self.cursor_a, self.cursor_b, self.step_ref_line, self.trig_vline):
            ln.setVisible(False)
            self.plot.addItem(ln)
        self.cursor_a.sigPositionChanged.connect(self._update_cursor_readout)
        self.cursor_b.sigPositionChanged.connect(self._update_cursor_readout)
        splitter.addWidget(self.plot)

        # 下半区：3 合 1 专业分析页签（FFT/阶跃 | dq矢量圆/霍尔相平面 | 闭环扫频 Bode）
        self.analyzer_tabs = QTabWidget()

        # 子页 1: FFT 共振峰检测 + 一键速度阶跃自测
        tab_fft = QWidget()
        dsp_lay = QVBoxLayout(tab_fft)
        dsp_lay.setContentsMargins(8, 8, 8, 8)
        dsp_lay.setSpacing(6)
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
        self.lbl_cursor.setStyleSheet("color: #FDE047; font-weight: 700;")
        dsp_ctrl.addWidget(self.lbl_cursor)
        dsp_lay.addLayout(dsp_ctrl)

        self.lbl_dsp_result = QLabel("提示：点击【计算 FFT 频谱】定位谐振峰后可一键填入二阶陷波器，或点击【一键速度阶跃自测】自动验收。")
        self.lbl_dsp_result.setStyleSheet("color: #93C5FD; font-weight: 600;")
        dsp_lay.addWidget(self.lbl_dsp_result)

        self.fft_plot = pg.PlotWidget()
        self.fft_plot.setMinimumHeight(130)
        style_plot_widget(self.fft_plot, title="Hann 窗单边功率谱密度 (FFT)")
        self.fft_plot.setLabel("bottom", "频率", units="Hz")
        self.fft_plot.setLabel("left", "幅值", units="dB")
        self.fft_curve = self.fft_plot.plot(
            [],
            [],
            pen=pg.mkPen("#00E5FF", width=2.0),
            fillLevel=-100.0,
            brush=make_area_brush("#00E5FF", 40),
        )
        dsp_lay.addWidget(self.fft_plot, 1)
        self.analyzer_tabs.addTab(tab_fft, "FFT 共振峰 && 阶跃自测")

        # 子页 2: dq 电流矢量圆 & 线性霍尔 Clarke α-β 相平面
        tab_xy = QWidget()
        xy_root = QVBoxLayout(tab_xy)
        xy_root.setContentsMargins(8, 8, 8, 8)
        xy_root.setSpacing(6)
        xy_bar = QHBoxLayout()
        xy_bar.addWidget(QLabel("电流限幅圆半径 I_max (A):"))
        self.xy_imax_spin = QDoubleSpinBox()
        self.xy_imax_spin.setRange(0.5, 100.0)
        self.xy_imax_spin.setValue(10.0)
        self.xy_imax_spin.valueChanged.connect(self._update_imax_circle)
        xy_bar.addWidget(self.xy_imax_spin)
        xy_bar.addStretch(1)
        self.lbl_xy_info = QLabel("电流矢量 |Is| = 0.00 A | 霍尔圆度诊断：等待采样")
        self.lbl_xy_info.setStyleSheet(
            "background-color: #0E172A; border: 1px solid #1E2E4A; border-radius: 6px; "
            "padding: 3px 10px; color: #7DD3FC; font-weight: 700;"
        )
        xy_bar.addWidget(self.lbl_xy_info)
        xy_root.addLayout(xy_bar)

        xy_plots = QHBoxLayout()
        xy_plots.setSpacing(10)

        self.dq_plot = pg.PlotWidget()
        style_plot_widget(self.dq_plot, title="d-q 电流空间矢量轨迹与 I_max 限幅圆")
        self.dq_plot.setAspectLocked(True)
        self.dq_plot.setLabel("bottom", "Id", units="A")
        self.dq_plot.setLabel("left", "Iq", units="A")
        # 坐标原点十字准星 + 50% 内环参考圆 + 100% 限幅圆
        self.dq_plot.addItem(pg.InfiniteLine(pos=0, angle=0, pen=pg.mkPen("#1E314E", width=1)))
        self.dq_plot.addItem(pg.InfiniteLine(pos=0, angle=90, pen=pg.mkPen("#1E314E", width=1)))
        self.dq_inner_circle = self.dq_plot.plot([], [], pen=pg.mkPen("#24395C", width=1.1, style=Qt.PenStyle.DotLine))
        self.dq_circle_curve = self.dq_plot.plot([], [], pen=pg.mkPen("#FFB020", width=1.8, style=Qt.PenStyle.DashLine))
        self.dq_vec_ray = self.dq_plot.plot([], [], pen=pg.mkPen("#10F5A0", width=2.4))
        self.dq_trail_curve = self.dq_plot.plot([], [], pen=pg.mkPen("#00E5FF", width=1.8))
        self.dq_head_pt = self.dq_plot.plot(
            [], [], pen=pg.mkPen("#FFFFFF", width=1.5), symbol="o", symbolSize=10, symbolBrush="#10F5A0"
        )
        xy_plots.addWidget(self.dq_plot, 1)

        self.hall_xy_plot = pg.PlotWidget()
        style_plot_widget(self.hall_xy_plot, title="线性霍尔 Clarke α-β 李萨如圆（偏心/饱和诊断）")
        self.hall_xy_plot.setAspectLocked(True)
        self.hall_xy_plot.setLabel("bottom", "Hall α (counts)")
        self.hall_xy_plot.setLabel("left", "Hall β (counts)")
        self.hall_xy_plot.addItem(pg.InfiniteLine(pos=0, angle=0, pen=pg.mkPen("#1E314E", width=1)))
        self.hall_xy_plot.addItem(pg.InfiniteLine(pos=0, angle=90, pen=pg.mkPen("#1E314E", width=1)))
        self.hall_ref_circle = self.hall_xy_plot.plot(
            [], [], pen=pg.mkPen("#00E5FF", width=1.4, style=Qt.PenStyle.DashLine)
        )
        self.hall_xy_curve = self.hall_xy_plot.plot(
            [],
            [],
            pen=pg.mkPen("#A78BFA", width=1.3),
            symbol="o",
            symbolSize=5,
            symbolPen=None,
            symbolBrush="#C084FC",
        )
        xy_plots.addWidget(self.hall_xy_plot, 1)
        xy_root.addLayout(xy_plots, 1)
        self._update_imax_circle()
        self.analyzer_tabs.addTab(tab_xy, "dq 矢量圆 && 霍尔相平面")

        # 子页 3: 一键闭环扫频实测 Bode 带宽
        tab_bode = QWidget()
        bd_root = QVBoxLayout(tab_bode)
        bd_root.setContentsMargins(8, 8, 8, 8)
        bd_root.setSpacing(6)
        bd_bar = QHBoxLayout()
        bd_bar.addWidget(QLabel("扫频幅值 (rad/s):"))
        self.bode_amp_spin = QDoubleSpinBox()
        self.bode_amp_spin.setRange(1.0, 50.0)
        self.bode_amp_spin.setValue(8.0)
        bd_bar.addWidget(self.bode_amp_spin)

        bd_bar.addWidget(QLabel("频段 (Hz):"))
        self.bode_f0_spin = QDoubleSpinBox()
        self.bode_f0_spin.setRange(0.5, 10.0)
        self.bode_f0_spin.setValue(1.0)
        bd_bar.addWidget(self.bode_f0_spin)
        bd_bar.addWidget(QLabel("→"))
        self.bode_f1_spin = QDoubleSpinBox()
        self.bode_f1_spin.setRange(5.0, 24.0)
        self.bode_f1_spin.setValue(20.0)
        bd_bar.addWidget(self.bode_f1_spin)

        self.btn_run_bode = QPushButton("▶ 一键闭环扫频测 Bode 带宽")
        self.btn_run_bode.setObjectName("primaryBtn")
        self.btn_run_bode.clicked.connect(lambda _=False: self.start_closed_loop_bode_sweep())
        bd_bar.addWidget(self.btn_run_bode)

        bd_bar.addStretch(1)
        self.lbl_bode_result = QLabel("待测：点击左侧按钮执行 Chirp 扫频，直接测出真实 -3 dB 闭环带宽与谐振峰 Mr。")
        self.lbl_bode_result.setStyleSheet(
            "background-color: #0E172A; border: 1px solid #1E2E4A; border-radius: 6px; "
            "padding: 3px 10px; color: #7DD3FC; font-weight: 700;"
        )
        bd_bar.addWidget(self.lbl_bode_result)
        bd_root.addLayout(bd_bar)

        bd_plots = QHBoxLayout()
        bd_plots.setSpacing(10)
        self.bode_mag_plot = pg.PlotWidget()
        style_plot_widget(self.bode_mag_plot, title="实测闭环幅频特性 |H(jω)| (dB)")
        self.bode_mag_plot.setLabel("bottom", "频率", units="Hz")
        self.bode_mag_plot.setLabel("left", "增益", units="dB")
        self.bode_mag_curve = self.bode_mag_plot.plot(
            [],
            [],
            pen=pg.mkPen("#00E5FF", width=2.2),
            symbol="o",
            symbolSize=5,
            symbolPen=None,
            symbolBrush="#7DD3FC",
            fillLevel=-20.0,
            brush=make_area_brush("#00E5FF", 38),
        )
        self.bode_3db_line = pg.InfiniteLine(
            pos=-3.0,
            angle=0,
            movable=False,
            pen=pg.mkPen("#FFB020", width=1.6, style=Qt.PenStyle.DashLine),
            label="-3 dB",
            labelOpts={"position": 0.92, "color": "#FFB020"},
        )
        self.bode_mag_plot.addItem(self.bode_3db_line)
        bd_plots.addWidget(self.bode_mag_plot, 1)

        self.bode_phase_plot = pg.PlotWidget()
        style_plot_widget(self.bode_phase_plot, title="实测闭环相频特性 ∠H(jω) (°)")
        self.bode_phase_plot.setLabel("bottom", "频率", units="Hz")
        self.bode_phase_plot.setLabel("left", "相位", units="deg")
        self.bode_phase_curve = self.bode_phase_plot.plot(
            [],
            [],
            pen=pg.mkPen("#FF4D8D", width=2.2),
            symbol="o",
            symbolSize=5,
            symbolPen=None,
            symbolBrush="#FDA4AF",
            fillLevel=-220.0,
            brush=make_area_brush("#FF4D8D", 32),
        )
        bd_plots.addWidget(self.bode_phase_plot, 1)
        bd_root.addLayout(bd_plots, 1)
        self.analyzer_tabs.addTab(tab_bode, "闭环扫频测 Bode 带宽")

        splitter.addWidget(self.analyzer_tabs)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 4)
        splitter.setSizes([380, 310])
        root.addWidget(splitter, 1)

    def _update_imax_circle(self) -> None:
        r = self.xy_imax_spin.value()
        theta = np.linspace(0.0, 2.0 * math.pi, 161)
        self.dq_circle_curve.setData(r * np.cos(theta), r * np.sin(theta))
        self.dq_inner_circle.setData(0.5 * r * np.cos(theta), 0.5 * r * np.sin(theta))
        pad = r * 1.28
        self.dq_plot.setXRange(-pad, pad, padding=0.0)
        self.dq_plot.setYRange(-pad, pad, padding=0.0)

    def _on_source_changed(self) -> None:
        self.clear_buffers()
        mode = self.src_combo.currentData()
        names = VOFA_DEFAULT_NAMES if mode == "vofa" else KPCD_TEL_NAMES
        for i in range(8):
            lbl = names[i] if i < len(names) else f"CH{i}"
            self.ch_checks[i].setText(lbl)
            self.ch_checks[i].setVisible(i < len(names))
            self.dsp_ch_combo.setItemText(i, lbl)

    def _on_trigger_cfg_changed(self) -> None:
        mode = str(self.trig_mode_combo.currentData() or "auto")
        if mode == "auto":
            self._trig_armed = False
            self._trig_fired = False
            self.trig_vline.setVisible(False)
            self.lbl_trig_state.setText("AUTO")
            self.lbl_trig_state.setStyleSheet(
                "background-color: #111C31; border: 1px solid #243654; border-radius: 5px; "
                "padding: 2px 7px; color: #94A3B8; font-size: 11px; font-weight: 700;"
            )
        else:
            self.arm_trigger()

    def arm_trigger(self) -> None:
        """使边沿触发进入单次待命状态（触发后自动多录一段后置窗口并暂停冻结画面）。"""
        mode = str(self.trig_mode_combo.currentData() or "auto")
        if mode == "auto":
            self.trig_mode_combo.setCurrentIndex(1)
            return
        self._trig_armed = True
        self._trig_fired = False
        self._trig_post_remaining = 0
        self._trig_prev_val = None
        self.trig_vline.setVisible(False)
        if self._paused:
            self.btn_pause.setChecked(False)
        self.lbl_trig_state.setText("WAIT ⏳")
        self.lbl_trig_state.setStyleSheet(
            "background-color: rgba(245, 158, 11, 0.18); border: 1px solid #F59E0B; border-radius: 5px; "
            "padding: 2px 7px; color: #FDE047; font-size: 11px; font-weight: 700;"
        )

    def _check_edge_trigger(self, t_sample: float, ch_vals: tuple[float, ...]) -> None:
        if not self._trig_armed:
            return
        if self._trig_fired:
            self._trig_post_remaining -= 1
            if self._trig_post_remaining <= 0:
                self._trig_armed = False
                self.lbl_trig_state.setText("TRIG'D ✅")
                self.lbl_trig_state.setStyleSheet(
                    "background-color: rgba(16, 185, 129, 0.18); border: 1px solid #10B981; border-radius: 5px; "
                    "padding: 2px 7px; color: #34D399; font-size: 11px; font-weight: 700;"
                )
                self.btn_pause.setChecked(True)
            return

        ch = int(self.trig_ch_combo.currentData() or 0)
        cur = float(ch_vals[ch]) if ch < len(ch_vals) else 0.0
        lvl = self.trig_level_spin.value()
        mode = str(self.trig_mode_combo.currentData() or "auto")
        hit = False
        if self._trig_prev_val is not None:
            if mode == "rising" and self._trig_prev_val < lvl <= cur:
                hit = True
            elif mode == "falling" and self._trig_prev_val > lvl >= cur:
                hit = True
        self._trig_prev_val = cur

        if hit:
            self._trig_fired = True
            self._trig_post_remaining = max(30, int(self._est_fs_hz * 0.5))
            self.trig_vline.setPos(t_sample)
            self.trig_vline.setVisible(True)
            self.lbl_trig_state.setText("CAPTURING...")
            self.lbl_trig_state.setStyleSheet(
                "background-color: rgba(192, 132, 252, 0.18); border: 1px solid #C084FC; border-radius: 5px; "
                "padding: 2px 7px; color: #D8B4FE; font-size: 11px; font-weight: 700;"
            )

    def _toggle_pause(self, checked: bool) -> None:
        self._paused = checked
        self.btn_pause.setText("恢复" if checked else "暂停")

    def clear_buffers(self) -> None:
        self._t0 = time.monotonic()
        self._t_buf.clear()
        self._hall_alpha_buf.clear()
        self._hall_beta_buf.clear()
        for b in self._ch_bufs:
            b.clear()
        for c in self.curves:
            c.setData([], [])
        self.fft_curve.setData([], [])
        self.dq_trail_curve.setData([], [])
        self.dq_vec_ray.setData([], [])
        self.dq_head_pt.setData([], [])
        self.hall_xy_curve.setData([], [])
        self.hall_ref_circle.setData([], [])
        self.trig_vline.setVisible(False)

    def _on_vofa_batch(self, batch: list[tuple[float, ...]]) -> None:
        if not batch:
            return
        if len(batch[-1]) >= 4:
            self._bode_last_speed = float(batch[-1][3])
            if self._bode_active:
                self._bode_vofa_fed = True
                for vals in batch:
                    if len(vals) >= 4:
                        self._bode_u_buf.append(self._bode_cur_u)
                        self._bode_y_buf.append(float(vals[3]))

        if self._paused or self.src_combo.currentData() != "vofa":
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
            t_s = t_start + idx * step
            self._t_buf.append(t_s)
            for ch in range(8):
                self._ch_bufs[ch].append(float(vals[ch]) if ch < len(vals) else 0.0)
            self._check_edge_trigger(t_s, vals)
            if self._paused:
                break

    def _on_kpcd_telemetry(self, tel: TelemetrySnapshot) -> None:
        self._bode_last_speed = tel.speed_rad_s
        ha = float(tel.hall_a) - 2048.0
        hb = float(tel.hall_b) - 2048.0
        hc = float(tel.hall_c) - 2048.0
        h_alpha = (2.0 / 3.0) * (ha - 0.5 * hb - 0.5 * hc)
        h_beta = (1.0 / math.sqrt(3.0)) * (hb - hc)
        self._hall_alpha_buf.append(h_alpha)
        self._hall_beta_buf.append(h_beta)

        if self._paused or self.src_combo.currentData() != "kpcd":
            return
        t_sample = time.monotonic() - self._t0
        self._t_buf.append(t_sample)
        vals = (tel.iq_a, tel.id_a, tel.speed_rad_s, tel.pos_rev, tel.vbus_v, tel.temp_motor_c)
        for ch in range(8):
            self._ch_bufs[ch].append(vals[ch] if ch < len(vals) else 0.0)
        self._check_edge_trigger(t_sample, vals)

    def _refresh_plots(self) -> None:
        if self._t_buf:
            t_arr = np.fromiter(self._t_buf, dtype=np.float64)
            if t_arr.size >= 10:
                span = t_arr[-1] - t_arr[0]
                if span > 0.05:
                    self._est_fs_hz = (t_arr.size - 1) / span
                    self.lbl_rate.setText(f"采样率 {self._est_fs_hz:.1f} Hz · {t_arr.size} pts")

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

            if self.analyzer_tabs.currentIndex() == 1:
                self._refresh_xy_plots()

    def _refresh_xy_plots(self) -> None:
        if not self._t_buf:
            return
        is_vofa = self.src_combo.currentData() == "vofa"
        id_ch, iq_ch = (0, 1) if is_vofa else (1, 0)
        id_arr = np.fromiter(self._ch_bufs[id_ch], dtype=np.float64)[-400:]
        iq_arr = np.fromiter(self._ch_bufs[iq_ch], dtype=np.float64)[-400:]
        if id_arr.size > 0:
            self.dq_trail_curve.setData(id_arr, iq_arr)
            self.dq_vec_ray.setData([0.0, float(id_arr[-1])], [0.0, float(iq_arr[-1])])
            self.dq_head_pt.setData([id_arr[-1]], [iq_arr[-1]])
            i_mag = float(math.hypot(id_arr[-1], iq_arr[-1]))
            i_ang = math.degrees(math.atan2(iq_arr[-1], id_arr[-1]))
        else:
            i_mag, i_ang = 0.0, 0.0

        hall_txt = "霍尔未采样"
        if len(self._hall_alpha_buf) >= 5:
            ha = np.fromiter(self._hall_alpha_buf, dtype=np.float64)
            hb = np.fromiter(self._hall_beta_buf, dtype=np.float64)
            # 按相位角排序连线避免高速采样跨圈折线呈星形，同时保留真实散点
            ang = np.arctan2(hb, ha)
            order = np.argsort(ang)
            ha_s = np.append(ha[order], ha[order[0]])
            hb_s = np.append(hb[order], hb[order[0]])
            self.hall_xy_curve.setData(ha_s, hb_s)

            radii = np.hypot(ha, hb)
            mean_r = float(np.mean(radii))
            if mean_r > 10.0:
                theta = np.linspace(0.0, 2.0 * math.pi, 161)
                self.hall_ref_circle.setData(mean_r * np.cos(theta), mean_r * np.sin(theta))
                pad = mean_r * 1.38
                self.hall_xy_plot.setXRange(-pad, pad, padding=0.0)
                self.hall_xy_plot.setYRange(-pad, pad, padding=0.0)
            ecc = (float(np.std(radii)) / mean_r * 100.0) if mean_r > 10.0 else 0.0
            hall_txt = f"霍尔 Clarke 半径 ≈ {mean_r:.0f} cnt · 圆度波动 {ecc:.1f}%"

        self.lbl_xy_info.setText(f"电流矢量 |Is|={i_mag:.2f} A (∠{i_ang:+.1f}°)  |  {hall_txt}")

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
        """一键非阻塞速度阶跃自测：清缓存 -> 速度模式阶跃给定 -> 520 ms 后自动评估指标 -> 安全归零。"""
        if not self.session.is_connected or self.session.client is None:
            self.lbl_dsp_result.setText("⚠ 请先连接驱动板或虚拟仿真后端再执行一键阶跃自测。")
            return
        if self._step_test_active or self._bode_active:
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
        spd_ch = 3 if self.src_combo.currentData() == "vofa" else 2
        self.dsp_ch_combo.setCurrentIndex(spd_ch)
        self.step_ref_line.setPos(target)
        self.step_ref_line.setVisible(True)

        try:
            self.session.client.write_register("state", KPCD_STATE_SPEED)
            self.session.client.write_register("tgt_speed", 0)
            self.lbl_dsp_result.setText(f"▶ 正在执行速度阶跃自测 (0 → {target:+.1f} rad/s)...")
        except Exception as exc:
            self._abort_all_active_tests()
            self.session.errorOccurred.emit(f"阶跃自测启动失败: {exc}")
            return

        QTimer.singleShot(80, lambda: self._apply_auto_step_target(target))

    def _apply_auto_step_target(self, target: float) -> None:
        if not self._step_test_active or self.session.client is None:
            return
        try:
            self.session.client.write_register("tgt_speed", int(round(target * RAD_TO_COUNTS)))
        except Exception as exc:
            self._abort_all_active_tests()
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

    # ==================== 一键闭环扫频测实测 Bode ====================

    def start_closed_loop_bode_sweep(self, *, duration_s: float = 2.2) -> None:
        """执行 50 Hz 同步 Chirp 速度闭环扫频，实时采集 (u_ref, y_fbk) 并估算 -3 dB 闭环带宽。"""
        if not self.session.is_connected or self.session.client is None:
            self.lbl_bode_result.setText("⚠ 请先连接驱动板或虚拟仿真后端再执行扫频测 Bode。")
            return
        if self._bode_active or self._step_test_active:
            return

        self._bode_active = True
        self._bode_duration_s = max(0.8, float(duration_s))
        self._bode_cur_u = 0.0
        self._bode_vofa_fed = False
        self._bode_u_buf = []
        self._bode_y_buf = []
        self._bode_t0 = time.monotonic()
        self.btn_run_bode.setEnabled(False)
        self.analyzer_tabs.setCurrentIndex(2)
        try:
            self.session.client.write_register("state", KPCD_STATE_SPEED)
        except Exception as exc:
            self._abort_all_active_tests()
            self.session.errorOccurred.emit(f"扫频模式切入失败: {exc}")
            return

        self.lbl_bode_result.setText(
            f"▶ 扫频采集中 ({self.bode_f0_spin.value():.1f} → {self.bode_f1_spin.value():.1f} Hz, {self._bode_duration_s:.1f}s)..."
        )
        self._bode_timer.start()

    def _on_bode_tick(self) -> None:
        if not self._bode_active or self.session.client is None or not self.session.is_connected:
            self._abort_all_active_tests()
            return
        elapsed = time.monotonic() - self._bode_t0
        if elapsed >= self._bode_duration_s:
            self._finish_bode_sweep()
            return

        cfg = SignalGenConfig(
            waveform="chirp",
            amplitude=self.bode_amp_spin.value(),
            offset=0.0,
            freq_hz=self.bode_f0_spin.value(),
            chirp_end_hz=self.bode_f1_spin.value(),
            chirp_duration_s=self._bode_duration_s,
            clamp_abs=100.0,
        )
        u_cmd, _ = eval_signal_sample(cfg, elapsed)
        self._bode_cur_u = u_cmd
        try:
            self.session.client.write_register("tgt_speed", int(round(u_cmd * RAD_TO_COUNTS)), no_reply=True)
        except Exception:
            pass
        if not self._bode_vofa_fed:
            self._bode_u_buf.append(u_cmd)
            self._bode_y_buf.append(self._bode_last_speed)

    def _finish_bode_sweep(self) -> None:
        self._bode_timer.stop()
        self._bode_active = False
        self.btn_run_bode.setEnabled(True)
        if self.session.client is not None and self.session.is_connected:
            try:
                self.session.client.write_register("tgt_speed", 0, no_reply=True)
            except Exception:
                pass

        fs_est = len(self._bode_u_buf) / max(self._bode_duration_s, 0.1)
        res = compute_empirical_bode(
            self._bode_u_buf,
            self._bode_y_buf,
            fs_hz=fs_est,
            f_min_hz=self.bode_f0_spin.value(),
            f_max_hz=self.bode_f1_spin.value(),
        )
        min_mag = float(np.min(res.mag_db)) - 3.0 if res.mag_db.size else -20.0
        min_ph = float(np.min(res.phase_deg)) - 20.0 if res.phase_deg.size else -220.0
        self.bode_mag_curve.setFillLevel(min_mag)
        self.bode_phase_curve.setFillLevel(min_ph)
        self.bode_mag_curve.setData(res.freqs_hz, res.mag_db)
        self.bode_phase_curve.setData(res.freqs_hz, res.phase_deg)
        self.bode_3db_line.setPos(res.dc_gain_db - 3.0)
        bw_txt = f"{res.bandwidth_3db_hz:.2f} Hz" if res.bandwidth_3db_hz is not None else f">{self.bode_f1_spin.value():.1f} Hz"
        coh_avg = float(np.mean(res.coherence)) if res.coherence.size else 0.0
        self.lbl_bode_result.setText(
            f"✅ 实测完成 ({len(self._bode_u_buf)} pts) → -3dB 带宽={bw_txt} | 谐振峰 Mr={res.peak_db:+.2f} dB @{res.peak_freq_hz:.1f}Hz | 相干={coh_avg:.2f}"
        )

    def _abort_all_active_tests(self) -> None:
        self._step_test_active = False
        self.btn_auto_step.setEnabled(True)
        self._bode_timer.stop()
        self._bode_active = False
        self.btn_run_bode.setEnabled(True)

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
