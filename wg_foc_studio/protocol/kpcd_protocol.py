"""KPCD Rev4.4 协议帧编解码、流式重组器与可读抓包解码器（100% 字节级兼容 WG_FOC）。"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .crc16 import crc16_modbus
from .kpcd_regmap import REG_BY_OFFSET
from .wg_cdnp_defs import WG_CDNP_PORT_NAMES

KPCD_MAC_HOST_DEFAULT = 0x00
KPCD_MAC_SLAVE_DEFAULT = 0xFE
KPCD_MAC_BROADCAST = 0xFF

KPCD_PORT_INFO = 0x01
KPCD_PORT_REG = 0x05
KPCD_PORT_QXCHG = 0x06
KPCD_PORT_IAP = 0x08
KPCD_PORT_DBG_PRINT = 0x09
KPCD_PORT_DBG_WAVE = 0x0A

KPCD_REG_CMD_READ = 0x00
KPCD_REG_CMD_READ_DFT = 0x01
KPCD_REG_CMD_WRITE = 0x20
KPCD_REG_CMD_WRITE_NR = 0xA0

KPCD_IAP_CMD_READ = 0x00
KPCD_IAP_CMD_CAL_CRC = 0x10
KPCD_IAP_CMD_WRITE = 0x20
KPCD_IAP_CMD_ERASE = 0x2F
KPCD_IAP_CMD_WRITE_NR = 0xA0

KPCD_MAX_PAYLOAD_LEN = 251
KPCD_MAX_FRAME_LEN = 258

PORT_NAMES: dict[int, str] = {
    KPCD_PORT_INFO: "INFO(0x01)",
    KPCD_PORT_REG: "REG(0x05)",
    KPCD_PORT_QXCHG: "QXCHG(0x06)",
    KPCD_PORT_IAP: "IAP(0x08)",
    KPCD_PORT_DBG_PRINT: "DBG_PRINT(0x09)",
    KPCD_PORT_DBG_WAVE: "DBG_WAVE(0x0A)",
    **WG_CDNP_PORT_NAMES,
}


@dataclass(frozen=True)
class KpcdFrame:
    """一条完整校验通过的 KPCD Rev4.4 帧。"""

    src_mac: int
    dst_mac: int
    src_port: int
    dst_port: int
    payload: bytes
    raw: bytes

    @property
    def is_reply(self) -> bool:
        return self.src_port < 0x40 and self.dst_port >= 0x40

    @property
    def service_port(self) -> int:
        return self.src_port if self.is_reply else self.dst_port


def pack_kpcd_frame(
    src_mac: int,
    dst_mac: int,
    src_port: int,
    dst_port: int,
    payload: bytes = b"",
) -> bytes:
    """按小端序与 Modbus CRC-16 打包标准 KPCD 帧。"""
    if len(payload) > KPCD_MAX_PAYLOAD_LEN:
        raise ValueError(f"KPCD 载荷超长: {len(payload)} > {KPCD_MAX_PAYLOAD_LEN}")
    header = bytes(
        (
            src_mac & 0xFF,
            dst_mac & 0xFF,
            (len(payload) + 2) & 0xFF,
            src_port & 0x7F,
            dst_port & 0x7F,
        )
    )
    body = header + payload
    crc = crc16_modbus(body)
    return body + struct.pack("<H", crc)


class KpcdStreamParser:
    """字节流滑动窗口 KPCD 帧重组与 CRC-16 校验器（容忍粘包、半包与链路噪声）。"""

    def __init__(self, max_buf: int = 4096) -> None:
        self._buf = bytearray()
        self._max_buf = max_buf
        self.crc_errors = 0
        self.frames_parsed = 0

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, data: bytes | bytearray) -> list[KpcdFrame]:
        if not data:
            return []
        self._buf.extend(data)
        if len(self._buf) > self._max_buf:
            del self._buf[: len(self._buf) - self._max_buf]

        frames: list[KpcdFrame] = []
        while len(self._buf) >= 7:
            found_frame = False
            first_pending: int | None = None
            max_start = len(self._buf) - 7
            idx = 0
            while idx <= max_start:
                length = self._buf[idx + 2]
                src_port = self._buf[idx + 3]
                dst_port = self._buf[idx + 4]
                if length < 2 or length > 253 or src_port > 0x7F or dst_port > 0x7F:
                    idx += 1
                    continue
                total = length + 5
                if idx + total > len(self._buf):
                    # 可能是合法半包，也可能是噪声字节恰好伪装出较大长度：先记录最早半包位并继续前瞻
                    if first_pending is None:
                        first_pending = idx
                    idx += 1
                    continue
                candidate = bytes(self._buf[idx : idx + total])
                calc_crc = crc16_modbus(candidate[:-2])
                recv_crc = struct.unpack("<H", candidate[-2:])[0]
                if calc_crc == recv_crc:
                    frames.append(
                        KpcdFrame(
                            src_mac=candidate[0],
                            dst_mac=candidate[1],
                            src_port=candidate[3],
                            dst_port=candidate[4],
                            payload=candidate[5:-2],
                            raw=candidate,
                        )
                    )
                    del self._buf[: idx + total]
                    self.frames_parsed += 1
                    found_frame = True
                    break
                self.crc_errors += 1
                idx += 1

            if not found_frame:
                if first_pending is not None:
                    if first_pending > 0:
                        del self._buf[:first_pending]
                else:
                    # 保留末尾至多 6 字节供下一批分片拼出 7 字节帧头
                    keep = min(6, len(self._buf))
                    del self._buf[: len(self._buf) - keep]
                break
        return frames


# ==================== 各端口标准请求构造函数 ====================


def build_info_request(
    dst_mac: int = KPCD_MAC_SLAVE_DEFAULT,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x01 基础设备信息查询帧（同时解除目标设备端口 0x05 静音）。"""
    return pack_kpcd_frame(src_mac, dst_mac, src_port, KPCD_PORT_INFO, b"")


