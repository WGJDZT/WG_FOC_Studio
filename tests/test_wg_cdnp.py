"""WG-CDNP v2 协议全端口、稀疏 SI 寄存器、三轴同步齐发、单总线黑匣子与 CLI 单元测试。"""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path

import pytest

from wg_foc_studio.cli import main as cli_main
from wg_foc_studio.protocol import (
    KPCD_STATE_IDLE,
    KPCD_STATE_SPEED,
    REG_BY_NAME,
    WG_BLOB_ID_ANTICOG_LUT,
    WG_CAP_BLACKBOX,
    WG_CAP_FLOAT,
    WG_CAP_NOTCH,
    WG_CDNP_PROTO_VER,
    WG_CDNP_SCHEMA_HASH,
    WG_HW_REV_CDFOC_V4,
    WG_HW_REV_WG_DUAL_R5,
    WG_RPC_STATE_DONE,
    WG_RPC_TASK_CALIB_FLUX,
    WG_RPC_TASK_CALIB_INERTIA,
    WG_RPC_TASK_CALIB_MOTOR,
    WG_RPC_TASK_FULL_MOTOR_ID,
    WG_RPC_TASK_RECALC_LQR,
    WG_SENSOR_TYPE_ABZ_ENCODER,
    WG_SENSOR_TYPE_DIGITAL_HALL,
    WG_SENSOR_TYPE_LINEAR_HALL,
    WG_SENSOR_TYPE_NAMES,
    WG_SENSOR_TYPE_SPI_ENCODER,
    BlackboxFrame,
    Drv8323Diagnosis,
    KpcdStreamParser,
    WgR5BoardDiagnosis,
    build_capability_request,
    build_diag_request,
    build_rpc_start,
    build_sync_arm,
    build_sync_exec,
    decode_capability,
    decode_diag,
    decode_hw_driver_status,
    describe_kpcd_frame,
    encode_capability,
    encode_diag,
    format_reg_physical,
    pack_blackbox_blob,
    parse_blackbox_blob,
)
from wg_foc_studio.transport import (
    KpcdClient,
    KpcdProtocolError,
    VirtualCdfocTransport,
    VirtualMultiAxisBusTransport,
    VirtualWgDualR5Transport,
)


def test_schema_hash_matches_firmware_header_and_codecs_roundtrip() -> None:
    """校验 Python 生成的 Schema 哈希与固件头文件一致，并验证全部二进制编解码无损往返。"""
    assert WG_CDNP_SCHEMA_HASH == 0xB63FCCFD

    fw_header = Path(__file__).resolve().parents[2] / "WG_FOC" / "comm" / "wg_cdnp_defs.h"
    if fw_header.is_file():
        m = re.search(r"#define\s+WG_CDNP_SCHEMA_HASH\s+\(0x([0-9A-Fa-f]+)UL\)", fw_header.read_text(encoding="utf-8"))
        assert m is not None
        assert int(m.group(1), 16) == WG_CDNP_SCHEMA_HASH

    # 32B 黑匣子二进制打包/解包往返
    frames = [
        BlackboxFrame(
            idx=i,
            id_a=0.1 * i,
            iq_a=2.5 - 0.05 * i,
            ud_v=-0.3,
            uq_v=4.8,
            vbus_v=24.0,
            elec_angle_rad=1.23,
            mech_speed_rad_s=15.0,
            fault_flags=(1 << 11) if i >= 48 else 0,
        )
        for i in range(64)
    ]
    blob = pack_blackbox_blob(frames)
    assert len(blob) == 64 * 32
    cap = parse_blackbox_blob(blob)
    assert len(cap.frames) == 64
    assert cap.trigger_index == 48
    assert cap.frames[48].fault_flags == (1 << 11)
    assert abs(cap.frames[5].iq_a - 2.25) < 1e-5

    # 协议抓包器可读摘要覆盖全部 5 个扩展端口
    parser = KpcdStreamParser()
    for raw in (
        build_capability_request(0xFE),
        build_diag_request(0xFE),
        build_rpc_start(0xFE, WG_RPC_TASK_CALIB_MOTOR),
        build_sync_arm(0x01, KPCD_STATE_SPEED, 12.5),
        build_sync_exec(seq=7),
    ):
        parsed = parser.feed(raw)
        assert len(parsed) == 1
        desc = describe_kpcd_frame(parsed[0])
        assert any(tag in desc for tag in ("CAPABILITY", "DIAG", "RPC", "SYNC"))


