"""传输抽象层与线程安全 KPCD Rev4.4 主站客户端（零 Qt 依赖，可独立作自动化脚本 SDK）。"""

from __future__ import annotations

import struct
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from wg_foc_studio.protocol import (
    DEFAULT_CUR_SCALE,
    KPCD_MAC_BROADCAST,
    KPCD_MAC_HOST_DEFAULT,
    KPCD_MAC_SLAVE_DEFAULT,
    KPCD_PORT_DBG_PRINT,
    KPCD_PORT_IAP,
    KPCD_PORT_INFO,
    KPCD_PORT_QXCHG,
    KPCD_PORT_REG,
    REG_BY_NAME,
    KpcdFrame,
    KpcdStreamParser,
    RegisterDef,
    TelemetrySnapshot,
    build_iap_calc_crc,
    build_iap_erase,
    build_iap_read,
    build_iap_write,
    build_info_request,
    build_qxchg_request,
    build_reg_read,
    build_reg_write,
    build_search_request,
    decode_ret8,
    describe_kpcd_frame,
    parse_telemetry_block,
)


class AbstractByteTransport(ABC):
    """通用字节流传输接口（兼容串口、RS-485/CDBUS、虚拟仿真后端）。"""

    @abstractmethod
    def open(self) -> None:
        """打开底层链路。"""

    @abstractmethod
    def close(self) -> None:
        """关闭底层链路。"""

    @property
    @abstractmethod
    def is_open(self) -> bool:
        """返回链路当前是否处于打开状态。"""

    @abstractmethod
    def write(self, data: bytes) -> int:
        """发送字节流。"""

    @abstractmethod
    def read(self, max_bytes: int = 1024, timeout_s: float = 0.02) -> bytes:
        """在指定超时内读取可用字节。"""

    def set_baudrate(self, baudrate: int) -> None:
        """可选动态切换波特率（供 KPCD 修改 BAUD_RATE 寄存器后同步主站串口）。"""
        del baudrate

    @property
    def name(self) -> str:
        return self.__class__.__name__


@dataclass(frozen=True)
class PacketEvent:
    """供开发者协议抓包器消费的单帧事件。"""

    timestamp: float
    direction: str  # "TX" | "RX"
    frame: KpcdFrame
    summary: str


@dataclass(frozen=True)
class DiscoveredDevice:
    """总线扫描发现的 WG_FOC 节点信息。"""

    mac: int
    info: str


@dataclass(frozen=True)
class LinkStats:
    """主通信链路实时健康诊断快照（用于状态栏实时显示 RTT、帧率与误码率）。"""

    tx_frames: int
    rx_frames: int
    timeout_count: int
    crc_errors: int
    last_rtt_ms: float
    avg_rtt_ms: float


class KpcdTimeoutError(TimeoutError):
    """KPCD 主站请求超时异常。"""


class KpcdProtocolError(RuntimeError):
    """KPCD 从机返回非零状态码或应答格式异常。"""