def build_search_request(
    max_time_ms: int = 100,
    mac_start: int = 0x00,
    mac_end: int = 0xFE,
    filter_str: str = "",
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x01 子命令 0x10 广播条件查找帧（支持地址段与设备信息串过滤）。"""
    payload = (
        struct.pack("<BHBB", 0x10, max_time_ms & 0xFFFF, mac_start & 0xFF, mac_end & 0xFF)
        + filter_str.encode("ascii", errors="ignore")
    )
    return pack_kpcd_frame(src_mac, KPCD_MAC_BROADCAST, src_port, KPCD_PORT_INFO, payload)


def build_reg_read(
    dst_mac: int,
    offset: int,
    length: int,
    *,
    read_default: bool = False,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x05 寄存器读取或读出厂默认值帧。"""
    subcmd = KPCD_REG_CMD_READ_DFT if read_default else KPCD_REG_CMD_READ
    payload = struct.pack("<BHB", subcmd, offset & 0xFFFF, length & 0xFF)
    return pack_kpcd_frame(src_mac, dst_mac, src_port, KPCD_PORT_REG, payload)


def build_reg_write(
    dst_mac: int,
    offset: int,
    data: bytes,
    *,
    no_reply: bool = False,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x05 寄存器写入帧（可选无回复写 0xA0）。"""
    subcmd = KPCD_REG_CMD_WRITE_NR if no_reply else KPCD_REG_CMD_WRITE
    payload = struct.pack("<BH", subcmd, offset & 0xFFFF) + data
    return pack_kpcd_frame(src_mac, dst_mac, src_port, KPCD_PORT_REG, payload)


def build_qxchg_request(
    dst_mac: int,
    write_payload: bytes,
    *,
    multi_axis: bool = False,
    no_reply: bool = False,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port_base: int = 0x40,
) -> bytes:
    """构造端口 0x06 快速交换帧（bit4=多轴组播，bit3=无回复）。"""
    sp = (src_port_base & 0x67) | (0x10 if multi_axis else 0x00) | (0x08 if no_reply else 0x00)
    return pack_kpcd_frame(src_mac, dst_mac, sp, KPCD_PORT_QXCHG, write_payload)


def build_iap_erase(
    dst_mac: int,
    addr: int,
    length: int,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x08 IAP Flash 擦除帧 (0x2F)。"""
    payload = struct.pack("<BII", KPCD_IAP_CMD_ERASE, addr & 0xFFFFFFFF, length & 0xFFFFFFFF)
    return pack_kpcd_frame(src_mac, dst_mac, src_port, KPCD_PORT_IAP, payload)


def build_iap_write(
    dst_mac: int,
    addr: int,
    chunk: bytes,
    *,
    no_reply: bool = False,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x08 IAP Flash 写入帧 (0x20/0xA0)。"""
    subcmd = KPCD_IAP_CMD_WRITE_NR if no_reply else KPCD_IAP_CMD_WRITE
    payload = struct.pack("<BI", subcmd, addr & 0xFFFFFFFF) + chunk
    return pack_kpcd_frame(src_mac, dst_mac, src_port, KPCD_PORT_IAP, payload)


def build_iap_read(
    dst_mac: int,
    addr: int,
    length: int,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x08 IAP Flash 回读帧 (0x00)。"""
    payload = struct.pack("<BIB", KPCD_IAP_CMD_READ, addr & 0xFFFFFFFF, length & 0xFF)
    return pack_kpcd_frame(src_mac, dst_mac, src_port, KPCD_PORT_IAP, payload)


def build_iap_calc_crc(
    dst_mac: int,
    addr: int,
    length: int,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x08 IAP Flash 流式 Modbus CRC-16 校验请求帧 (0x10)。"""
    payload = struct.pack("<BII", KPCD_IAP_CMD_CAL_CRC, addr & 0xFFFFFFFF, length & 0xFFFFFFFF)
    return pack_kpcd_frame(src_mac, dst_mac, src_port, KPCD_PORT_IAP, payload)


def decode_ret8(ret8: int) -> tuple[int, bool, bool]:
    """解码端口 0x05 应答首字节 ret8，返回 (err_code, has_error_flag, has_warn_flag)。"""
    return (ret8 & 0x0F), bool(ret8 & 0x80), bool(ret8 & 0x40)


def describe_kpcd_frame(frame: KpcdFrame) -> str:
    """将 KPCD 帧翻译为面向开发者的可读语义摘要（供协议抓包器使用）。"""
    sport = frame.service_port
    pname = PORT_NAMES.get(sport, f"PORT(0x{sport:02X})")
    p = frame.payload
    if sport == KPCD_PORT_INFO:
        if frame.is_reply:
            return f"{pname} 应答: {p.decode('utf-8', errors='replace')}"
        if not p:
            return f"{pname} 基础信息查询"
        if p[0] == 0x10 and len(p) >= 5:
            tmo, s_mac, e_mac = struct.unpack("<HBB", p[1:5])
            needle = p[5:].decode("ascii", errors="replace")
            return f"{pname} 条件查找 MAC[{s_mac:#04x}..{e_mac:#04x}] tmo={tmo}ms '{needle}'"
    elif sport == KPCD_PORT_REG:
        if frame.is_reply and len(p) >= 1:
            err, eflag, wflag = decode_ret8(p[0])
            flags = f" err={err}" + (" [FLT]" if eflag else "") + (" [WARN]" if wflag else "")
            return f"{pname} 应答:{flags} data={len(p) - 1}B"
        if len(p) >= 3:
            sub = p[0]
            off = struct.unpack("<H", p[1:3])[0]
            reg = REG_BY_OFFSET.get(off)
            rlabel = f"{reg.name}({off:#06x})" if reg else f"{off:#06x}"
            if sub in (KPCD_REG_CMD_READ, KPCD_REG_CMD_READ_DFT) and len(p) >= 4:
                tag = "读默认" if sub == KPCD_REG_CMD_READ_DFT else "读"
                return f"{pname} {tag} {rlabel} len={p[3]}B"
            if sub in (KPCD_REG_CMD_WRITE, KPCD_REG_CMD_WRITE_NR):
                tag = "写(无回)" if sub == KPCD_REG_CMD_WRITE_NR else "写"
                return f"{pname} {tag} {rlabel} {len(p) - 3}B [{p[3:].hex(' ')}]"
    elif sport == KPCD_PORT_QXCHG:
        tag = "应答" if frame.is_reply else "快写"
        return f"{pname} {tag} {len(p)}B"
    elif sport == KPCD_PORT_IAP:
        if frame.is_reply and p:
            return f"{pname} 应答 status={p[0]} ({len(p) - 1}B)"
        if len(p) >= 5:
            addr = struct.unpack("<I", p[1:5])[0]
            cmd_map = {0x00: "READ", 0x10: "CRC", 0x20: "WRITE", 0x2F: "ERASE", 0xA0: "WRITE_NR"}
            return f"{pname} {cmd_map.get(p[0], hex(p[0]))} @{addr:#010x} ({len(p) - 5}B)"
    elif sport == KPCD_PORT_DBG_PRINT:
        return f"{pname} {p.decode('utf-8', errors='replace').strip()}"
    elif sport in WG_CDNP_PORT_NAMES:
        from .wg_cdnp import describe_wg_cdnp_frame

        desc = describe_wg_cdnp_frame(frame)
        if desc is not None:
            return desc
    return f"{pname} payload={len(p)}B"
