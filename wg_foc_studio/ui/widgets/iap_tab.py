"""KPCD 端口 0x08 IAP 在线固件升级页签（擦除 -> 分片写入 -> 流式 CRC16 校验 -> 软复位）。"""

from __future__ import annotations

import time
from pathlib import Path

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
    """完整对接 WG_FOC 端口 0x08 的在线固件刷写与 CRC-16 硬件一致性验证工具。"""

    def __init__(self, session: StudioSession, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.session = session
        self._firmware_bytes: bytes = b""
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        cfg_box = QGroupBox("KPCD 端口 0x08 IAP 固件升级配置")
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

        btn_verify = QPushButton("仅执行硬件 CRC-16 校验 (0x10)")
        btn_verify.clicked.connect(self._verify_only)
        act_row.addWidget(btn_verify)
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

    def run_flash_sequence(self) -> None:
        if self.session.client is None:
            self.log.append("⚠ 请先连接设备或虚拟 CDFOC 仿真后端。")
            return
        if not self._firmware_bytes:
            self.log.append("⚠ 请先加载 .bin 固件或生成测试镜像。")
            return

        client = self.session.client
        addr = int(self.addr_edit.text().strip(), 0)
        chunk_sz = int(self.chunk_combo.currentData() or 128)
        no_reply = self.chk_no_reply.isChecked()
        fw = self._firmware_bytes
        local_crc = crc16_modbus(fw)

        t0 = time.monotonic()
        self.progress.setValue(0)
        try:
            self.log.append(f"1/3 擦除 Flash: addr=0x{addr:08X}, len={len(fw)} B ...")
            client.iap_erase(addr, len(fw))

            self.log.append(f"2/3 分片烧录 ({chunk_sz} B/帧, no_reply={no_reply}) ...")
            total = len(fw)
            offset = 0
            while offset < total:
                chunk = fw[offset : offset + chunk_sz]
                client.iap_write(addr + offset, chunk, no_reply=no_reply)
                offset += len(chunk)
                self.progress.setValue(int(offset * 90 / total))

            self.log.append("3/3 请求设备流式计算 Flash CRC-16 (0x10) ...")
            dev_crc = client.iap_calc_crc(addr, total)
            self.progress.setValue(100)
            elapsed = max(0.001, time.monotonic() - t0)
            speed_kbps = (total / 1024.0) / elapsed
            if dev_crc == local_crc:
                self.log.append(
                    f"✅ 升级校验通过！本地 CRC16=0x{local_crc:04X} == 设备 CRC16=0x{dev_crc:04X} "
                    f"({speed_kbps:.1f} KB/s)"
                )
                if self.chk_reboot_after.isChecked():
                    client.reboot(2)
                    self.log.append("🔄 已下发软复位指令 (do_reboot=2) 跳转至新固件。")
            else:
                self.log.append(f"❌ CRC16 不一致！本地 0x{local_crc:04X} != 设备 0x{dev_crc:04X}")
        except Exception as exc:
            self.log.append(f"❌ IAP 升级异常: {exc}")

    def _verify_only(self) -> None:
        if self.session.client is None or not self._firmware_bytes:
            return
        addr = int(self.addr_edit.text().strip(), 0)
        local_crc = crc16_modbus(self._firmware_bytes)
        try:
            dev_crc = self.session.client.iap_calc_crc(addr, len(self._firmware_bytes))
            ok = dev_crc == local_crc
            self.log.append(
                f"{'✅ 一致' if ok else '❌ 不一致'} — 本地 0x{local_crc:04X} vs 设备 0x{dev_crc:04X}"
            )
        except Exception as exc:
            self.log.append(f"❌ 校验失败: {exc}")
