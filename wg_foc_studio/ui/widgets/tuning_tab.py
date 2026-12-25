"""多路径在线调参台（兼容 CASCADE_PID / HYBRID_LQR / ADRC + 2 列紧凑参数网格 + 理论响应预览）。"""

from __future__ import annotations

import json
import math

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.analysis import (
    calc_adrc_params,
    calc_current_pi_pole_zero,
    calc_notch_bode,
    design_lqr_pos,
    design_lqr_speed,
)
from wg_foc_studio.protocol import COUNTS_TO_RAD, RAD_TO_COUNTS
from wg_foc_studio.reports import export_foc_config_c_header
from wg_foc_studio.ui.session_controller import StudioSession
from wg_foc_studio.ui.theme import make_area_brush, style_plot_widget


class TuningTab(QWidget):
    """集在线三环 2 列调参网格、轨迹/保护配置、参数快照与多路径离线自整定计算器于一体的调参台。"""

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(8)

        # ---- 顶部控制路径选择与批量动作卡片 ----
        top_card = QFrame()
        top_card.setObjectName("surfaceCard")
        top = QHBoxLayout(top_card)
        top.setContentsMargins(10, 6, 10, 6)
        top.setSpacing(6)
        top.addWidget(QLabel("固件编译控制路径:"))
        self.path_combo = QComboBox()
        self.path_combo.addItem("路径 1: CASCADE_PID (纯 PID 串级，默认)", "CASCADE_PID")
        self.path_combo.addItem("路径 2: HYBRID_LQR (全状态反馈 LQI + DARE)", "HYBRID_LQR")
        self.path_combo.addItem("路径 3: ADRC (位置 PID + 速度一阶 LADRC)", "ADRC")
        self.path_combo.currentIndexChanged.connect(self._update_path_labels)
        top.addWidget(self.path_combo)

        btn_read = QPushButton("从驱动板读取全部")
        btn_read.setObjectName("primaryBtn")
        btn_read.clicked.connect(self.read_all_from_device)
        top.addWidget(btn_read)

        btn_write = QPushButton("下发全部修改")
        btn_write.setObjectName("successBtn")
        btn_write.clicked.connect(self.write_all_to_device)
        top.addWidget(btn_write)

        btn_exp = QPushButton("导出 JSON")
        btn_exp.clicked.connect(self._export_profile)
        top.addWidget(btn_exp)

        btn_imp = QPushButton("导入 JSON")
        btn_imp.clicked.connect(self._import_profile)
        top.addWidget(btn_imp)

        btn_c = QPushButton("导出 C 头文件 (.h)")
        btn_c.clicked.connect(self._export_c_header)
        top.addWidget(btn_c)
        top.addStretch(1)
        root.addWidget(top_card)

        # ---- 主体左右分栏：左侧 2 列紧凑参数卡片，右侧离线自整定 + 理论响应预览 ----
        body = QHBoxLayout()
        body.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        left_container = QWidget()
        left_lay = QVBoxLayout(left_container)
        left_lay.setContentsMargins(0, 0, 6, 0)
        left_lay.setSpacing(8)

        # 1. 三环控制增益与限幅（2 列紧凑网格，视觉整洁高密度）
        g_loop = QGroupBox("三环控制增益与电流限幅（KPCD 0x01B0..0x024F）")
        gl = QGridLayout(g_loop)
        gl.setHorizontalSpacing(12)
        gl.setVerticalSpacing(7)

        self.sp_iq_kp = self._dspin(0.0, 500.0, 0.5, 4)
        self.sp_iq_ki = self._dspin(0.0, 50000.0, 50.0, 2)
        self.sp_id_kp = self._dspin(0.0, 500.0, 0.5, 4)
        self.sp_id_ki = self._dspin(0.0, 50000.0, 50.0, 2)
        self.lbl_spd_kp = QLabel("速度环 Kp:")
        self.lbl_spd_ki = QLabel("速度环 Ki:")
        self.sp_spd_kp = self._dspin(0.0, 500.0, 0.15, 4)
        self.sp_spd_ki = self._dspin(0.0, 2000.0, 2.0, 4)
        self.lbl_pos_kp = QLabel("位置环 Kp:")
        self.lbl_pos_ki = QLabel("位置环 Ki:")
        self.sp_pos_kp = self._dspin(0.0, 500.0, 15.0, 4)
        self.sp_pos_ki = self._dspin(0.0, 500.0, 0.0, 4)
        self.sp_imax = self._dspin(0.1, 100.0, 10.0, 2)
        self.sp_imp_kp = self._dspin(0.0, 500.0, 0.0, 4)
        self.sp_imp_kd = self._dspin(0.0, 50.0, 0.0, 4)

        self._add_pair(gl, 0, 0, "Iq 环 Kp (V/A)", self.sp_iq_kp)
        self._add_pair(gl, 0, 1, "Iq 环 Ki (V/(A·s))", self.sp_iq_ki)
        self._add_pair(gl, 1, 0, "Id 环 Kp (V/A)", self.sp_id_kp)
        self._add_pair(gl, 1, 1, "Id 环 Ki (V/(A·s))", self.sp_id_ki)
        self._add_pair(gl, 2, 0, self.lbl_spd_kp, self.sp_spd_kp)
        self._add_pair(gl, 2, 1, self.lbl_spd_ki, self.sp_spd_ki)
        self._add_pair(gl, 3, 0, self.lbl_pos_kp, self.sp_pos_kp)
        self._add_pair(gl, 3, 1, self.lbl_pos_ki, self.sp_pos_ki)
        self._add_pair(gl, 4, 0, "最大相电流 ±Imax (A)", self.sp_imax)
        self._add_pair(gl, 4, 1, "阻抗刚度 imp_kp", self.sp_imp_kp)
        self._add_pair(gl, 5, 0, "阻抗阻尼 imp_kd", self.sp_imp_kd)
        left_lay.addWidget(g_loop)

        # 2. S/T 轨迹规划参数（2x2 网格）
        g_traj = QGroupBox("S 型 / T 型轨迹规划器（KPCD 0x0154..0x0163）")
        gt = QGridLayout(g_traj)
        gt.setHorizontalSpacing(12)
        gt.setVerticalSpacing(7)
        self.sp_tp_spd = self._dspin(0.1, 500.0, 31.416, 2)
        self.sp_tp_acc = self._dspin(0.1, 2000.0, 125.66, 2)
        self.sp_tp_dec = self._dspin(0.1, 2000.0, 125.66, 2)
        self.sp_tp_err = self._dspin(0.0, 100.0, 0.0, 3)
        self._add_pair(gt, 0, 0, "最大巡航速度 (rad/s)", self.sp_tp_spd)
        self._add_pair(gt, 0, 1, "最大加速度 (rad/s²)", self.sp_tp_acc)
        self._add_pair(gt, 1, 0, "最大减速度 (rad/s²)", self.sp_tp_dec)
        self._add_pair(gt, 1, 1, "跟随误差阈值 (rad,0=关)", self.sp_tp_err)
        left_lay.addWidget(g_traj)

        # 3. 安全保护阈值（2x4 网格）
        g_prot = QGroupBox("安全保护护栏阈值（KPCD 0x0120..0x0135）")
        gp = QGridLayout(g_prot)
        gp.setHorizontalSpacing(12)
        gp.setVerticalSpacing(7)
        self.sp_ocp_fast = self._dspin(0.5, 100.0, 15.0, 2)
        self.sp_ocp_slow = self._dspin(0.5, 100.0, 10.0, 2)
        self.sp_vmin = self._dspin(5.0, 100.0, 8.0, 1)
        self.sp_vmax = self._dspin(10.0, 120.0, 60.0, 1)
        self.sp_temp_warn = self._dspin(30.0, 150.0, 85.0, 1)
        self.sp_temp_err = self._dspin(40.0, 160.0, 100.0, 1)
        self.sp_comm_tmo = self._dspin(0.0, 60000.0, 0.0, 0)
        self._add_pair(gp, 0, 0, "快速过流保护 (A)", self.sp_ocp_fast)
        self._add_pair(gp, 0, 1, "慢速持续过流 (A)", self.sp_ocp_slow)
        self._add_pair(gp, 1, 0, "母线欠压阈值 (V)", self.sp_vmin)
        self._add_pair(gp, 1, 1, "母线过压阈值 (V)", self.sp_vmax)
        self._add_pair(gp, 2, 0, "高温软降额预警 (°C)", self.sp_temp_warn)
        self._add_pair(gp, 2, 1, "过温停机阈值 (°C)", self.sp_temp_err)
        self._add_pair(gp, 3, 0, "通讯超时看门狗 (ms)", self.sp_comm_tmo)
        left_lay.addWidget(g_prot)
        left_lay.addStretch(1)

        scroll.setWidget(left_container)
        body.addWidget(scroll, 5)

        # ---- 右侧：离线物理自整定计算器 + 理论响应预览 & 二阶陷波器预览 ----
        self.calc_tabs = QTabWidget()
        calc_tabs = self.calc_tabs

        # Tab A: 电流环极零点 + LQR DARE + ADRC 自整定（2 列紧凑表单 + 理论动态响应曲线）
        w_auto = QWidget()
        la = QVBoxLayout(w_auto)
        la.setContentsMargins(10, 10, 10, 10)
        la.setSpacing(8)
        g_motor = QGroupBox("电机物理参数（来自离线辨识或规格书）")
        gm = QGridLayout(g_motor)
        gm.setHorizontalSpacing(12)
        gm.setVerticalSpacing(7)
        self.c_rs = self._dspin(0.001, 50.0, 0.24, 4)
        self.c_ld = self._dspin(0.001, 50.0, 0.22, 4)
        self.c_lq = self._dspin(0.001, 50.0, 0.22, 4)
        self.c_bw = self._dspin(20.0, 5000.0, 600.0, 1)
        self.c_pp = self._dspin(1.0, 64.0, 7.0, 0)
        self.c_flux = self._dspin(0.0001, 1.0, 0.012, 5)
        self.c_j = self._dspin(1e-6, 1.0, 1.6e-4, 6)
        self.c_b = self._dspin(0.0, 1.0, 2.5e-4, 6)
        self._add_pair(gm, 0, 0, "相电阻 Rs (Ω)", self.c_rs)
        self._add_pair(gm, 0, 1, "期望电流带宽 (Hz)", self.c_bw)
        self._add_pair(gm, 1, 0, "d 轴电感 Ld (mH)", self.c_ld)
        self._add_pair(gm, 1, 1, "q 轴电感 Lq (mH)", self.c_lq)
        self._add_pair(gm, 2, 0, "极对数 Np", self.c_pp)
        self._add_pair(gm, 2, 1, "永磁磁链 ψf (Wb)", self.c_flux)
        self._add_pair(gm, 3, 0, "转动惯量 J (kg·m²)", self.c_j)
        self._add_pair(gm, 3, 1, "粘滞阻尼 B", self.c_b)
        la.addWidget(g_motor)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        b1 = QPushButton("计算并填入电流环 PI")
        b1.setObjectName("primaryBtn")
        b1.clicked.connect(self._calc_curr_pi)
        b2 = QPushButton("求解 LQR DARE 并填入")
        b2.setObjectName("successBtn")
        b2.clicked.connect(self._calc_lqr)
        b3 = QPushButton("计算 ADRC 参数并填入")
        b3.clicked.connect(self._calc_adrc)
        btn_row.addWidget(b1)
        btn_row.addWidget(b2)
        btn_row.addWidget(b3)
        la.addLayout(btn_row)

        self.lbl_calc_out = QLabel("输入辨识得到的 Rs/Ls/ψf/J 后，一键推导各路径理论最优增益并实时预览理论阶跃响应。")
        self.lbl_calc_out.setWordWrap(True)
        self.lbl_calc_out.setStyleSheet(
            "background-color: #080E1B; border: 1px solid #1E3252; border-left: 3px solid #22D3EE; "
            "border-radius: 7px; padding: 8px 10px; color: #BAE6FD; font-weight: 600;"
        )
        la.addWidget(self.lbl_calc_out)

        # 理论闭环阶跃动态预览图（填补右侧下半区并直观呈现阻尼/带宽特性）
        self.sim_step_plot = pg.PlotWidget()
        self.sim_step_plot.setMinimumHeight(185)
        style_plot_widget(self.sim_step_plot, title="理论闭环单位阶跃响应预览（实时解析仿真）")
        self.sim_step_plot.setLabel("bottom", "时间", units="ms")
        self.sim_step_plot.setLabel("left", "归一化响应")
        self.sim_step_plot.addItem(
            pg.InfiniteLine(pos=1.0, angle=0, movable=False, pen=pg.mkPen("#FFB020", width=1.4, style=Qt.PenStyle.DashLine))
        )
        self.sim_step_curve = self.sim_step_plot.plot(
            [],
            [],
            pen=pg.mkPen("#00E5FF", width=2.2),
            fillLevel=0.0,
            brush=make_area_brush("#00E5FF", 42),
        )
        la.addWidget(self.sim_step_plot, 1)
        calc_tabs.addTab(w_auto, "极零点 / LQR DARE / ADRC 计算器")

        # Tab B: 二阶机械谐振陷波器 Bode 预览
        w_notch = QWidget()
        ln = QVBoxLayout(w_notch)
        ln.setContentsMargins(10, 10, 10, 10)
        ln.setSpacing(8)
        fn = QFormLayout()
        self.n_f0 = self._dspin(5.0, 450.0, 120.0, 1)
        self.n_bw = self._dspin(1.0, 200.0, 25.0, 1)
        self.n_fs = self._dspin(200.0, 10000.0, 1000.0, 0)
        fn.addRow("机械谐振中心频率 f0 (Hz):", self.n_f0)
        fn.addRow("陷波 -3 dB 带宽 (Hz):", self.n_bw)
        fn.addRow("中环采样频率 fs (Hz):", self.n_fs)
        ln.addLayout(fn)

        btn_notch = QPushButton("刷新二阶陷波器幅频曲线")
        btn_notch.setObjectName("primaryBtn")
        btn_notch.clicked.connect(self._update_notch_plot)
        ln.addWidget(btn_notch)

        self.notch_plot = pg.PlotWidget()
        style_plot_widget(self.notch_plot, title="二阶机械谐振陷波器幅频特性 |H(jω)| (dB)")
        self.notch_plot.setLabel("bottom", "频率", units="Hz")
        self.notch_plot.setLabel("left", "增益", units="dB")
        self.notch_f0_line = pg.InfiniteLine(
            pos=120.0, angle=90, movable=False, pen=pg.mkPen("#FFB020", width=1.5, style=Qt.PenStyle.DashLine)
        )
        self.notch_plot.addItem(self.notch_f0_line)
        self.notch_curve = self.notch_plot.plot(
            [],
            [],
            pen=pg.mkPen("#10F5A0", width=2.2),
            fillLevel=-45.0,
            brush=make_area_brush("#10F5A0", 38),
        )
        ln.addWidget(self.notch_plot, 1)
        self._update_notch_plot()
        calc_tabs.addTab(w_notch, "机械谐振陷波器预览")

        body.addWidget(calc_tabs, 5)
        root.addLayout(body, 1)
        self._update_path_labels()
        self._preview_first_order_step(self.c_bw.value(), label="电流环 600 Hz 极零点理论阶跃")

    @staticmethod
    def _dspin(lo: float, hi: float, val: float, dec: int) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(dec)
        sp.setValue(val)
        return sp

    @staticmethod
    def _add_pair(grid: QGridLayout, row: int, half: int, label: str | QLabel, widget: QWidget) -> None:
        lbl = label if isinstance(label, QLabel) else QLabel(label)
        lbl.setStyleSheet("color: #B4C6DE; font-size: 11.5px; font-weight: 600;")
        col_base = half * 2
        grid.addWidget(lbl, row, col_base)
        grid.addWidget(widget, row, col_base + 1)

    def _preview_first_order_step(self, bw_hz: float, *, label: str, color: str = "#00E5FF") -> None:
        wn = max(1.0, 2.0 * math.pi * bw_hz)
        t_end_s = min(0.25, max(0.004, 6.0 / wn))
        t = np.linspace(0.0, t_end_s, 180)
        y = 1.0 - np.exp(-wn * t)
        self.sim_step_plot.setTitle(label, color="#CBD5E1", size="10pt", bold=True)
        self.sim_step_curve.setPen(pg.mkPen(color, width=2.2))
        self.sim_step_curve.setBrush(make_area_brush(color, 40))
        self.sim_step_curve.setData(t * 1000.0, y)

    def _preview_lqr_step(self, j: float, b: float, kt: float, k_pos: float, k_vel: float, k_int: float) -> None:
        """在 1 kHz 步长下用三态 LQI 状态空间闭环仿真单位阶跃响应并绘制。"""
        dt = 0.001
        steps = 360
        pos = 0.0
        vel = 0.0
        z_int = 0.0
        ts = np.arange(steps) * dt * 1000.0
        ys = np.zeros(steps)
        for i in range(steps):
            err = 1.0 - pos
            z_int += err * dt
            u = k_pos * err - k_vel * vel + k_int * z_int
            u = max(-12.0, min(12.0, u))
            acc = (kt * u - b * vel) / max(j, 1e-7)
            vel += acc * dt
            pos += vel * dt
            ys[i] = pos
        self.sim_step_plot.setTitle("三态位置 LQI (SDA DARE) 理论阶跃响应预览", color="#CBD5E1", size="10pt", bold=True)
        self.sim_step_curve.setPen(pg.mkPen("#10F5A0", width=2.2))
        self.sim_step_curve.setBrush(make_area_brush("#10F5A0", 42))
        self.sim_step_curve.setData(ts, ys)

    def _update_path_labels(self) -> None:
        path = self.path_combo.currentData()
        if path == "HYBRID_LQR":
            self.lbl_spd_kp.setText("速度 LQI K_vel:")
            self.lbl_spd_ki.setText("速度 LQI K_int:")
            self.lbl_pos_kp.setText("位置 LQI K_pos:")
            self.lbl_pos_ki.setText("位置 LQI K_int:")
        elif path == "ADRC":
            self.lbl_spd_kp.setText("速度 LADRC wc (Hz):")
            self.lbl_spd_ki.setText("LESO 观测 wo (Hz):")
            self.lbl_pos_kp.setText("外环位置 Kp:")
            self.lbl_pos_ki.setText("外环位置 Ki:")
        else:
            self.lbl_spd_kp.setText("速度环 Kp:")
            self.lbl_spd_ki.setText("速度环 Ki:")
            self.lbl_pos_kp.setText("位置环 Kp:")
            self.lbl_pos_ki.setText("位置环 Ki:")

    def _calc_curr_pi(self) -> None:
        res = calc_current_pi_pole_zero(
            self.c_rs.value(), self.c_ld.value() * 1e-3, self.c_lq.value() * 1e-3, self.c_bw.value()
        )
        self.sp_id_kp.setValue(res.kp_d)
        self.sp_id_ki.setValue(res.ki_d)
        self.sp_iq_kp.setValue(res.kp_q)
        self.sp_iq_ki.setValue(res.ki_q)
        self.lbl_calc_out.setText(
            f"✅ 极零点自整定完成 (BW={res.bandwidth_hz:.0f} Hz):\n"
            f"• Id: Kp={res.kp_d:.4f} V/A, Ki={res.ki_d:.1f} V/(A·s)  |  "
            f"Iq: Kp={res.kp_q:.4f} V/A, Ki={res.ki_q:.1f} V/(A·s)"
        )
        self._preview_first_order_step(res.bandwidth_hz, label=f"电流环极零点闭环阶跃预览 (BW={res.bandwidth_hz:.0f} Hz)")

    def _calc_lqr(self) -> None:
        kt = 1.5 * self.c_pp.value() * self.c_flux.value()
        rp = design_lqr_pos(self.c_j.value(), self.c_b.value(), kt)
        rs = design_lqr_speed(self.c_j.value(), self.c_b.value(), kt)
        self.path_combo.setCurrentIndex(1)
        self.sp_pos_kp.setValue(rp.k_pos)
        self.sp_pos_ki.setValue(rp.k_int)
        self.sp_spd_kp.setValue(rs.k_vel)
        self.sp_spd_ki.setValue(rs.k_int)
        self.lbl_calc_out.setText(
            f"✅ 离线双精度 SDA DARE 求解完成 (Kt={kt:.4f} N·m/A, 收敛={rp.converged and rs.converged}):\n"
            f"• 三态位置 LQI: K_pos={rp.k_pos:.4f}, K_vel={rp.k_vel:.4f}, K_int={rp.k_int:.4f}, K_acc_ff={rp.k_acc_ff:.5f}\n"
            f"• 二态速度 LQI: K_vel={rs.k_vel:.4f}, K_int={rs.k_int:.4f}"
        )
        self._preview_lqr_step(self.c_j.value(), self.c_b.value(), kt, rp.k_pos, rp.k_vel, rp.k_int)

    def _calc_adrc(self) -> None:
        kt = 1.5 * self.c_pp.value() * self.c_flux.value()
        res = calc_adrc_params(self.c_j.value(), kt, wc_hz=20.0, wo_ratio=4.0)
        self.path_combo.setCurrentIndex(2)
        self.sp_spd_kp.setValue(res.wc_hz)
        self.sp_spd_ki.setValue(res.wo_hz)
        self.lbl_calc_out.setText(
            f"✅ 速度 LADRC 参数计算完成 (Kt={kt:.4f} N·m/A):\n"
            f"• wc = {res.wc_hz:.1f} Hz, wo = {res.wo_hz:.1f} Hz\n"
            f"• 物理增益 b0 = {res.b0_si:.1f} rad/(s²·A) → 固件缩放项 adrc_b0_ms = {res.b0_ms:.4f}"
        )
        self._preview_first_order_step(res.wc_hz, label=f"速度 LADRC 闭环阶跃预览 (wc={res.wc_hz:.0f} Hz)", color="#A78BFA")

    def _update_notch_plot(self) -> None:
        freqs, db = calc_notch_bode(self.n_f0.value(), self.n_bw.value(), self.n_fs.value())
        self.notch_f0_line.setPos(self.n_f0.value())
        self.notch_curve.setData(freqs, db)

    def apply_notch_frequency(self, freq_hz: float) -> None:
        """响应示波器 FFT 主峰联动：自动切至陷波器预览页、填入中心频率并推荐 -3 dB 带宽。"""
        f0 = max(self.n_f0.minimum(), min(self.n_f0.maximum(), float(freq_hz)))
        bw = max(self.n_bw.minimum(), min(self.n_bw.maximum(), round(f0 * 0.15, 1)))
        self.calc_tabs.setCurrentIndex(1)
        self.n_f0.setValue(f0)
        self.n_bw.setValue(bw)
        self._update_notch_plot()
        self.session.statusMessage.emit(
            f"已将示波器 FFT 共振峰 f0={f0:.1f} Hz (推荐带宽 {bw:.1f} Hz) 填入机械谐振陷波器预览"
        )

    def read_all_from_device(self) -> None:
        if self.session.client is None:
            return
        c = self.session.client
        try:
            scale = c.refresh_cur_scale()
            self.sp_iq_kp.setValue(float(c.read_register("pid_iq_kp")))
            self.sp_iq_ki.setValue(float(c.read_register("pid_iq_ki")))
            self.sp_id_kp.setValue(float(c.read_register("pid_id_kp")))
            self.sp_id_ki.setValue(float(c.read_register("pid_id_ki")))
            self.sp_spd_kp.setValue(float(c.read_register("pid_speed_kp")))
            self.sp_spd_ki.setValue(float(c.read_register("pid_speed_ki")))
            self.sp_pos_kp.setValue(float(c.read_register("pid_pos_kp")))
            self.sp_pos_ki.setValue(float(c.read_register("pid_pos_ki")))
            self.sp_imax.setValue(float(c.read_register("cur_limit_max")) * scale)
            self.sp_imp_kp.setValue(float(c.read_register("imp_kp")))
            self.sp_imp_kd.setValue(float(c.read_register("imp_kd")))
            self.sp_tp_spd.setValue(float(c.read_register("tp_speed")) * COUNTS_TO_RAD)
            self.sp_tp_acc.setValue(float(c.read_register("tp_accel_s")) * COUNTS_TO_RAD)
            self.sp_tp_dec.setValue(float(c.read_register("tp_accel_e")) * COUNTS_TO_RAD)
            self.sp_tp_err.setValue(float(c.read_register("tp_max_err")) * COUNTS_TO_RAD)
            self.sp_ocp_fast.setValue(float(c.read_register("ocp_fast")) * scale)
            self.sp_ocp_slow.setValue(float(c.read_register("ocp_slow")) * scale)
            self.sp_vmin.setValue(float(c.read_register("voltage_min")) * 0.1)
            self.sp_vmax.setValue(float(c.read_register("voltage_max")) * 0.1)
            self.sp_temp_warn.setValue(float(c.read_register("temp_warn")) * 0.1)
            self.sp_temp_err.setValue(float(c.read_register("temp_err")) * 0.1)
            self.sp_comm_tmo.setValue(float(c.read_register("comm_tmo")))
            self.session.statusMessage.emit("已从驱动板同步全部控制增益、轨迹与保护参数")
        except Exception as exc:
            self.session.errorOccurred.emit(f"读取参数失败: {exc}")

    def write_all_to_device(self) -> None:
        if self.session.client is None:
            return
        c = self.session.client
        scale = c.cur_scale
        try:
            c.write_register("pid_iq_kp", self.sp_iq_kp.value())
            c.write_register("pid_iq_ki", self.sp_iq_ki.value())
            c.write_register("pid_id_kp", self.sp_id_kp.value())
            c.write_register("pid_id_ki", self.sp_id_ki.value())
            c.write_register("pid_speed_kp", self.sp_spd_kp.value())
            c.write_register("pid_speed_ki", self.sp_spd_ki.value())
            c.write_register("pid_pos_kp", self.sp_pos_kp.value())
            c.write_register("pid_pos_ki", self.sp_pos_ki.value())
            ilim = int(round(self.sp_imax.value() / scale))
            c.write_register("cur_limit_min", -ilim)
            c.write_register("cur_limit_max", ilim)
            c.write_register("imp_kp", self.sp_imp_kp.value())
            c.write_register("imp_kd", self.sp_imp_kd.value())
            c.write_register("tp_speed", int(round(self.sp_tp_spd.value() * RAD_TO_COUNTS)))
            c.write_register("tp_accel_s", int(round(self.sp_tp_acc.value() * RAD_TO_COUNTS)))
            c.write_register("tp_accel_e", int(round(self.sp_tp_dec.value() * RAD_TO_COUNTS)))
            c.write_register("tp_max_err", int(round(self.sp_tp_err.value() * RAD_TO_COUNTS)))
            c.write_register("ocp_fast", int(round(self.sp_ocp_fast.value() / scale)))
            c.write_register("ocp_slow", int(round(self.sp_ocp_slow.value() / scale)))
            c.write_register("voltage_min", int(round(self.sp_vmin.value() * 10.0)))
            c.write_register("voltage_max", int(round(self.sp_vmax.value() * 10.0)))
            c.write_register("temp_warn", int(round(self.sp_temp_warn.value() * 10.0)))
            c.write_register("temp_err", int(round(self.sp_temp_err.value() * 10.0)))
            c.write_register("comm_tmo", int(round(self.sp_comm_tmo.value())))
            self.session.statusMessage.emit("已下发全部调参项至驱动板（如需掉电保留请点击保存 Flash）")
        except Exception as exc:
            self.session.errorOccurred.emit(f"下发参数失败: {exc}")

    def _export_profile(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "导出参数快照 JSON", "wg_foc_profile.json", "JSON (*.json)")
        if not path:
            return
        data = {
            "ctrl_path": self.path_combo.currentData(),
            "pid_iq_kp": self.sp_iq_kp.value(),
            "pid_iq_ki": self.sp_iq_ki.value(),
            "pid_id_kp": self.sp_id_kp.value(),
            "pid_id_ki": self.sp_id_ki.value(),
            "pid_speed_kp": self.sp_spd_kp.value(),
            "pid_speed_ki": self.sp_spd_ki.value(),
            "pid_pos_kp": self.sp_pos_kp.value(),
            "pid_pos_ki": self.sp_pos_ki.value(),
            "i_max_a": self.sp_imax.value(),
            "imp_kp": self.sp_imp_kp.value(),
            "imp_kd": self.sp_imp_kd.value(),
            "tp_speed_rad_s": self.sp_tp_spd.value(),
            "tp_accel_rad_s2": self.sp_tp_acc.value(),
            "tp_decel_rad_s2": self.sp_tp_dec.value(),
        }
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
        self.session.statusMessage.emit(f"参数快照已导出至 {path}")

    def _import_profile(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入参数快照 JSON", "", "JSON (*.json)")
        if not path:
            return
        with open(path, encoding="utf-8") as fp:
            data = json.load(fp)
        mapping = {
            "pid_iq_kp": self.sp_iq_kp,
            "pid_iq_ki": self.sp_iq_ki,
            "pid_id_kp": self.sp_id_kp,
            "pid_id_ki": self.sp_id_ki,
            "pid_speed_kp": self.sp_spd_kp,
            "pid_speed_ki": self.sp_spd_ki,
            "pid_pos_kp": self.sp_pos_kp,
            "pid_pos_ki": self.sp_pos_ki,
            "i_max_a": self.sp_imax,
            "imp_kp": self.sp_imp_kp,
            "imp_kd": self.sp_imp_kd,
            "tp_speed_rad_s": self.sp_tp_spd,
            "tp_accel_rad_s2": self.sp_tp_acc,
            "tp_decel_rad_s2": self.sp_tp_dec,
        }
        for key, spin in mapping.items():
            if key in data:
                spin.setValue(float(data[key]))
        self.session.statusMessage.emit(f"已载入参数快照 {path}（点击【下发全部修改】应用至驱动板）")

    def build_c_header_text(self) -> str:
        """收集当前调参台参数并格式化为 WG_FOC C 头文件文本。"""
        params = {
            "pid_iq_kp": self.sp_iq_kp.value(),
            "pid_iq_ki": self.sp_iq_ki.value(),
            "pid_id_kp": self.sp_id_kp.value(),
            "pid_id_ki": self.sp_id_ki.value(),
            "pid_speed_kp": self.sp_spd_kp.value(),
            "pid_speed_ki": self.sp_spd_ki.value(),
            "pid_pos_kp": self.sp_pos_kp.value(),
            "pid_pos_ki": self.sp_pos_ki.value(),
            "max_cur_a": self.sp_imax.value(),
            "tp_vel_rad_s": self.sp_tp_spd.value(),
            "tp_acc_rad_s2": self.sp_tp_acc.value(),
            "tp_dec_rad_s2": self.sp_tp_dec.value(),
            "vbus_min_v": self.sp_vmin.value(),
            "vbus_max_v": self.sp_vmax.value(),
            "temp_max_c": self.sp_temp_err.value(),
            "notch_f0_hz": self.n_f0.value(),
            "notch_bw_hz": self.n_bw.value(),
        }
        return export_foc_config_c_header(
            params,
            ctrl_path=str(self.path_combo.currentData() or "CASCADE_PID"),
            device_info=self.session.device_info,
        )

    def _export_c_header(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 WG_FOC 固件配置 C 头文件", "wg_foc_tuned_params.h", "C Header (*.h)"
        )
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fp:
            fp.write(self.build_c_header_text())
        self.session.statusMessage.emit(f"固件配置 C 头文件已导出至 {path}")
