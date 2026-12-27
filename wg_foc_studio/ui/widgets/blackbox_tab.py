"""64 帧故障黑匣子（Blackbox）多历史快照管理、三联同步游标回放与故障后区段红晕高亮页签。"""

from __future__ import annotations

import time
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.protocol import (
    BlackboxCapture,
    decode_foc_fault_flags,
    format_foc_fault_summary,
    parse_blackbox_text,
)
from wg_foc_studio.ui.session_controller import StudioSession
from wg_foc_studio.ui.theme import make_area_brush, style_plot_widget


class BlackboxTab(QWidget):
    """还原 WG_FOC 致命故障前 75% + 后 25% 共 64 帧高速现场录波，支持多轮历史归档与点击行联动游标。"""

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._capture: BlackboxCapture | None = None
        self._history: list[tuple[str, BlackboxCapture]] = []
        self._build_ui()
        self.session.blackboxCaptured.connect(self.load_capture)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        root.setSpacing(7)

        # ---- 顶部控制条卡片 ----
        bar_card = QFrame()
        bar_card.setObjectName("surfaceCard")
        bar = QHBoxLayout(bar_card)
        bar.setContentsMargins(10, 6, 10, 6)
        bar.setSpacing(8)
        bar.addWidget(QLabel("历史快照:"))
        self.history_combo = QComboBox()
        self.history_combo.setMinimumWidth(230)
        self.history_combo.addItem("(暂无已捕获黑匣子)")
        self.history_combo.currentIndexChanged.connect(self._on_history_selected)
        bar.addWidget(self.history_combo)

        self.lbl_summary = QLabel("支持 PB10 自动捕获或通过单根 RS-485 总线 (0x12 BLOB) 随时拉取 64 帧黑匣子...")
        self.lbl_summary.setStyleSheet("color: #FDE68A; font-weight: 700;")
        bar.addWidget(self.lbl_summary, 1)

        self.btn_pull_blob = QPushButton("单总线拉取 (0x12 BLOB)")
        self.btn_pull_blob.setObjectName("successBtn")
        self.btn_pull_blob.setToolTip("无需连接 PB10 串口，直接经主 RS-485/CDBUS 端口 0x12 分片拉取 64 帧二进制黑匣子")
        self.btn_pull_blob.clicked.connect(self.pull_from_device_blob)
        bar.addWidget(self.btn_pull_blob)

        self.btn_rearm_bb = QPushButton("重装待命")
        self.btn_rearm_bb.setObjectName("warnBtn")
        self.btn_rearm_bb.setToolTip("发送 WG-CDNP 0x11 RPC (REARM_BB) 解除冻结并恢复循环录波")
        self.btn_rearm_bb.clicked.connect(self.rearm_device_blackbox)
        bar.addWidget(self.btn_rearm_bb)

        btn_load = QPushButton("导入 CSV")
        btn_load.setObjectName("primaryBtn")
        btn_load.clicked.connect(self._on_import)
        bar.addWidget(btn_load)

        btn_save = QPushButton("导出 CSV")
        btn_save.clicked.connect(self._on_export)
        bar.addWidget(btn_save)
        root.addWidget(bar_card)

        self.lbl_advice = QLabel("提示：点击下方表格任意一行，上方三联同步波形将以电光青游标联动定位该帧瞬间（红色阴影区为触发后 25% 录波）。")
        self.lbl_advice.setWordWrap(True)
        self.lbl_advice.setStyleSheet(
            "background-color: #0D1628; border: 1px solid #223454; border-left: 4px solid #F59E0B; "
            "border-radius: 7px; padding: 6px 10px; color: #E2E8F0; font-weight: 600;"
        )
        root.addWidget(self.lbl_advice)

        splitter = QSplitter(Qt.Orientation.Vertical)

        # 上半区：三联同步时间轴图（电流 / 电压 / 母线与转速）
        plot_wrap = QWidget()
        pl = QVBoxLayout(plot_wrap)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(6)

        self.p_curr = pg.PlotWidget()
        self.p_volt = pg.PlotWidget()
        self.p_bus = pg.PlotWidget()
        style_plot_widget(self.p_curr, title="d / q 轴电流 (Id / Iq, A)")
        style_plot_widget(self.p_volt, title="d / q 轴电压 (Ud / Uq, V)")
        style_plot_widget(self.p_bus, title="母线电压 Vbus (V) & 机械转速 (rad/s)")
        self.p_volt.setXLink(self.p_curr)
        self.p_bus.setXLink(self.p_curr)

        for p in (self.p_curr, self.p_volt, self.p_bus):
            leg = p.addLegend(offset=(10, 6), colCount=2)
            leg.setBrush(pg.mkBrush(10, 17, 32, 185))
            leg.setPen(pg.mkPen("#1F3252"))

        self.c_iq_fill = self.p_curr.plot([], [], pen=None, fillLevel=0.0, brush=make_area_brush("#10F5A0", 30))
        self.c_id = self.p_curr.plot([], [], pen=pg.mkPen("#00E5FF", width=2.0), name="Id (A)")
        self.c_iq = self.p_curr.plot([], [], pen=pg.mkPen("#10F5A0", width=2.0), name="Iq (A)")
        self.c_uq_fill = self.p_volt.plot([], [], pen=None, fillLevel=0.0, brush=make_area_brush("#FF4D8D", 28))
        self.c_ud = self.p_volt.plot([], [], pen=pg.mkPen("#FFB020", width=2.0), name="Ud (V)")
        self.c_uq = self.p_volt.plot([], [], pen=pg.mkPen("#FF4D8D", width=2.0), name="Uq (V)")
        self.c_vbus = self.p_bus.plot([], [], pen=pg.mkPen("#A78BFA", width=2.0), name="Vbus (V)")
        self.c_spd = self.p_bus.plot([], [], pen=pg.mkPen("#2DD4BF", width=2.0), name="Speed (rad/s)")

        self._trig_lines: list[pg.InfiniteLine] = []
        self._inspect_lines: list[pg.InfiniteLine] = []
        self._post_regions: list[pg.LinearRegionItem] = []
        for p in (self.p_curr, self.p_volt, self.p_bus):
            region = pg.LinearRegionItem(
                values=[0, 0],
                movable=False,
                brush=pg.mkBrush(239, 68, 68, 28),
                pen=pg.mkPen(None),
            )
            region.setVisible(False)
            p.addItem(region)
            self._post_regions.append(region)

            trig_line = pg.InfiniteLine(
                pos=0,
                angle=90,
                movable=False,
                pen=pg.mkPen("#EF4444", width=2.0, style=Qt.PenStyle.DashLine),
            )
            trig_line.setVisible(False)
            p.addItem(trig_line)
            self._trig_lines.append(trig_line)

            inspect_line = pg.InfiniteLine(
                pos=0,
                angle=90,
                movable=False,
                pen=pg.mkPen("#00E5FF", width=1.8, style=Qt.PenStyle.DotLine),
            )
            inspect_line.setVisible(False)
            p.addItem(inspect_line)
            self._inspect_lines.append(inspect_line)
            pl.addWidget(p)

        splitter.addWidget(plot_wrap)

        # 下半区：64 帧逐帧明细表（点击任意行同步联动上方三联游标）
        self.table = QTableWidget(0, 10)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setHorizontalHeaderLabels(
            ["帧号", "Id (A)", "Iq (A)", "Ud (V)", "Uq (V)", "Vbus (V)", "电角 (rad)", "转速 (rad/s)", "故障掩码", "中文故障解析"]
        )
        self.table.horizontalHeader().setSectionResizeMode(9, QHeaderView.ResizeMode.Stretch)
        for col, w in ((0, 54), (1, 70), (2, 70), (3, 70), (4, 70), (5, 76), (6, 78), (7, 86), (8, 98)):
            self.table.setColumnWidth(col, w)
        self.table.currentCellChanged.connect(self._on_row_selected)
        splitter.addWidget(self.table)
        splitter.setStretchFactor(0, 5)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([450, 210])
        root.addWidget(splitter, 1)

    @property
    def history_count(self) -> int:
        return len(self._history)

    def load_capture(self, capture: BlackboxCapture, *, record_history: bool = True) -> None:
        if not capture.frames:
            return
        if record_history:
            stamp = time.strftime("%H:%M:%S")
            summary = format_foc_fault_summary(capture.combined_fault_mask)
            label = f"#{len(self._history) + 1} [{stamp}] {summary} ({len(capture.frames)}帧)"
            self._history.append((label, capture))
            self.history_combo.blockSignals(True)
            if len(self._history) == 1:
                self.history_combo.clear()
            self.history_combo.addItem(label)
            self.history_combo.setCurrentIndex(len(self._history) - 1)
            self.history_combo.blockSignals(False)

        self._render_capture(capture)

    def _on_history_selected(self, idx: int) -> None:
        if 0 <= idx < len(self._history):
            self._render_capture(self._history[idx][1])

    def _render_capture(self, capture: BlackboxCapture) -> None:
        self._capture = capture
        frames = capture.frames
        if not frames:
            return
        xs = [f.idx for f in frames]
        iqs = [f.iq_a for f in frames]
        uqs = [f.uq_v for f in frames]
        self.c_iq_fill.setData(xs, iqs)
        self.c_id.setData(xs, [f.id_a for f in frames])
        self.c_iq.setData(xs, iqs)
        self.c_uq_fill.setData(xs, uqs)
        self.c_ud.setData(xs, [f.ud_v for f in frames])
        self.c_uq.setData(xs, uqs)
        self.c_vbus.setData(xs, [f.vbus_v for f in frames])
        self.c_spd.setData(xs, [f.mech_speed_rad_s for f in frames])

        trig = capture.trigger_index
        for line, reg in zip(self._trig_lines, self._post_regions, strict=False):
            if trig is not None:
                t_idx = frames[trig].idx
                line.setPos(t_idx)
                line.setVisible(True)
                reg.setRegion([t_idx, frames[-1].idx])
                reg.setVisible(True)
            else:
                line.setVisible(False)
                reg.setVisible(False)
        for line in self._inspect_lines:
            line.setVisible(False)

        mask = capture.combined_fault_mask
        trig_txt = f"触发帧 idx={frames[trig].idx}" if trig is not None else "无致命触发标记"
        self.lbl_summary.setText(
            f"🔥 已捕获故障黑匣子：{len(frames)} 帧 | {trig_txt} | {format_foc_fault_summary(mask)}"
        )

        infos = decode_foc_fault_flags(mask)
        if infos:
            tips = "；".join(f"[{it.zh_name}] {it.suggestion}" for it in infos)
            self.lbl_advice.setText(f"排障建议：{tips}")
        else:
            self.lbl_advice.setText("当前黑匣子录波帧中未包含致命故障位。")

        self.table.blockSignals(True)
        self.table.setRowCount(len(frames))
        for r, f in enumerate(frames):
            vals = (
                str(f.idx),
                f"{f.id_a:.2f}",
                f"{f.iq_a:.2f}",
                f"{f.ud_v:.2f}",
                f"{f.uq_v:.2f}",
                f"{f.vbus_v:.2f}",
                f"{f.elec_angle_rad:.2f}",
                f"{f.mech_speed_rad_s:.2f}",
                f"0x{f.fault_flags:08X}",
                f.fault_summary,
            )
            for c, text in enumerate(vals):
                item = QTableWidgetItem(text)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if f.fault_flags != 0:
                    item.setBackground(QColor(127, 29, 29, 85))
                    item.setForeground(QColor("#FCA5A5") if c >= 8 else QColor("#FDE68A"))
                self.table.setItem(r, c, item)
        self.table.blockSignals(False)

        if trig is not None:
            self.table.selectRow(trig)
            self._on_row_selected(trig, 0, -1, -1)

    def _on_row_selected(self, row: int, _col: int, _prev_r: int, _prev_c: int) -> None:
        if self._capture is None or not (0 <= row < len(self._capture.frames)):
            return
        f = self._capture.frames[row]
        for line in self._inspect_lines:
            line.setPos(f.idx)
            line.setVisible(True)
        self.session.statusMessage.emit(
            f"黑匣子定位帧 idx={f.idx}: Id={f.id_a:+.2f}A, Iq={f.iq_a:+.2f}A, "
            f"Ud={f.ud_v:+.2f}V, Uq={f.uq_v:+.2f}V, Vbus={f.vbus_v:.2f}V, ω={f.mech_speed_rad_s:+.2f} rad/s"
        )

    def _on_import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入故障黑匣子 CSV / 串口日志", "", "CSV / 文本 (*.csv *.txt *.log);;All (*)"
        )
        if not path:
            return
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
        cap = parse_blackbox_text(text)
        if cap.frames:
            self.load_capture(cap, record_history=True)
            self.session.statusMessage.emit(f"已导入 {len(cap.frames)} 帧故障黑匣子录波")
        else:
            self.session.errorOccurred.emit("所选文件未解析到有效的 BB,... 故障黑匣子记录")

    def _on_export(self) -> None:
        if self._capture is None or not self._capture.frames:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出黑匣子 CSV 报告", "wg_foc_blackbox.csv", "CSV (*.csv)")
        if not path:
            return
        self._capture.save_csv(path)
        self.session.statusMessage.emit(f"黑匣子报告已保存至 {path}")

    def pull_from_device_blob(self) -> bool:
        """经 WG-CDNP v2 端口 0x12 BLOB 单根 RS-485/CDBUS 总线拉取 64 帧二进制黑匣子（免 PB10 串口）。"""
        if self.session.client is None or not self.session.is_connected:
            self.session.errorOccurred.emit("请先连接驱动板或虚拟仿真后端再拉取黑匣子。")
            return False
        try:
            with self.session.suspend_polling():
                cap, info = self.session.client.read_blackbox_blob()
            if not cap.frames:
                self.session.statusMessage.emit("当前设备黑匣子缓冲为空（0 帧）。")
                return False
            self.load_capture(cap, record_history=True)
            self.session.statusMessage.emit(
                f"✅ 已通过单总线 0x12 BLOB 拉取 {len(cap.frames)} 帧黑匣子（CRC16=0x{info.crc16:04X}）"
            )
            return True
        except Exception as exc:
            self.session.errorOccurred.emit(f"单总线拉取黑匣子失败（设备可能未开启 WG-CDNP v2）: {exc}")
            return False

    def rearm_device_blackbox(self) -> bool:
        """经 WG-CDNP v2 端口 0x11 RPC (REARM_BB) 解除黑匣子冻结并恢复循环录波待命。"""
        if self.session.client is None or not self.session.is_connected:
            self.session.errorOccurred.emit("请先连接驱动板再执行重装待命。")
            return False
        try:
            with self.session.suspend_polling():
                self.session.client.rearm_blackbox()
            self.session.statusMessage.emit("✅ 已发送 0x11 RPC (REARM_BB)，设备故障黑匣子已解除冻结重装待命")
            return True
        except Exception as exc:
            self.session.errorOccurred.emit(f"黑匣子重装待命失败: {exc}")
            return False
