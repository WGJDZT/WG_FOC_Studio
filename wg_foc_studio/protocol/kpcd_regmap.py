"""KPCD Rev4.4 全量寄存器元数据表、编解码与物理量换算（严格对齐 WG_FOC/comm/kpcd_regmap.h）。"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Any

from .wg_cdnp_defs import WG_CDNP_EXT_REG_SPECS, WG_SCOPE_SIGNALS

_SCOPE_SIG_NAMES: dict[int, str] = {sid: name for sid, name, _ in WG_SCOPE_SIGNALS}

COUNTS_PER_REV: float = 65536.0
TWO_PI: float = 2.0 * math.pi
RAD_TO_COUNTS: float = COUNTS_PER_REV / TWO_PI
COUNTS_TO_RAD: float = TWO_PI / COUNTS_PER_REV
DEG_TO_COUNTS: float = COUNTS_PER_REV / 360.0
COUNTS_TO_DEG: float = 360.0 / COUNTS_PER_REV
DEFAULT_CUR_SCALE: float = 0.001  # 默认 1 mA / count
REG_MEM_SIZE: int = 0x04B4

# state 寄存器 (0x0400) 运行模式枚举（与 KPCD_STATE_* 完全一致）
KPCD_STATE_IDLE = 0
KPCD_STATE_OPENLOOP_V = 1
KPCD_STATE_CURRENT = 2
KPCD_STATE_SPEED = 3
KPCD_STATE_POSITION = 4
KPCD_STATE_TP_PROFILE = 5
KPCD_STATE_IMPEDANCE = 6

KPCD_STATE_LABELS: dict[int, str] = {
    KPCD_STATE_IDLE: "0: 悬空停机 (IDLE)",
    KPCD_STATE_OPENLOOP_V: "1: 电压直驱开环 (VOLTAGE_DQ)",
    KPCD_STATE_CURRENT: "2: 电流/力矩闭环 (TORQUE_IQ)",
    KPCD_STATE_SPEED: "3: 速度闭环 (SPEED)",
    KPCD_STATE_POSITION: "4: 直接位置闭环 (POSITION)",
    KPCD_STATE_TP_PROFILE: "5: S/T 轨迹规划位置 (TP_PROFILE)",
    KPCD_STATE_IMPEDANCE: "6: 阻抗/混合控制 (IMPEDANCE)",
}

_TYPE_FMT: dict[str, tuple[str, int]] = {
    "u8": ("<B", 1),
    "i8": ("<b", 1),
    "u16": ("<H", 2),
    "i16": ("<h", 2),
    "u32": ("<I", 4),
    "i32": ("<i", 4),
    "f32": ("<f", 4),
}


@dataclass(frozen=True)
class RegisterDef:
    """单条 KPCD 寄存器定义（支持使用者物理单位展示与开发者原始字节编辑）。"""

    name: str
    offset: int
    dtype: str
    group: str
    readonly: bool
    unit: str
    desc: str
    default: int | float = 0

    @property
    def size(self) -> int:
        return _TYPE_FMT[self.dtype][1]

    @property
    def struct_fmt(self) -> str:
        return _TYPE_FMT[self.dtype][0]

    def encode(self, value: int | float) -> bytes:
        if self.dtype == "f32":
            return struct.pack(self.struct_fmt, float(value))
        return struct.pack(self.struct_fmt, int(round(value)))

    def decode(self, raw: bytes | bytearray | memoryview) -> int | float:
        val: Any = struct.unpack(self.struct_fmt, raw[: self.size])[0]
        return float(val) if self.dtype == "f32" else int(val)


# 全量 KPCD Rev4.4 寄存器目录（按功能域分组，地址与 WG_FOC/comm/kpcd_regmap.h 逐一对应）
KPCD_LEGACY_REGISTERS: tuple[RegisterDef, ...] = (
    # ---- 系统与总线 ----
    RegisterDef("magic_code", 0x0000, "u16", "系统与总线", True, "hex", "固定魔数 0x4B50", 0x4B50),
    RegisterDef("conf_ver", 0x0002, "u16", "系统与总线", True, "hex", "寄存器表版本号", 0x0100),
    RegisterDef("conf_from", 0x0004, "u8", "系统与总线", True, "", "配置来源 (0=默认,1=Flash,0xFF=CRC错)", 0),
    RegisterDef("do_reboot", 0x0005, "u8", "系统与总线", False, "", "软复位命令 (1=进BL, 2=进APP)", 0),
    RegisterDef("keep_bl", 0x0006, "u8", "系统与总线", False, "", "上电停留在 Bootloader", 0),
    RegisterDef("save_conf", 0x0007, "u8", "系统与总线", False, "", "写 1 保存全部参数与查找表至 Flash", 0),
    RegisterDef("mac", 0x000F, "u8", "系统与总线", False, "hex", "从机单播 MAC 地址 (改后先回ACK再切硬件)", 0xFE),
    RegisterDef("baud_rate", 0x0010, "u32", "系统与总线", False, "bps", "总线波特率 (同步至 CDCTL01A)", 1000000),
    RegisterDef("bus_idle_wait", 0x001D, "u8", "系统与总线", False, "bit", "RS-485 总线空闲判定时间", 10),
    RegisterDef("bus_tx_permit", 0x001E, "u16", "系统与总线", False, "bit", "总线空闲后允许发送延时", 20),
    RegisterDef("dbg_en", 0x0030, "u8", "系统与总线", False, "", "端口 0x09 调试打印使能等级", 0),
    RegisterDef("dbg_raw_en", 0x0031, "u8", "系统与总线", False, "", "端口 0x0A 原始波形上报使能", 0),
    # ---- 电机硬件、线性霍尔与齿槽补偿 ----
    RegisterDef("nominal_voltage", 0x00A0, "u16", "校准与补偿", False, "0.1V", "额定工作母线电压", 240),
    RegisterDef("cur_scale", 0x00A4, "f32", "校准与补偿", True, "A/cnt", "电流 counts 转物理安培系数", 0.001),
    RegisterDef("hall_cali", 0x00B0, "u8", "校准与补偿", False, "", "写 1 开始/写 0 结束线性霍尔量程标定", 0),
    RegisterDef("hall_a_min", 0x00B2, "u16", "校准与补偿", False, "LSB", "线性霍尔 A 通道标定最小值", 0),
    RegisterDef("hall_a_max", 0x00B4, "u16", "校准与补偿", False, "LSB", "线性霍尔 A 通道标定最大值", 0),
    RegisterDef("hall_b_min", 0x00B6, "u16", "校准与补偿", False, "LSB", "线性霍尔 B 通道标定最小值", 0),
    RegisterDef("hall_b_max", 0x00B8, "u16", "校准与补偿", False, "LSB", "线性霍尔 B 通道标定最大值", 0),
    RegisterDef("hall_c_min", 0x00BA, "u16", "校准与补偿", False, "LSB", "线性霍尔 C 通道标定最小值", 0),
    RegisterDef("hall_c_max", 0x00BC, "u16", "校准与补偿", False, "LSB", "线性霍尔 C 通道标定最大值", 0),
    RegisterDef("anticog_en", 0x00E0, "u8", "校准与补偿", False, "", "256 点齿槽转矩补偿使能 (0/1)", 0),
    RegisterDef("anticog_max_iq", 0x00E2, "u16", "校准与补偿", False, "cnt", "齿槽表满量程对应最大 Iq", 0),
    RegisterDef("anticog_ratio_vq", 0x00E4, "u16", "校准与补偿", False, "", "齿槽表 Iq/Vq 标定比例记录", 0),
    RegisterDef("anticog_crc", 0x00E6, "u16", "校准与补偿", True, "hex", "齿槽查找表 Modbus CRC-16", 0),
    RegisterDef("bias_encoder", 0x00F2, "u16", "校准与补偿", False, "cnt", "编码器电角度零偏 (65536=2π)", 0),
    RegisterDef("bias_pos", 0x00F4, "i32", "校准与补偿", False, "cnt", "输出轴多圈位置软件零偏", 0),
    RegisterDef("pos_in_min", 0x00F8, "i32", "校准与补偿", False, "cnt", "目标位置输入软限位下限", 0),
    RegisterDef("pos_in_max", 0x00FC, "i32", "校准与补偿", False, "cnt", "目标位置输入软限位上限", 0),
    # ---- 安全保护阈值 ----
    RegisterDef("ocp_fast", 0x0120, "u16", "安全保护", False, "cnt", "快速瞬时过流保护阈值", 15000),
    RegisterDef("ocp_slow", 0x0122, "u16", "安全保护", False, "cnt", "慢速持续过流保护阈值", 10000),
    RegisterDef("ocp_slow_tmo", 0x0124, "u16", "安全保护", False, "ms", "慢速过流持续触发时长", 500),
    RegisterDef("voltage_min", 0x0126, "u16", "安全保护", False, "0.1V", "母线欠压保护阈值", 80),
    RegisterDef("voltage_max", 0x0128, "u16", "安全保护", False, "0.1V", "母线过压保护阈值", 600),
    RegisterDef("voltage_tmo", 0x012A, "u16", "安全保护", False, "ms", "母线过欠压滤波触发时长", 50),
    RegisterDef("stall_speed", 0x012C, "u16", "安全保护", False, "cnt/s", "堵转判定低速阈值", 0),
    RegisterDef("stall_tmo", 0x012E, "u16", "安全保护", False, "ms", "堵转触发时长", 0),
    RegisterDef("temp_err", 0x0130, "u16", "安全保护", False, "0.1°C", "电机过温停机保护阈值", 1000),
    RegisterDef("temp_warn", 0x0132, "u16", "安全保护", False, "0.1°C", "电机高温软降额告警阈值", 850),
    RegisterDef("comm_tmo", 0x0134, "u16", "安全保护", False, "ms", "通讯超时看门狗 (0=关闭)", 0),
    # ---- S/T 轨迹规划 ----
    RegisterDef("tp_pos", 0x0150, "i32", "轨迹规划", False, "cnt", "轨迹规划目标多圈位置 (65536=1圈)", 0),
    RegisterDef("tp_speed", 0x0154, "u32", "轨迹规划", False, "cnt/s", "规划最大巡航速度", 327680),
    RegisterDef("tp_accel_s", 0x0158, "u32", "轨迹规划", False, "cnt/s²", "规划最大加速度", 1310720),
    RegisterDef("tp_accel_e", 0x015C, "u32", "轨迹规划", False, "cnt/s²", "规划最大减速度", 1310720),
    RegisterDef("tp_max_err", 0x0160, "u32", "轨迹规划", False, "cnt", "规划最大允许跟随误差", 0),
    RegisterDef("tp_state", 0x017F, "i8", "轨迹规划", True, "", "规划器状态 (-1停用/0空闲/1运行)", -1),
    RegisterDef("tp_vel_out", 0x0180, "i32", "轨迹规划", True, "cnt/s", "规划器当前输出速度", 0),
    # ---- 三环控制器增益与阻抗 ----
    RegisterDef("pid_pos_kp", 0x01B0, "f32", "控制增益", False, "", "位置环 Kp (LQR下映射 K_pos)", 15.0),
    RegisterDef("pid_pos_ki", 0x01B4, "f32", "控制增益", False, "", "位置环 Ki (LQR下映射 K_int)", 0.0),
    RegisterDef("pid_pos_out_min", 0x01BC, "i32", "控制增益", False, "cnt/s", "位置环输出最小速度限幅", 0),
    RegisterDef("pid_pos_out_max", 0x01C0, "i32", "控制增益", False, "cnt/s", "位置环输出最大速度限幅", 0),
    RegisterDef("imp_kp", 0x01C4, "f32", "控制增益", False, "cnt/cnt", "阻抗模式刚度 Kp", 0.0),
    RegisterDef("imp_kd", 0x01C8, "f32", "控制增益", False, "cnt/(cnt/s)", "阻抗模式阻尼 Kd", 0.0),
    RegisterDef("pid_speed_kp", 0x01E0, "f32", "控制增益", False, "", "速度环 Kp (LQR=K_vel, ADRC=wc_hz)", 0.15),
    RegisterDef("pid_speed_ki", 0x01E4, "f32", "控制增益", False, "", "速度环 Ki (LQR=K_int, ADRC=wo_hz)", 2.0),
    RegisterDef("cur_limit_min", 0x01EC, "i16", "控制增益", False, "cnt", "q 轴电流负向限幅", -10000),
    RegisterDef("cur_limit_max", 0x01EE, "i16", "控制增益", False, "cnt", "q 轴电流正向限幅", 10000),
    RegisterDef("pid_iq_kp", 0x0210, "f32", "控制增益", False, "V/A", "q 轴电流环 Kp", 0.5),
    RegisterDef("pid_iq_ki", 0x0214, "f32", "控制增益", False, "V/(A·s)", "q 轴电流环 Ki", 50.0),
    RegisterDef("pid_iq_out_min", 0x021C, "i16", "控制增益", False, "cnt", "Iq 环输出电压下限", 0),
    RegisterDef("pid_iq_out_max", 0x021E, "i16", "控制增益", False, "cnt", "Iq 环输出电压上限", 0),
    RegisterDef("pid_id_kp", 0x0240, "f32", "控制增益", False, "V/A", "d 轴电流环 Kp", 0.5),
    RegisterDef("pid_id_ki", 0x0244, "f32", "控制增益", False, "V/(A·s)", "d 轴电流环 Ki", 50.0),
    RegisterDef("pid_id_out_min", 0x024C, "i16", "控制增益", False, "cnt", "Id 环输出电压下限", 0),
    RegisterDef("pid_id_out_max", 0x024E, "i16", "控制增益", False, "cnt", "Id 环输出电压上限", 0),
    # ---- 实时控制指令 ----
    RegisterDef("pos_cali", 0x03FE, "u8", "运动控制", False, "", "0x80=设当前位为零点, 0x01=启动编码器校准", 0),
    RegisterDef("state", 0x0400, "u8", "运动控制", False, "", "运行模式/状态 (0..6)", 0),
    RegisterDef("error_flag", 0x0401, "u8", "运动控制", False, "hex", "主故障位图 (写 0 清除所有故障)", 0),
    RegisterDef("error_flag2", 0x0402, "u8", "运动控制", True, "hex", "扩展故障位图 (bit4=通讯超时)", 0),
    RegisterDef("warn_flag", 0x0403, "u8", "运动控制", True, "hex", "告警位图 (bit7=高温降额预警)", 0),
    RegisterDef("tgt_pos", 0x0440, "i32", "运动控制", False, "cnt", "直接位置模式目标多圈位置", 0),
    RegisterDef("tgt_speed", 0x0444, "i32", "运动控制", False, "cnt/s", "速度模式目标转速", 0),
    RegisterDef("tgt_iq", 0x0448, "i16", "运动控制", False, "cnt", "力矩模式目标电流 Iq", 0),
    RegisterDef("tgt_vq", 0x044C, "i16", "运动控制", False, "cnt", "电压模式目标 Vq (32768=Vbus)", 0),
    RegisterDef("tgt_vd", 0x044E, "i16", "运动控制", False, "cnt", "电压模式目标 Vd (32768=Vbus)", 0),
    RegisterDef("tgt_elec_angle", 0x0450, "u16", "运动控制", True, "cnt", "当前电角度 (65536=2π)", 0),
    RegisterDef("tgt_iq_ff", 0x0452, "i16", "运动控制", False, "cnt", "阻抗模式前馈力矩电流 Iq_ff", 0),
    # ---- 实时只读遥测 ----
    RegisterDef("hall_angle", 0x0480, "u16", "实时遥测", True, "cnt", "线性霍尔解算磁角度", 0),
    RegisterDef("hall_a", 0x0482, "u16", "实时遥测", True, "LSB", "线性霍尔 A 原始 ADC 值", 0),
    RegisterDef("hall_b", 0x0484, "u16", "实时遥测", True, "LSB", "线性霍尔 B 原始 ADC 值", 0),
    RegisterDef("hall_c", 0x0486, "u16", "实时遥测", True, "LSB", "线性霍尔 C 原始 ADC 值", 0),
    RegisterDef("meas_encoder", 0x0490, "u16", "实时遥测", True, "cnt", "单圈机械角度 (65536=360°)", 0),
    RegisterDef("meas_pos", 0x0494, "i32", "实时遥测", True, "cnt", "多圈机械位置", 0),
    RegisterDef("meas_speed", 0x0498, "i32", "实时遥测", True, "cnt/s", "实时机械转速", 0),
    RegisterDef("meas_iq", 0x049C, "i16", "实时遥测", True, "cnt", "实时 q 轴电流 Iq", 0),
    RegisterDef("meas_id", 0x049E, "i16", "实时遥测", True, "cnt", "实时 d 轴电流 Id", 0),
    RegisterDef("bus_current", 0x04A0, "i16", "实时遥测", True, "cnt", "估算直流母线电流 Ibus", 0),
    RegisterDef("bus_voltage", 0x04A2, "i16", "实时遥测", True, "0.1V", "实时母线电压 Vbus", 240),
    RegisterDef("motor_temp", 0x04A4, "i16", "实时遥测", True, "0.1°C", "实时电机绕组 NTC 温度", 250),
    RegisterDef("meas_pos2", 0x04B0, "i32", "实时遥测", True, "cnt", "二号编码器多圈位置", 0),
)

# WG-CDNP v2 扩展 SI 稀疏寄存器目录 (0x0500..0x073F，由单一 Schema 自动同步)
WG_EXT_REGISTERS: tuple[RegisterDef, ...] = tuple(
    RegisterDef(
        name=name,
        offset=offset,
        dtype=dtype,
        group=group,
        readonly=readonly,
        unit=unit,
        desc=desc,
        default=default,
    )
    for offset, name, dtype, group, default, readonly, unit, desc in WG_CDNP_EXT_REG_SPECS
)

KPCD_REGISTERS: tuple[RegisterDef, ...] = KPCD_LEGACY_REGISTERS + WG_EXT_REGISTERS

REG_BY_NAME: dict[str, RegisterDef] = {r.name: r for r in KPCD_REGISTERS}
REG_BY_OFFSET: dict[int, RegisterDef] = {r.offset: r for r in KPCD_REGISTERS}
REG_GROUPS: tuple[str, ...] = tuple(dict.fromkeys(r.group for r in KPCD_REGISTERS))


@dataclass
class TelemetrySnapshot:
    """一次性连续读取 0x0400..0x0403 与 0x0480..0x04A6 解析出的实时遥测物理量。"""

    timestamp: float = 0.0
    state: int = 0
    error_flag: int = 0
    error_flag2: int = 0
    warn_flag: int = 0
    hall_angle_deg: float = 0.0
    hall_a: int = 0
    hall_b: int = 0
    hall_c: int = 0
    enc_single_deg: float = 0.0
    pos_rev: float = 0.0
    pos_rad: float = 0.0
    speed_rad_s: float = 0.0
    speed_rpm: float = 0.0
    iq_a: float = 0.0
    id_a: float = 0.0
    ibus_a: float = 0.0
    vbus_v: float = 0.0
    temp_motor_c: float = 0.0
    elec_angle_deg: float = 0.0
    tp_state: int = -1
    tp_vel_rad_s: float = 0.0


def parse_telemetry_block(
    status_bytes: bytes,
    meas_bytes: bytes,
    *,
    cur_scale: float = DEFAULT_CUR_SCALE,
    elec_angle_cnt: int = 0,
    tp_state: int = -1,
    tp_vel_cnt: int = 0,
    timestamp: float = 0.0,
) -> TelemetrySnapshot:
    """解码 0x0400(4B) 状态块与 0x0480(38B: 0x0480..0x04A5) 遥测块为 SI 物理单位。"""
    state, ef, ef2, wf = struct.unpack("<BBBB", status_bytes[:4])
    hall_ang, hall_a, hall_b, hall_c = struct.unpack("<HHHH", meas_bytes[0:8])
    enc_cnt = struct.unpack("<H", meas_bytes[0x10:0x12])[0]
    meas_pos, meas_spd = struct.unpack("<ii", meas_bytes[0x14:0x1C])
    meas_iq, meas_id, ibus, vbus10, temp10 = struct.unpack("<hhhhh", meas_bytes[0x1C:0x26])

    pos_rev = meas_pos / COUNTS_PER_REV
    speed_rad_s = meas_spd * COUNTS_TO_RAD
    return TelemetrySnapshot(
        timestamp=timestamp,
        state=state,
        error_flag=ef,
        error_flag2=ef2,
        warn_flag=wf,
        hall_angle_deg=hall_ang * COUNTS_TO_DEG,
        hall_a=hall_a,
        hall_b=hall_b,
        hall_c=hall_c,
        enc_single_deg=enc_cnt * COUNTS_TO_DEG,
        pos_rev=pos_rev,
        pos_rad=pos_rev * TWO_PI,
        speed_rad_s=speed_rad_s,
        speed_rpm=speed_rad_s * 60.0 / TWO_PI,
        iq_a=meas_iq * cur_scale,
        id_a=meas_id * cur_scale,
        ibus_a=ibus * cur_scale,
        vbus_v=vbus10 * 0.1,
        temp_motor_c=temp10 * 0.1,
        elec_angle_deg=elec_angle_cnt * COUNTS_TO_DEG,
        tp_state=tp_state,
        tp_vel_rad_s=tp_vel_cnt * COUNTS_TO_RAD,
    )


def format_reg_physical(reg: RegisterDef, raw_val: int | float, cur_scale: float = DEFAULT_CUR_SCALE) -> str:
    """把寄存器原始值格式化为面向现场工程师的友好物理量字符串。"""
    if reg.name == "state":
        st = int(raw_val)
        label = KPCD_STATE_LABELS.get(st, "未知模式")
        return f"{st} ({label})"
    if reg.name == "wg_elec_sensor_type":
        return "0 (磁编码器)" if int(raw_val) == 0 else "1 (线性霍尔)"
    if reg.name == "wg_svpwm_mode":
        return "0 (7段式)" if int(raw_val) == 0 else "1 (5段式)"
    if reg.unit == "bool":
        return "开启 (1)" if int(raw_val) else "关闭 (0)"
    if reg.unit in ("hex", "mask"):
        width = reg.size * 2
        return f"0x{int(raw_val):0{width}X}"
    if reg.unit == "sig_id[4]":
        v = int(raw_val) & 0xFFFFFFFF
        chs = [_SCOPE_SIG_NAMES.get((v >> (8 * i)) & 0xFF, f"SIG{(v >> (8 * i)) & 0xFF}") for i in range(4)]
        return f"[{' | '.join(chs)}]"
    if reg.unit == "0.1V":
        return f"{raw_val * 0.1:.1f} V"
    if reg.unit == "0.1°C":
        return f"{raw_val * 0.1:.1f} °C"
    if reg.unit == "C":
        return f"{float(raw_val):.1f} °C"
    if reg.unit == "Ohm":
        return f"{float(raw_val):.4f} Ω"
    if reg.unit == "H":
        return f"{float(raw_val) * 1e3:.3f} mH"
    if reg.unit == "us":
        return f"{int(raw_val)} μs"
    if reg.name in ("meas_iq", "meas_id", "bus_current", "tgt_iq", "tgt_iq_ff", "cur_limit_min", "cur_limit_max", "ocp_fast", "ocp_slow", "anticog_max_iq"):
        return f"{raw_val * cur_scale:.3f} A ({int(raw_val)} cnt)"
    if reg.name in ("meas_pos", "tgt_pos", "tp_pos", "bias_pos", "pos_in_min", "pos_in_max", "meas_pos2"):
        return f"{raw_val / COUNTS_PER_REV:.4f} rev ({int(raw_val)} cnt)"
    if reg.name in ("meas_speed", "tgt_speed", "tp_speed", "tp_vel_out", "pid_pos_out_min", "pid_pos_out_max", "stall_speed"):
        rpm = raw_val * COUNTS_TO_RAD * 60.0 / TWO_PI
        return f"{rpm:.1f} RPM ({int(raw_val)} cnt/s)"
    if reg.name in ("meas_encoder", "tgt_elec_angle", "bias_encoder", "hall_angle"):
        return f"{raw_val * COUNTS_TO_DEG:.2f}° ({int(raw_val)})"
    if reg.dtype == "f32":
        return f"{float(raw_val):.5g} {reg.unit}".strip()
    return f"{int(raw_val)} {reg.unit}".strip()