def test_wg_cdnp_capability_ext_regs_and_si_telemetry() -> None:
    """验证 0x10 能力自发现、0x0500..0x073F SI 寄存器读写/只读拒写/默认读与 64B 批量 SI 遥测。"""
    sim = VirtualCdfocTransport(mac=0xFE, ctrl_path="HYBRID_LQR")
    sim.open()
    try:
        client = KpcdClient(sim, target_mac=0xFE)
        cap = client.query_capability()
        assert cap.proto_ver == WG_CDNP_PROTO_VER
        assert cap.ctrl_path_name == "HYBRID_LQR"
        assert cap.is_float and cap.schema_matches
        assert cap.has_feature(WG_CAP_FLOAT | WG_CAP_NOTCH | WG_CAP_BLACKBOX)
        assert cap.fast_loop_hz == 20000
        assert decode_capability(encode_capability(cap)) == cap

        # 写入并回读陷波器、HPR、死区、S型加加速度与电压模型切换
        client.write_register("wg_use_voltage_model", 1)
        client.write_register("wg_notch0_en", 1)
        client.write_register("wg_notch0_f0_hz", 145.5)
        client.write_register("wg_notch0_q", 6.25)
        client.write_register("wg_hpr_en", 1)
        client.write_register("wg_dt_en", 1)
        client.write_register("wg_dt_ns", 620.0)
        client.write_register("wg_traj_max_jerk", 850.0)

        assert int(client.read_register("wg_use_voltage_model")) == 1
        assert int(client.read_register("wg_notch0_en")) == 1
        assert abs(float(client.read_register("wg_notch0_f0_hz")) - 145.5) < 1e-3
        assert abs(float(client.read_register("wg_notch0_q")) - 6.25) < 1e-3
        assert abs(float(client.read_register("wg_dt_ns")) - 620.0) < 1e-2
        assert abs(float(client.read_register("wg_traj_max_jerk")) - 850.0) < 1e-2

        # 出厂默认值对比仍返回 Schema 默认值
        assert int(client.read_register("wg_notch0_en", read_default=True)) == 0
        assert abs(float(client.read_register("wg_notch0_f0_hz", read_default=True)) - 120.0) < 1e-3

        # 写入 wg_curr_bw_hz 自动联动重算 d/q 电流环 PI
        client.write_register("wg_curr_bw_hz", 800.0)
        kp_q = float(client.read_register("pid_iq_kp"))
        assert abs(kp_q - 2.0 * math.pi * 800.0 * sim.ls) < 1e-3

        # 只读 SI 遥测与只读属性必须拒绝写入
        with pytest.raises(KpcdProtocolError):
            client.write_register("wg_tel_iq_a", 5.0)
        with pytest.raises(KpcdProtocolError):
            client.write_register("wg_rs_effective", 1.0)

        # 单帧连续读取 64B 全 SI 遥测块
        si = client.read_si_telemetry()
        assert 20.0 < si.vbus_v < 26.0
        assert si.isr_us_max == 19

        # 物理量格式化器检查
        assert "Ω" in format_reg_physical(REG_BY_NAME["wg_rs_nominal"], 0.24)
        assert "mH" in format_reg_physical(REG_BY_NAME["wg_ld_h"], 0.00022)
        assert "ID_MEAS" in format_reg_physical(REG_BY_NAME["wg_scope_ch_sel"], 0x03020100)
    finally:
        sim.close()


