"""多轴共享 RS-485 / CDBUS 虚拟总线仿真传输层（免硬件体验多节点扫描、快切与广播 0xFF 急停）。"""

from __future__ import annotations

import threading
import time

from .base import AbstractByteTransport
from .virtual_pmsm import VirtualCdfocTransport


class VirtualMultiAxisBusTransport(AbstractByteTransport):
    """在单条共享虚拟 RS-485/CDBUS 总线上挂载多台独立 CDFOC v4.3.1 驱动节点。

    典型场景（例如三自由度机械臂关节）：
    - MAC 0x01 (肩关节, CASCADE_PID)
    - MAC 0x02 (肘关节, HYBRID_LQR)
    - MAC 0x03 (腕关节, ADRC)

    特点：
    1. 写入总线的每一字节同步广播送达全部在线节点；各节点按 KPCD Rev4.4 规则自行过滤 MAC 与静音状态；
    2. 广播查找帧 (0xFF, Port 0x01, subcmd 0x10) 可一次性收集所有匹配节点的设备信息；
    3. 广播急停帧 (0xFF, Port 0x05, 0xA0 WRITE_NR state=0) 可在单帧内同步关停全部电机轴！
    """

    def __init__(
        self,
        nodes: tuple[tuple[int, str], ...] = (
            (0x01, "CASCADE_PID"),
            (0x02, "HYBRID_LQR"),
            (0x03, "ADRC"),
        ),
    ) -> None:
        self._nodes: dict[int, VirtualCdfocTransport] = {
            (mac & 0xFF): VirtualCdfocTransport(mac=mac, ctrl_path=path) for mac, path in nodes
        }
        self._active_scope_mac: int = nodes[0][0] & 0xFF
        self._open = False
        self._lock = threading.RLock()

    @property
    def name(self) -> str:
        macs = ",".join(f"0x{m:02X}" for m in sorted(self._nodes))
        return f"Virtual RS-485 Multi-Axis Bus [{macs}]"

    @property
    def node_macs(self) -> list[int]:
        return sorted(self._nodes)

    def get_node(self, mac: int) -> VirtualCdfocTransport | None:
        return self._nodes.get(mac & 0xFF)

    def set_active_scope_mac(self, mac: int) -> None:
        if (mac & 0xFF) in self._nodes:
            self._active_scope_mac = mac & 0xFF

    @property
    def active_node(self) -> VirtualCdfocTransport:
        return self._nodes[self._active_scope_mac]

    @property
    def scope_transport(self) -> AbstractByteTransport:
        """返回当前焦点节点的虚拟 PB10 DBG_TX 示波器与黑匣子通道。"""
        return self.active_node.scope_transport

    def open(self) -> None:
        with self._lock:
            if self._open:
                return
            for node in self._nodes.values():
                node.open()
            self._open = True

    def close(self) -> None:
        with self._lock:
            self._open = False
            for node in self._nodes.values():
                node.close()

    @property
    def is_open(self) -> bool:
        return self._open

    def set_baudrate(self, baudrate: int) -> None:
        for node in self._nodes.values():
            node.set_baudrate(baudrate)

    def write(self, data: bytes) -> int:
        if not self._open:
            raise OSError("虚拟多轴总线未打开")
        for node in self._nodes.values():
            node.write(data)
        return len(data)

    def read(self, max_bytes: int = 1024, timeout_s: float = 0.02) -> bytes:
        if not self._open:
            return b""
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            chunks: list[bytes] = []
            for node in self._nodes.values():
                part = node.read(max_bytes=max_bytes, timeout_s=0.0)
                if part:
                    chunks.append(part)
            if chunks:
                return b"".join(chunks)
            if time.monotonic() >= deadline:
                return b""
            time.sleep(0.002)
