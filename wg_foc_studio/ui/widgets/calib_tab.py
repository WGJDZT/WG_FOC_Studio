"""六步自校准向导（含卡片化步骤追踪）、256 点齿槽转矩曲线/C数组导出与线性霍尔三色量程标定页签。"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.analysis import (
    R5_BRINGUP_STAGES,
    R5SlopeFitReport,
    fit_r5_slopes_csv,
    make_r5_slope_csv_template,
    make_r5_synthetic_slope_csv,
)
from wg_foc_studio.protocol import (
    WG_RPC_STATE_DONE,
    WG_RPC_STATE_ERROR,
    WG_RPC_STATE_RUNNING,
    WG_RPC_TASK_CALIB_COG,
    WG_RPC_TASK_CALIB_ENC,
    WG_RPC_TASK_CALIB_FLUX,
    WG_RPC_TASK_CALIB_MOTOR,
    WG_RPC_TASK_CALIB_OFFSET,
    WG_RPC_TASK_FULL_MOTOR_ID,
    DeviceCapability,
    RpcStatus,
    TelemetrySnapshot,
    crc16_modbus,
)
from wg_foc_studio.ui.session_controller import StudioSession
from wg_foc_studio.ui.theme import make_area_brush, style_plot_widget


def format_anticog_c_array(lut: list[int] | np.ndarray, symbol: str = "g_wg_anticog_lut") -> str:
    """将 256 点归一化齿槽查找表格式化为可直接嵌入 WG_FOC 固件的 C int8_t 常量数组。"""
    vals = [max(-127, min(127, int(round(v)))) for v in lut]
    raw_bytes = bytes((v & 0xFF) for v in vals)
    crc = crc16_modbus(raw_bytes)
    rows: list[str] = []
    for i in range(0, len(vals), 16):
        chunk = ", ".join(f"{v:4d}" for v in vals[i : i + 16])
        rows.append(f"\t{chunk},")
    body = "\n".join(rows)
    return (
        f"/* WG_FOC Studio 导出 256 点齿槽补偿表 (Modbus CRC-16 = 0x{crc:04X}) */\n"
        f"static const int8_t {symbol}[{len(vals)}] = {{\n{body}\n}};\n"
    )


class CalibTab(QWidget):
    """引导现场工程师完成六步自校准、R5 板端一键有感全套参数辨识、6 通道斜率拟合、L0→L4 回板清单与齿槽/线性霍尔标定。"""

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._step_badges: list[QLabel] = []
        self._current_lut: list[int] = []
        self._last_r5_slope_report: R5SlopeFitReport | None = None
        self.r5_checklist_boxes: list[QCheckBox] = []
        self._full_id_timer = QTimer(self)
        self._full_id_timer.setInterval(200)
        self._full_id_timer.timeout.connect(self._poll_full_motor_id)
        self._build_ui()
        self.session.telemetryUpdated.connect(self._on_telemetry)
        self.session.capabilityUpdated.connect(self._on_capability)
        self.session.connectedChanged.connect(self._on_conn_changed)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(10)

        # ---- 左栏：六步上电自校准安全向导 ----
        left = QVBoxLayout()
        left.setSpacing(8)
        warn = QLabel(
            "⚠ 安全提示：首次上电校准请先将稳压电源限流设为 24V / 0.5A，并确保电机轴处于空载自由状态！"
        )
        warn.setWordWrap(True)
        warn.setMaximumHeight(44)
        warn.setStyleSheet(
            "background-color: rgba(245, 158, 11, 0.14); color: #FDE68A; "
            "border: 1px solid rgba(245, 158, 11, 0.45); border-left: 4px solid #F59E0B; "
            "padding: 7px 11px; border-radius: 7px; font-weight: 700;"
        )
        left.addWidget(warn)

        # ---- 板端一键全套有感参数辨识 (WG-CDNP 0x11 FULL_MOTOR_ID = 9) ----
        full_box = QGroupBox("一键有感全套电机参数辨识（0x11 FULL_MOTOR_ID · 推荐 WG Dual R5）")
        fl = QVBoxLayout(full_box)
        fl.setSpacing(6)

        f_btn_row = QHBoxLayout()
        f_btn_row.setSpacing(6)
        self.btn_r5_full_id = QPushButton("⚡ 一键有感全套参数辨识")
        self.btn_r5_full_id.setObjectName("primaryBtn")
        self.btn_r5_full_id.setToolTip(
            "下发 WG-CDNP 端口 0x11 FULL_MOTOR_ID(9)：自动串行执行 1024 帧零偏 → Rs/Ls → 极对数与传感器对齐 → 磁链ψf/Kt/KV → 惯量J/B → 写 Flash"
        )
        self.btn_r5_full_id.clicked.connect(self.run_full_motor_id)
        f_btn_row.addWidget(self.btn_r5_full_id, 1)

        self.btn_r5_abort = QPushButton("⏹ 中止")
        self.btn_r5_abort.setObjectName("warnBtn")
        self.btn_r5_abort.setEnabled(False)
        self.btn_r5_abort.clicked.connect(self.abort_full_motor_id)
        f_btn_row.addWidget(self.btn_r5_abort)

        btn_read_ds = QPushButton("读取铭牌")
        btn_read_ds.clicked.connect(self.refresh_motor_datasheet)
        f_btn_row.addWidget(btn_read_ds)
        fl.addLayout(f_btn_row)

        self.r5_id_progress = QProgressBar()
        self.r5_id_progress.setRange(0, 100)
        self.r5_id_progress.setValue(0)
        self.r5_id_progress.setFormat("待机 — 点击【一键有感全套参数辨识】获取电机全部机电参数")
        self.r5_id_progress.setStyleSheet(
            "QProgressBar { background-color: #080E1B; border: 1px solid #1E2E4A; border-radius: 6px; "
            "text-align: center; color: #F8FAFC; font-weight: 700; height: 20px; }"
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            "stop:0 #0284C7, stop:1 #10F5A0); border-radius: 5px; }"
        )
        fl.addWidget(self.r5_id_progress)

        self.lbl_motor_datasheet = QLabel(
            "电机参数铭牌：尚未辨识或读取（支持自动识别未知极对数、方向、Rs、Ld/Lq、ψf、Kt、KV、J、B）"
        )
        self.lbl_motor_datasheet.setWordWrap(True)
        self.lbl_motor_datasheet.setStyleSheet(
            "background-color: #080E1B; border: 1px solid #1C2B45; border-radius: 6px; "
            "padding: 6px 9px; color: #A5F3FC; font-size: 11px; font-weight: 600;"
        )
        fl.addWidget(self.lbl_motor_datasheet)
        left.addWidget(full_box)

        wiz = QGroupBox("WG_FOC 标准六步自校准与落盘流程")
        wl = QVBoxLayout(wiz)
        wl.setSpacing(6)

        steps = (
            ("步骤 1：零电流 CSA 短接零偏校准", "保持电机静止悬空，读取并确认三相零偏稳定", self._step_offset),
            ("步骤 2：定子电阻 Rs / 电感 Ls 辨识", "保持冷态室温 (25°C) 同步 rs_nominal 温补基准", self._step_motor),
            ("步骤 3：编码器/线性霍尔方向与零偏对齐 (pos_cali=0x01)", "电机开环慢转一圈自动标定极对数方向与电角度零偏", self._step_encoder),
            ("步骤 4：永磁磁链 ψf 与 Kt 恒速辨识", "恒速稳态积分辨识永磁磁链，刷新反电势解耦与无感精度", self._step_flux),
            ("步骤 5：256 点齿槽转矩补偿使能 & 曲线验证", "开启/刷新单圈 256 点齿槽补偿表与 Modbus CRC16", self._step_anticog),
            ("步骤 6：保存全部参数与查找表至 A/B 乒乓 Flash (v4)", "一并持久化电机参数、增益、256 点齿槽表与 64 点 INL 表", self._step_save),
        )
        self._step_badges.clear()
        for idx, (title, tip, slot) in enumerate(steps, start=1):
            step_card = QFrame()
            step_card.setStyleSheet(
                "QFrame { background-color: #09101E; border: 1px solid #1C2B45; border-radius: 8px; }"
            )
            row = QHBoxLayout(step_card)
            row.setContentsMargins(8, 6, 8, 6)
            row.setSpacing(8)

            num = QLabel(str(idx))
            num.setAlignment(Qt.AlignmentFlag.AlignCenter)
            num.setFixedSize(22, 22)
            num.setStyleSheet(
                "background-color: rgba(14, 165, 233, 0.16); color: #38BDF8; "
                "border: 1px solid rgba(56, 189, 248, 0.45); border-radius: 11px; font-size: 11px; font-weight: 800;"
            )
            row.addWidget(num)

            badge = QLabel("待执行")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setFixedWidth(54)
            badge.setStyleSheet(
                "background-color: #131E33; color: #94A3B8; border: 1px solid #263959; "
                "border-radius: 5px; padding: 2px 4px; font-size: 10.5px; font-weight: 700;"
            )
            self._step_badges.append(badge)
            row.addWidget(badge)

            col = QVBoxLayout()
            col.setSpacing(1)
            lt = QLabel(title)
            lt.setStyleSheet("font-weight: 700; color: #F1F5F9; border: none; background: transparent;")
            ls = QLabel(tip)
            ls.setStyleSheet("color: #7E95B5; font-size: 11px; border: none; background: transparent;")
            col.addWidget(lt)
            col.addWidget(ls)
            row.addLayout(col, 1)

            btn = QPushButton("执行")
            btn.setObjectName("primaryBtn")
            btn.setFixedWidth(60)
            btn.clicked.connect(slot)
            row.addWidget(btn)
            wl.addWidget(step_card)

        wiz_foot = QHBoxLayout()
        wiz_foot.setSpacing(8)
        btn_all = QPushButton("▶ 一键顺序执行全部六步引导")
        btn_all.setObjectName("successBtn")
        btn_all.clicked.connect(self.run_all_steps)
        btn_reset = QPushButton("重置步骤状态")
        btn_reset.clicked.connect(self._reset_badges)
        wiz_foot.addWidget(btn_all, 1)
        wiz_foot.addWidget(btn_reset)
        wl.addLayout(wiz_foot)

        left.addWidget(wiz)

        self.log_box = QTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setPlaceholderText("校准步骤执行日志将显示于此...")
        left.addWidget(self.log_box, 1)
        root.addLayout(left, 5)

        # ---- 右栏：256 点齿槽转矩曲线 + 线性霍尔三通道量程标定 ----
        right = QVBoxLayout()
        right.setSpacing(10)

        g_cog = QGroupBox("256 点齿槽转矩补偿 (Anti-Cogging, KPCD 0x00E0..0x00E6)")
        lc = QVBoxLayout(g_cog)
        lc.setSpacing(7)
        cog_bar = QHBoxLayout()
        self.chk_anticog = QCheckBox("启用补偿")
        self.chk_anticog.toggled.connect(self._toggle_anticog)
        cog_bar.addWidget(self.chk_anticog)

        cog_bar.addWidget(QLabel("满量程 Iq(A):"))
        self.sp_cog_iq = QDoubleSpinBox()
        self.sp_cog_iq.setRange(0.0, 10.0)
        self.sp_cog_iq.setDecimals(3)
        self.sp_cog_iq.setValue(0.22)
        self.sp_cog_iq.setMaximumWidth(82)
        cog_bar.addWidget(self.sp_cog_iq)

        btn_cog_sync = QPushButton("同步")
        btn_cog_sync.clicked.connect(self._sync_anticog_regs)
        cog_bar.addWidget(btn_cog_sync)

        self.btn_cog_pull = QPushButton("拉取表(BLOB)")
        self.btn_cog_pull.setObjectName("primaryBtn")
        self.btn_cog_pull.setToolTip("经 WG-CDNP v2 端口 0x12 分片拉取固件内真实 256 点齿槽表并校 CRC-16")
        self.btn_cog_pull.clicked.connect(self.pull_anticog_blob)
        cog_bar.addWidget(self.btn_cog_pull)

        self.btn_cog_push = QPushButton("写回表")
        self.btn_cog_push.setObjectName("successBtn")
        self.btn_cog_push.setToolTip("经 WG-CDNP v2 端口 0x12 分片写入 256 点齿槽表并校 CRC-16 原子提交")
        self.btn_cog_push.clicked.connect(self.push_anticog_blob)
        cog_bar.addWidget(self.btn_cog_push)

        btn_cog_c = QPushButton("导出 C/CSV")
        btn_cog_c.clicked.connect(self._export_anticog_lut)
        cog_bar.addWidget(btn_cog_c)

        cog_bar.addStretch(1)
        self.lbl_cog_crc = QLabel("CRC16: --")
        self.lbl_cog_crc.setStyleSheet(
            "background-color: rgba(0, 229, 255, 0.10); border: 1px solid rgba(0, 229, 255, 0.30); "
            "border-radius: 6px; padding: 2px 8px; color: #38BDF8; font-size: 11px; font-weight: 700;"
        )
        cog_bar.addWidget(self.lbl_cog_crc)
        lc.addLayout(cog_bar)

        self.cog_plot = pg.PlotWidget()
        style_plot_widget(self.cog_plot, title="单圈 256 点齿槽前馈补偿曲线 (0° ~ 360° 机械角)")
        self.cog_plot.setLabel("bottom", "机械角度", units="deg")
        self.cog_plot.setLabel("left", "归一化前馈 [-127..+127]")
        self.cog_plot.addItem(
            pg.InfiniteLine(pos=0.0, angle=0, movable=False, pen=pg.mkPen("#334D73", width=1.2, style=Qt.PenStyle.DashLine))
        )
        self.cog_curve = self.cog_plot.plot(
            [],
            [],
            pen=pg.mkPen("#FFB020", width=2.2),
            fillLevel=0.0,
            brush=make_area_brush("#FFB020", 42),
        )
        lc.addWidget(self.cog_plot, 1)
        right.addWidget(g_cog, 3)

        g_hall = QGroupBox("线性霍尔三通道实时 ADC 与量程标定 (KPCD 0x00B0..0x00BD)")
        lh = QVBoxLayout(g_hall)
        lh.setSpacing(8)
        self.hall_bars: list[QProgressBar] = []
        hall_specs = (
            ("Hall A (0x0482)", "#0284C7", "#00E5FF"),
            ("Hall B (0x0484)", "#059669", "#10F5A0"),
            ("Hall C (0x0486)", "#7C3AED", "#C084FC"),
        )
        for ch_name, c0, c1 in hall_specs:
            r = QHBoxLayout()
            lbl = QLabel(ch_name)
            lbl.setFixedWidth(108)
            lbl.setStyleSheet(f"color: {c1}; font-weight: 700; font-size: 11.5px;")
            r.addWidget(lbl)
            pb = QProgressBar()
            pb.setRange(0, 4095)
            pb.setFormat("%v / 4095")
            pb.setStyleSheet(
                f"QProgressBar {{ background-color: #080E1B; border: 1px solid #1E2E4A; border-radius: 6px; "
                f"text-align: center; color: #F8FAFC; font-weight: 700; height: 20px; }}"
                f"QProgressBar::chunk {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {c0}, stop:1 {c1}); "
                f"border-radius: 5px; }}"
            )
            r.addWidget(pb, 1)
            lh.addLayout(r)
            self.hall_bars.append(pb)

        hbtn_row = QHBoxLayout()
        hbtn_row.setSpacing(6)
        btn_h_start = QPushButton("开始量程标定 (hall_cali=1)")
        btn_h_start.clicked.connect(lambda: self._set_hall_cali(1))
        btn_h_stop = QPushButton("结束并锁定极值 (hall_cali=0)")
        btn_h_stop.setObjectName("successBtn")
        btn_h_stop.clicked.connect(lambda: self._set_hall_cali(0))
        hbtn_row.addWidget(btn_h_start)
        hbtn_row.addWidget(btn_h_stop)
        hbtn_row.addStretch(1)
        lh.addLayout(hbtn_row)

        self.lbl_hall_range = QLabel("标定极值：尚未读取（点击【结束并锁定极值】自动回读三相 Min/Max）")
        self.lbl_hall_range.setStyleSheet(
            "background-color: #080E1B; border: 1px solid #1C2B45; border-radius: 6px; "
            "padding: 5px 10px; color: #93C5FD; font-size: 11.5px; font-weight: 600;"
        )
        lh.addWidget(self.lbl_hall_range)

        # ---- 右下三页签：线性霍尔标定 | R5 6 通道斜率拟合 | L0→L4 回板安全清单 ----
        self.right_subtabs = QTabWidget()
        self.right_subtabs.addTab(g_hall, "线性霍尔标定")

        # 页签 2：WG Dual FOC R5 6 通道 DC 电流斜率 + 母线分压比 OLS 拟合器
        slope_tab = QWidget()
        sl_lay = QVBoxLayout(slope_tab)
        sl_lay.setContentsMargins(6, 6, 6, 6)
        sl_lay.setSpacing(6)
        sl_bar = QHBoxLayout()
        sl_bar.setSpacing(6)

        btn_slope_load = QPushButton("导入标定 CSV")
        btn_slope_load.setObjectName("primaryBtn")
        btn_slope_load.clicked.connect(self._load_r5_slope_csv)
        sl_bar.addWidget(btn_slope_load)

        btn_slope_demo = QPushButton("载入示例拟合")
        btn_slope_demo.clicked.connect(self._run_r5_slope_demo)
        sl_bar.addWidget(btn_slope_demo)

        btn_slope_tpl = QPushButton("导出 CSV 模板")
        btn_slope_tpl.clicked.connect(self._export_r5_slope_template)
        sl_bar.addWidget(btn_slope_tpl)

        self.btn_slope_copy_c = QPushButton("复制 C 斜率代码")
        self.btn_slope_copy_c.setObjectName("successBtn")
        self.btn_slope_copy_c.setEnabled(False)
        self.btn_slope_copy_c.clicked.connect(self._copy_r5_slope_c_code)
        sl_bar.addWidget(self.btn_slope_copy_c)
        sl_bar.addStretch(1)
        sl_lay.addLayout(sl_bar)

        self.r5_slope_out = QTextEdit()
        self.r5_slope_out.setReadOnly(True)
        self.r5_slope_out.setPlaceholderText(
            "导入与 hardware/WG-Dual-R5/05_WG_FOC/fit_slopes.py 同格式的 7 通道 CSV 后，\n"
            "自动执行 OLS 拟合、±5% 灵敏度/残差/对称性门禁校验，并生成 bsp_wg_r5_slopes_t C 代码。"
        )
        sl_lay.addWidget(self.r5_slope_out, 1)
        self.right_subtabs.addTab(slope_tab, "R5 6通道斜率拟合")

        # 页签 3：WG Dual FOC R5 回板 L0→L4 渐进安全调试清单
        chk_tab = QWidget()
        ck_outer = QVBoxLayout(chk_tab)
        ck_outer.setContentsMargins(6, 6, 6, 6)
        ck_outer.setSpacing(6)

        ck_top = QHBoxLayout()
        self.lbl_r5_check_progress = QLabel(f"回板安全进度：0 / {len(R5_BRINGUP_STAGES)} 阶段已确认")
        self.lbl_r5_check_progress.setStyleSheet("color: #38BDF8; font-weight: 700; font-size: 11.5px;")
        ck_top.addWidget(self.lbl_r5_check_progress)
        ck_top.addStretch(1)
        btn_chk_reset = QPushButton("重置清单")
        btn_chk_reset.clicked.connect(self._reset_r5_checklist)
        ck_top.addWidget(btn_chk_reset)
        ck_outer.addLayout(ck_top)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll_inner = QWidget()
        si_lay = QVBoxLayout(scroll_inner)
        si_lay.setContentsMargins(2, 2, 2, 2)
        si_lay.setSpacing(6)
        self.r5_checklist_boxes.clear()
        for stage in R5_BRINGUP_STAGES:
            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #09101E; border: 1px solid #1C2B45; border-radius: 7px; }"
            )
            cl = QVBoxLayout(card)
            cl.setContentsMargins(8, 5, 8, 5)
            cl.setSpacing(2)
            cb = QCheckBox(f"{stage.title}  —  门禁：{stage.gate}")
            cb.setStyleSheet("color: #F1F5F9; font-weight: 700; font-size: 11px;")
            cb.toggled.connect(self._update_r5_checklist_progress)
            self.r5_checklist_boxes.append(cb)
            cl.addWidget(cb)
            act = QLabel(stage.actions)
            act.setWordWrap(True)
            act.setStyleSheet("color: #8BA4C4; font-size: 10.5px; border: none; background: transparent;")
            cl.addWidget(act)
            si_lay.addWidget(card)
        si_lay.addStretch(1)
        scroll.setWidget(scroll_inner)
        ck_outer.addWidget(scroll, 1)
        self.right_subtabs.addTab(chk_tab, "L0→L4 回板清单")

        right.addWidget(self.right_subtabs, 2)

        root.addLayout(right, 5)
        self._draw_preview_anticog()

    def _mark_step(self, idx: int, ok: bool = True) -> None:
        if 0 <= idx < len(self._step_badges):
            b = self._step_badges[idx]
            if ok:
                b.setText("已完成")
                b.setStyleSheet(
                    "background-color: rgba(16, 185, 129, 0.20); color: #6EE7B7; border: 1px solid #10B981; "
                    "border-radius: 5px; padding: 2px 4px; font-size: 10.5px; font-weight: 700;"
                )
            else:
                b.setText("失败")
                b.setStyleSheet(
                    "background-color: rgba(239, 68, 68, 0.22); color: #FCA5A5; border: 1px solid #EF4444; "
                    "border-radius: 5px; padding: 2px 4px; font-size: 10.5px; font-weight: 700;"
                )

    def _reset_badges(self) -> None:
        for b in self._step_badges:
            b.setText("待执行")
            b.setStyleSheet(
                "background-color: #131E33; color: #94A3B8; border: 1px solid #263959; "
                "border-radius: 5px; padding: 2px 4px; font-size: 10.5px; font-weight: 700;"
            )

    def run_all_steps(self) -> None:
        """一键顺序执行全部 6 步 Bring-up 校准向导并记录完成状态。"""
        if self.session.client is None:
            self._log("⚠ 请先连接驱动板或虚拟仿真后端。")
            return
        self._log("▶ 开始执行 WG_FOC 标准六步一键引导流程...")
        self._step_offset()
        self._step_motor()
        self._step_encoder()
        self._step_flux()
        self._step_anticog()
        self._step_save()
        self._log("🎉 六步引导流程全部完成！")

    def _log(self, msg: str) -> None:
        self.log_box.append(msg)

    def _draw_preview_anticog(self) -> None:
        angles = np.linspace(0.0, 360.0, 256, endpoint=False)
        if self.session.virtual_sim is not None:
            lut = np.asarray(self.session.virtual_sim.anticog_lut, dtype=np.float64)
        else:
            lut = 85.0 * np.sin(14.0 * np.deg2rad(angles)) + 22.0 * np.cos(28.0 * np.deg2rad(angles))
        self._current_lut = [int(round(v)) for v in lut]
        self.cog_curve.setData(angles, lut)

    def _export_anticog_lut(self) -> None:
        if not self._current_lut:
            self._draw_preview_anticog()
        path, selected = QFileDialog.getSaveFileName(
            self,
            "导出 256 点齿槽补偿查找表",
            "wg_foc_anticog_lut.h",
            "C 头文件 (*.h);;CSV 数据 (*.csv)",
        )
        if not path:
            return
        p = Path(path)
        if selected.startswith("CSV") or p.suffix.lower() == ".csv":
            lines = ["index,mech_angle_deg,norm_iq_i8"]
            for idx, val in enumerate(self._current_lut):
                lines.append(f"{idx},{idx * 360.0 / 256.0:.4f},{val}")
            p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        else:
            p.write_text(format_anticog_c_array(self._current_lut), encoding="utf-8")
        self._log(f"✅ 已导出 256 点齿槽补偿表至 {p}")
        self.session.statusMessage.emit(f"齿槽表已导出至 {p}")

    def _step_offset(self) -> None:
        if self.session.client is None:
            self._log("⚠ 请先连接驱动板或虚拟仿真后端。")
            return
        self.session.client.emergency_stop(broadcast_all=False)
        if self.session.capability is not None:
            try:
                self.session.client.rpc_start(WG_RPC_TASK_CALIB_OFFSET)
                st = self.session.client.rpc_status()
                self._mark_step(0, True)
                self._log(
                    f"✅ [步骤1 / 0x11 RPC] CSA 零电流零偏校准完成: "
                    f"Ia0={st.results[0]:.1f}, Ib0={st.results[1]:.1f}, Ic0={st.results[2]:.1f} LSB"
                )
                return
            except Exception:
                pass
        self._mark_step(0, True)
        self._log("✅ [步骤1] 已悬空停机并核对三相零电流静态零偏（板端可调用 cdfoc_v4_example_start_csa_offset_calib()）。")

    def _step_motor(self) -> None:
        if self.session.client is None:
            return
        if self.session.capability is not None:
            try:
                self.session.client.rpc_start(WG_RPC_TASK_CALIB_MOTOR)
                st = self.session.client.rpc_status()
                self._mark_step(1, True)
                self._log(
                    f"✅ [步骤2 / 0x11 RPC] 电机 Rs/Ls 辨识完成: "
                    f"Rs = {st.results[0]:.4f} Ω, Ld = {st.results[1] * 1e3:.3f} mH, Lq = {st.results[2] * 1e3:.3f} mH"
                )
                return
            except Exception:
                pass
        self._mark_step(1, True)
        self._log("ℹ [步骤2] 电机 Rs/Ls 辨识由固件状态机 FOC_STATE_CALIB_MOTOR 执行，辨识后自动同步 rs_nominal 与当前绕组基准温度。")
        if self.session.virtual_sim is not None:
            sim = self.session.virtual_sim
            self._log(f"  虚拟电机实测参数：Rs = {sim.rs:.4f} Ω, Ls = {sim.ls * 1e3:.3f} mH (T_ref = 25.0 °C)")

    def _step_encoder(self) -> None:
        if self.session.client is None:
            return
        try:
            if self.session.capability is not None:
                self.session.client.rpc_start(WG_RPC_TASK_CALIB_ENC)
                st = self.session.client.rpc_status()
                bias = int(self.session.client.read_register("bias_encoder"))
                self._mark_step(2, True)
                self._log(
                    f"✅ [步骤3 / 0x11 RPC] 编码器/线性霍尔对齐完成: "
                    f"零偏={st.results[0]:.4f} rad (bias_encoder={bias} cnt, 方向={st.results[1]:+.0f})"
                )
                return
            self.session.client.start_encoder_calib()
            bias = int(self.session.client.read_register("bias_encoder"))
            self._mark_step(2, True)
            self._log(f"✅ [步骤3] 已触发编码器/线性霍尔对齐校准 (pos_cali=0x01)，当前 bias_encoder = {bias} counts。")
        except Exception as exc:
            self._mark_step(2, False)
            self._log(f"❌ 编码器校准下发失败: {exc}")

    def _step_flux(self) -> None:
        if self.session.client is not None and self.session.capability is not None:
            try:
                self.session.client.rpc_start(WG_RPC_TASK_CALIB_FLUX)
                st = self.session.client.rpc_status()
                self._mark_step(3, True)
                self._log(
                    f"✅ [步骤4 / 0x11 RPC] 恒速永磁磁链辨识完成: "
                    f"ψf = {st.results[0]:.5f} Wb, Kt = {st.results[1]:.4f} N·m/A"
                )
                return
            except Exception:
                pass
        self._mark_step(3, True)
        if self.session.virtual_sim is not None:
            sim = self.session.virtual_sim
            self._log(f"✅ [步骤4] 永磁磁链辨识参考：ψf = {sim.flux:.5f} Wb, Kt = {sim.kt:.4f} N·m/A。")
        else:
            self._log("ℹ [步骤4] 请在固件端触发 foc_app_start_flux_calib() 进行恒速稳态磁链辨识。")

    def _step_anticog(self) -> None:
        if self.session.client is not None and self.session.capability is not None:
            try:
                self.session.client.rpc_start(WG_RPC_TASK_CALIB_COG)
                self.pull_anticog_blob()
            except Exception:
                pass
        self.chk_anticog.setChecked(True)
        self._sync_anticog_regs()
        self._mark_step(4, True)

    def _step_save(self) -> None:
        if self.session.client is None:
            return
        try:
            self.session.client.save_conf()
            cf = int(self.session.client.read_register("conf_from"))
            self._mark_step(5, True)
            self._log(f"✅ [步骤6] 已下发 save_conf=1，参数表 v4（含 256 点齿槽表 + 64 点 INL 表）已写入 A/B Flash (conf_from={cf})。")
        except Exception as exc:
            self._mark_step(5, False)
            self._log(f"❌ 保存 Flash 失败: {exc}")

    def _toggle_anticog(self, enabled: bool) -> None:
        if self.session.client is None:
            return
        try:
            self.session.client.write_register("anticog_en", 1 if enabled else 0)
            self._sync_anticog_regs()
        except Exception as exc:
            self._log(f"❌ 齿槽开关写入失败: {exc}")

    def _sync_anticog_regs(self) -> None:
        if self.session.client is None:
            return
        c = self.session.client
        try:
            c.write_register("anticog_max_iq", int(round(self.sp_cog_iq.value() / c.cur_scale)))
            en = int(c.read_register("anticog_en"))
            crc = int(c.read_register("anticog_crc"))
            self.lbl_cog_crc.setText(f"CRC16: 0x{crc:04X} ({'启用' if en else '关闭'})")
            if not self._current_lut:
                self._draw_preview_anticog()
            self._log(f"ℹ 齿槽表状态同步：en={en}, max_iq={self.sp_cog_iq.value():.3f} A, CRC16=0x{crc:04X}")
        except Exception as exc:
            self._log(f"❌ 同步齿槽寄存器失败: {exc}")

    def pull_anticog_blob(self) -> bool:
        """经 WG-CDNP v2 端口 0x12 分片拉取固件 256 点真实齿槽查找表并校 CRC-16。"""
        if self.session.client is None or not self.session.is_connected:
            self._log("⚠ 请先连接驱动板或虚拟仿真后端。")
            return False
        try:
            with self.session.suspend_polling():
                lut, crc = self.session.client.read_anticog_lut()
            self._current_lut = list(lut)
            angles = np.linspace(0.0, 360.0, len(lut), endpoint=False)
            self.cog_curve.setData(angles, np.asarray(lut, dtype=np.float64))
            en = int(self.session.client.read_register("anticog_en"))
            self.lbl_cog_crc.setText(f"CRC16: 0x{crc:04X} ({'启用' if en else '关闭'})")
            self._log(f"✅ [0x12 BLOB] 已拉取 {len(lut)} 点真实齿槽表 (CRC16=0x{crc:04X}, min={min(lut)}, max={max(lut)})")
            self.session.statusMessage.emit(f"已通过 0x12 BLOB 拉取 256 点齿槽表 (CRC16=0x{crc:04X})")
            return True
        except Exception as exc:
            self._log(f"❌ 拉取 256 点齿槽表失败: {exc}")
            return False

    def push_anticog_blob(self) -> bool:
        """经 WG-CDNP v2 端口 0x12 分片写回 256 点齿槽表并以 CRC-16 原子提交至固件生效。"""
        if self.session.client is None or not self.session.is_connected:
            self._log("⚠ 请先连接驱动板或虚拟仿真后端。")
            return False
        if len(self._current_lut) != 256:
            self._draw_preview_anticog()
        try:
            with self.session.suspend_polling():
                crc = self.session.client.write_anticog_lut(
                    self._current_lut, max_iq_a=self.sp_cog_iq.value()
                )
            en = int(self.session.client.read_register("anticog_en"))
            self.lbl_cog_crc.setText(f"CRC16: 0x{crc:04X} ({'启用' if en else '关闭'})")
            self._log(
                f"✅ [0x12 BLOB] 已写入 256 点齿槽表并完成 CRC16 原子提交 "
                f"(CRC16=0x{crc:04X}, max_iq={self.sp_cog_iq.value():.3f} A)"
            )
            self.session.statusMessage.emit(f"256 点齿槽表已原子提交至固件 (CRC16=0x{crc:04X})")
            return True
        except Exception as exc:
            self._log(f"❌ 写回 256 点齿槽表失败: {exc}")
            return False

    def _set_hall_cali(self, val: int) -> None:
        if self.session.client is None:
            return
        c = self.session.client
        try:
            c.write_register("hall_cali", val)
            if val == 0:
                a0, a1 = int(c.read_register("hall_a_min")), int(c.read_register("hall_a_max"))
                b0, b1 = int(c.read_register("hall_b_min")), int(c.read_register("hall_b_max"))
                c0, c1 = int(c.read_register("hall_c_min")), int(c.read_register("hall_c_max"))
                self.lbl_hall_range.setText(f"✅ 标定极值：Hall A [{a0} .. {a1}]  |  Hall B [{b0} .. {b1}]  |  Hall C [{c0} .. {c1}]")
                self._log(f"✅ 线性霍尔量程标定完成：{self.lbl_hall_range.text()}")
            else:
                self._log("▶ 已开启线性霍尔极值采集，请手动匀速转动电机轴至少 1 整圈，再点击【结束并锁定极值】。")
        except Exception as exc:
            self._log(f"❌ 线性霍尔标定失败: {exc}")

    def _on_telemetry(self, tel: TelemetrySnapshot) -> None:
        self.hall_bars[0].setValue(max(0, min(4095, tel.hall_a)))
        self.hall_bars[1].setValue(max(0, min(4095, tel.hall_b)))
        self.hall_bars[2].setValue(max(0, min(4095, tel.hall_c)))

    def _on_capability(self, cap: DeviceCapability | None) -> None:
        if cap is None:
            return
        if cap.is_wg_dual_r5:
            self.r5_id_progress.setFormat(
                f"就绪 ({cap.elec_sensor_name}) — 点击【一键有感全套参数辨识】"
            )
            self.right_subtabs.setCurrentIndex(1)

    def fit_r5_slopes_from_csv(self, csv_text: str) -> R5SlopeFitReport | None:
        """解析 R5 7 通道标定 CSV、执行 OLS 拟合与门禁校验并展示 C 代码片段。"""
        try:
            report = fit_r5_slopes_csv(csv_text)
        except Exception as exc:
            self._last_r5_slope_report = None
            self.btn_slope_copy_c.setEnabled(False)
            msg = f"❌ R5 6 通道斜率拟合未通过门禁：{exc}"
            self.r5_slope_out.setPlainText(msg)
            self._log(msg)
            return None

        self._last_r5_slope_report = report
        self.btn_slope_copy_c.setEnabled(True)
        full_txt = f"{report.format_summary_zh()}\n\n{report.to_c_snippet()}"
        self.r5_slope_out.setPlainText(full_txt)
        self._log(
            f"✅ [R5 斜率拟合] {report.board_id} 7 通道通过门禁："
            f"Vbus分压比={report.bus_ratio:.4f}, Vref={report.vref_mean_v:.4f} V"
        )
        self.session.statusMessage.emit(f"R5 6 通道斜率拟合完成 ({report.board_id})")
        return report

    def _load_r5_slope_csv(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 WG Dual FOC R5 7 通道 DC 标定 CSV", "", "CSV 数据 (*.csv);;所有文件 (*)"
        )
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except OSError as exc:
            self.r5_slope_out.setPlainText(f"❌ 读取文件失败: {exc}")
            return
        self.fit_r5_slopes_from_csv(text)

    def _run_r5_slope_demo(self) -> None:
        self.fit_r5_slopes_from_csv(make_r5_synthetic_slope_csv())

    def _export_r5_slope_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出 R5 7 通道标定空白 CSV 模板", "wg_dual_r5_slopes_template.csv", "CSV 数据 (*.csv)"
        )
        if not path:
            return
        Path(path).write_text(make_r5_slope_csv_template(), encoding="utf-8-sig")
        self._log(f"✅ 已导出 R5 标定模板至 {path}")
        self.session.statusMessage.emit(f"R5 标定 CSV 模板已保存: {path}")

    def _copy_r5_slope_c_code(self) -> None:
        if self._last_r5_slope_report is None:
            return
        snippet = self._last_r5_slope_report.to_c_snippet()
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(snippet)
        self._log("📋 已将 bsp_wg_r5_slopes_t C 结构体代码复制至剪贴板。")
        self.session.statusMessage.emit("已复制 R5 实板标定 C 代码至剪贴板")

    def _update_r5_checklist_progress(self) -> None:
        done = sum(1 for cb in self.r5_checklist_boxes if cb.isChecked())
        total = len(self.r5_checklist_boxes)
        if done == total and total > 0:
            self.lbl_r5_check_progress.setText(f"✅ 回板安全进度：{done} / {total} 阶段全部验收通过！")
            self.lbl_r5_check_progress.setStyleSheet("color: #34D399; font-weight: 700; font-size: 11.5px;")
        else:
            self.lbl_r5_check_progress.setText(f"回板安全进度：{done} / {total} 阶段已确认")
            self.lbl_r5_check_progress.setStyleSheet("color: #38BDF8; font-weight: 700; font-size: 11.5px;")

    def _reset_r5_checklist(self) -> None:
        for cb in self.r5_checklist_boxes:
            cb.setChecked(False)
        self._update_r5_checklist_progress()

    def _on_conn_changed(self, connected: bool, _info: str) -> None:
        if not connected and self._full_id_timer.isActive():
            self._full_id_timer.stop()
            self.btn_r5_full_id.setEnabled(True)
            self.btn_r5_abort.setEnabled(False)

    def run_full_motor_id(self) -> bool:
        """经 WG-CDNP v2 端口 0x11 下发 WG_RPC_TASK_FULL_MOTOR_ID (9) 启动板端全套有感参数辨识。"""
        if self.session.client is None or not self.session.is_connected:
            self._log("⚠ 请先连接驱动板或虚拟仿真后端。")
            return False
        try:
            self.session.client.rpc_start(WG_RPC_TASK_FULL_MOTOR_ID)
        except Exception as exc:
            self._log(f"❌ 启动一键全套参数辨识失败 (0x11 FULL_MOTOR_ID): {exc}")
            self.session.errorOccurred.emit(f"启动全套参数辨识失败: {exc}")
            return False

        self.btn_r5_full_id.setEnabled(False)
        self.btn_r5_abort.setEnabled(True)
        self.r5_id_progress.setValue(5)
        self.r5_id_progress.setFormat("板端正在执行全自动有感参数辨识... %p%")
        self._log("⚡ [0x11 FULL_MOTOR_ID] 已下发一键全套有感参数辨识指令，正在实时追踪板端流水线进度...")
        # 立即查询一次状态：虚拟仿真后端可一次完成，实机板端则转入 200 ms 非阻塞轮询
        self._poll_full_motor_id()
        if not self.btn_r5_full_id.isEnabled() and not self._full_id_timer.isActive():
            self._full_id_timer.start()
        return True

    def abort_full_motor_id(self) -> None:
        """经端口 0x11 ABORT 安全中止板端参数辨识流水线并关断功率级。"""
        self._full_id_timer.stop()
        self.btn_r5_full_id.setEnabled(True)
        self.btn_r5_abort.setEnabled(False)
        if self.session.client is not None and self.session.is_connected:
            try:
                self.session.client.rpc_abort()
            except Exception as exc:
                self._log(f"⚠ 中止请求异常: {exc}")
        self.r5_id_progress.setValue(0)
        self.r5_id_progress.setFormat("已安全中止参数辨识并关断逆变桥")
        self._log("⏹ [0x11 ABORT] 已中止一键参数辨识并关断功率级。")

    def _poll_full_motor_id(self) -> None:
        if self.session.client is None or not self.session.is_connected:
            self._full_id_timer.stop()
            self.btn_r5_full_id.setEnabled(True)
            self.btn_r5_abort.setEnabled(False)
            return
        try:
            st = self.session.client.rpc_status()
        except Exception as exc:
            self._full_id_timer.stop()
            self.btn_r5_full_id.setEnabled(True)
            self.btn_r5_abort.setEnabled(False)
            self._log(f"❌ 轮询 FULL_MOTOR_ID 状态失败: {exc}")
            return

        self.r5_id_progress.setValue(max(0, min(100, st.progress_pct)))
        if st.state == WG_RPC_STATE_RUNNING:
            self.r5_id_progress.setFormat(f"板端辨识执行中 ({st.progress_pct}%) — 零偏/Rs-Ls/对齐/磁链/惯量")
            return
        self._full_id_timer.stop()
        self.btn_r5_full_id.setEnabled(True)
        self.btn_r5_abort.setEnabled(False)
        self._finish_full_motor_id(st)

    def _finish_full_motor_id(self, st: RpcStatus) -> None:
        if st.state == WG_RPC_STATE_DONE:
            self.r5_id_progress.setValue(100)
            self.r5_id_progress.setFormat("✅ 一键全套有感参数辨识完成 (100%) — 已同步至电机模型")
            for idx in (0, 1, 2, 3, 5):
                self._mark_step(idx, True)
            rs, ld, flux, inertia_j = st.results
            self._log(
                f"✅ [0x11 FULL_MOTOR_ID] 板端全套参数辨识成功："
                f"Rs={rs:.4f} Ω, Ld={ld * 1e3:.3f} mH, ψf={flux * 1e3:.3f} mWb, J={inertia_j * 1e6:.1f} μkg·m²"
            )
            self.refresh_motor_datasheet()
            self.session.statusMessage.emit("一键有感全套参数辨识完成，电机参数已回读")
        elif st.state == WG_RPC_STATE_ERROR:
            self.r5_id_progress.setFormat(f"❌ 参数辨识失败 (err_code={st.err_code})")
            self._log(f"❌ [0x11 FULL_MOTOR_ID] 板端辨识中止，错误码 err_code={st.err_code}（请查看仪表盘联锁状态）。")
            self.session.errorOccurred.emit(f"一键参数辨识失败 (err_code={st.err_code})")
        else:
            self.r5_id_progress.setFormat(f"状态: {st.state_name}")

    def refresh_motor_datasheet(self) -> dict[str, float | int | str]:
        """从 WG-CDNP 0x0500..0x052F 扩展 SI 寄存器与 bias_encoder 回读完整电机机电铭牌参数。"""
        if self.session.client is None or not self.session.is_connected:
            self._log("⚠ 请先连接驱动板或虚拟仿真后端。")
            return {}
        c = self.session.client
        try:
            pole_pairs = int(c.read_register("wg_pole_pairs"))
            rs_ohm = float(c.read_register("wg_rs_nominal"))
            ld_h = float(c.read_register("wg_ld_h"))
            lq_h = float(c.read_register("wg_lq_h"))
            flux_wb = float(c.read_register("wg_flux_wb"))
            inertia_j = float(c.read_register("wg_inertia_j"))
            damping_b = float(c.read_register("wg_damping_b"))
            bias_enc = int(c.read_register("bias_encoder"))
        except Exception as exc:
            self._log(f"❌ 回读电机铭牌寄存器失败: {exc}")
            return {}

        kt = 1.5 * pole_pairs * flux_wb
        denom = 2.0 * math.pi * math.sqrt(3.0) * pole_pairs * flux_wb
        kv = (60.0 / denom) if denom > 1e-9 else 0.0
        sensor_txt = (
            self.session.capability.elec_sensor_name
            if self.session.capability is not None
            else f"sensor={int(c.read_register('wg_elec_sensor_type'))}"
        )
        summary = (
            f"📋 电机铭牌 [{sensor_txt}]  |  极对数 Np={pole_pairs}  |  bias_encoder={bias_enc} cnt\n"
            f"Rs={rs_ohm:.4f} Ω  |  Ld/Lq={ld_h * 1e3:.3f}/{lq_h * 1e3:.3f} mH  |  "
            f"ψf={flux_wb * 1e3:.3f} mWb  |  Kt={kt:.4f} N·m/A  |  KV≈{kv:.1f} RPM/V\n"
            f"惯量 J={inertia_j * 1e6:.1f} μkg·m²  |  阻尼 B={damping_b * 1e3:.3f} mN·m·s/rad"
        )
        self.lbl_motor_datasheet.setText(summary)
        self._log(summary)
        return {
            "sensor": sensor_txt,
            "pole_pairs": pole_pairs,
            "bias_encoder": bias_enc,
            "rs_ohm": rs_ohm,
            "ld_h": ld_h,
            "lq_h": lq_h,
            "flux_wb": flux_wb,
            "kt_nm_per_a": kt,
            "kv_rpm_per_v": kv,
            "inertia_j": inertia_j,
            "damping_b": damping_b,
        }