def test_wg_cdnp_rpc_blob_diag_and_single_wire_blackbox() -> None:
    """验证 0x11 RPC、0x12 BLOB 分片读写/CRC 拒收与提交、0x13 DRV8323 诊断及单总线黑匣子。"""
    sim = VirtualCdfocTransport(mac=0xFE, ctrl_path="CASCADE_PID")
    sim.open()
    try:
        client = KpcdClient(sim, target_mac=0xFE)
        client.query_info()

        # 1. RPC 电机参数 / 磁链 / 惯量 / LQR 重算
        client.rpc_start(WG_RPC_TASK_CALIB_MOTOR)
        st = client.rpc_status()
        assert st.state == WG_RPC_STATE_DONE
        assert abs(st.results[0] - sim.rs) < 1e-4

        client.rpc_start(WG_RPC_TASK_CALIB_FLUX)
        st_f = client.rpc_status()
        assert abs(st_f.results[0] - sim.flux) < 1e-5

        client.rpc_start(WG_RPC_TASK_CALIB_INERTIA)
        st_j = client.rpc_status()
        assert abs(st_j.results[0] - sim.inertia_j) < 1e-6

        client.rpc_start(WG_RPC_TASK_RECALC_LQR)
        assert client.rpc_status().progress_pct == 100

        # 2. BLOB 256 点齿槽表：读 -> 篡改 CRC 拒收 -> 正确 CRC 原子提交并回读校验
        orig_lut, orig_crc = client.read_anticog_lut()
        assert len(orig_lut) == 256
        assert orig_crc != 0

        new_lut = [int(round(100.0 * math.sin(2.0 * math.pi * i / 256.0))) for i in range(256)]
        raw_new = bytes((v & 0xFF) for v in new_lut)
        with pytest.raises(KpcdProtocolError):
            client.blob_write_and_commit(WG_BLOB_ID_ANTICOG_LUT, raw_new, expected_crc16=0xDEAD)

        committed_crc = client.write_anticog_lut(new_lut, max_iq_a=0.35)
        rb_lut, rb_crc = client.read_anticog_lut()
        assert rb_crc == committed_crc
        assert rb_lut == new_lut
        assert int(client.read_register("anticog_crc")) == committed_crc

        # 3. BLOB 64 点编码器 INL 表往返
        inl_new = [max(-120, min(120, (i - 32) * 3)) for i in range(64)]
        inl_crc = client.write_enc_inl_lut(inl_new, max_err_rad=0.015)
        inl_rb, inl_rb_crc = client.read_enc_inl_lut()
        assert inl_rb == inl_new
        assert inl_rb_crc == inl_crc

        # 4. 注入 DRV8323RS 故障 -> 0x13 DIAG 实时回报 SPI 0x00/0x01 + 单总线 0x12 拉取 64 帧冻结黑匣子 + REARM_BB
        time.sleep(0.35)  # 积攒 64 帧前置循环缓冲
        sim.inject_fault(1 << 11)
        time.sleep(0.14)  # 等待 16 帧后置录制并冻结

        diag = client.query_diag()
        assert decode_diag(encode_diag(diag)) == diag
        assert diag.latched_faults & (1 << 11)
        assert diag.drv8323_reg0 == 0x0601
        assert diag.drv8323_reg1 == 0x0040
        assert diag.bb_state == 2
        assert diag.bb_valid_frames == 64

        bb_cap, bb_info = client.read_blackbox_blob()
        assert len(bb_cap.frames) == 64
        assert bb_cap.trigger_index is not None
        assert bb_info.extra == 2

        # 解除黑匣子冻结并清除故障
        client.rearm_blackbox()
        client.clear_fault()
        diag2 = client.query_diag()
        assert diag2.bb_state == 0
        assert diag2.latched_faults == 0
        assert diag2.drv8323_reg0 == 0
    finally:
        sim.close()


def test_wg_cdnp_three_axis_sync_broadcast_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """验证 3 轴共享总线各轴独立能力发现、0x14 预装 + 0xFF 广播齐发与 CLI 新命令。"""
    bus = VirtualMultiAxisBusTransport()
    bus.open()
    try:
        client = KpcdClient(bus, target_mac=0x01)
        assert client.query_capability(mac=0x01).ctrl_path_name == "CASCADE_PID"
        assert client.query_capability(mac=0x02).ctrl_path_name == "HYBRID_LQR"
        assert client.query_capability(mac=0x03).ctrl_path_name == "ADRC"

        # 分别向 3 轴预装不同速度目标，齐发前 3 轴均须保持 IDLE 且 sync_armed=True
        assert client.sync_arm_target(KPCD_STATE_SPEED, 12.0, mac=0x01)
        assert client.sync_arm_target(KPCD_STATE_SPEED, -15.0, mac=0x02)
        assert client.sync_arm_target(KPCD_STATE_SPEED, 8.0, mac=0x03)

        for m in (0x01, 0x02, 0x03):
            node = bus.get_node(m)
            assert node is not None
            assert int(node.get_register_value("state")) == KPCD_STATE_IDLE
            assert client.query_diag(mac=m).sync_armed is True

        # 单条 0xFF 广播 EXEC_SYNC 静默齐发全部 3 轴！
        client.sync_exec(seq=42, broadcast=True)

        for m in (0x01, 0x02, 0x03):
            node = bus.get_node(m)
            assert node is not None
            assert int(node.get_register_value("state")) == KPCD_STATE_SPEED
            assert client.query_diag(mac=m).sync_armed is False
    finally:
        bus.close()

    # CLI 新增命令回归验证 (cap / diag / blob / sync)
    assert cli_main(["--sim-multi", "--mac", "0x02", "cap", "--json"]) == 0
    cap_out = json.loads(capsys.readouterr().out)
    assert cap_out["ctrl_path_name"] == "HYBRID_LQR"
    assert cap_out["schema_matches"] is True

    assert cli_main(["--sim", "diag", "--json"]) == 0
    diag_out = json.loads(capsys.readouterr().out)
    assert diag_out["isr_max_us"] > 0

    cog_json = tmp_path / "cog.json"
    assert cli_main(["--sim", "blob", "read-cog", "-o", str(cog_json)]) == 0
    assert len(json.loads(cog_json.read_text(encoding="utf-8"))["lut"]) == 256

    assert cli_main(["--sim-multi", "sync", "--state", "3", "--targets", "0x01:10.0,0x02:-10.0,0x03:5.0"]) == 0
    assert "3 轴预装" in capsys.readouterr().out


