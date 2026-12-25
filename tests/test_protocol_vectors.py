"""KPCD Rev4.4 逐字节协议测试向量（严格对齐 WG_FOC/tests/test_kpcd_protocol.c）。"""

from __future__ import annotations

import struct

from wg_foc_studio.protocol import (
    KPCD_MAC_HOST_DEFAULT,
    KPCD_MAC_SLAVE_DEFAULT,
    KPCD_PORT_IAP,
    KPCD_PORT_INFO,
    KPCD_PORT_REG,
    REG_BY_NAME,
    KpcdStreamParser,
    build_iap_calc_crc,
    build_iap_read,
    build_iap_write,
    build_info_request,
    build_qxchg_request,
    build_reg_read,
    build_reg_write,
    build_search_request,
    crc16_modbus,
    crc16_modbus_update,
    decode_foc_fault_flags,
    decode_kpcd_status_flags,
    decode_ret8,
    describe_kpcd_frame,
    format_foc_fault_summary,
    format_reg_physical,
    pack_kpcd_frame,
)


def test_crc16_modbus_standard_and_streaming() -> None:
    """Modbus CRC-16 标准向量 "123456789" -> 0x4B37 及分段流式更新等价性。"""
    assert crc16_modbus(b"123456789") == 0x4B37
    # 流式增量计算与一次性计算完全一致（IAP CAL_CRC 语义）
    crc = 0xFFFF
    crc = crc16_modbus_update(crc, b"1234")
    crc = crc16_modbus_update(crc, b"56789")
    assert crc == 0x4B37
    # WG_FOC/tests/test_kpcd_protocol.c 实测 IAP 8 字节向量：0x01..0x08 -> 0xCFB0
    assert crc16_modbus(bytes(range(1, 9))) == 0xCFB0


def test_kpcd_exact_hex_vectors_from_firmware() -> None:
    """逐字节校验与 WG_FOC/tests/test_kpcd_protocol.c 全部官方测试帧完全一致。"""
    # 1. 端口 0x01 基础信息查询
    req_info = bytes((0x00, 0xFE, 0x02, 0x40, 0x01, 0x44, 0x28))
    assert build_info_request(dst_mac=0xFE, src_mac=0x00, src_port=0x40) == req_info

    # 2. 端口 0x05 写寄存器 0x0124 = 0x01020304
    req_wr = bytes((0x00, 0xFE, 0x09, 0x40, 0x05, 0x20, 0x24, 0x01, 0x04, 0x03, 0x02, 0x01, 0x59, 0x4C))
    assert build_reg_write(0xFE, 0x0124, bytes((0x04, 0x03, 0x02, 0x01))) == req_wr

    # 3. 端口 0x05 写成功应答帧
    exp_wr = bytes((0xFE, 0x00, 0x03, 0x05, 0x40, 0x00, 0x34, 0x40))
    assert pack_kpcd_frame(0xFE, 0x00, KPCD_PORT_REG, 0x40, b"\x00") == exp_wr

    # 4. 端口 0x05 读寄存器 0x0124 (4 字节) 与应答
    req_rd = bytes((0x00, 0xFE, 0x06, 0x40, 0x05, 0x00, 0x24, 0x01, 0x04, 0x60, 0xA0))
    assert build_reg_read(0xFE, 0x0124, 4) == req_rd

    exp_rd = bytes((0xFE, 0x00, 0x07, 0x05, 0x40, 0x00, 0x04, 0x03, 0x02, 0x01, 0x3F, 0x87))
    assert pack_kpcd_frame(0xFE, 0x00, KPCD_PORT_REG, 0x40, bytes((0x00, 0x04, 0x03, 0x02, 0x01))) == exp_rd

    # 5. 切入规划位置模式 state(0x0400) = 5 及给定 +90° tp_pos(0x0150) = 0x00004000
    req_tp_en = bytes((0x00, 0xFE, 0x06, 0x40, 0x05, 0x20, 0x00, 0x04, 0x05, 0xE9, 0xFB))
    assert build_reg_write(0xFE, 0x0400, b"\x05") == req_tp_en

    req_90deg = bytes((0x00, 0xFE, 0x09, 0x40, 0x05, 0x20, 0x50, 0x01, 0x00, 0x40, 0x00, 0x00, 0x63, 0xBC))
    assert build_reg_write(0xFE, 0x0150, struct.pack("<i", 0x4000)) == req_90deg

    # 6. 端口 0x06 qxchg 快速交换
    req_qx = bytes((0x00, 0xFE, 0x06, 0x40, 0x06, 0x00, 0x40, 0x00, 0x00, 0x65, 0x2C))
    assert build_qxchg_request(0xFE, struct.pack("<i", 0x4000)) == req_qx

    # 7. 端口 0x08 IAP 写 / 读 / CRC16
    req_iap_wr = bytes(
        (0x00, 0xFE, 0x0F, 0x40, 0x08, 0x20, 0x00, 0x60, 0x00, 0x08, 1, 2, 3, 4, 5, 6, 7, 8, 0x4B, 0xDD)
    )
    assert build_iap_write(0xFE, 0x08006000, bytes(range(1, 9))) == req_iap_wr

    exp_iap_ok = bytes((0xFE, 0x00, 0x03, 0x08, 0x40, 0x00, 0xA5, 0x83))
    assert pack_kpcd_frame(0xFE, 0x00, KPCD_PORT_IAP, 0x40, b"\x00") == exp_iap_ok

    req_iap_rd = bytes((0x00, 0xFE, 0x08, 0x40, 0x08, 0x00, 0x00, 0x60, 0x00, 0x08, 0x08, 0x90, 0xE4))
    assert build_iap_read(0xFE, 0x08006000, 8) == req_iap_rd

    exp_iap_rd = bytes(
        (0xFE, 0x00, 0x0B, 0x08, 0x40, 0x00, 1, 2, 3, 4, 5, 6, 7, 8, 0x69, 0x94)
    )
    assert pack_kpcd_frame(0xFE, 0x00, KPCD_PORT_IAP, 0x40, b"\x00" + bytes(range(1, 9))) == exp_iap_rd

    req_iap_crc = bytes(
        (0x00, 0xFE, 0x0B, 0x40, 0x08, 0x10, 0x00, 0x60, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00, 0x82, 0xE9)
    )
    assert build_iap_calc_crc(0xFE, 0x08006000, 8) == req_iap_crc

    exp_iap_crc = bytes((0xFE, 0x00, 0x05, 0x08, 0x40, 0x00, 0xB0, 0xCF, 0x0F, 0x03))
    assert pack_kpcd_frame(0xFE, 0x00, KPCD_PORT_IAP, 0x40, struct.pack("<BH", 0, 0xCFB0)) == exp_iap_crc


