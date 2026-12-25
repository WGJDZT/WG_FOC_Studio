"""64 帧故障黑匣子（Blackbox）多历史快照管理、三联同步游标回放与 32 位故障解码页签。"""

from __future__ import annotations

import time
from pathlib import Path

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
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

        bar = QHBoxLayout()
        bar.addWidget(QLabel("历史快照:"))
        self.history_combo = QComboBox()
        self.history_combo.setMinimumWidth(220)
        self.history_combo.addItem("(暂无已捕获黑匣子)")
        self.history_combo.currentIndexChanged.connect(self._on_history_selected)
        bar.addWidget(self.history_combo)

        self.lbl_summary = QLabel("等待 PB10 DBG_TX / KPCD 端口 0x09 自动捕获故障黑匣子，或手动导入 CSV...")
        self.lbl_summary.setStyleSheet("color: #FDE68A; font-weight: 700;")
        bar.addWidget(self.lbl_summary, 1)

        btn_load = QPushButton("导入 CSV / 日志")
        btn_load.setObjectName("primaryBtn")
        btn_load.clicked.connect(self._on_import)
        bar.addWidget(btn_load)

        btn_save = QPushButton("导出 CSV 报告")
        btn_save.clicked.connect(self._on_export)
        bar.addWidget(btn_save)
        root.addLayout(bar)

        self.lbl_advice = QLabel("提示：点击下方表格任意一行，上方三联同步波形将以青色游标联动定位该帧瞬间。")
        self.lbl_advice.setWordWrap(True)
        self.lbl_advice.setStyleSheet(
            "background-color: #1E293B; border: 1px solid #334155; border-radius: 6px; padding: 6px 10px; color: #CBD5E1;"
        )
        root.addWidget(self.lbl_advice)

        splitter = QSplitter(Qt.Orientation.Vertical)

        # 上半区：三联同步时间轴图（电流 / 电压 / 母线与转速）
        plot_wrap = QWidget()
        pl = QVBoxLayout(plot_wrap)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(4)

        self.p_curr = pg.PlotWidget(title="d / q 轴电流 (Id / Iq, A)")
        self.p_volt = pg.PlotWidget(title="d / q 轴电压 (Ud / Uq, V)")
        self.p_bus = pg.PlotWidget(title="母线电压 Vbus (V) & 机械转速 (rad/s)")
        self.p_volt.setXLink(self.p_curr)
        self.p_bus.setXLink(self.p_curr)

        for p in (self.p_curr, self.p_volt, self.p_bus):
            p.showGrid(x=True, y=True, alpha=0.25)
            p.addLegend(offset=(8, 8))

        self.c_id = self.p_curr.plot([], [], pen=pg.mkPen("#38BDF8", width=2), name="Id (A)")
        self.c_iq = self.p_curr.plot([], [], pen=pg.mkPen("#22C55E", width=2), name="Iq (A)")
        self.c_ud = self.p_volt.plot([], [], pen=pg.mkPen("#F59E0B", width=2), name="Ud (V)")
        self.c_uq = self.p_volt.plot([], [], pen=pg.mkPen("#F43F5E", width=2), name="Uq (V)")
        self.c_vbus = self.p_bus.plot([], [], pen=pg.mkPen("#A855F7", width=2), name="Vbus (V)")
        self.c_spd = self.p_bus.plot([], [], pen=pg.mkPen("#14B8A6", width=2), name="Speed (rad/s)")

        self._trig_lines: list[pg.InfiniteLine] = []
        self._inspect_lines: list[pg.InfiniteLine] = []
        for p in (self.p_curr, self.p_volt, self.p_bus):
            trig_line = pg.InfiniteLine(
                pos=0, angle=90, movable=False, pen=pg.mkPen("#EF4444", width=2, style=Qt.PenStyle.DashLine)
            )
            trig_line.setVisible(False)
            p.addItem(trig_line)
            self._trig_lines.append(trig_line)

            inspect_line = pg.InfiniteLine(
                pos=0, angle=90, movable=False, pen=pg.mkPen("#38BDF8", width=1.8, style=Qt.PenStyle.DotLine)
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
        self.table.setHorizontalHeaderLabels(
            ["帧号", "Id (A)", "Iq (A)", "Ud (V)", "Uq (V)", "Vbus (V)", "电角 (rad)", "转速 (rad/s)", "故障掩码", "中文故障解析"]
        )
        self.table.horizontalHeader().setSectionResizeMode(9, QHeaderView.ResizeMode.Stretch)
        self.table.currentCellChanged.connect(self._on_row_selected)
        splitter.addWidget(self.table)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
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
        self.c_id.setData(xs, [f.id_a for f in frames])
        self.c_iq.setData(xs, [f.iq_a for f in frames])
        self.c_ud.setData(xs, [f.ud_v for f in frames])
        self.c_uq.setData(xs, [f.uq_v for f in frames])
        self.c_vbus.setData(xs, [f.vbus_v for f in frames])
        self.c_spd.setData(xs, [f.mech_speed_rad_s for f in frames])

        trig = capture.trigger_index
        for line in self._trig_lines:
            if trig is not None:
                line.setPos(frames[trig].idx)
                line.setVisible(True)
            else:
                line.setVisible(False)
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
                    item.setForeground(Qt.GlobalColor.red if c >= 8 else Qt.GlobalColor.yellow)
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
