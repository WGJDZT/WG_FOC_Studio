"""CAN 8 字节 MIT 协议、VOFA+ 混合解复用器、64 帧黑匣子、FFT/阶跃 DSP 与多路径自整定单元测试。"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from wg_foc_studio.analysis import (
    analyze_step_response,
    calc_adrc_params,
    calc_current_pi_pole_zero,
    calc_notch_bode,
    compute_fft_spectrum,
    design_lqr_pos,
    design_lqr_speed,
)
from wg_foc_studio.protocol import (
    BB_CSV_HEADER,
    CAN_MIT_CMD_DISABLE,
    CAN_MIT_CMD_ENABLE,
    CAN_MIT_CMD_SET_ZERO,
    BlackboxCapture,
    BlackboxFrame,
    BlackboxStreamCollector,
    CanMitCommand,
    CanMitConfig,
    VofaJustFloatDemuxer,
    pack_mit_command,
    pack_mit_feedback,
    pack_vofa_justfloat,
    parse_blackbox_line,
    parse_blackbox_text,
    unpack_mit_command,
    unpack_mit_feedback,
)
from wg_foc_studio.transport import CanMitSession


def test_can_mit_pack_unpack_and_virtual_session() -> None:
    """验证 8 字节 MIT 协议编解码精度、特殊控制字及虚拟 MIT 关节动力学收敛。"""
    cfg = CanMitConfig(motor_id=3)
    cmd = CanMitCommand(pos_rad=1.57, vel_rad_s=-4.2, kp_nm_rad=85.0, kd_nm_s_rad=1.25, torque_ff_nm=2.4)
    raw = pack_mit_command(cfg, cmd)
    assert len(raw) == 8

    ftype, decoded = unpack_mit_command(cfg, raw)
    assert ftype == "control"
    assert decoded is not None
    assert abs(decoded.pos_rad - cmd.pos_rad) < 0.002
    assert abs(decoded.vel_rad_s - cmd.vel_rad_s) < 0.03
    assert abs(decoded.kp_nm_rad - cmd.kp_nm_rad) < 0.25
    assert abs(decoded.kd_nm_s_rad - cmd.kd_nm_s_rad) < 0.01
    assert abs(decoded.torque_ff_nm - cmd.torque_ff_nm) < 0.02

    # 特殊帧 0xFC / 0xFD / 0xFE
    assert unpack_mit_command(cfg, CAN_MIT_CMD_ENABLE) == ("enable", None)
    assert unpack_mit_command(cfg, CAN_MIT_CMD_DISABLE) == ("disable", None)
    assert unpack_mit_command(cfg, CAN_MIT_CMD_SET_ZERO) == ("set_zero", None)

    # 反馈帧回环
    fb_raw = pack_mit_feedback(cfg, pos_rad=-3.14, vel_rad_s=10.5, torque_nm=-6.2, temp_mos_c=48.0, fault_low=0x05)
    fb = unpack_mit_feedback(cfg, fb_raw)
    assert fb.motor_id == 3
    assert abs(fb.pos_rad - (-3.14)) < 0.002
    assert abs(fb.vel_rad_s - 10.5) < 0.03
    assert abs(fb.torque_nm - (-6.2)) < 0.03
    assert fb.temp_mos_c == 48.0
    assert fb.fault_low == 0x05

    # 虚拟 CAN MIT 关节会话跟踪位置指令并支持一键设零
    sess = CanMitSession(cfg)
    sess.connect_virtual()
    sess.send_enable()
    last_fb = None
    for _ in range(40):
        _, last_fb = sess.send_command(CanMitCommand(pos_rad=1.0, vel_rad_s=0.0, kp_nm_rad=35.0, kd_nm_s_rad=1.2))
    assert last_fb is not None
    assert last_fb.pos_rad > 0.2
    fb_zero = sess.send_set_zero()
    assert fb_zero is not None
    assert abs(fb_zero.pos_rad) < 0.02
    sess.send_disable()


def test_vofa_demuxer_interleaved_with_blackbox(tmp_path: Path) -> None:
    """验证 PB10 DBG_TX 单字节流同时承载 VOFA+ JustFloat 波形与 64 帧 BB CSV 时零丢帧分离。"""
    demux = VofaJustFloatDemuxer()
    collector = BlackboxStreamCollector()

    # 构造混合流：3 帧 VOFA -> 杂散噪声 -> BB 表头 + 64 帧数据 -> 2 帧 VOFA
    stream = bytearray()
    for k in range(3):
        stream.extend(pack_vofa_justfloat((0.1 * k, 1.5 + k, 0.5 * k, 12.0)))
    stream.extend(b"\xff\xee")
    stream.extend(f"{BB_CSV_HEADER}\r\n".encode("ascii"))
    for i in range(64):
        fault = 0x00002000 if i >= 48 else 0
        line = f"BB,{i},0.05,{2.5 + 0.1 * i:.2f},0.20,5.40,24.00,1.20,10.00,0x{fault:08X}\r\n"
        stream.extend(line.encode("ascii"))
    for _ in range(2):
        stream.extend(pack_vofa_justfloat((0.0, 0.0, 3.14, 0.0)))

    # 模拟串口碎片到达
    all_pkts = []
    all_lines = []
    for pos in range(0, len(stream), 19):
        pkts, lines = demux.feed(stream[pos : pos + 19])
        all_pkts.extend(pkts)
        all_lines.extend(lines)
        for ln in lines:
            collector.feed_line(ln)

    cap = collector.flush()
    assert len(all_pkts) == 5
    assert abs(all_pkts[0].values[1] - 1.5) < 1e-5
    assert abs(all_pkts[-1].values[2] - 3.14) < 1e-5
    assert cap is not None
    assert len(cap.frames) == 64
    assert cap.trigger_index == 48
    assert cap.combined_fault_mask == 0x00002000

    # 测试导出标准 CSV 并重新导入
    csv_path = tmp_path / "bb_dump.csv"
    cap.save_csv(csv_path)
    reloaded = parse_blackbox_text(csv_path.read_text(encoding="utf-8"))
    assert len(reloaded.frames) == 64
    assert reloaded.trigger_index == 48
    assert parse_blackbox_line("BB,idx,id,iq,ud,uq,vbus,elec_ang,spd,fault") is None
    assert isinstance(BlackboxCapture(frames=[BlackboxFrame(0, 0, 0, 0, 0, 24, 0, 0, 0)]).to_csv_lines(), list)


def test_dsp_fft_and_step_response_metrics() -> None:
    """验证汉宁窗 FFT 峰值频率定位精度（用于齿槽/谐振陷波整定）与阶跃响应指标。"""
    fs = 1000.0
    t = np.arange(1024) / fs
    sig = 2.0 + 1.2 * np.sin(2.0 * math.pi * 84.0 * t) + 0.5 * np.sin(2.0 * math.pi * 168.0 * t)
    spec = compute_fft_spectrum(sig, fs_hz=fs, remove_dc=True, top_peaks=2)
    assert len(spec.peaks) == 2
    assert abs(spec.peaks[0][0] - 84.0) < 2.0
    assert abs(spec.peaks[0][1] - 1.2) < 0.12
    assert abs(spec.peaks[1][0] - 168.0) < 2.0

    # 二阶欠阻尼阶跃响应（自然频率 wn=40 rad/s, 阻尼比 zeta=0.5 -> 理论超调 ~16.3%）
    t_step = np.linspace(0.0, 0.5, 501)
    wn = 40.0
    zeta = 0.5
    wd = wn * math.sqrt(1.0 - zeta * zeta)
    phi = math.acos(zeta)
    y_step = 10.0 * (1.0 - (1.0 / math.sqrt(1.0 - zeta * zeta)) * np.exp(-zeta * wn * t_step) * np.sin(wd * t_step + phi))
    m = analyze_step_response(t_step, y_step, target=10.0, initial=0.0)
    assert m.rise_time_ms is not None and 25.0 < m.rise_time_ms < 60.0
    assert 13.0 < m.overshoot_pct < 20.0
    assert m.settling_time_ms is not None and 120.0 < m.settling_time_ms < 250.0
    assert abs(m.steady_state_err) < 0.05


def test_autotune_pole_zero_lqr_dare_adrc_and_notch() -> None:
    """验证极零点电流 PI、二态/三态 LQR DARE 收敛、ADRC b0_ms 与陷波器凹槽深度。"""
    pi = calc_current_pi_pole_zero(rs_ohm=0.24, ld_h=0.00022, lq_h=0.00022, bandwidth_hz=500.0)
    assert abs(pi.kp_d - 0.00022 * 2.0 * math.pi * 500.0) < 1e-6
    assert abs(pi.ki_q - 0.24 * 2.0 * math.pi * 500.0) < 1e-6

    lqr_spd = design_lqr_speed(inertia_j=1.6e-4, damping_b=2.5e-4, kt=0.126, ts_s=0.001)
    assert lqr_spd.converged
    assert lqr_spd.k_vel > 0.0 and lqr_spd.k_int > 0.0

    lqr_pos = design_lqr_pos(inertia_j=1.6e-4, damping_b=2.5e-4, kt=0.126, ts_s=0.001)
    assert lqr_pos.converged
    assert lqr_pos.k_pos > 0.0 and lqr_pos.k_vel > 0.0 and lqr_pos.k_int > 0.0
    assert abs(lqr_pos.k_acc_ff - 1.6e-4 / 0.126) < 1e-6

    adrc = calc_adrc_params(inertia_j=1.6e-4, kt=0.126, wc_hz=20.0, wo_ratio=4.0)
    assert adrc.wo_hz == 80.0
    assert abs(adrc.b0_ms - (0.126 / 1.6e-4) * 1e-3) < 1e-6

    freqs, mag_db = calc_notch_bode(center_hz=120.0, bandwidth_hz=15.0, fs_hz=1000.0, n_pts=400)
    idx_f0 = int(np.argmin(np.abs(freqs - 120.0)))
    assert mag_db[idx_f0] < -25.0  # 中心频率处应有深衰减凹槽
    assert mag_db[0] > -1.0  # 低频通带几乎无衰减
