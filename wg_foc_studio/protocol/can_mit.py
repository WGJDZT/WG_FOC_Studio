"""机器人关节电机 CAN 8 字节 MIT 运控协议编解码（与 WG_FOC/comm/can_mit.c 逐比特一致）。"""

from __future__ import annotations

from dataclasses import dataclass

CAN_MIT_CMD_ENABLE = bytes((0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFC))
CAN_MIT_CMD_DISABLE = bytes((0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFD))
CAN_MIT_CMD_SET_ZERO = bytes((0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFE))


@dataclass
class CanMitConfig:
    """MIT 协议物理量映射量程配置（与 foc_can_mit_cfg_t 默认值完全一致）。"""

    motor_id: int = 1
    p_min: float = -12.5
    p_max: float = 12.5
    v_min: float = -30.0
    v_max: float = 30.0
    kp_min: float = 0.0
    kp_max: float = 500.0
    kd_min: float = 0.0
    kd_max: float = 5.0
    t_min: float = -18.0
    t_max: float = 18.0
    kt: float = 0.1


@dataclass(frozen=True)
class CanMitCommand:
    """MIT 运控目标指令（物理 SI 单位）。"""

    pos_rad: float = 0.0
    vel_rad_s: float = 0.0
    kp_nm_rad: float = 0.0
    kd_nm_s_rad: float = 0.0
    torque_ff_nm: float = 0.0


@dataclass(frozen=True)
class CanMitFeedback:
    """解码后的 8 字节 MIT 状态反馈帧。"""

    motor_id: int
    pos_rad: float
    vel_rad_s: float
    torque_nm: float
    temp_mos_c: float
    fault_low: int


def _float_to_uint(x: float, x_min: float, x_max: float, bits: int) -> int:
    span = x_max - x_min
    if span <= 1e-6:
        return 0
    x = max(x_min, min(x_max, x))
    max_val = (1 << bits) - 1
    return int(((x - x_min) / span) * max_val + 0.5)


def _uint_to_float(x_int: int, x_min: float, x_max: float, bits: int) -> float:
    max_val = (1 << bits) - 1
    x_int = max(0, min(max_val, x_int))
    return (x_int * (x_max - x_min)) / max_val + x_min


def pack_mit_command(cfg: CanMitConfig, cmd: CanMitCommand) -> bytes:
    """打包 8 字节大端位序 MIT 阻抗控制帧：pos[16]|vel[12]|kp[12]|kd[12]|torque[12]。"""
    p_int = _float_to_uint(cmd.pos_rad, cfg.p_min, cfg.p_max, 16)
    v_int = _float_to_uint(cmd.vel_rad_s, cfg.v_min, cfg.v_max, 12)
    kp_int = _float_to_uint(cmd.kp_nm_rad, cfg.kp_min, cfg.kp_max, 12)
    kd_int = _float_to_uint(cmd.kd_nm_s_rad, cfg.kd_min, cfg.kd_max, 12)
    t_int = _float_to_uint(cmd.torque_ff_nm, cfg.t_min, cfg.t_max, 12)

    return bytes(
        (
            (p_int >> 8) & 0xFF,
            p_int & 0xFF,
            (v_int >> 4) & 0xFF,
            ((v_int & 0x0F) << 4) | ((kp_int >> 8) & 0x0F),
            kp_int & 0xFF,
            (kd_int >> 4) & 0xFF,
            ((kd_int & 0x0F) << 4) | ((t_int >> 8) & 0x0F),
            t_int & 0xFF,
        )
    )


def unpack_mit_command(cfg: CanMitConfig, data: bytes) -> tuple[str, CanMitCommand | None]:
    """解包 8 字节 MIT 指令帧，返回 (frame_type, CanMitCommand | None)。"""
    if len(data) != 8:
        return "invalid", None
    if data[:7] == b"\xff" * 7:
        if data[7] == 0xFC:
            return "enable", None
        if data[7] == 0xFD:
            return "disable", None
        if data[7] == 0xFE:
            return "set_zero", None
        return "invalid", None

    p_int = (data[0] << 8) | data[1]
    v_int = (data[2] << 4) | (data[3] >> 4)
    kp_int = ((data[3] & 0x0F) << 8) | data[4]
    kd_int = (data[5] << 4) | (data[6] >> 4)
    t_int = ((data[6] & 0x0F) << 8) | data[7]
    return (
        "control",
        CanMitCommand(
            pos_rad=_uint_to_float(p_int, cfg.p_min, cfg.p_max, 16),
            vel_rad_s=_uint_to_float(v_int, cfg.v_min, cfg.v_max, 12),
            kp_nm_rad=_uint_to_float(kp_int, cfg.kp_min, cfg.kp_max, 12),
            kd_nm_s_rad=_uint_to_float(kd_int, cfg.kd_min, cfg.kd_max, 12),
            torque_ff_nm=_uint_to_float(t_int, cfg.t_min, cfg.t_max, 12),
        ),
    )


def pack_mit_feedback(
    cfg: CanMitConfig,
    pos_rad: float,
    vel_rad_s: float,
    torque_nm: float,
    temp_mos_c: float,
    fault_low: int,
) -> bytes:
    """打包 8 字节 MIT 反馈帧：id[8]|pos[16]|vel[12]|torque[12]|temp_mos[8]|fault_low[8]。"""
    p_int = _float_to_uint(pos_rad, cfg.p_min, cfg.p_max, 16)
    v_int = _float_to_uint(vel_rad_s, cfg.v_min, cfg.v_max, 12)
    t_int = _float_to_uint(torque_nm, cfg.t_min, cfg.t_max, 12)
    temp_u8 = max(0, min(255, int(temp_mos_c + 0.5)))

    return bytes(
        (
            cfg.motor_id & 0xFF,
            (p_int >> 8) & 0xFF,
            p_int & 0xFF,
            (v_int >> 4) & 0xFF,
            ((v_int & 0x0F) << 4) | ((t_int >> 8) & 0x0F),
            t_int & 0xFF,
            temp_u8,
            fault_low & 0xFF,
        )
    )


def unpack_mit_feedback(cfg: CanMitConfig, data: bytes) -> CanMitFeedback:
    """解码 8 字节 MIT 反馈帧为物理 SI 单位。"""
    if len(data) != 8:
        raise ValueError(f"MIT 反馈帧长度必须为 8 字节，当前 {len(data)}")
    motor_id = data[0]
    p_int = (data[1] << 8) | data[2]
    v_int = (data[3] << 4) | (data[4] >> 4)
    t_int = ((data[4] & 0x0F) << 8) | data[5]
    return CanMitFeedback(
        motor_id=motor_id,
        pos_rad=_uint_to_float(p_int, cfg.p_min, cfg.p_max, 16),
        vel_rad_s=_uint_to_float(v_int, cfg.v_min, cfg.v_max, 12),
        torque_nm=_uint_to_float(t_int, cfg.t_min, cfg.t_max, 12),
        temp_mos_c=float(data[6]),
        fault_low=data[7],
    )
