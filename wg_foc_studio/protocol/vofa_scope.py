"""VOFA+ JustFloat 高速波形流解码器与 DBG_TX 混合文本/黑匣子分离器。

CDFOC v4.3.1 的 PB10 (USART3_TX / DBG_TX) 物理独立通道同时承载：
1. 快环 VOFA+ JustFloat 浮点波形帧（N × float32_le + 固定 4 字节尾 0x00 0x00 0x80 0x7F）；
2. 致命故障发生后 foc_app_dump_blackbox() 输出的 ASCII 文本行（"BB,idx,id,iq,...\\r\\n"）。

本模块在单一字节流上自动无损分离二进制波形帧与 ASCII 黑匣子文本行。
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

VOFA_JUSTFLOAT_TAIL = b"\x00\x00\x80\x7f"
MAX_VOFA_CHANNELS = 16


@dataclass(frozen=True)
class VofaPacket:
    """一帧解码后的 VOFA+ JustFloat 通道值列表。"""

    values: tuple[float, ...]


class VofaJustFloatDemuxer:
    """同时解析 VOFA+ JustFloat 波形帧与穿插的 `BB,...` 黑匣子 ASCII 行。"""

    def __init__(self, max_channels: int = MAX_VOFA_CHANNELS, max_buf: int = 8192) -> None:
        self._buf = bytearray()
        self._max_channels = max_channels
        self._max_buf = max_buf
        self.packets_decoded = 0
        self.text_lines_decoded = 0

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, data: bytes | bytearray) -> tuple[list[VofaPacket], list[str]]:
        """喂入新到达字节流，返回 (JustFloat 波形帧列表, 剥离出的 ASCII 文本行列表)。"""
        if not data:
            return [], []
        self._buf.extend(data)
        if len(self._buf) > self._max_buf:
            del self._buf[: len(self._buf) - self._max_buf]

        packets: list[VofaPacket] = []
        lines: list[str] = []

        while self._buf:
            # 1) 优先识别行首以 "BB," 开头的黑匣子文本行（避免被误判为浮点二进制流）
            bb_pos = self._buf.find(b"BB,")
            tail_pos = self._buf.find(VOFA_JUSTFLOAT_TAIL)

            if bb_pos != -1 and (tail_pos == -1 or bb_pos < tail_pos):
                if bb_pos > 0:
                    # 丢弃 BB, 之前的残余噪声字节
                    del self._buf[:bb_pos]
                nl_pos = self._buf.find(b"\n")
                if nl_pos == -1:
                    break  # 半行，等待后续字节
                raw_line = bytes(self._buf[: nl_pos + 1])
                del self._buf[: nl_pos + 1]
                text = raw_line.decode("ascii", errors="ignore").strip()
                if text:
                    lines.append(text)
                    self.text_lines_decoded += 1
                continue

            # 2) 按 JustFloat 4 字节尾 (0x00, 0x00, 0x80, 0x7F) 切片
            if tail_pos == -1:
                break

            payload = bytes(self._buf[:tail_pos])
            del self._buf[: tail_pos + 4]

            # 若帧前粘连了非 4 字节对齐的残留垃圾，从末尾按 4 字节对齐截取有效通道
            if len(payload) < 4:
                continue
            rem = len(payload) % 4
            if rem != 0:
                payload = payload[rem:]
            n_ch = len(payload) // 4
            if n_ch == 0 or n_ch > self._max_channels:
                continue

            vals = struct.unpack(f"<{n_ch}f", payload)
            if all(math.isfinite(v) for v in vals):
                packets.append(VofaPacket(values=vals))
                self.packets_decoded += 1

        return packets, lines


def pack_vofa_justfloat(values: list[float] | tuple[float, ...]) -> bytes:
    """将多通道浮点数组打包为 VOFA+ JustFloat 帧（供虚拟仿真与单元测试使用）。"""
    return struct.pack(f"<{len(values)}f", *(float(v) for v in values)) + VOFA_JUSTFLOAT_TAIL
