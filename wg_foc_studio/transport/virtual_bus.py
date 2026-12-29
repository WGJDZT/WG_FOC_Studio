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


class VirtualWgDualR5Transport(VirtualMultiAxisBusTransport):
    """WG Dual FOC R5 (AT32F435RGT7 双轴隔离驱动板) 共享单口双 MAC 虚拟仿真后端。

    精确复现 WG_FOC/bsp/wg_dual_r5 实机拓扑：
    - 单物理口 (USB-C USART6 / RS-485 CDCTL01A) 路由双轴单播 MAC 0x01 / 0x02 与广播 0xFF；
    - 轴 A (MAC 0x01)：SPI 绝对磁编码器 (AS5047P, sensor_type=0)，7 极对、Rs=0.50 Ω、Ls=0.45 mH、ψf=15 mWb；
    - 轴 B (MAC 0x02)：ABZ 正交增量编码器 (sensor_type=2)，4 极对、Rs=0.60 Ω、Ls=0.50 mH、ψf=18 mWb；
    - 端口 0x10 CAPABILITY 报告 hw_rev=0x0500、axis_count=2；
    - 端口 0x13 DIAG 报告 R5 板级错误码与联锁状态位图 (reg0=0, reg1=0x0D/0x0F)；
    - 端口 0x11 支持一键全套有感参数辨识 RPC (WG_RPC_TASK_FULL_MOTOR_ID=9)。
    """

    def __init__(
        self,
        *,
        mac_a: int = 0x01,
        mac_b: int = 0x02,
        ctrl_path: str = "CASCADE_PID",
    ) -> None:
        from wg_foc_studio.protocol import (
            WG_HW_REV_WG_DUAL_R5,
            WG_SENSOR_TYPE_ABZ_ENCODER,
            WG_SENSOR_TYPE_SPI_ENCODER,
        )

        self._lock = threading.RLock()
        self._open = False
        node_a = VirtualCdfocTransport(
            mac=mac_a,
            ctrl_path=ctrl_path,
            hw_rev=WG_HW_REV_WG_DUAL_R5,
            axis_count=2,
            elec_sensor_type=WG_SENSOR_TYPE_SPI_ENCODER,
            info_str=f"M: wg_dual_r5_A; HW: R5; MCU: AT32F435; FB: SPI-ENC; BUS: USB-USART6; PATH: {ctrl_path}",
            board_label=f"WG Dual FOC R5 Axis A (MAC=0x{mac_a & 0xFF:02X})",
            pole_pairs=7,
            rs=0.50,
            ls=0.00045,
            flux=0.015,
            inertia_j=0.00035,
            damping_b=0.00025,
        )
        node_b = VirtualCdfocTransport(
            mac=mac_b,
            ctrl_path=ctrl_path,
            hw_rev=WG_HW_REV_WG_DUAL_R5,
            axis_count=2,
            elec_sensor_type=WG_SENSOR_TYPE_ABZ_ENCODER,
            info_str=f"M: wg_dual_r5_B; HW: R5; MCU: AT32F435; FB: ABZ; BUS: USB-USART6; PATH: {ctrl_path}",
            board_label=f"WG Dual FOC R5 Axis B (MAC=0x{mac_b & 0xFF:02X})",
            pole_pairs=4,
            rs=0.60,
            ls=0.00050,
            flux=0.018,
            inertia_j=0.00030,
            damping_b=0.00020,
        )
        self._nodes = {(mac_a & 0xFF): node_a, (mac_b & 0xFF): node_b}
        self._active_scope_mac = mac_a & 0xFF

    @property
    def name(self) -> str:
        macs = ",".join(f"0x{m:02X}" for m in sorted(self._nodes))
        return f"Virtual WG Dual FOC R5 (USB-C/RS-485) [{macs}]"

