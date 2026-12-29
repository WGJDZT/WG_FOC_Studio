"""真 C 固件 (WG_FOC wg_dual_r5_hil_bridge) ↔ Python 上位机 (WG_FOC_Studio) 跨语言端到端 PTY HIL 验收测试。

本测试直接编译并启动同级仓库 `../WG_FOC` 中的真实 C 二进制 `wg_dual_r5_hil_bridge`
（完整运行 `wg_dual_r5_app.c` + 两套连续物理方程 `sim_pmsm.c` 电机），
通过 Linux POSIX 伪终端 (PTY) 以真实 `SerialByteTransport` + `KpcdClient` 与 `wg-foc-cli`
端到端验证：
  1. 双 MAC 总线扫描与 WG-CDNP v2 Schema 0xB63FCCFD / hw_rev=0x0500 / 传感器枚举自发现；
  2. R5 0x13 DIAG 板级状态解码（杜绝 DRV8323RS SPI 误报）；
  3. 通过 `wg-foc-cli --port <pty> --mac 0x01 motor-id --json` 在真实 C 20 kHz 闭环上跑完
     1024 帧零偏 -> Rs/Ls -> 极对数自动发现 (5 -> 7) -> 磁链/Kt -> 惯量 J/B -> Flash 保存；
  4. 端口 0x08 IAP 分区擦写/回读/CRC16 及 Bootloader (0x08000000) / NV_PARAM (0x080FC000) 写保护；
  5. 双轴 1024 帧零偏后通过 0xFF 广播 0x14 SYNC 实现单次 PC9 ARM 边沿双轴同步齐发运行。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from wg_foc_studio import cli
from wg_foc_studio.protocol import (
    WG_CDNP_SCHEMA_HASH,
    WG_HW_REV_WG_DUAL_R5,
    WG_RPC_STATE_DONE,
    WG_RPC_STATE_ERROR,
    WG_RPC_TASK_CALIB_OFFSET,
    WG_SENSOR_TYPE_ABZ_ENCODER,
    WG_SENSOR_TYPE_SPI_ENCODER,
    WgR5BoardDiagnosis,
    crc16_modbus,
    decode_hw_driver_status,
)
from wg_foc_studio.transport import KpcdClient, KpcdProtocolError, SerialByteTransport

_STUDIO_ROOT = Path(__file__).resolve().parent.parent
_SIBLING_FW_ROOT = _STUDIO_ROOT.parent / "WG_FOC"


def _resolve_hil_bridge_binary(tmp_path_factory: pytest.TempPathFactory) -> Path:
    env_bin = os.environ.get("WG_FOC_HIL_BRIDGE")
    if env_bin:
        p = Path(env_bin)
        if p.is_file() and os.access(p, os.X_OK):
            return p

    if not (_SIBLING_FW_ROOT / "tools" / "wg_dual_r5_hil_bridge.c").is_file():
        pytest.skip("未检测到同级 WG_FOC 仓库，跳过跨语言 C 固件 HIL 联调测试。")
    if shutil.which("cmake") is None:
        pytest.skip("当前环境未安装 cmake，跳过跨语言 C 固件 HIL 联调测试。")

    build_dir = tmp_path_factory.mktemp("wg_foc_hil_build")
    subprocess.run(
        [
            "cmake",
            "-S",
            str(_SIBLING_FW_ROOT),
            "-B",
            str(build_dir),
            "-DFOC_USE_FLOAT=ON",
            "-DFOC_CTRL_PATH=CASCADE_PID",
            "-DCMAKE_C_FLAGS=-O2 -Werror",
        ],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["cmake", "--build", str(build_dir), "--target", "wg_dual_r5_hil_bridge", "-j"],
        check=True,
        capture_output=True,
    )
    binary = build_dir / "wg_dual_r5_hil_bridge"
    assert binary.is_file(), f"未生成联调桥可执行文件: {binary}"
    return binary


@pytest.fixture(scope="module")
def r5_c_hil_pty(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """启动真实 C 编译的 wg_dual_r5_hil_bridge 并返回其暴露的 Linux PTY 串口路径。"""
    if sys.platform != "linux":
        pytest.skip("POSIX PTY 跨语言 HIL 联调桥仅在 Linux 下运行。")

    binary = _resolve_hil_bridge_binary(tmp_path_factory)
    proc = subprocess.Popen(
        [str(binary), "--speedup", "30"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    pty_path: str | None = None
    try:
        assert proc.stdout is not None
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            line = proc.stdout.readline()
            if line.startswith("PTY="):
                pty_path = line.strip().split("=", 1)[1]
                break
            if proc.poll() is not None:
                break
        if not pty_path:
            err = proc.stderr.read() if proc.stderr else ""
            pytest.fail(f"启动 wg_dual_r5_hil_bridge 失败，未输出 PTY 路径: {err}")
        yield pty_path
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2.0)


def _open_pty_client(pty_path: str, mac: int = 0x01) -> tuple[SerialByteTransport, KpcdClient]:
    tr = SerialByteTransport(port=pty_path, baudrate=115200)
    tr.open()
    return tr, KpcdClient(tr, target_mac=mac, timeout_s=1.0)


def test_hil_scan_capability_and_diag_against_real_c_firmware(r5_c_hil_pty: str) -> None:
    """真 C R5 固件通过真实串口响应双轴扫描、能力自发现 (0xB63FCCFD / R5) 与 0x13 DIAG。"""
    tr, client = _open_pty_client(r5_c_hil_pty, mac=0x01)
    try:
        devs = client.scan_devices(wait_s=0.35)
        macs = [d.mac for d in devs]
        assert macs == [0x01, 0x02], f"应发现真实 C 双轴节点 [0x01, 0x02]，实得 {devs}"
        assert "wg_dual_r5_A" in devs[0].info
        assert "wg_dual_r5_B" in devs[1].info

        cap_a = client.query_capability(mac=0x01)
        cap_b = client.query_capability(mac=0x02)
        assert cap_a.schema_hash == WG_CDNP_SCHEMA_HASH
        assert cap_a.schema_matches and cap_b.schema_matches
        assert cap_a.hw_rev == WG_HW_REV_WG_DUAL_R5 and cap_a.is_wg_dual_r5
        assert cap_a.axis_count == 2 and cap_b.axis_count == 2
        assert cap_a.elec_sensor_type == WG_SENSOR_TYPE_SPI_ENCODER
        assert cap_b.elec_sensor_type == WG_SENSOR_TYPE_ABZ_ENCODER

        diag_a = client.query_diag(mac=0x01)
        hw_diag = decode_hw_driver_status(cap_a.hw_rev, diag_a.drv8323_reg0, diag_a.drv8323_reg1)
        assert isinstance(hw_diag, WgR5BoardDiagnosis)
        assert hw_diag.err_code == 0 and not hw_diag.has_fault
        assert hw_diag.bus_ok and hw_diag.ntc_ok
        assert not hw_diag.can_locked
    finally:
        tr.close()


def test_hil_cli_full_motor_id_against_real_c_20khz_firmware(
    r5_c_hil_pty: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """真实 wg-foc-cli 经真实 PTY 驱动真 C 固件执行一键全套有感参数辨识（含自动发现 7 极对）。"""
    rc = cli.main(
        [
            "--port",
            r5_c_hil_pty,
            "--baud",
            "115200",
            "--mac",
            "0x01",
            "motor-id",
            "--timeout-id",
            "20",
            "--json",
        ]
    )
    out = capsys.readouterr().out
    assert rc == 0, f"CLI motor-id 失败: {out}"
    payload = json.loads(out)
    assert payload["ok"] is True
    assert payload["pole_pairs"] == 7, f"真 C 固件应自动将初始 5 极对纠正为真实 7 极对: {payload}"
    assert 0.42 <= payload["rs_ohm"] <= 0.58
    assert 0.00030 <= payload["ld_h"] <= 0.00065
    assert 0.012 <= payload["flux_wb"] <= 0.018
    assert 0.00018 <= payload["inertia_j"] <= 0.00055
    assert payload["kt_nm_per_a"] > 0.12 and payload["kv_rpm_per_v"] > 40.0


def test_hil_port08_iap_and_partition_protection_against_real_c_firmware(r5_c_hil_pty: str) -> None:
    """真 C R5 固件经真实 PTY 验证端口 0x08 IAP 擦写/回读/CRC16 与 Boot/NV 分区硬写保护。"""
    tr, client = _open_pty_client(r5_c_hil_pty, mac=0x01)
    try:
        # 1. Bootloader (0x08000000) 与 16KB 双轴 NV 参数区 (0x080FC000) 必须被固件拒绝擦除
        with pytest.raises(KpcdProtocolError):
            client.iap_erase(0x08000000, 2048)
        with pytest.raises(KpcdProtocolError):
            client.iap_erase(0x080FC000, 2048)

        # 2. APP 分区 (0x08008000) 擦除 -> 分块写入 128 字节 -> 回读比对 -> 流式 CRC16 校验
        fw_blob = bytes(((i * 37) ^ 0x5A) & 0xFF for i in range(128))
        client.iap_erase(0x08008000, 4096)
        client.iap_write(0x08008000, fw_blob[:64])
        client.iap_write(0x08008040, fw_blob[64:])
        read_back = client.iap_read(0x08008000, 64) + client.iap_read(0x08008040, 64)
        assert read_back == fw_blob
        dev_crc = client.iap_calc_crc(0x08008000, len(fw_blob))
        assert dev_crc == crc16_modbus(fw_blob)
    finally:
        tr.close()


def test_hil_dual_axis_sync_single_arm_against_real_c_firmware(r5_c_hil_pty: str) -> None:
    """真 C R5 固件经真实 PTY 执行双轴 1024 帧零偏 + 0xFF 广播 0x14 SYNC 单边沿双轴同步齐发。"""
    tr, client = _open_pty_client(r5_c_hil_pty, mac=0x01)
    try:
        # 1. 先通过端口 0x11 为轴 A/B 执行 1024 帧静态零偏筛查
        for mac in (0x01, 0x02):
            client.rpc_start(WG_RPC_TASK_CALIB_OFFSET, mac=mac)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                st = client.rpc_status(mac=mac)
                if st.state == WG_RPC_STATE_DONE:
                    break
                assert st.state != WG_RPC_STATE_ERROR, f"轴 0x{mac:02X} 零偏校准失败: {st}"
                time.sleep(0.02)
            else:
                pytest.fail(f"轴 0x{mac:02X} 零偏校准超时")

        # 2. 预装双轴反向转速目标并以 0xFF 广播触发 0x14 SYNC（单次 PC9 ARM 上升沿同时使能双轴）
        assert client.sync_arm_target(3, 18.0, mac=0x01)
        assert client.sync_arm_target(3, -18.0, mac=0x02)
        assert client.sync_exec(seq=11, broadcast=True)

        time.sleep(0.08)
        for mac in (0x01, 0x02):
            d = client.query_diag(mac=mac)
            r5 = decode_hw_driver_status(WG_HW_REV_WG_DUAL_R5, d.drv8323_reg0, d.drv8323_reg1)
            assert isinstance(r5, WgR5BoardDiagnosis)
            assert r5.err_code == 0 and not r5.has_fault, f"双轴 SYNC 齐发不应触发板级故障: {r5}"
            assert r5.calibrated and r5.running, f"轴 0x{mac:02X} 应进入运行态: {r5}"

        # 3. 安全停机双轴
        client.write_register("state", 0, mac=0x01)
        client.write_register("state", 0, mac=0x02)
        time.sleep(0.05)
        for mac in (0x01, 0x02):
            d = client.query_diag(mac=mac)
            r5 = decode_hw_driver_status(WG_HW_REV_WG_DUAL_R5, d.drv8323_reg0, d.drv8323_reg1)
            assert isinstance(r5, WgR5BoardDiagnosis)
            assert r5.err_code == 0 and not r5.running
    finally:
        tr.close()