def test_wg_dual_r5_protocol_diag_motor_id_and_cli(capsys: pytest.CaptureFixture[str]) -> None:
    """验证 WG Dual FOC R5 标准传感器枚举、板级联锁解码（无 DRV8323 误报）、双轴仿真、FULL_MOTOR_ID 与 CLI。"""
    # 1. 四类标准传感器枚举无冲突 (0=SPI, 1=LinearHall, 2=ABZ, 3=DigitalHall)
    assert WG_SENSOR_TYPE_SPI_ENCODER == 0
    assert WG_SENSOR_TYPE_LINEAR_HALL == 1
    assert WG_SENSOR_TYPE_ABZ_ENCODER == 2
    assert WG_SENSOR_TYPE_DIGITAL_HALL == 3
    assert set(WG_SENSOR_TYPE_NAMES.keys()) == {0, 1, 2, 3}

    # 2. 硬件板型自适应诊断解码：R5 健康状态 (0x0000, 0x000D) 绝不能误报 DRV8323RS 故障！
    r5_ok = decode_hw_driver_status(WG_HW_REV_WG_DUAL_R5, 0x0000, 0x000D)
    assert isinstance(r5_ok, WgR5BoardDiagnosis)
    assert not r5_ok.has_fault
    assert r5_ok.is_ready_to_arm
    assert r5_ok.calibrated and (not r5_ok.running) and r5_ok.ntc_ok and r5_ok.bus_ok
    assert "联锁正常" in r5_ok.format_report_zh()

    r5_ocp = decode_hw_driver_status(WG_HW_REV_WG_DUAL_R5, 9, 0x000D)
    assert isinstance(r5_ocp, WgR5BoardDiagnosis)
    assert r5_ocp.has_fault and r5_ocp.err_symbol == "OVERCURRENT"

    drv_flt = decode_hw_driver_status(WG_HW_REV_CDFOC_V4, 0x0601, 0x0040)
    assert isinstance(drv_flt, Drv8323Diagnosis) and drv_flt.has_fault

    # 3. 虚拟 WG Dual FOC R5 双轴板端到端协议测试
    bus = VirtualWgDualR5Transport()
    bus.open()
    try:
        client = KpcdClient(bus, target_mac=0x01)
        found = client.scan_devices()
        assert [d.mac for d in found] == [0x01, 0x02]
        assert "wg_dual_r5_A" in found[0].info and "wg_dual_r5_B" in found[1].info

        cap_a = client.query_capability(mac=0x01)
        cap_b = client.query_capability(mac=0x02)
        assert cap_a.is_wg_dual_r5 and cap_a.axis_count == 2 and cap_a.elec_sensor_type == WG_SENSOR_TYPE_SPI_ENCODER
        assert cap_b.is_wg_dual_r5 and cap_b.axis_count == 2 and cap_b.elec_sensor_type == WG_SENSOR_TYPE_ABZ_ENCODER
        assert "WG Dual R5 · 2轴" in cap_a.summary_badges()

        diag_a = client.query_diag(mac=0x01)
        assert diag_a.drv8323_reg0 == 0 and diag_a.drv8323_reg1 == 0x000D

        # 端口 0x11 一键全套有感参数辨识 RPC (WG_RPC_TASK_FULL_MOTOR_ID = 9)
        assert WG_RPC_TASK_FULL_MOTOR_ID == 9
        client.rpc_start(WG_RPC_TASK_FULL_MOTOR_ID, mac=0x01)
        st = client.rpc_status(mac=0x01)
        assert st.state == WG_RPC_STATE_DONE and st.progress_pct == 100
        assert abs(st.results[0] - 0.50) < 1e-4
        assert abs(st.results[1] - 0.00045) < 1e-6
        assert abs(st.results[2] - 0.015) < 1e-5
        assert abs(st.results[3] - 0.00035) < 1e-6

        # 0xFF 广播 SYNC 同时武装双轴后，R5 联锁位图 bit1 (RUNNING) 应置位为 0x000F
        assert client.sync_arm_target(KPCD_STATE_SPEED, 15.0, mac=0x01)
        assert client.sync_arm_target(KPCD_STATE_SPEED, -15.0, mac=0x02)
        client.sync_exec(seq=11, broadcast=True)
        assert client.query_diag(mac=0x01).drv8323_reg1 == 0x000F
        assert client.query_diag(mac=0x02).drv8323_reg1 == 0x000F
    finally:
        bus.close()

    # 4. CLI --sim-r5 回归验证 (cap / diag / motor-id / drv8323 --r5)
    assert cli_main(["--sim-r5", "--mac", "0x02", "cap", "--json"]) == 0
    r5_cap_json = json.loads(capsys.readouterr().out)
    assert r5_cap_json["is_wg_dual_r5"] is True
    assert r5_cap_json["elec_sensor_type"] == WG_SENSOR_TYPE_ABZ_ENCODER

    assert cli_main(["--sim-r5", "diag", "--json"]) == 0
    r5_diag_json = json.loads(capsys.readouterr().out)
    assert r5_diag_json["r5_board"]["err_symbol"] == "OK"
    assert r5_diag_json["r5_board"]["calibrated"] is True
    assert "DRV8323RS" not in r5_diag_json["hw_driver_report"]

    assert cli_main(["--sim-r5", "motor-id", "--json"]) == 0
    mid_json = json.loads(capsys.readouterr().out)
    assert mid_json["ok"] is True
    assert mid_json["pole_pairs"] == 7
    assert abs(mid_json["rs_ohm"] - 0.50) < 1e-4
    assert mid_json["kt_nm_per_a"] > 0.1 and mid_json["kv_rpm_per_v"] > 10.0

    assert cli_main(["drv8323", "--r5", "0", "0x000D"]) == 0
    assert "板级联锁正常" in capsys.readouterr().out


