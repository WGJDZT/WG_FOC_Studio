"""全量 KPCD Rev4.4 寄存器浏览器（分组过滤、出厂默认值 Diff 高亮、快照导入导出与安全改 MAC/波特率）。"""

from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.protocol import (
    KPCD_REGISTERS,
    REG_BY_NAME,
    REG_GROUPS,
    RegisterDef,
    format_reg_physical,
)
from wg_foc_studio.ui.session_controller import StudioSession


class RegmapTab(QWidget):
    """面向底层固件与协议开发者的全量 70+ KPCD 寄存器交互浏览器。"""

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._live_vals: dict[str, int | float] = {}
        self._dft_vals: dict[str, int | float] = {}
        self._visible_regs: list[RegisterDef] = list(KPCD_REGISTERS)
        self._updating = False
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # ---- 顶部过滤与批量读写工具栏 ----
        bar = QHBoxLayout()
        bar.addWidget(QLabel("功能分组:"))
        self.group_combo = QComboBox()
        self.group_combo.addItem("全部寄存器", "")
        for g in REG_GROUPS:
            self.group_combo.addItem(g, g)
        self.group_combo.currentIndexChanged.connect(self._rebuild_table)
        bar.addWidget(self.group_combo)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("按寄存器名、地址 (如 0x01E0) 或中文说明过滤...")
        self.search_edit.textChanged.connect(self._rebuild_table)
        bar.addWidget(self.search_edit, 1)

        btn_rd_all = QPushButton("全量读取当前值")
        btn_rd_all.setObjectName("primaryBtn")
        btn_rd_all.clicked.connect(self.read_all_registers)
        bar.addWidget(btn_rd_all)

        btn_diff = QPushButton("对比出厂默认值 (Diff)")
        btn_diff.clicked.connect(self.read_defaults_and_diff)
        bar.addWidget(btn_diff)

        btn_exp = QPushButton("导出 JSON")
        btn_exp.clicked.connect(self._export_json)
        bar.addWidget(btn_exp)

        btn_imp = QPushButton("导入写回")
        btn_imp.clicked.connect(self._import_json)
        bar.addWidget(btn_imp)
        root.addLayout(bar)

        # ---- 寄存器表格（支持行内双击修改原始值并实时下发） ----
        self.table = QTableWidget(0, 8)
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalHeaderLabels(
            ["偏移地址", "寄存器名", "分组", "类型", "当前值 (双击修改)", "物理量换算", "出厂默认值", "中文说明"]
        )
        self.table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.table.itemChanged.connect(self._on_item_edited)
        root.addWidget(self.table, 1)

        # ---- 底部安全总线改参区（动态修改 MAC / 波特率 + 软复位） ----
        bus_box = QGroupBox("安全总线改参 && 系统控制（固件严格先发 ACK 再切 CDCTL01A 滤波器与分频）")
        bl = QHBoxLayout(bus_box)
        bl.addWidget(QLabel("新 MAC (0~254):"))
        self.sp_new_mac = QSpinBox()
        self.sp_new_mac.setRange(0, 254)
        self.sp_new_mac.setValue(0xFE)
        self.sp_new_mac.setDisplayIntegerBase(16)
        self.sp_new_mac.setPrefix("0x")
        bl.addWidget(self.sp_new_mac)

        bl.addWidget(QLabel("新波特率:"))
        self.cb_new_baud = QComboBox()
        for b in (115200, 500000, 1000000, 2000000, 5000000):
            self.cb_new_baud.addItem(f"{b} bps", b)
        self.cb_new_baud.setCurrentIndex(2)
        bl.addWidget(self.cb_new_baud)

        btn_apply_bus = QPushButton("安全切换 MAC / 波特率")
        btn_apply_bus.setObjectName("warnBtn")
        btn_apply_bus.clicked.connect(self._apply_mac_baud)
        bl.addWidget(btn_apply_bus)

        bl.addStretch(1)
        btn_rbt_app = QPushButton("软复位进 APP (do_reboot=2)")
        btn_rbt_app.clicked.connect(lambda: self._send_reboot(2))
        btn_rbt_bl = QPushButton("重启进 Bootloader (do_reboot=1)")
        btn_rbt_bl.clicked.connect(lambda: self._send_reboot(1))
        bl.addWidget(btn_rbt_app)
        bl.addWidget(btn_rbt_bl)
        root.addWidget(bus_box)

        self._rebuild_table()

    def _rebuild_table(self) -> None:
        grp = str(self.group_combo.currentData() or "")
        kw = self.search_edit.text().strip().lower()
        self._visible_regs = [
            r
            for r in KPCD_REGISTERS
            if (not grp or r.group == grp)
            and (
                not kw
                or kw in r.name.lower()
                or kw in f"0x{r.offset:04x}"
                or kw in r.desc.lower()
            )
        ]

        self._updating = True
        try:
            scale = self.session.client.cur_scale if self.session.client else 0.001
            self.table.setRowCount(len(self._visible_regs))
            for row, r in enumerate(self._visible_regs):
                live = self._live_vals.get(r.name)
                dft = self._dft_vals.get(r.name, r.default)
                val_str = "--" if live is None else (f"{live:.6g}" if r.dtype == "f32" else str(live))
                phys_str = "--" if live is None else format_reg_physical(r, live, scale)
                dft_str = f"{dft:.6g}" if r.dtype == "f32" else str(dft)

                cols = (
                    f"0x{r.offset:04X}",
                    r.name,
                    r.group,
                    f"{r.dtype}{'(R)' if r.readonly else ''}",
                    val_str,
                    phys_str,
                    dft_str,
                    r.desc,
                )
                is_diff = live is not None and abs(float(live) - float(dft)) > 1e-6
                for col, text in enumerate(cols):
                    item = QTableWidgetItem(text)
                    if col != 4 or r.readonly:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if is_diff and col in (1, 4, 5):
                        item.setBackground(QColor("#451A03"))
                        item.setForeground(QColor("#FDE68A"))
                    self.table.setItem(row, col, item)
        finally:
            self._updating = False

    def read_all_registers(self) -> None:
        if self.session.client is None:
            return
        from wg_foc_studio.transport import KpcdProtocolError

        c = self.session.client
        read_cnt = 0
        try:
            with self.session.suspend_polling():
                c.refresh_cur_scale()
                for r in KPCD_REGISTERS:
                    try:
                        self._live_vals[r.name] = c.read_register(r)
                        read_cnt += 1
                    except KpcdProtocolError:
                        continue
            self._rebuild_table()
            self.session.statusMessage.emit(f"已读取 {read_cnt}/{len(KPCD_REGISTERS)} 个 KPCD / WG-CDNP 寄存器")
        except Exception as exc:
            self.session.errorOccurred.emit(f"读取寄存器表失败: {exc}")

    def read_defaults_and_diff(self) -> None:
        if self.session.client is None:
            return
        from wg_foc_studio.transport import KpcdProtocolError

        c = self.session.client
        try:
            with self.session.suspend_polling():
                for r in KPCD_REGISTERS:
                    try:
                        self._live_vals[r.name] = c.read_register(r, read_default=False)
                        self._dft_vals[r.name] = c.read_register(r, read_default=True)
                    except KpcdProtocolError:
                        continue
            self._rebuild_table()
            diff_cnt = sum(
                1
                for r in KPCD_REGISTERS
                if r.name in self._live_vals
                and r.name in self._dft_vals
                and abs(float(self._live_vals[r.name]) - float(self._dft_vals[r.name])) > 1e-6
            )
            self.session.statusMessage.emit(f"出厂默认值 Diff 完成：共 {diff_cnt} 项与出厂配置不同（已琥珀高亮）")
        except Exception as exc:
            self.session.errorOccurred.emit(f"对比出厂默认值失败: {exc}")

    def _on_item_edited(self, item: QTableWidgetItem) -> None:
        if self._updating or item.column() != 4 or self.session.client is None:
            return
        r = self._visible_regs[item.row()]
        text = item.text().strip()
        try:
            val: int | float = float(text) if r.dtype == "f32" else int(text, 0)
            self.session.client.write_register(r, val)
            self._live_vals[r.name] = val
            self._rebuild_table()
            self.session.statusMessage.emit(f"写入寄存器 {r.name} (0x{r.offset:04X}) = {val}")
        except Exception as exc:
            self.session.errorOccurred.emit(f"写入寄存器 {r.name} 失败: {exc}")
            self._rebuild_table()

    def _apply_mac_baud(self) -> None:
        if self.session.client is None:
            return
        mac = self.sp_new_mac.value()
        baud = int(self.cb_new_baud.currentData() or 1000000)
        try:
            self.session.client.set_bus_mac_baud(mac, baud)
            self.session.statusMessage.emit(
                f"✅ 总线参数已热切换至 MAC=0x{mac:02X}, {baud} bps（主站已自动同步）"
            )
        except Exception as exc:
            self.session.errorOccurred.emit(f"切换 MAC/波特率失败: {exc}")

    def _send_reboot(self, mode: int) -> None:
        if self.session.client is None:
            return
        try:
            self.session.client.reboot(mode)
            self.session.statusMessage.emit(f"已发送软复位指令 do_reboot={mode}")
        except Exception as exc:
            self.session.errorOccurred.emit(f"软复位失败: {exc}")

    def _export_json(self) -> None:
        if not self._live_vals:
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出全量寄存器 JSON", "kpcd_regmap.json", "JSON (*.json)")
        if not path:
            return
        with open(path, "w", encoding="utf-8") as fp:
            json.dump(self._live_vals, fp, ensure_ascii=False, indent=2)
        self.session.statusMessage.emit(f"寄存器快照已导出至 {path}")

    def _import_json(self) -> None:
        if self.session.client is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "导入寄存器 JSON 并写回", "", "JSON (*.json)")
        if not path:
            return
        with open(path, encoding="utf-8") as fp:
            data = json.load(fp)
        written = 0
        for name, val in data.items():
            r = REG_BY_NAME.get(name)
            if r is None or r.readonly or name in ("do_reboot", "save_conf", "mac", "baud_rate", "state"):
                continue
            self.session.client.write_register(r, val)
            self._live_vals[name] = val
            written += 1
        self._rebuild_table()
        self.session.statusMessage.emit(f"已从 JSON 批量写回 {written} 个可写配置寄存器")
