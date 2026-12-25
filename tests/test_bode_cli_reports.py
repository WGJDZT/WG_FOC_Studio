"""实测闭环 Bode 辨识、3 轴共享虚拟 RS-485 总线、HTML/C 报告导出与 wg-foc-cli 命令行全链路测试。"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import numpy as np

from wg_foc_studio import cli
from wg_foc_studio.analysis import SignalGenConfig, compute_empirical_bode, eval_signal_sample
from wg_foc_studio.protocol import (
    KPCD_STATE_IDLE,
    KPCD_STATE_SPEED,
    RAD_TO_COUNTS,
)
from wg_foc_studio.reports import export_foc_config_c_header
from wg_foc_studio.transport import KpcdClient, VirtualMultiAxisBusTransport


def test_empirical_bode_identifies_known_cutoff_frequency() -> None:
    """用解析一阶低通对象 (fc = 12 Hz) 叠加线性 Chirp 扫频验证实测 Bode 带宽与相干性精度。"""
    fs = 400.0
    dur = 8.0
    n = int(fs * dur)
    fc = 12.0
    dt = 1.0 / fs
    alpha = 1.0 - math.exp(-2.0 * math.pi * fc * dt)

    cfg = SignalGenConfig(waveform="chirp", amplitude=5.0, freq_hz=1.0, chirp_end_hz=50.0, chirp_duration_s=dur, clamp_abs=50.0)
    u = np.array([eval_signal_sample(cfg, k * dt)[0] for k in range(n)], dtype=np.float64)
    y = np.zeros(n, dtype=np.float64)
    for k in range(1, n):
        y[k] = y[k - 1] + alpha * (u[k] - y[k - 1])

    res = compute_empirical_bode(u, y, fs_hz=fs, f_min_hz=1.0, f_max_hz=45.0, nperseg=512)
    assert res.freqs_hz.size > 20
    assert abs(res.dc_gain_db) < 0.6
    assert res.bandwidth_3db_hz is not None
    assert abs(res.bandwidth_3db_hz - fc) < 1.5
    assert float(np.mean(res.coherence)) > 0.95


def test_virtual_multi_axis_bus_scan_addressing_and_broadcast_estop() -> None:
    """验证 3 轴共享虚拟 RS-485 总线的多节点广播扫描、条件过滤与单帧 0xFF 全轴急停。"""
    bus = VirtualMultiAxisBusTransport()
    bus.open()
    try:
        client = KpcdClient(bus, target_mac=0x01, timeout_s=0.25)

        # 1. 全总线广播扫描发现全部 3 个节点 (0x01, 0x02, 0x03)
        all_nodes = client.scan_devices(max_time_ms=20, wait_s=0.08)
        assert [d.mac for d in all_nodes] == [0x01, 0x02, 0x03]
        assert "CASCADE_PID" in all_nodes[0].info
        assert "HYBRID_LQR" in all_nodes[1].info
        assert "ADRC" in all_nodes[2].info

        # 2. 按固件路径关键字条件过滤仅命中 0x02
        lqr_only = client.scan_devices(max_time_ms=20, filter_str="HYBRID_LQR", wait_s=0.06)
        assert [d.mac for d in lqr_only] == [0x02]

        # 3. 逐节点解除静音并同时启动 3 台电机进入速度闭环
        for mac in (0x01, 0x02, 0x03):
            client.target_mac = mac
            client.query_info()
            client.write_register("state", KPCD_STATE_SPEED)
            client.write_register("tgt_speed", int(round(10.0 * RAD_TO_COUNTS)))
        time.sleep(0.15)
        for mac in (0x01, 0x02, 0x03):
            client.target_mac = mac
            assert client.read_telemetry().state == KPCD_STATE_SPEED

        # 4. 单帧广播 0xFF 急停同时停掉全部 3 轴！
        client.emergency_stop(broadcast_all=True)
        for mac in (0x01, 0x02, 0x03):
            client.target_mac = mac
            assert client.read_telemetry().state == KPCD_STATE_IDLE
    finally:
        bus.close()


def test_c_header_export_and_cli_end_to_end(tmp_path: Path, capsys) -> None:
    """验证 WG_FOC C 配置头文件导出及 wg-foc-cli 全部核心子命令无界面端到端通过。"""
    hdr = export_foc_config_c_header(
        {"pid_iq_kp": 0.85, "pid_speed_kp": 1.12, "notch_f0_hz": 68.5},
        ctrl_path="HYBRID_LQR",
        device_info="cdfoc_v4_sim",
    )
    assert "#define WG_TUNED_IQ_KP" in hdr
    assert "68.50f" in hdr
    assert "HYBRID_LQR" in hdr

    # 1. 多轴扫描 JSON 输出
    assert cli.main(["--sim-multi", "scan", "--json"]) == 0
    scan_out = json.loads(capsys.readouterr().out)
    assert len(scan_out) == 3

    # 2. 单轴遥测 JSON 输出
    assert cli.main(["--sim", "telemetry", "--json"]) == 0
    tel_out = json.loads(capsys.readouterr().out)
    assert tel_out["vbus_v"] > 10.0

    # 3. 寄存器导出与 Diff
    dump_path = tmp_path / "regs.json"
    assert cli.main(["--sim", "reg", "dump", "-o", str(dump_path)]) == 0
    assert dump_path.is_file()
    assert "pid_iq_kp" in json.loads(dump_path.read_text(encoding="utf-8"))
    assert cli.main(["--sim", "reg", "diff"]) == 0
    capsys.readouterr()

    # 4. 内置自动化宏列表与执行
    assert cli.main(["--sim", "macro", "list"]) == 0
    assert cli.main(["--sim", "macro", "run", "--builtin"]) == 0
    assert "全部通过" in capsys.readouterr().out

    # 5. 命令行 IAP 烧录 + CRC16 校验
    fw_file = tmp_path / "app.bin"
    fw_file.write_bytes(bytes((i * 19 + 7) & 0xFF for i in range(1024)))
    assert cli.main(["--sim", "iap", "flash", str(fw_file), "--addr", "0x08006000", "--reboot"]) == 0
    assert "校验成功" in capsys.readouterr().out

    # 6. DRV8323RS 离线位级解码
    assert cli.main(["drv8323", "0x0601", "0x0040"]) == 0
    drv_out = capsys.readouterr().out
    assert "VDS_LC" in drv_out and "CPUV" in drv_out

    # 7. 自包含 HTML 调试验收报告生成
    rep_file = tmp_path / "commissioning.html"
    assert cli.main(["--sim", "report", "-o", str(rep_file)]) == 0
    html_text = rep_file.read_text(encoding="utf-8")
    assert "WG_FOC Studio 调试验收与诊断报告" in html_text
    assert "<svg" in html_text
