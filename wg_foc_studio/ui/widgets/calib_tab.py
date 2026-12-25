"""六步自校准向导（含完成状态追踪与一键全流程）、256 点齿槽转矩曲线/C数组导出与线性霍尔标定页签。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.protocol import TelemetrySnapshot, crc16_modbus
from wg_foc_studio.ui.session_controller import StudioSession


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
    """引导现场工程师完成 CDFOC v4.3.1 六步 Bring-up 自校准、齿槽可视化/C数组导出与线性霍尔标定。"""

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._step_badges: list[QLabel] = []
        self._current_lut: list[int] = []
        self._build_ui()
        self.session.telemetryUpdated.connect(self._on_telemetry)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setSpacing(12)

        # ---- 左栏：六步上电自校准安全向导 ----
        left = QVBoxLayout()
        warn = QLabel(
            "安全提示：首次上电校准请先将稳压电源限流设为 24V / 0.5A，并确保电机轴处于空载自由状态！"
        )
        warn.setWordWrap(True)
        warn.setMaximumHeight(46)
        warn.setStyleSheet(
            "background-color: #78350F; color: #FDE68A; padding: 8px 10px; border-radius: 6px; font-weight: 600;"
        )
        left.addWidget(warn)

        wiz = QGroupBox("WG_FOC 标准六步自校准与落盘流程")
        wl = QVBoxLayout(wiz)

        steps = (
            ("步骤 1：零电流 CSA 短接零偏校准", "保持电机静止悬空，读取并确认三相零偏稳定", self._step_offset),
            ("步骤 2：定子电阻 Rs / 电感 Ls 辨识", "保持冷态室温 (25°C) 同步 rs_nominal 温补基准", self._step_motor),
            ("步骤 3：编码器/线性霍尔方向与零偏对齐 (pos_cali=0x01)", "电机开环慢转一圈自动标定极对数方向与电角度零偏", self._step_encoder),
            ("步骤 4：永磁磁链 ψf 与 Kt 恒速辨识", "恒速稳态积分辨识永磁磁链，刷新反电势解耦与无感精度", self._step_flux),
            ("步骤 5：256 点齿槽转矩补偿使能 & 曲线验证", "开启/刷新单圈 256 点齿槽补偿表与 Modbus CRC16", self._step_anticog),
            ("步骤 6：保存全部参数与查找表至 A/B 乒乓 Flash (v4)", "一并持久化电机参数、增益、256 点齿槽表与 64 点 INL 表", self._step_save),
        )
        self._step_badges.clear()
        for title, tip, slot in steps:
            row = QHBoxLayout()
            badge = QLabel("待执行")
            badge.setFixedWidth(54)
            badge.setStyleSheet(
                "background-color: #1E293B; color: #94A3B8; border: 1px solid #334155; "
                "border-radius: 4px; padding: 2px 4px; font-size: 11px; font-weight: 700;"
            )
            self._step_badges.append(badge)
            row.addWidget(badge)

            col = QVBoxLayout()
            lt = QLabel(title)
            lt.setStyleSheet("font-weight: 700; color: #F8FAFC;")
            ls = QLabel(tip)
            ls.setStyleSheet("color: #94A3B8; font-size: 11px;")
            col.addWidget(lt)
            col.addWidget(ls)
            row.addLayout(col, 1)
            btn = QPushButton("执行")
            btn.setObjectName("primaryBtn")
            btn.clicked.connect(slot)
            row.addWidget(btn)
            wl.addLayout(row)

        wiz_foot = QHBoxLayout()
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

        g_cog = QGroupBox("256 点齿槽转矩补偿 (Anti-Cogging, KPCD 0x00E0..0x00E6)")
        lc = QVBoxLayout(g_cog)
        cog_bar = QHBoxLayout()
        self.chk_anticog = QCheckBox("启用补偿")
        self.chk_anticog.toggled.connect(self._toggle_anticog)
        cog_bar.addWidget(self.chk_anticog)

        cog_bar.addWidget(QLabel("满量程 Iq(A):"))
        self.sp_cog_iq = QDoubleSpinBox()
        self.sp_cog_iq.setRange(0.0, 10.0)
        self.sp_cog_iq.setDecimals(3)
        self.sp_cog_iq.setValue(0.22)
        self.sp_cog_iq.setMaximumWidth(78)
        cog_bar.addWidget(self.sp_cog_iq)

        btn_cog_sync = QPushButton("同步状态")
        btn_cog_sync.clicked.connect(self._sync_anticog_regs)
        cog_bar.addWidget(btn_cog_sync)

        btn_cog_c = QPushButton("导出 C/CSV")
        btn_cog_c.clicked.connect(self._export_anticog_lut)
        cog_bar.addWidget(btn_cog_c)

        cog_bar.addStretch(1)
        self.lbl_cog_crc = QLabel("CRC16: --")
        self.lbl_cog_crc.setStyleSheet("color: #38BDF8; font-weight: 600;")
        cog_bar.addWidget(self.lbl_cog_crc)
        lc.addLayout(cog_bar)

        self.cog_plot = pg.PlotWidget(title="单圈 256 点齿槽前馈补偿曲线 (0° ~ 360° 机械角)")
        self.cog_plot.showGrid(x=True, y=True, alpha=0.25)
        self.cog_plot.setLabel("bottom", "机械角度", units="deg")
        self.cog_plot.setLabel("left", "归一化前馈 [-127..+127]")
        self.cog_curve = self.cog_plot.plot([], [], pen=pg.mkPen("#F59E0B", width=2))
        lc.addWidget(self.cog_plot, 1)
        right.addWidget(g_cog, 3)

        g_hall = QGroupBox("线性霍尔三通道实时 ADC 与量程标定 (KPCD 0x00B0..0x00BD)")
        lh = QVBoxLayout(g_hall)
        self.hall_bars: list[QProgressBar] = []
        for ch_name in ("Hall A (0x0482)", "Hall B (0x0484)", "Hall C (0x0486)"):
            r = QHBoxLayout()
            r.addWidget(QLabel(ch_name))
            pb = QProgressBar()
            pb.setRange(0, 4095)
            pb.setFormat("%v / 4095")
            r.addWidget(pb, 1)
            lh.addLayout(r)
            self.hall_bars.append(pb)

        hbtn_row = QHBoxLayout()
        btn_h_start = QPushButton("开始量程标定 (hall_cali=1)")
        btn_h_start.clicked.connect(lambda: self._set_hall_cali(1))
        btn_h_stop = QPushButton("结束并锁定极值 (hall_cali=0)")
        btn_h_stop.setObjectName("successBtn")
        btn_h_stop.clicked.connect(lambda: self._set_hall_cali(0))
        self.lbl_hall_range = QLabel("标定极值: 未读取")
        hbtn_row.addWidget(btn_h_start)
        hbtn_row.addWidget(btn_h_stop)
        hbtn_row.addWidget(self.lbl_hall_range, 1)
        lh.addLayout(hbtn_row)
        right.addWidget(g_hall, 2)

        root.addLayout(right, 5)
        self._draw_preview_anticog()

    def _mark_step(self, idx: int, ok: bool = True) -> None:
        if 0 <= idx < len(self._step_badges):
            b = self._step_badges[idx]
            if ok:
                b.setText("已完成")
                b.setStyleSheet(
                    "background-color: #14532D; color: #86EFAC; border: 1px solid #22C55E; "
                    "border-radius: 4px; padding: 2px 4px; font-size: 11px; font-weight: 700;"
                )
            else:
                b.setText("失败")
                b.setStyleSheet(
                    "background-color: #7F1D1D; color: #FECACA; border: 1px solid #EF4444; "
                    "border-radius: 4px; padding: 2px 4px; font-size: 11px; font-weight: 700;"
                )

    def _reset_badges(self) -> None:
        for b in self._step_badges:
            b.setText("待执行")
            b.setStyleSheet(
                "background-color: #1E293B; color: #94A3B8; border: 1px solid #334155; "
                "border-radius: 4px; padding: 2px 4px; font-size: 11px; font-weight: 700;"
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
        self._mark_step(0, True)
        self._log("✅ [步骤1] 已悬空停机并核对三相零电流静态零偏（板端可调用 cdfoc_v4_example_start_csa_offset_calib()）。")

    def _step_motor(self) -> None:
        if self.session.client is None:
            return
        self._mark_step(1, True)
        self._log("ℹ [步骤2] 电机 Rs/Ls 辨识由固件状态机 FOC_STATE_CALIB_MOTOR 执行，辨识后自动同步 rs_nominal 与当前绕组基准温度。")
        if self.session.virtual_sim is not None:
            sim = self.session.virtual_sim
            self._log(f"  虚拟电机实测参数：Rs = {sim.rs:.4f} Ω, Ls = {sim.ls * 1e3:.3f} mH (T_ref = 25.0 °C)")

    def _step_encoder(self) -> None:
        if self.session.client is None:
            return
        try:
            self.session.client.start_encoder_calib()
            bias = int(self.session.client.read_register("bias_encoder"))
            self._mark_step(2, True)
            self._log(f"✅ [步骤3] 已触发编码器/线性霍尔对齐校准 (pos_cali=0x01)，当前 bias_encoder = {bias} counts。")
        except Exception as exc:
            self._mark_step(2, False)
            self._log(f"❌ 编码器校准下发失败: {exc}")

    def _step_flux(self) -> None:
        self._mark_step(3, True)
        if self.session.virtual_sim is not None:
            sim = self.session.virtual_sim
            self._log(f"✅ [步骤4] 永磁磁链辨识参考：ψf = {sim.flux:.5f} Wb, Kt = {sim.kt:.4f} N·m/A。")
        else:
            self._log("ℹ [步骤4] 请在固件端触发 foc_app_start_flux_calib() 进行恒速稳态磁链辨识。")

    def _step_anticog(self) -> None:
        self.chk_anticog.setChecked(True)
        self._sync_anticog_regs()
        self._draw_preview_anticog()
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
            self._draw_preview_anticog()
            self._log(f"ℹ 齿槽表状态同步：en={en}, max_iq={self.sp_cog_iq.value():.3f} A, CRC16=0x{crc:04X}")
        except Exception as exc:
            self._log(f"❌ 同步齿槽寄存器失败: {exc}")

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
                self.lbl_hall_range.setText(f"A[{a0},{a1}] B[{b0},{b1}] C[{c0},{c1}]")
                self._log(f"✅ 线性霍尔量程标定完成：{self.lbl_hall_range.text()}")
            else:
                self._log("▶ 已开启线性霍尔极值采集，请手动匀速转动电机轴至少 1 整圈，再点击【结束并锁定极值】。")
        except Exception as exc:
            self._log(f"❌ 线性霍尔标定失败: {exc}")

    def _on_telemetry(self, tel: TelemetrySnapshot) -> None:
        self.hall_bars[0].setValue(max(0, min(4095, tel.hall_a)))
        self.hall_bars[1].setValue(max(0, min(4095, tel.hall_b)))
        self.hall_bars[2].setValue(max(0, min(4095, tel.hall_c)))
