"""开发者协议抓包器（TX/RX 实时 Hex 解码与手工注入）+ 可扩展自动化测试宏运行台。"""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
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
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.plugins import MacroRecipe, builtin_macros, run_macro_recipe
from wg_foc_studio.protocol import PORT_NAMES, pack_kpcd_frame
from wg_foc_studio.transport import PacketEvent
from wg_foc_studio.ui.session_controller import StudioSession


class InspectorTab(QWidget):
    """面向固件与算法开发者的实时 KPCD 抓包分析仪与可扩展自动化宏测试台。"""

    macroLogSignal = Signal(str)
    macroFinishedSignal = Signal(bool)

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._recipes = builtin_macros()
        self._stop_macro = threading.Event()
        self._max_rows = 300
        self._build_ui()

        self.session.packetLogged.connect(self._on_packet)
        self.macroLogSignal.connect(self.macro_log.append)
        self.macroFinishedSignal.connect(self._on_macro_done)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Vertical)

        # ---- 上半区：实时 KPCD 协议抓包器 ----
        cap_box = QGroupBox("KPCD Rev4.4 实时协议抓包分析仪（带 CRC-16 校验与可读语义解码）")
        cl = QVBoxLayout(cap_box)

        bar = QHBoxLayout()
        self.chk_capture = QCheckBox("开启实时抓包")
        self.chk_capture.setChecked(True)
        bar.addWidget(self.chk_capture)

        self.chk_hide_poll = QCheckBox("屏蔽高频遥测读包 (0x0400/0x0480/0x0450/0x017F)")
        self.chk_hide_poll.setChecked(True)
        bar.addWidget(self.chk_hide_poll)

        btn_clr = QPushButton("清空抓包记录")
        btn_clr.clicked.connect(lambda: self.pkt_table.setRowCount(0))
        bar.addWidget(btn_clr)
        bar.addStretch(1)
        cl.addLayout(bar)

        self.pkt_table = QTableWidget(0, 6)
        self.pkt_table.setAlternatingRowColors(True)
        self.pkt_table.setHorizontalHeaderLabels(["时间", "方向", "源→目的 MAC", "端口", "可读解码", "完整原始 Hex"])
        self.pkt_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.pkt_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        cl.addWidget(self.pkt_table, 1)

        # 手工构造自定义帧注入行
        inj = QHBoxLayout()
        inj.addWidget(QLabel("自定义发包 — 目标端口 (Hex):"))
        self.inj_port = QLineEdit("05")
        self.inj_port.setMaximumWidth(50)
        inj.addWidget(self.inj_port)
        inj.addWidget(QLabel("载荷 Hex (自动补帧头与 Modbus CRC-16):"))
        self.inj_payload = QLineEdit("00 00 00 04")
        inj.addWidget(self.inj_payload, 1)
        btn_send = QPushButton("发送自定义帧")
        btn_send.setObjectName("primaryBtn")
        btn_send.clicked.connect(self._send_custom_frame)
        inj.addWidget(btn_send)
        cl.addLayout(inj)
        splitter.addWidget(cap_box)

        # ---- 下半区：可扩展自动化测试宏运行台 ----
        mac_box = QGroupBox("可扩展自动化测试宏与产测脚本台（JSON 配方可随时自定义与分享）")
        ml = QVBoxLayout(mac_box)

        mbar = QHBoxLayout()
        mbar.addWidget(QLabel("选择测试宏:"))
        self.macro_combo = QComboBox()
        for r in self._recipes:
            self.macro_combo.addItem(f"{r.name} — {r.description}")
        self.macro_combo.currentIndexChanged.connect(self._load_recipe_editor)
        mbar.addWidget(self.macro_combo, 1)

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
        self.macro_editor = QPlainTextEdit()
        self.macro_editor.setStyleSheet("font-family: monospace;")
        mbody.addWidget(self.macro_editor, 5)

        self.macro_log = QTextEdit()
        self.macro_log.setReadOnly(True)
        self.macro_log.setPlaceholderText("点击【运行自动化宏】执行闭环阶跃/定位/产测自动断言...")
        mbody.addWidget(self.macro_log, 5)
        ml.addLayout(mbody, 1)
        splitter.addWidget(mac_box)

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        root.addWidget(splitter, 1)
        self._load_recipe_editor(0)

    def _on_packet(self, evt: PacketEvent) -> None:
        if not self.chk_capture.isChecked():
            return
        if self.chk_hide_poll.isChecked():
            # 过滤掉 25 Hz 高频状态轮询读包，让用户清楚看到控制指令与配置变更
            s = evt.summary
            if any(tag in s for tag in ("0x0400", "0x0480", "0x0450", "0x017f", "REG(0x05) 应答: err=0 data=4B", "REG(0x05) 应答: err=0 data=38B", "REG(0x05) 应答: err=0 data=2B", "REG(0x05) 应答: err=0 data=5B")):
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
        color = QColor("#38BDF8") if evt.direction == "TX" else QColor("#4ADE80")
        for col, txt in enumerate(vals):
            item = QTableWidgetItem(txt)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if col == 1:
                item.setForeground(color)
            self.pkt_table.setItem(row, col, item)
        self.pkt_table.scrollToBottom()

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