def test_wg_dual_r5_slope_fitter_and_checklist() -> None:
    """验证 R5 6 通道 DC 电流斜率 + 母线分压 OLS 拟合精度、门禁拒绝与 L0→L4 清单完整性。"""
    from wg_foc_studio.analysis import (
        R5_BRINGUP_STAGES,
        R5_SLOPE_CHANNELS,
        fit_r5_slopes_csv,
        make_r5_slope_csv_template,
        make_r5_synthetic_slope_csv,
    )

    assert len(R5_BRINGUP_STAGES) == 5
    assert [s.code for s in R5_BRINGUP_STAGES] == ["L0", "L1", "L2", "L3", "L4"]

    tpl = make_r5_slope_csv_template()
    assert tpl.startswith("board_id,channel,point,reference_A_or_V")

    syn_csv = make_r5_synthetic_slope_csv("R5-UNIT-07")
    rep = fit_r5_slopes_csv(syn_csv)
    assert rep.board_id == "R5-UNIT-07"
    assert abs(rep.bus_ratio - 15.68) < 1e-3
    assert abs(rep.vref_mean_v - 3.3) < 1e-4
    assert set(rep.channels.keys()) == set(R5_SLOPE_CHANNELS)
    for ch in R5_SLOPE_CHANNELS[:-1]:
        c = rep.channels[ch]
        assert 45.0 <= c.slope_mv_per_unit <= 55.0
        assert c.r2 > 0.99999
        assert c.residual_max_mv < 0.05
        assert c.amp_per_count > 0.014

    c_code = rep.to_c_snippet()
    assert "bsp_wg_r5_slopes_t" in c_code
    assert "wg_dual_r5_app_apply_slopes" in c_code
    assert "15.6800f" in c_code

    # 负例 1：VREF 漂移超过 5 mV 必须拒绝
    bad_vref = syn_csv.replace(",3.3000,", ",3.3100,", 1)
    with pytest.raises(ValueError, match="VREF"):
        fit_r5_slopes_csv(bad_vref)

    # 负例 2：错误表头必须拒绝
    with pytest.raises(ValueError, match="表头"):
        fit_r5_slopes_csv("wrong,header\n1,2\n")


