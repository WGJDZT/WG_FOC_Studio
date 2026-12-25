"""进阶功能单元测试：DRV8323RS 位级诊断、信号/扫频发生器、偏好持久化、宏插件发现、齿槽 C 数组与广播急停。"""

from __future__ import annotations

import math
import time
from pathlib import Path

from wg_foc_studio.analysis import SignalGenConfig, eval_signal_sample
from wg_foc_studio.config import StudioSettings, load_studio_settings, save_studio_settings
from wg_foc_studio.plugins import (
    MacroRecipe,
    MacroStep,
    discover_user_macros,
    save_user_macro,
)
from wg_foc_studio.protocol import (
    KPCD_STATE_IDLE,
    KPCD_STATE_SPEED,
    RAD_TO_COUNTS,
    decode_drv8323_status,
)
from wg_foc_studio.transport import KpcdClient, VirtualCdfocTransport
from wg_foc_studio.ui.widgets.calib_tab import format_anticog_c_array


def test_drv8323_bit_level_decoder() -> None:
    """校验 DRV8323RS 0x00/0x01 11-bit 位级解析与桥臂识别。"""
    ok = decode_drv8323_status(0x000, 0x000)
    assert not ok.has_fault
    assert "正常" in ok.format_report_zh()

    # Reg0: FAULT(b10) | VDS_OCP(b9) | VDS_LC(b0) = 0x601; Reg1: SA_OC(b10) | CPUV(b6) = 0x440
    diag = decode_drv8323_status(0x0601, 0x0440)
    assert diag.has_fault
    codes = {b.code for b in diag.active_bits}
    assert {"FAULT", "VDS_OCP", "VDS_LC", "SA_OC", "CPUV"} == codes
    assert "LC" in diag.affected_legs
    assert "CSA_A" in diag.affected_legs
    report = diag.format_report_zh()
    assert "C 相下管" in report
    assert "电荷泵欠压" in report


def test_signal_generator_waveforms_and_chirp_sweep() -> None:
    """校验正弦、方波、三角波与线性扫频 Chirp 输出幅度、频率增长及安全限幅。"""
    cfg_sin = SignalGenConfig(waveform="sine", amplitude=10.0, offset=2.0, freq_hz=2.0, clamp_abs=50.0)
    v, f = eval_signal_sample(cfg_sin, 0.125)  # 1/4 周期
    assert abs(v - 12.0) < 1e-6 and abs(f - 2.0) < 1e-6

    cfg_sq = SignalGenConfig(waveform="square", amplitude=5.0, offset=0.0, freq_hz=1.0, clamp_abs=3.0)
    v_pos, _ = eval_signal_sample(cfg_sq, 0.1)
    v_neg, _ = eval_signal_sample(cfg_sq, 0.6)
    assert v_pos == 3.0 and v_neg == -3.0  # 验证安全限幅生效

    cfg_tri = SignalGenConfig(waveform="triangle", amplitude=4.0, offset=0.0, freq_hz=1.0)
    v_peak, _ = eval_signal_sample(cfg_tri, 0.25)
    assert abs(v_peak - 4.0) < 1e-6

    cfg_chirp = SignalGenConfig(waveform="chirp", amplitude=6.0, freq_hz=1.0, chirp_end_hz=21.0, chirp_duration_s=5.0)
    _, f_start = eval_signal_sample(cfg_chirp, 0.0)
    _, f_mid = eval_signal_sample(cfg_chirp, 2.5)
    assert abs(f_start - 1.0) < 1e-6
    assert abs(f_mid - 11.0) < 1e-6


def test_settings_persistence_and_user_macro_discovery(tmp_path: Path) -> None:
    """验证用户配置 JSON 原子落盘/损坏降级恢复，以及用户自定义宏目录自动发现。"""
    cfg_file = tmp_path / "settings.json"
    # 缺失文件回退默认
    dft = load_studio_settings(cfg_file)
    assert dft.target_mac == 0xFE and dft.baudrate == 1_000_000

    custom = StudioSettings(
        conn_mode="serial",
        main_port="/dev/ttyUSB0",
        baudrate=2_000_000,
        scope_port="/dev/ttyUSB1",
        target_mac=0x12,
        view_mode="user",
        poll_interval_ms=25,
        ctrl_path_idx=1,
        scope_window_s=10.0,
    )
    save_studio_settings(custom, cfg_file)
    loaded = load_studio_settings(cfg_file)
    assert loaded == custom

    # 损坏 JSON 不抛异常并回退默认
    cfg_file.write_text("{broken json", encoding="utf-8")
    assert load_studio_settings(cfg_file).baudrate == 1_000_000

    # 用户宏保存、自动扫描与非法文件容错
    macros_dir = tmp_path / "macros"
    recipe = MacroRecipe(
        name="custom_burnin",
        description="自定义老化巡检",
        steps=[MacroStep("clear_fault", {}, "清错")],
    )
    saved_path = save_user_macro(recipe, macros_dir=macros_dir)
    assert saved_path.is_file()
    (macros_dir / "bad.json").write_text("not-json", encoding="utf-8")
    found = discover_user_macros(macros_dir)
    assert len(found) == 1
    assert found[0][1].name == "custom_burnin"


def test_anticog_c_array_export_and_broadcast_estop_with_link_stats() -> None:
    """验证 256 点齿槽表 C 数组格式化及 KpcdClient 链路统计与广播 0xFF 急停。"""
    lut = [int(round(90.0 * math.sin(2.0 * math.pi * i / 256.0))) for i in range(256)]
    c_src = format_anticog_c_array(lut, symbol="k_test_lut")
    assert "static const int8_t k_test_lut[256]" in c_src
    assert "Modbus CRC-16 = 0x" in c_src

    sim = VirtualCdfocTransport(mac=0x22)
    sim.open()
    try:
        client = KpcdClient(sim, target_mac=0x22)
        client.query_info()
        client.write_register("state", KPCD_STATE_SPEED)
        client.write_register("tgt_speed", int(round(12.0 * RAD_TO_COUNTS)))
        time.sleep(0.15)
        assert client.read_telemetry().state == KPCD_STATE_SPEED

        # 即使目标 MAC 指向另一节点，广播 0xFF 急停也必须立即关停 0x22 节点
        client.target_mac = 0x33
        client.write_reg_bytes(0x0400, b"\x00", no_reply=True, mac=0xFF)
        client.target_mac = 0x22
        assert client.read_telemetry().state == KPCD_STATE_IDLE

        stats = client.get_link_stats()
        assert stats.tx_frames >= 6
        assert stats.rx_frames >= 5
        assert stats.avg_rtt_ms >= 0.0
        assert stats.crc_errors == 0
    finally:
        sim.close()
