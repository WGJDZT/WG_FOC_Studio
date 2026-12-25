"""WG_FOC 32 位故障位图与 KPCD 错误/告警字节中文诊断字典。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FaultInfo:
    """单条故障位元数据及现场排障建议。"""

    bit: int
    name: str
    zh_name: str
    fatal: bool
    suggestion: str


# 严格对应 WG_FOC/protection/fault.h bit0..bit14 定义
FOC_FAULT_DEFS: tuple[FaultInfo, ...] = (
    FaultInfo(0, "OVER_CURRENT", "瞬时快速过流", True, "检查相线短路、电流环 Kp 过大或 CDFOC_CSA_INVERT 采样极性。"),
    FaultInfo(1, "HW_BREAK", "硬件刹车触发", True, "检查外部急停/TIM1 BKIN 硬件刹车引脚电平。"),
    FaultInfo(2, "OVER_VOLTAGE", "母线过压", True, "降低减速加速度、开启再生限流或外接泄放制动电阻。"),
    FaultInfo(3, "UNDER_VOLTAGE", "母线欠压", True, "检查电源容量、保险丝 F1 及大电流启动时的电源压降。"),
    FaultInfo(4, "OVER_TEMP_MOS", "功率管过温", True, "降低连续电流或检查散热器/MOS 导热垫贴合情况。"),
    FaultInfo(5, "OVER_TEMP_MOTOR", "电机绕组过温", True, "检查 PA3 NTC 接线及电机堵转/持续过载工况。"),
    FaultInfo(6, "STALL", "电机堵转", True, "检查机械卡阻、负载超限或编码器方向极性反转。"),
    FaultInfo(7, "SENSOR_INVALID", "传感器无效/掉线", True, "检查 TLE5014 SPI1 线束、磁铁气隙与 CRC-8 误码。"),
    FaultInfo(8, "OBSERVER_LOST", "无感观测器失步", True, "核对 Rs/Ls/磁链参数并提高开环强拖切环转速阈值。"),
    FaultInfo(9, "ADC_OFFSET", "ADC 零偏异常", True, "在零电流静止状态下重做 CSA 内部短接零偏自校准。"),
    FaultInfo(10, "CALIB_FAILED", "自校准失败", True, "确保电机空载可自由转动且供电电压稳定后重新校准。"),
    FaultInfo(11, "DRV_FAULT", "预驱芯片故障 (nFAULT)", True, "读取 DRV8323RS 0x00/0x01 寄存器排查 VDS 过流/GDF/UVLO/OTSD。"),
    FaultInfo(12, "OVER_CURRENT_SLOW", "慢速持续过流", True, "负载长期超过慢速过流阈值，建议检查机械阻力或放宽限流。"),
    FaultInfo(13, "FOLLOW_ERR", "位置规划跟随超差", True, "降低 S/T 规划最大速度加速度，或增大位置/速度环增益。"),
    FaultInfo(14, "PHASE_LOSS", "三相断相/电流不平衡", True, "检查电机 UVW 插头接触、采样电阻焊接及三相通断。"),
)

# 对应 KPCD_REG_ERROR_FLAG (0x0401)
KPCD_ERROR_FLAG_BITS: dict[int, tuple[str, str]] = {
    0: ("OCP_FAST", "快速过流"),
    1: ("OCP_SLOW", "慢速过流"),
    2: ("UVLO", "母线欠压"),
    3: ("OVP", "母线过压"),
    4: ("STALL/FOLLOW", "堵转或跟随超差"),
    6: ("DRV_FAULT", "预驱硬件故障 (DRV8323RS)"),
    7: ("OTP", "电机或功率管过温"),
}

# 对应 KPCD_REG_ERROR_FLAG2 (0x0402) & KPCD_REG_WARN_FLAG (0x0403)
KPCD_ERROR_FLAG2_BITS: dict[int, tuple[str, str]] = {
    4: ("COMM_TMO", "通讯看门狗超时停机"),
}

KPCD_WARN_FLAG_BITS: dict[int, tuple[str, str]] = {
    7: ("TEMP_WARN", "电机高温预警（已进入温升软降额）"),
}


def decode_foc_fault_flags(mask: int) -> list[FaultInfo]:
    """将 32 位 FOC_FAULT_* 掩码解码为中文故障列表。"""
    return [info for info in FOC_FAULT_DEFS if (mask & (1 << info.bit)) != 0]


def format_foc_fault_summary(mask: int) -> str:
    """生成一行简洁的中文故障摘要。"""
    if mask == 0:
        return "无故障"
    items = decode_foc_fault_flags(mask)
    if not items:
        return f"未知故障 (0x{mask:08X})"
    return " | ".join(f"{it.zh_name}({it.name})" for it in items)


def decode_kpcd_status_flags(
    error_flag: int, error_flag2: int = 0, warn_flag: int = 0
) -> tuple[list[str], list[str]]:
    """解码 KPCD 寄存器 error_flag/error_flag2/warn_flag，返回 (错误列表, 告警列表)。"""
    errors: list[str] = []
    warns: list[str] = []
    for bit, (code, label) in KPCD_ERROR_FLAG_BITS.items():
        if error_flag & (1 << bit):
            errors.append(f"{label} [{code}]")
    for bit, (code, label) in KPCD_ERROR_FLAG2_BITS.items():
        if error_flag2 & (1 << bit):
            errors.append(f"{label} [{code}]")
    for bit, (code, label) in KPCD_WARN_FLAG_BITS.items():
        if warn_flag & (1 << bit):
            warns.append(f"{label} [{code}]")
    return errors, warns
