"""开发者协议抓包器、端口 0x09/DBG_TX 实时调试文本终端与可扩展 JSON 自动化测试宏运行台。"""

from __future__ import annotations

import csv
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.plugins import (
    MacroRecipe,
    builtin_macros,
    discover_user_macros,
    run_macro_recipe,
    save_user_macro,
)
from wg_foc_studio.protocol import PORT_NAMES, pack_kpcd_frame
from wg_foc_studio.transport import PacketEvent
from wg_foc_studio.ui.session_controller import StudioSession
from wg_foc_studio.ui.widgets.motor_gauges import JsonSyntaxHighlighter


class InspectorTab(QWidget):
    """面向固件与算法开发者的实时 KPCD 抓包仪、端口 0x09 调试终端与可扩展自动化宏工作台。"""

    macroLogSignal = Signal(str)
    macroFinishedSignal = Signal(bool)

    def __init__(
        self,
        session: StudioSession,
        parent: QWidget | None = None,
        *,
        macros_dir: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.session = session
        self._macros_dir = macros_dir
        self._recipes: list[MacroRecipe] = []
        self._stop_macro = threading.Event()
        self._max_rows = 400
        self._max_console_lines = 500
        self._build_ui()
        self.reload_macros()

        self.session.packetLogged.connect(self._on_packet)
        self.session.debugTextReceived.connect(self._on_debug_text)
        self.session.emergencyStopTriggered.connect(self._stop_macro.set)
        self.macroLogSignal.connect(self.macro_log.append)
        self.macroFinishedSignal.connect(self._on_macro_done)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(2, 2, 2, 2)
        splitter = QSplitter(Qt.Orientation.Vertical)

        # ---- 上半区：协议抓包分析仪 + 端口 0x09 / DBG_TX 实时文本终端 ----
        top_tabs = QTabWidget()

        # 子页 1: KPCD 实时 Hex 抓包分析仪
        cap_page = QWidget()
        cl = QVBoxLayout(cap_page)
        cl.setContentsMargins(8, 8, 8, 8)
        cl.setSpacing(6)
        bar = QHBoxLayout()
        self.chk_capture = QCheckBox("开启实时抓包")
        self.chk_capture.setChecked(True)
        bar.addWidget(self.chk_capture)

        self.chk_hide_poll = QCheckBox("屏蔽高频遥测读包 (0x0400/0x0480/0x0450/0x017F)")
        self.chk_hide_poll.setChecked(True)
        bar.addWidget(self.chk_hide_poll)

        btn_export = QPushButton("导出抓包 CSV")
        btn_export.clicked.connect(self._export_packets_csv)
        bar.addWidget(btn_export)

        btn_clr = QPushButton("清空抓包记录")
        btn_clr.clicked.connect(lambda: self.pkt_table.setRowCount(0))
        bar.addWidget(btn_clr)
        bar.addStretch(1)
        cl.addLayout(bar)

        self.pkt_table = QTableWidget(0, 6)
        self.pkt_table.setAlternatingRowColors(True)
        self.pkt_table.verticalHeader().setDefaultSectionSize(25)
        self.pkt_table.setHorizontalHeaderLabels(["时间", "方向", "源→目的 MAC", "端口", "可读解码", "完整原始 Hex"])
        self.pkt_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.pkt_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        for col, w in ((0, 96), (1, 56), (2, 112), (3, 86)):
            self.pkt_table.setColumnWidth(col, w)
        cl.addWidget(self.pkt_table, 1)

        # 手工构造自定义帧注入行
        inj = QHBoxLayout()
        inj.addWidget(QLabel("自定义发包 — 目标端口 (Hex):"))
        self.inj_port = QLineEdit("05")
        self.inj_port.setMaximumWidth(52)
        inj.addWidget(self.inj_port)
        inj.addWidget(QLabel("载荷 Hex (自动补帧头与 Modbus CRC-16):"))
        self.inj_payload = QLineEdit("00 00 00 04")
        inj.addWidget(self.inj_payload, 1)
        btn_send = QPushButton("发送自定义帧")
        btn_send.setObjectName("primaryBtn")
        btn_send.clicked.connect(self._send_custom_frame)
        inj.addWidget(btn_send)
        cl.addLayout(inj)
        top_tabs.addTab(cap_page, "KPCD Rev4.4 实时协议抓包仪")

        # 子页 2: KPCD 端口 0x09 / PB10 DBG_TX 文本调试终端
        con_page = QWidget()
        con_lay = QVBoxLayout(con_page)
        con_lay.setContentsMargins(8, 8, 8, 8)
        con_bar = QHBoxLayout()
        self.chk_hide_bb = QCheckBox("隐藏 BB,... 黑匣子原始行（已在黑匣子页签图形化展示）")
        self.chk_hide_bb.setChecked(False)
        con_bar.addWidget(self.chk_hide_bb)
        con_bar.addStretch(1)
        btn_con_clr = QPushButton("清空终端")
        btn_con_clr.clicked.connect(lambda: self.debug_console.clear())
        con_bar.addWidget(btn_con_clr)
        con_lay.addLayout(con_bar)

        self.debug_console = QPlainTextEdit()
        self.debug_console.setReadOnly(True)
        self.debug_console.setMaximumBlockCount(self._max_console_lines)
        self.debug_console.setStyleSheet("font-family: monospace; color: #6EE7B7;")
        self.debug_console.setPlaceholderText("实时接收固件 KPCD 端口 0x09 调试打印与 PB10 DBG_TX 文本日志...")
        con_lay.addWidget(self.debug_console, 1)
        top_tabs.addTab(con_page, "端口 0x09 / DBG_TX 实时调试终端")

        splitter.addWidget(top_tabs)

        # ---- 下半区：可扩展自动化测试宏运行台 ----
        mac_box = QGroupBox("可扩展自动化测试宏与产测脚本台（自动加载 ~/.config/wg_foc_studio/macros/*.json）")
        ml = QVBoxLayout(mac_box)
        ml.setSpacing(7)

        mbar = QHBoxLayout()
        mbar.addWidget(QLabel("选择测试宏:"))
        self.macro_combo = QComboBox()
        self.macro_combo.currentIndexChanged.connect(self._load_recipe_editor)
        mbar.addWidget(self.macro_combo, 1)

        btn_save_mac = QPushButton("保存自定义宏")
        btn_save_mac.clicked.connect(self._save_current_macro)
        mbar.addWidget(btn_save_mac)

        btn_load_mac = QPushButton("导入宏 JSON")
        btn_load_mac.clicked.connect(self._import_macro_file)
        mbar.addWidget(btn_load_mac)

        self.btn_run_macro = QPushButton("▶ 运行自动化宏")
        self.btn_run_macro.setObjectName("successBtn")
        self.btn_run_macro.clicked.connect(self._start_macro)
        mbar.addWidget(self.btn_run_macro)

        self.btn_stop_macro = QPushButton("⏹ 中止并急停")
        self.btn_stop_macro.setObjectName("warnBtn")
        self.btn_stop_macro.setEnabled(False)
        self.btn_stop_macro.clicked.connect(self._stop_macro.set)
        mbar.addWidget(self.btn_stop_macro)
        ml.addLayout(mbar)

        mbody = QHBoxLayout()
        mbody.setSpacing(8)
        self.macro_editor = QPlainTextEdit()
        self.macro_editor.setStyleSheet("font-family: monospace; font-size: 12px;")
        self._json_highlighter = JsonSyntaxHighlighter(self.macro_editor.document())
        mbody.addWidget(self.macro_editor, 5)

        self.macro_log = QTextEdit()
        self.macro_log.setReadOnly(True)
        self.macro_log.setStyleSheet("font-family: monospace; font-size: 12px; color: #CBD5E1;")
        self.macro_log.setPlaceholderText("点击【运行自动化宏】执行闭环阶跃/定位/产测自动断言（急停 Esc 自动中止）...")
        mbody.addWidget(self.macro_log, 5)
        ml.addLayout(mbody, 1)
        splitter.addWidget(mac_box)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([410, 270])
        root.addWidget(splitter, 1)

    def reload_macros(self) -> None:
        """重新加载内置 3 套宏 + 用户自定义宏目录下的全部 *.json 配方。"""
        self._recipes = builtin_macros()
        for _path, user_recipe in discover_user_macros(self._macros_dir):
            self._recipes.append(user_recipe)

        self.macro_combo.blockSignals(True)
        self.macro_combo.clear()
        for idx, r in enumerate(self._recipes):
            prefix = "[内置]" if idx < 3 else "[自定义]"
            self.macro_combo.addItem(f"{prefix} {r.name} — {r.description}")
        self.macro_combo.blockSignals(False)
        if self._recipes:
            self.macro_combo.setCurrentIndex(0)
            self._load_recipe_editor(0)

    def _on_debug_text(self, text: str) -> None:
        for line in text.splitlines():
            s = line.strip()
            if not s:
                continue
            if self.chk_hide_bb.isChecked() and s.startswith("BB,"):
                continue
            stamp = time.strftime("%H:%M:%S")
            self.debug_console.appendPlainText(f"[{stamp}] {s}")

    def _on_packet(self, evt: PacketEvent) -> None:
        if not self.chk_capture.isChecked():
            return
        if self.chk_hide_poll.isChecked():
            s = evt.summary
            if any(
                tag in s
                for tag in (
                    "0x0400",
                    "0x0480",
                    "0x0450",
                    "0x017f",
                    "REG(0x05) 应答: err=0 data=4B",
                    "REG(0x05) 应答: err=0 data=38B",
                    "REG(0x05) 应答: err=0 data=2B",
                    "REG(0x05) 应答: err=0 data=5B",
                )
            ):
                return

        if self.pkt_table.rowCount() >= self._max_rows:
            self.pkt_table.removeRow(0)
        row = self.pkt_table.rowCount()
        self.pkt_table.insertRow(row)

        f = evt.frame
        t_str = time.strftime("%H:%M:%S", time.localtime(evt.timestamp)) + f".{int((evt.timestamp % 1) * 1000):03d}"
        port_txt = PORT_NAMES.get(f.service_port, f"0x{f.service_port:02X}")
        vals = (
            t_str,
            evt.direction,
            f"0x{f.src_mac:02X} → 0x{f.dst_mac:02X}",
            port_txt,
            evt.summary,
            f.raw.hex(" ").upper(),
        )
        color = QColor("#00E5FF") if evt.direction == "TX" else QColor("#10F5A0")
        bold_font = QFont()
        bold_font.setBold(True)
        for col, txt in enumerate(vals):
            item = QTableWidgetItem(txt)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if col == 1:
                item.setForeground(color)
                item.setFont(bold_font)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            elif col == 5:
                item.setForeground(QColor("#93C5FD"))
            self.pkt_table.setItem(row, col, item)
        self.pkt_table.scrollToBottom()

    def _export_packets_csv(self) -> None:
        if self.pkt_table.rowCount() == 0:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 KPCD 协议抓包 CSV", "kpcd_capture.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8") as fp:
            writer = csv.writer(fp)
            writer.writerow(["time", "direction", "mac_route", "port", "summary", "raw_hex"])
            for r in range(self.pkt_table.rowCount()):
                row_vals = [
                    (self.pkt_table.item(r, c).text() if self.pkt_table.item(r, c) is not None else "")
                    for c in range(6)
                ]
                writer.writerow(row_vals)
        self.session.statusMessage.emit(f"已导出 {self.pkt_table.rowCount()} 条协议抓包至 {path}")

    def _send_custom_frame(self) -> None:
        if self.session.client is None:
            return
        try:
            dst_port = int(self.inj_port.text().strip(), 16)
            payload = bytes.fromhex(self.inj_payload.text().strip())
            raw = pack_kpcd_frame(
                self.session.client.host_mac,
                self.session.client.target_mac,
                0x40,
                dst_port,
                payload,
            )
            self.session.client.send_raw_frame(raw)
        except Exception as exc:
            self.session.errorOccurred.emit(f"自定义帧格式错误: {exc}")

    def _load_recipe_editor(self, idx: int) -> None:
        if 0 <= idx < len(self._recipes):
            self.macro_editor.setPlainText(self._recipes[idx].to_json())

    def _save_current_macro(self) -> None:
        try:
            recipe = MacroRecipe.from_json(self.macro_editor.toPlainText())
            saved = save_user_macro(recipe, macros_dir=self._macros_dir)
            self.reload_macros()
            self.macro_log.append(f"✅ 自定义宏 [{recipe.name}] 已持久化保存至 {saved}")
            self.session.statusMessage.emit(f"已保存自定义测试宏：{saved.name}")
        except Exception as exc:
            self.macro_log.append(f"❌ 保存自定义宏失败: {exc}")

    def _import_macro_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入测试宏 JSON 配方", "", "JSON (*.json)")
        if not path:
            return
        try:
            text = Path(path).read_text(encoding="utf-8")
            recipe = MacroRecipe.from_json(text)
            self.macro_editor.setPlainText(recipe.to_json())
            self.macro_log.append(f"✅ 已加载宏配方：{recipe.name} ({len(recipe.steps)} 步)")
        except Exception as exc:
            self.macro_log.append(f"❌ 导入宏 JSON 失败: {exc}")

    def _start_macro(self) -> None:
        if self.session.client is None:
            self.macro_log.append("⚠ 请先连接设备或虚拟 CDFOC 仿真后端。")
            return
        try:
            recipe = MacroRecipe.from_json(self.macro_editor.toPlainText())
        except Exception as exc:
            self.macro_log.append(f"❌ JSON 配方解析失败: {exc}")
            return

        self.macro_log.clear()
        self._stop_macro.clear()
        self.btn_run_macro.setEnabled(False)
        self.btn_stop_macro.setEnabled(True)
        client = self.session.client

        def worker() -> None:
            rep = run_macro_recipe(
                client,
                recipe,
                on_log=lambda m: self.macroLogSignal.emit(m),
                stop_flag=self._stop_macro.is_set,
            )
            self.macroFinishedSignal.emit(rep.passed)

        threading.Thread(target=worker, name="MacroRunner", daemon=True).start()

    def _on_macro_done(self, _passed: bool) -> None:
        self.btn_run_macro.setEnabled(True)
        self.btn_stop_macro.setEnabled(False)