def test_stream_parser_handles_noise_sticky_and_split_frames() -> None:
    """滑动窗口重组器在噪声前导、粘包与逐字节分片下均能无损提取全部有效帧。"""
    f1 = build_info_request()
    f2 = build_search_request(max_time_ms=500, mac_start=0x00, mac_end=0xFF, filter_str="kpfoc")
    f3 = build_reg_read(KPCD_MAC_SLAVE_DEFAULT, 0x0480, 0x26)

    bad_crc_frame = bytes((0x00, 0xFE, 0x02, 0x40, 0x01, 0x00, 0x00))
    noisy_stream = b"\xaa\x55\x00\xff\x01" + bad_crc_frame + f1 + b"\xde\xad" + f2 + f3
    parser = KpcdStreamParser()
    out = []
    # 模拟逐字节/随机小块到达
    for i in range(0, len(noisy_stream), 3):
        out.extend(parser.feed(noisy_stream[i : i + 3]))

    assert len(out) == 3
    assert out[0].service_port == KPCD_PORT_INFO
    assert out[0].src_mac == KPCD_MAC_HOST_DEFAULT
    assert out[1].dst_mac == 0xFF
    assert out[2].service_port == KPCD_PORT_REG
    assert parser.frames_parsed == 3
    assert parser.crc_errors >= 1

    # 校验人类可读摘要不抛异常且包含关键信息
    assert "INFO" in describe_kpcd_frame(out[0])
    assert "REG" in describe_kpcd_frame(out[2])


def test_ret8_fault_codes_and_physical_formatters() -> None:
    """验证 ret8 状态字节解码（bit7=error_flag, bit6=warn_flag, low4=err）、32 位故障中文字典与物理量换算。"""
    assert decode_ret8(0x00) == (0, False, False)
    assert decode_ret8(0x83) == (3, True, False)
    assert decode_ret8(0x40) == (0, False, True)

    faults = decode_foc_fault_flags((1 << 0) | (1 << 11))
    names = [f.name for f in faults]
    assert "OVER_CURRENT" in names
    assert "DRV_FAULT" in names
    assert "nFAULT" in faults[1].zh_name
    assert "过流" in format_foc_fault_summary((1 << 0) | (1 << 11))
    assert "无故障" in format_foc_fault_summary(0)

    kpcd_msgs = decode_kpcd_status_flags(0x11, 0x00, 0x00)
    assert len(kpcd_msgs) == 2

    # 寄存器物理量友好格式
    assert "0.2500 rev" in format_reg_physical(REG_BY_NAME["tp_pos"], 0x4000)
    assert "V" in format_reg_physical(REG_BY_NAME["bus_voltage"], 240)
    assert "A" in format_reg_physical(REG_BY_NAME["meas_iq"], 3277, cur_scale=10.0 / 32768.0)
    assert "空闲" in format_reg_physical(REG_BY_NAME["state"], 0) or "IDLE" in format_reg_physical(REG_BY_NAME["state"], 0)