class KpcdClient:
    """线程安全的 KPCD Rev4.4 主站协议客户端。

    支持：
    - 全寄存器单次/批量/默认值读取与写入；
    - 一键读取合并遥测快照（0x0400 状态 + 0x0480..0x04A5 测量区）；
    - 总线多节点广播扫描（端口 0x01 子命令 0x10）；
    - 端口 0x06 qxchg 快速通道；
    - 端口 0x08 IAP Flash 擦除/写入/回读/CRC16；
    - 单播 + 广播 0xFF 多轴联合急停保护；
    - 实时 RTT / 误码 / 超时链路健康统计与 TX/RX 全帧监听器。
    """

    def __init__(
        self,
        transport: AbstractByteTransport,
        *,
        host_mac: int = KPCD_MAC_HOST_DEFAULT,
        target_mac: int = KPCD_MAC_SLAVE_DEFAULT,
        timeout_s: float = 0.35,
    ) -> None:
        self.transport = transport
        self.host_mac = host_mac & 0xFF
        self.target_mac = target_mac & 0xFF
        self.timeout_s = timeout_s
        self.cur_scale: float = DEFAULT_CUR_SCALE

        self._lock = threading.RLock()
        self._parser = KpcdStreamParser()
        self._src_port_seq = 0x40
        self._packet_listeners: list[Callable[[PacketEvent], None]] = []
        self._dbg_print_listeners: list[Callable[[str], None]] = []
        self._tx_frames = 0
        self._rx_frames = 0
        self._timeout_count = 0
        self._last_rtt_ms = 0.0
        self._avg_rtt_ms = 0.0

    def get_link_stats(self) -> LinkStats:
        """返回线程安全的链路往返延时、收发计数与 CRC 误码统计快照。"""
        with self._lock:
            return LinkStats(
                tx_frames=self._tx_frames,
                rx_frames=self._rx_frames,
                timeout_count=self._timeout_count,
                crc_errors=self._parser.crc_errors,
                last_rtt_ms=self._last_rtt_ms,
                avg_rtt_ms=self._avg_rtt_ms,
            )

    def add_packet_listener(self, cb: Callable[[PacketEvent], None]) -> None:
        self._packet_listeners.append(cb)

    def add_dbg_print_listener(self, cb: Callable[[str], None]) -> None:
        self._dbg_print_listeners.append(cb)

    def _emit_packet(self, direction: str, frame: KpcdFrame) -> None:
        if not self._packet_listeners:
            return
        evt = PacketEvent(
            timestamp=time.time(),
            direction=direction,
            frame=frame,
            summary=describe_kpcd_frame(frame),
        )
        for cb in list(self._packet_listeners):
            try:
                cb(evt)
            except Exception:
                pass

    def _next_src_port(self) -> int:
        # 使用 0x40..0x47 轮转，避开 qxchg 的 bit3/bit4 特殊标志位
        sp = self._src_port_seq
        self._src_port_seq = 0x40 + ((self._src_port_seq - 0x40 + 1) & 0x07)
        return sp

    def send_raw_frame(self, raw: bytes) -> None:
        """发送一条完整 KPCD 原始帧并推送至抓包器。"""
        with self._lock:
            self.transport.write(raw)
            self._tx_frames += 1
            parsed = KpcdStreamParser().feed(raw)
            if parsed:
                self._emit_packet("TX", parsed[0])

    def _exchange(
        self,
        raw_req: bytes,
        *,
        expect_src_port: int,
        expect_dst_port: int,
        expect_mac: int | None = None,
        timeout_s: float | None = None,
    ) -> KpcdFrame:
        tmo = self.timeout_s if timeout_s is None else timeout_s
        with self._lock:
            # 发送前排空陈旧字节
            self._drain_async_unlocked()
            t_req = time.monotonic()
            self.send_raw_frame(raw_req)
            deadline = t_req + tmo
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    self._timeout_count += 1
                    raise KpcdTimeoutError(
                        f"KPCD 应答超时 (port=0x{expect_src_port:02X}, mac=0x{(expect_mac if expect_mac is not None else self.target_mac):02X})"
                    )
                chunk = self.transport.read(512, timeout_s=min(0.02, rem))
                if not chunk:
                    continue
                for frame in self._parser.feed(chunk):
                    self._rx_frames += 1
                    self._emit_packet("RX", frame)
                    if frame.src_port == KPCD_PORT_DBG_PRINT or frame.dst_port == KPCD_PORT_DBG_PRINT:
                        text = frame.payload.decode("utf-8", errors="replace")
                        for cb in list(self._dbg_print_listeners):
                            cb(text)
                        continue
                    if (
                        frame.src_port == expect_src_port
                        and frame.dst_port == expect_dst_port
                        and (expect_mac is None or frame.src_mac == expect_mac)
                    ):
                        rtt_ms = (time.monotonic() - t_req) * 1000.0
                        self._last_rtt_ms = rtt_ms
                        self._avg_rtt_ms = (
                            rtt_ms if self._avg_rtt_ms <= 0.0 else (0.8 * self._avg_rtt_ms + 0.2 * rtt_ms)
                        )
                        return frame

    def _drain_async_unlocked(self) -> None:
        chunk = self.transport.read(1024, timeout_s=0.0)
        if not chunk:
            return
        for frame in self._parser.feed(chunk):
            self._emit_packet("RX", frame)
            if frame.src_port == KPCD_PORT_DBG_PRINT or frame.dst_port == KPCD_PORT_DBG_PRINT:
                text = frame.payload.decode("utf-8", errors="replace")
                for cb in list(self._dbg_print_listeners):
                    cb(text)

    # ==================== 设备发现与基础信息 ====================

    def query_info(self, mac: int | None = None) -> str:
        """端口 0x01 基础信息查询（同时自动解除端口 0x05 静音）。"""
        dst = self.target_mac if mac is None else (mac & 0xFF)
        sp = self._next_src_port()
        req = build_info_request(dst_mac=dst, src_mac=self.host_mac, src_port=sp)
        reply = self._exchange(req, expect_src_port=KPCD_PORT_INFO, expect_dst_port=sp, expect_mac=dst)
        return reply.payload.decode("utf-8", errors="replace")

    def scan_devices(
        self,
        *,
        max_time_ms: int = 80,
        mac_start: int = 0x00,
        mac_end: int = 0xFE,
        filter_str: str = "",
        wait_s: float = 0.25,
    ) -> list[DiscoveredDevice]:
        """发送端口 0x01 广播条件查找帧并收集总线上所有应答节点。"""
        sp = self._next_src_port()
        req = build_search_request(
            max_time_ms=max_time_ms,
            mac_start=mac_start,
            mac_end=mac_end,
            filter_str=filter_str,
            src_mac=self.host_mac,
            src_port=sp,
        )
        found: dict[int, str] = {}
        with self._lock:
            self._drain_async_unlocked()
            self.send_raw_frame(req)
            deadline = time.monotonic() + max(wait_s, max_time_ms / 1000.0 + 0.08)
            while time.monotonic() < deadline:
                chunk = self.transport.read(512, timeout_s=0.02)
                if not chunk:
                    continue
                for frame in self._parser.feed(chunk):
                    self._emit_packet("RX", frame)
                    if frame.src_port == KPCD_PORT_INFO and frame.dst_port == sp:
                        found[frame.src_mac] = frame.payload.decode("utf-8", errors="replace")
        return [DiscoveredDevice(mac=m, info=found[m]) for m in sorted(found)]

    # ==================== 端口 0x05 寄存器读写 ====================

    def read_reg_bytes(
        self, offset: int, length: int, *, read_default: bool = False, mac: int | None = None
    ) -> bytes:
        dst = self.target_mac if mac is None else (mac & 0xFF)
        sp = self._next_src_port()
        req = build_reg_read(
            dst, offset, length, read_default=read_default, src_mac=self.host_mac, src_port=sp
        )
        reply = self._exchange(req, expect_src_port=KPCD_PORT_REG, expect_dst_port=sp, expect_mac=dst)
        if not reply.payload:
            raise KpcdProtocolError("寄存器读应答为空")
        err, _, _ = decode_ret8(reply.payload[0])
        if err != 0:
            raise KpcdProtocolError(f"寄存器读取失败 (offset={offset:#06x}, err={err})")
        return reply.payload[1:]

    def write_reg_bytes(
        self, offset: int, data: bytes, *, no_reply: bool = False, mac: int | None = None
    ) -> None:
        dst = self.target_mac if mac is None else (mac & 0xFF)
        sp = self._next_src_port()
        req = build_reg_write(
            dst, offset, data, no_reply=no_reply, src_mac=self.host_mac, src_port=sp
        )
        if no_reply:
            self.send_raw_frame(req)
            return
        reply = self._exchange(req, expect_src_port=KPCD_PORT_REG, expect_dst_port=sp, expect_mac=dst)
        if not reply.payload:
            raise KpcdProtocolError("寄存器写应答为空")
        err, _, _ = decode_ret8(reply.payload[0])
        if err != 0:
            raise KpcdProtocolError(f"寄存器写入失败 (offset={offset:#06x}, err={err})")

    def read_register(self, reg: RegisterDef | str, *, read_default: bool = False) -> int | float:
        rdef = REG_BY_NAME[reg] if isinstance(reg, str) else reg
        raw = self.read_reg_bytes(rdef.offset, rdef.size, read_default=read_default)
        return rdef.decode(raw)

    def write_register(
        self, reg: RegisterDef | str, value: int | float, *, no_reply: bool = False
    ) -> None:
        rdef = REG_BY_NAME[reg] if isinstance(reg, str) else reg
        self.write_reg_bytes(rdef.offset, rdef.encode(value), no_reply=no_reply)

    def refresh_cur_scale(self) -> float:
        """从固件读取 cur_scale (0x00A4) 并缓存，供全界面安培换算使用。"""
        val = float(self.read_register("cur_scale"))
        if val > 1e-9:
            self.cur_scale = val
        return self.cur_scale

    def read_telemetry(self) -> TelemetrySnapshot:
        """高效 3 帧批量读取完整实时遥测（状态位图 + 全部传感器/电流/母线/温度 + 电角度/规划器）。"""
        status_b = self.read_reg_bytes(0x0400, 4)
        meas_b = self.read_reg_bytes(0x0480, 0x26)
        elec_b = self.read_reg_bytes(0x0450, 2)
        tp_b = self.read_reg_bytes(0x017F, 5)
        elec_cnt = struct.unpack("<H", elec_b[:2])[0]
        tp_st, tp_vel = struct.unpack("<bi", tp_b[:5])
        return parse_telemetry_block(
            status_b,
            meas_b,
            cur_scale=self.cur_scale,
            elec_angle_cnt=elec_cnt,
            tp_state=tp_st,
            tp_vel_cnt=tp_vel,
            timestamp=time.time(),
        )

    # ==================== 系统控制快捷方法 ====================

    def emergency_stop(self, *, broadcast_all: bool = True) -> None:
        """急停：立刻对当前目标节点下发 state=0 (IDLE)，并可选向总线广播 0xFF 联合停机全部节点。"""
        if broadcast_all:
            try:
                self.write_reg_bytes(
                    0x0400, b"\x00", no_reply=True, mac=KPCD_MAC_BROADCAST
                )
            except Exception:
                pass
        try:
            self.write_register("state", 0, no_reply=True)
            self.write_register("state", 0, no_reply=False)
        except Exception:
            self.write_register("state", 0, no_reply=True)

    def clear_fault(self) -> None:
        self.write_register("error_flag", 0)

    def save_conf(self) -> None:
        self.write_register("save_conf", 1)

    def set_zero_position(self) -> None:
        self.write_register("pos_cali", 0x80)

    def start_encoder_calib(self) -> None:
        self.write_register("pos_cali", 0x01)

    def reboot(self, mode: int = 2) -> None:
        """发送软复位指令（1=进 Bootloader, 2=重启进 APP；固件先回 ACK 再复位）。"""
        self.write_register("do_reboot", mode)

    def set_bus_mac_baud(self, new_mac: int, new_baud: int) -> None:
        """原子修改从机 MAC(0x000F) 与波特率(0x0010..0x0013)，并在收到旧地址 ACK 后自动切换主站参数。"""
        payload = struct.pack("<BI", new_mac & 0xFF, int(new_baud))
        self.write_reg_bytes(0x000F, payload)
        self.target_mac = new_mac & 0xFF
        self.transport.set_baudrate(int(new_baud))

    # ==================== 端口 0x06 快速交换与 0x08 IAP ====================

    def qxchg(self, write_payload: bytes, *, no_reply: bool = False) -> bytes:
        sp = self._next_src_port()
        req = build_qxchg_request(
            self.target_mac, write_payload, no_reply=no_reply, src_mac=self.host_mac, src_port_base=sp
        )
        if no_reply:
            self.send_raw_frame(req)
            return b""
        reply = self._exchange(
            req, expect_src_port=KPCD_PORT_QXCHG, expect_dst_port=sp, expect_mac=self.target_mac
        )
        return reply.payload

    def iap_erase(self, addr: int, length: int, *, timeout_s: float = 3.0) -> None:
        sp = self._next_src_port()
        req = build_iap_erase(self.target_mac, addr, length, src_mac=self.host_mac, src_port=sp)
        reply = self._exchange(
            req,
            expect_src_port=KPCD_PORT_IAP,
            expect_dst_port=sp,
            expect_mac=self.target_mac,
            timeout_s=timeout_s,
        )
        if not reply.payload or reply.payload[0] != 0:
            raise KpcdProtocolError(f"IAP 擦除失败 @{addr:#010x}")

    def iap_write(self, addr: int, chunk: bytes, *, no_reply: bool = False) -> None:
        sp = self._next_src_port()
        req = build_iap_write(
            self.target_mac, addr, chunk, no_reply=no_reply, src_mac=self.host_mac, src_port=sp
        )
        if no_reply:
            self.send_raw_frame(req)
            return
        reply = self._exchange(
            req, expect_src_port=KPCD_PORT_IAP, expect_dst_port=sp, expect_mac=self.target_mac
        )
        if not reply.payload or reply.payload[0] != 0:
            raise KpcdProtocolError(f"IAP 写入失败 @{addr:#010x}")

    def iap_read(self, addr: int, length: int) -> bytes:
        sp = self._next_src_port()
        req = build_iap_read(self.target_mac, addr, length, src_mac=self.host_mac, src_port=sp)
        reply = self._exchange(
            req, expect_src_port=KPCD_PORT_IAP, expect_dst_port=sp, expect_mac=self.target_mac
        )
        if not reply.payload or reply.payload[0] != 0:
            raise KpcdProtocolError(f"IAP 读取失败 @{addr:#010x}")
        return reply.payload[1:]

    def iap_calc_crc(self, addr: int, length: int, *, timeout_s: float = 3.0) -> int:
        sp = self._next_src_port()
        req = build_iap_calc_crc(self.target_mac, addr, length, src_mac=self.host_mac, src_port=sp)
        reply = self._exchange(
            req,
            expect_src_port=KPCD_PORT_IAP,
            expect_dst_port=sp,
            expect_mac=self.target_mac,
            timeout_s=timeout_s,
        )
        if len(reply.payload) < 3 or reply.payload[0] != 0:
            raise KpcdProtocolError(f"IAP CRC 校验失败 @{addr:#010x}")
        return int(struct.unpack("<H", reply.payload[1:3])[0])
