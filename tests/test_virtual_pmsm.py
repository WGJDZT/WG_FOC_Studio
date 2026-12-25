"""端到端集成测试：KpcdClient + VirtualCdfocTransport（含宏自动化验收、改参时序、IAP 与黑匣子）。"""

from __future__ import annotations

import struct
import time

import pytest

from wg_foc_studio.plugins import MacroRecipe, builtin_macros, run_macro_recipe
from wg_foc_studio.protocol import (
    BlackboxStreamCollector,
    VofaJustFloatDemuxer,
    crc16_modbus,
)
from wg_foc_studio.transport import KpcdClient, KpcdTimeoutError, VirtualCdfocTransport


def test_virtual_cdfoc_info_scan_regs_qxchg_and_bus_cfg() -> None:
    """验证虚拟驱动板端口 0x01/0x05/0x06、未命中自动静音与先 ACK 后切 MAC/波特率原子语义。"""
    sim = VirtualCdfocTransport(mac=0xFE)
    sim.open()
    try:
        client = KpcdClient(sim, target_mac=0xFE, timeout_s=0.15)
        events = []
        client.add_packet_listener(events.append)

        # 1. 基础信息与广播扫描
        info = client.query_info()
        assert "cdfoc_v4_sim" in info and "WG_FOC" in info

        found = client.scan_devices(max_time_ms=20, filter_str="WG_FOC", wait_s=0.08)
        assert len(found) == 1 and found[0].mac == 0xFE

        # KPCD Rev4.4 规范：条件查找未命中时从机自动静音端口 0x05，发送 query_info() 立即解除静音
        none_found = client.scan_devices(max_time_ms=20, filter_str="NON_EXISTENT", wait_s=0.06)
        assert none_found == []
        with pytest.raises(KpcdTimeoutError):
            client.read_register("pid_speed_kp")
        assert "WG_FOC" in client.query_info()

        # 2. 读写寄存器与读出厂默认值
        dft_kp = float(client.read_register("pid_speed_kp", read_default=True))
        client.write_register("pid_speed_kp", dft_kp + 0.15)
        assert abs(float(client.read_register("pid_speed_kp")) - (dft_kp + 0.15)) < 1e-4
        assert abs(float(client.read_register("pid_speed_kp", read_default=True)) - dft_kp) < 1e-4

        # 3. 端口 0x06 qxchg 快速交换（默认 12B 写 tp_pos/tp_vel/tp_acc，返回 5B state+err+pos）
        reply = client.qxchg(struct.pack("<iii", 0x4000, 0x10000, 0x20000))
        assert len(reply) >= 5

        # 4. 原子修改 MAC 与波特率：旧地址 0xFE 收到 ACK 后客户端与从机同步切至 0x22
        client.set_bus_mac_baud(0x22, 2000000)
        assert client.target_mac == 0x22
        info_new = client.query_info()
        assert "cdfoc_v4_sim" in info_new
        assert len(events) >= 8
    finally:
        sim.close()


def test_virtual_cdfoc_iap_flash_erase_write_read_crc() -> None:
    """验证端口 0x08 IAP 全流程（擦除 -> 128B 分片烧录 -> 回读比对 -> 流式 CRC16 校验）。"""
    sim = VirtualCdfocTransport(mac=0xFE)
    sim.open()
    try:
        client = KpcdClient(sim, target_mac=0xFE)
        base_addr = 0x08008000
        image = bytes((i * 37 + 13) & 0xFF for i in range(2048))

        client.iap_erase(base_addr, len(image))
        # 擦除后全 0xFF
        assert client.iap_read(base_addr, 16) == b"\xff" * 16

        for offset in range(0, len(image), 128):
            client.iap_write(base_addr + offset, image[offset : offset + 128])

        assert client.iap_read(base_addr, 64) == image[:64]
        assert client.iap_read(base_addr + 1024, 64) == image[1024:1088]
        assert client.iap_calc_crc(base_addr, len(image)) == crc16_modbus(image)

        client.reboot(2)
        assert sim.reboot_count == 1
    finally:
        sim.close()


def test_virtual_cdfoc_builtin_macros_and_fault_blackbox_stream() -> None:
    """运行全部 3 套内置闭环自动化宏，并注入 DRV8323RS 故障验证 DBG_TX 64 帧黑匣子吐出。"""
    sim = VirtualCdfocTransport(mac=0xFE)
    sim.open()
    try:
        client = KpcdClient(sim, target_mac=0xFE)
        client.refresh_cur_scale()

        # 验证宏配方 JSON 往返序列化 + 全量闭环执行通过
        for recipe in builtin_macros():
            cloned = MacroRecipe.from_json(recipe.to_json())
            report = run_macro_recipe(client, cloned)
            assert report.passed, "\n".join(report.logs)

        # 注入 DRV8323RS 预驱故障 (bit13)，从虚拟 DBG_TX 通道收集 VOFA+ 波形 + 64 帧黑匣子
        demux = VofaJustFloatDemuxer()
        collector = BlackboxStreamCollector()
        vofa_count = 0

        # 先让缓冲积累足够多帧，再注入故障
        time.sleep(0.32)
        sim.inject_fault(1 << 13)

        deadline = time.monotonic() + 1.0
        captured = None
        while time.monotonic() < deadline:
            raw = sim.scope_transport.read(4096, timeout_s=0.03)
            if raw:
                pkts, lines = demux.feed(raw)
                vofa_count += len(pkts)
                for ln in lines:
                    cap = collector.feed_line(ln)
                    if cap is not None:
                        captured = cap
            if len(collector.current_frames) >= 64:
                captured = collector.flush()
                break

        assert vofa_count > 10
        assert captured is not None
        assert len(captured.frames) == 64
        assert captured.combined_fault_mask & (1 << 13)
        assert captured.trigger_index is not None
    finally:
        sim.close()
