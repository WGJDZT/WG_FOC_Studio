"""KPCD 端口 0x08 IAP 非阻塞后台固件升级页签（自动挂起遥测轮询、支持中途取消与流式 CRC16 校验）。"""

from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.protocol import crc16_modbus
from wg_foc_studio.ui.session_controller import StudioSession


class IapTab(QWidget):
    """完整对接 WG_FOC 端口 0x08 的非阻塞在线固件刷写与 CRC-16 硬件一致性验证工具。"""

    progressSignal = Signal(int)
    logSignal = Signal(str)
    finishedSignal = Signal(bool)

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._firmware_bytes: bytes = b""
        self._flashing = False
        self._cancel_evt = threading.Event()
        self._worker: threading.Thread | None = None
        self._build_ui()

        self.progressSignal.connect(self.progress.setValue)
        self.logSignal.connect(self.log.append)
        self.finishedSignal.connect(self._on_flash_finished)

    @property
    def is_flashing(self) -> bool:
        return self._flashing

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        cfg_box = QGroupBox("KPCD 端口 0x08 IAP 固件升级配置（烧录期间自动挂起主口遥测轮询，满速独占总线）")
        fl = QFormLayout(cfg_box)

        file_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("选择待烧录的 .bin 固件文件（仿真模式可点击右侧生成测试镜像）")
        file_row.addWidget(self.path_edit, 1)

        btn_browse = QPushButton("选择 .bin 文件")
        btn_browse.clicked.connect(self._browse_bin)
        file_row.addWidget(btn_browse)

        btn_gen = QPushButton("生成 4 KB 仿真测试固件")
        btn_gen.clicked.connect(self._gen_test_fw)
        file_row.addWidget(btn_gen)
        fl.addRow("固件文件:", file_row)

        self.addr_edit = QLineEdit("0x08006000")
        fl.addRow("目标 Flash 起始地址:", self.addr_edit)

        self.chunk_combo = QComboBox()
        for sz in (64, 128, 240):
            self.chunk_combo.addItem(f"{sz} Bytes / 帧", sz)
        self.chunk_combo.setCurrentIndex(1)
        fl.addRow("单帧分片大小:", self.chunk_combo)

        self.chk_no_reply = QCheckBox("高速无回复写入模式 (0xA0 WRITE_NR，结束后统一用 0x10 校验 CRC16)")
        fl.addRow(self.chk_no_reply)

        self.chk_reboot_after = QCheckBox("CRC16 校验通过后自动软复位进 APP (do_reboot=2)")
        fl.addRow(self.chk_reboot_after)
        root.addWidget(cfg_box)

        act_row = QHBoxLayout()
        self.btn_flash = QPushButton("一键执行 IAP 擦除 → 写入 → CRC-16 校验")
        self.btn_flash.setObjectName("primaryBtn")
        self.btn_flash.clicked.connect(self.run_flash_sequence)
        act_row.addWidget(self.btn_flash)

        self.btn_cancel = QPushButton("中止烧录")
        self.btn_cancel.setObjectName("warnBtn")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self.cancel_flash)
        act_row.addWidget(self.btn_cancel)

        self.btn_verify = QPushButton("仅执行硬件 CRC-16 校验 (0x10)")
        self.btn_verify.clicked.connect(self._verify_only)
        act_row.addWidget(self.btn_verify)
        act_row.addStretch(1)
        root.addLayout(act_row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        root.addWidget(self.progress)

        self.log = QTextEdit()
        self.log.setReadOnly(True)
        root.addWidget(self.log, 1)

    def _browse_bin(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择固件镜像 (.bin)", "", "Binary (*.bin);;All (*)")
        if not path:
            return
        self._firmware_bytes = Path(path).read_bytes()
        self.path_edit.setText(path)
        crc = crc16_modbus(self._firmware_bytes)
        self.log.append(f"已加载固件：{path} ({len(self._firmware_bytes)} B, 本地 Modbus CRC16 = 0x{crc:04X})")

    def _gen_test_fw(self) -> None:
        self._firmware_bytes = bytes((i * 37 + 13) & 0xFF for i in range(4096))
        self.path_edit.setText("<内置 4096 B 测试镜像>")
        crc = crc16_modbus(self._firmware_bytes)
        self.log.append(f"已生成 4096 B 测试镜像，本地 Modbus CRC16 = 0x{crc:04X}")

    def cancel_flash(self) -> None:
        if self._flashing:
            self._cancel_evt.set()
            self.log.append("⏹ 正在中止烧录任务...")

    def run_flash_sequence(self) -> None:
        """在独立后台线程非阻塞执行 IAP 擦除 → 分片写入 → CRC16 校验 → 可选软复位。"""
        if self._flashing:
            return
        if self.session.client is None:
            self.log.append("⚠ 请先连接设备或虚拟 CDFOC 仿真后端。")
            return
        if not self._firmware_bytes:
            self.log.append("⚠ 请先加载 .bin 固件或生成测试镜像。")
            return

        try:
            addr = int(self.addr_edit.text().strip(), 0)
        except ValueError as exc:
            self.log.append(f"❌ Flash 起始地址无效: {exc}")
            return

        client = self.session.client
        chunk_sz = int(self.chunk_combo.currentData() or 128)
        no_reply = self.chk_no_reply.isChecked()
        reboot_after = self.chk_reboot_after.isChecked()
        fw = bytes(self._firmware_bytes)
        local_crc = crc16_modbus(fw)

        self._flashing = True
        self._cancel_evt.clear()
        self.btn_flash.setEnabled(False)
        self.btn_verify.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        self.progress.setValue(0)

        def worker() -> None:
            ok = False
            t0 = time.monotonic()
            try:
                with self.session.suspend_polling():
                    self.logSignal.emit(f"1/3 擦除 Flash: addr=0x{addr:08X}, len={len(fw)} B ...")
                    client.iap_erase(addr, len(fw))
                    self.progressSignal.emit(8)

                    self.logSignal.emit(f"2/3 分片烧录 ({chunk_sz} B/帧, no_reply={no_reply}) ...")
                    total = len(fw)
                    offset = 0
                    while offset < total:
                        if self._cancel_evt.is_set():
                            self.logSignal.emit("⏹ 烧录已由用户中止。")
                            return
                        chunk = fw[offset : offset + chunk_sz]
                        client.iap_write(addr + offset, chunk, no_reply=no_reply)
                        offset += len(chunk)
                        self.progressSignal.emit(8 + int(offset * 84 / total))

                    self.logSignal.emit("3/3 请求设备流式计算 Flash CRC-16 (0x10) ...")
                    dev_crc = client.iap_calc_crc(addr, total)
                    self.progressSignal.emit(100)
                    elapsed = max(0.001, time.monotonic() - t0)
                    speed_kbps = (total / 1024.0) / elapsed
                    if dev_crc == local_crc:
                        ok = True
                        self.logSignal.emit(
                            f"✅ 升级校验通过！本地 CRC16=0x{local_crc:04X} == 设备 CRC16=0x{dev_crc:04X} "
                            f"({speed_kbps:.1f} KB/s)"
                        )
                        if reboot_after:
                            client.reboot(2)
                            self.logSignal.emit("🔄 已下发软复位指令 (do_reboot=2) 跳转至新固件。")
                    else:
                        self.logSignal.emit(
                            f"❌ CRC16 不一致！本地 0x{local_crc:04X} != 设备 0x{dev_crc:04X}"
                        )
            except Exception as exc:
                self.logSignal.emit(f"❌ IAP 升级异常: {exc}")
            finally:
                self.finishedSignal.emit(ok)

        self._worker = threading.Thread(target=worker, name="IapFlashWorker", daemon=True)
        self._worker.start()

    def _on_flash_finished(self, ok: bool) -> None:
        self._flashing = False
        self.btn_flash.setEnabled(True)
        self.btn_verify.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        if ok:
            self.session.statusMessage.emit("IAP 固件烧录与 CRC-16 硬件校验全部通过")

    def _verify_only(self) -> None:
        if self._flashing or self.session.client is None or not self._firmware_bytes:
            return
        addr = int(self.addr_edit.text().strip(), 0)
        local_crc = crc16_modbus(self._firmware_bytes)
        try:
            with self.session.suspend_polling():
                dev_crc = self.session.client.iap_calc_crc(addr, len(self._firmware_bytes))
            match = "一致 ✅" if dev_crc == local_crc else "不一致 ❌"
            self.log.append(f"硬件 CRC16 回查：本地=0x{local_crc:04X}, 设备=0x{dev_crc:04X} → {match}")
        except Exception as exc:
            self.log.append(f"❌ CRC16 查询失败: {exc}")
