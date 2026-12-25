"""Modbus CRC-16 计算模块（与 WG_FOC 固件 foc_crc16_modbus 逐比特一致）。"""

from __future__ import annotations

_CRC16_TABLE: tuple[int, ...] = tuple(
    (lambda c: [c := ((c >> 1) ^ 0xA001) if (c & 1) else (c >> 1) for _ in range(8)][-1])(i)
    for i in range(256)
)


def crc16_modbus_update(crc: int, data: bytes | bytearray | memoryview) -> int:
    """增量更新 Modbus CRC-16（多项式 0xA001 反射，供 IAP 大文件流式校验使用）。"""
    crc &= 0xFFFF
    table = _CRC16_TABLE
    for byte in data:
        crc = (crc >> 8) ^ table[(crc ^ byte) & 0xFF]
    return crc


def crc16_modbus(data: bytes | bytearray | memoryview) -> int:
    """计算字节流的标准 Modbus CRC-16（初值 0xFFFF，小端输出）。"""
    return crc16_modbus_update(0xFFFF, data)
