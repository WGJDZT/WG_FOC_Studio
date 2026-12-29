"""TI DRV8323RS 智能栅极驱动芯片故障状态寄存器 (0x00 / 0x01) 位级诊断解码器。

严格对应 CDFOC v4.3.1 硬件所载 DRV8323RS 数据手册 (SLVSDJ3D) 与 WG_FOC/bsp/cdfoc_v4_drv8323.c：
- 寄存器 0x00 (Fault Status 1, 11-bit): FAULT / VDS_OCP / GDF / UVLO / OTSD / VDS_HA..LC
- 寄存器 0x01 (VGS Status 2, 11-bit):   SA_OC / SB_OC / SC_OC / OTW / CPUV / VGS_HA..LC
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Drv8323BitInfo:
    """DRV8323RS 单比特状态位中文解释与硬件排障指引。"""

    reg_addr: int
    bit: int
    code: str
    zh_name: str
    bridge_leg: str  # "GLOBAL" | "HA" | "LA" | "HB" | "LB" | "HC" | "LC" | "CSA_A" | "CSA_B" | "CSA_C"
    severity: str  # "fatal" | "warn"
    suggestion: str


DRV8323_REG0_BITS: tuple[Drv8323BitInfo, ...] = (
    Drv8323BitInfo(0x00, 10, "FAULT", "芯片总故障锁存 (nFAULT 拉低)", "GLOBAL", "fatal", "结合其余置位位确认根因后通过 CLR_FLT 或重新使能清除。"),
    Drv8323BitInfo(0x00, 9, "VDS_OCP", "MOSFET Vds 过流保护", "GLOBAL", "fatal", "检查相间短路、直通、VDS_LVL 阈值过低或电机堵转电流尖峰。"),
    Drv8323BitInfo(0x00, 8, "GDF", "栅极驱动异常 (Gate Drive Fault)", "GLOBAL", "fatal", "检查对应桥臂 MOSFET 栅极电阻、寄生电容、焊锡连锡或 IDRIVE 过小。"),
    Drv8323BitInfo(0x00, 7, "UVLO", "VM 电源欠压锁定", "GLOBAL", "fatal", "检查主电源 VM 电压是否跌落至 6V 以下或输入电容容量不足。"),
    Drv8323BitInfo(0x00, 6, "OTSD", "芯片过温关断 (>150°C)", "GLOBAL", "fatal", "检查 DRV8323RS 底部散热焊盘焊接及驱动损耗。"),
    Drv8323BitInfo(0x00, 5, "VDS_HA", "A 相上管 Vds 过流", "HA", "fatal", "重点排查 A 相上管 MOSFET 及 A 相下管击穿短路。"),
    Drv8323BitInfo(0x00, 4, "VDS_LA", "A 相下管 Vds 过流", "LA", "fatal", "重点排查 A 相下管 MOSFET、A 相采样电阻及相线对电源短路。"),
    Drv8323BitInfo(0x00, 3, "VDS_HB", "B 相上管 Vds 过流", "HB", "fatal", "重点排查 B 相上管 MOSFET 及 B 相下管击穿短路。"),
    Drv8323BitInfo(0x00, 2, "VDS_LB", "B 相下管 Vds 过流", "LB", "fatal", "重点排查 B 相下管 MOSFET 及相线对电源短路。"),
    Drv8323BitInfo(0x00, 1, "VDS_HC", "C 相上管 Vds 过流", "HC", "fatal", "重点排查 C 相上管 MOSFET 及 C 相下管击穿短路。"),
    Drv8323BitInfo(0x00, 0, "VDS_LC", "C 相下管 Vds 过流", "LC", "fatal", "重点排查 C 相下管 MOSFET 及相线对电源短路。"),
)

DRV8323_REG1_BITS: tuple[Drv8323BitInfo, ...] = (
    Drv8323BitInfo(0x01, 10, "SA_OC", "A 相电流放大器 (CSA) 过流", "CSA_A", "fatal", "检查 A 相采样电阻阻值、CSA_GAIN 档位与 SEN_LVL 保护阈值。"),
    Drv8323BitInfo(0x01, 9, "SB_OC", "B 相电流放大器 (CSA) 过流", "CSA_B", "fatal", "检查 B 相采样电阻阻值、CSA_GAIN 档位与 SEN_LVL 保护阈值。"),
    Drv8323BitInfo(0x01, 8, "SC_OC", "C 相电流放大器 (CSA) 过流", "CSA_C", "fatal", "检查 C 相采样电阻阻值、CSA_GAIN 档位与 SEN_LVL 保护阈值。"),
    Drv8323BitInfo(0x01, 7, "OTW", "芯片高温预警 (>135°C)", "GLOBAL", "warn", "芯片结温逼近关断阈值，建议降低开关频率或加强散热风道。"),
    Drv8323BitInfo(0x01, 6, "CPUV", "电荷泵欠压 (VCP UVLO)", "GLOBAL", "fatal", "检查 VCP/CPH/CPL 升压电容（推荐 47nF/1uF X7R）与焊点虚焊。"),
    Drv8323BitInfo(0x01, 5, "VGS_HA", "A 相上管栅极驱动故障", "HA", "fatal", "检查 A 相上管栅极波形、自举电压与 MOSFET GS 是否击穿。"),
    Drv8323BitInfo(0x01, 4, "VGS_LA", "A 相下管栅极驱动故障", "LA", "fatal", "检查 A 相下管栅极驱动走线及 MOSFET GS 漏电。"),
    Drv8323BitInfo(0x01, 3, "VGS_HB", "B 相上管栅极驱动故障", "HB", "fatal", "检查 B 相上管栅极波形与 MOSFET GS 是否击穿。"),
    Drv8323BitInfo(0x01, 2, "VGS_LB", "B 相下管栅极驱动故障", "LB", "fatal", "检查 B 相下管栅极驱动走线及 MOSFET GS 漏电。"),
    Drv8323BitInfo(0x01, 1, "VGS_HC", "C 相上管栅极驱动故障", "HC", "fatal", "检查 C 相上管栅极波形与 MOSFET GS 是否击穿。"),
    Drv8323BitInfo(0x01, 0, "VGS_LC", "C 相下管栅极驱动故障", "LC", "fatal", "检查 C 相下管栅极驱动走线及 MOSFET GS 漏电。"),
)


@dataclass(frozen=True)
class Drv8323Diagnosis:
    """DRV8323RS 0x00 + 0x01 综合诊断报告。"""

    reg0_raw: int
    reg1_raw: int
    active_bits: tuple[Drv8323BitInfo, ...]
    affected_legs: tuple[str, ...]

    @property
    def has_fault(self) -> bool:
        return bool(self.active_bits)

    def format_report_zh(self) -> str:
        """生成面向硬件与固件工程师的多行中文诊断报告。"""
        if not self.active_bits:
            return (
                f"✅ DRV8323RS 状态正常 (0x00=0x{self.reg0_raw:03X}, 0x01=0x{self.reg1_raw:03X})，"
                "未检出 Vds/Vgs/CSA/UVLO/OTSD 异常。"
            )
        legs_txt = "、".join(self.affected_legs) if self.affected_legs else "全局电源/温度/电荷泵"
        lines = [
            f"🔥 DRV8323RS 故障解码 (0x00=0x{self.reg0_raw:03X}, 0x01=0x{self.reg1_raw:03X}) | 受累桥臂/通道：{legs_txt}",
        ]
        for b in self.active_bits:
            tag = "致命" if b.severity == "fatal" else "告警"
            lines.append(f"  • [Reg0x{b.reg_addr:02X}.b{b.bit} {b.code} | {tag}] {b.zh_name} → {b.suggestion}")
        return "\n".join(lines)


def decode_drv8323_status(reg0_val: int, reg1_val: int = 0) -> Drv8323Diagnosis:
    """解码 DRV8323RS 11-bit 状态寄存器 0x00 (Fault Status 1) 与 0x01 (VGS Status 2)。"""
    r0 = reg0_val & 0x07FF
    r1 = reg1_val & 0x07FF
    hits: list[Drv8323BitInfo] = []
    legs: list[str] = []
    for info in DRV8323_REG0_BITS:
        if r0 & (1 << info.bit):
            hits.append(info)
            if info.bridge_leg != "GLOBAL" and info.bridge_leg not in legs:
                legs.append(info.bridge_leg)
    for info in DRV8323_REG1_BITS:
        if r1 & (1 << info.bit):
            hits.append(info)
            if info.bridge_leg != "GLOBAL" and info.bridge_leg not in legs:
                legs.append(info.bridge_leg)
    return Drv8323Diagnosis(
        reg0_raw=r0,
        reg1_raw=r1,
        active_bits=tuple(hits),
        affected_legs=tuple(legs),
    )


# ==================== WG Dual FOC R5 (hw_rev=0x0500) 板级安全联锁诊断解码 ====================

WG_R5_ERR_DEFS: dict[int, tuple[str, str, str]] = {
    0: ("OK", "整板联锁正常", "无板级故障。"),
    1: ("BAD_BIND", "硬件端口/配置绑定非法", "检查 PWM ARR、载波频率与 ADC Vref 参数合法性。"),
    2: ("BAD_ADC", "ADC123 同步采样帧越界或标志无效", "检查三相抢占同步触发与 ADC 采样窗口。"),
    3: ("LOST_SAMPLE", "20 kHz 快环遗漏消费三相电流帧", "排查快环 ISR 超时阻塞或中断优先级抢占。"),
    4: ("BAD_BUS", "母线电压超出 R5 窗口 (10.5~25.5 V)", "检查直流电源供电电压与 PC2(VDC) 分压回路。"),
    5: ("BAD_NTC", "板载功率 NTC 或电机绕组 NTC 异常/过温", "检查功率管温升 (>75°C) 或裸电机 require_motor_ntc 配置。"),
    6: ("BAD_OFFSET", "1024 帧零偏均值/噪声超出筛查阈值", "确保停机悬空无相电流，检查 CSA 供电与接地噪声。"),
    7: ("NOT_READY", "未完成 1024 帧零偏/单次 PC9 ARM 授权或监视超时", "先执行静态零偏校准并保持 1 kHz housekeeping 刷新。"),
    8: ("BAD_PWM", "PWM 占空比越界 [0.10..0.90] 或写入拒绝", "检查 SVPWM 硬限幅配置。"),
    9: ("OVERCURRENT", "三相峰值电流触及板级软守护", "检查 peak_guard_a 档位、相间短路或电流环整定。"),
    10: ("TRIPPED", "硬件 nFAULT / 跨轴联动安全急停跳闸", "排查 PC14(A_FLT)/PC7(B_FLT) 栅驱故障并导出 64 帧黑匣子。"),
    11: ("BRAKE_UNSUPPORTED", "R5 硬件不支持主动短路制动", "请保持标准高阻态安全停机 (IDLE)。"),
    12: ("CAN_LOCKED", "CAN2 错误触发 ES0003 永久急停锁死", "排查 CAN2 总线断线/短路后重启控制器复位。"),
}

WG_R5_STATUS_BITS: tuple[tuple[int, str, str], ...] = (
    (0, "CALIBRATED", "1024 帧静态零偏已就绪"),
    (1, "RUNNING", "功率级武装运行中"),
    (2, "NTC_OK", "温度监视正常"),
    (3, "BUS_OK", "母线电压在安全窗内"),
    (4, "CAN_LOCKED", "CAN2 已触发 ES0003 锁死"),
)


@dataclass(frozen=True)
class WgR5BoardDiagnosis:
    """WG Dual FOC R5 (hw_rev=0x0500) 端口 0x13 板级错误码与联锁位图解码结果。"""

    err_code: int
    status_mask: int
    err_symbol: str
    err_zh: str
    suggestion: str
    calibrated: bool
    running: bool
    ntc_ok: bool
    bus_ok: bool
    can_locked: bool

    @property
    def has_fault(self) -> bool:
        return self.err_code != 0 or self.can_locked

    @property
    def is_ready_to_arm(self) -> bool:
        return (not self.has_fault) and self.calibrated and self.ntc_ok and self.bus_ok

    def format_report_zh(self) -> str:
        """生成面向 R5 硬件调试的中文板级安全联锁诊断报告。"""
        flags = [
            f"零偏={'已就绪' if self.calibrated else '未校准'}",
            f"功率级={'运行中' if self.running else '安全关断'}",
            f"NTC={'正常' if self.ntc_ok else '异常'}",
            f"母线={'正常' if self.bus_ok else '异常'}",
        ]
        if self.can_locked:
            flags.append("CAN2=ES0003锁死")
        flag_line = " | ".join(flags)
        if not self.has_fault:
            ready_txt = "可安全执行 PC9 ARM 武装" if self.is_ready_to_arm else "待完成 1024 帧零偏或监视就绪"
            return (
                f"✅ WG Dual FOC R5 板级联锁正常 (err={self.err_code} [{self.err_symbol}], "
                f"status=0x{self.status_mask:04X}) | {ready_txt}\n"
                f"  • 轴状态：{flag_line}"
            )
        return (
            f"🔥 WG Dual FOC R5 板级保护触发 (err={self.err_code} [{self.err_symbol}], "
            f"status=0x{self.status_mask:04X})\n"
            f"  • 故障原因：{self.err_zh}\n"
            f"  • 排障建议：{self.suggestion}\n"
            f"  • 轴状态：{flag_line}"
        )


def decode_wg_r5_board_status(reg0_err: int, reg1_status: int = 0) -> WgR5BoardDiagnosis:
    """解码 WG Dual FOC R5 在 WG-CDNP 端口 0x13 回传的板级错误码与联锁状态位图。"""
    err = int(reg0_err) & 0xFFFF
    st = int(reg1_status) & 0xFFFF
    sym, zh, tip = WG_R5_ERR_DEFS.get(
        err, (f"ERR_{err}", f"未知板级错误码 ({err})", "请核对 bsp_wg_r5_err_t 定义并导出黑匣子日志。")
    )
    return WgR5BoardDiagnosis(
        err_code=err,
        status_mask=st,
        err_symbol=sym,
        err_zh=zh,
        suggestion=tip,
        calibrated=bool(st & (1 << 0)),
        running=bool(st & (1 << 1)),
        ntc_ok=bool(st & (1 << 2)),
        bus_ok=bool(st & (1 << 3)),
        can_locked=bool(st & (1 << 4)),
    )


def decode_hw_driver_status(
    hw_rev: int | None, reg0_val: int, reg1_val: int = 0
) -> Drv8323Diagnosis | WgR5BoardDiagnosis:
    """按硬件板型版本号自动分发解码：R5 (0x0500) 走板级联锁解码，其余走 DRV8323RS SPI 解码。"""
    from .wg_cdnp_defs import WG_HW_REV_WG_DUAL_R5

    if hw_rev == WG_HW_REV_WG_DUAL_R5:
        return decode_wg_r5_board_status(reg0_val, reg1_val)
    return decode_drv8323_status(reg0_val, reg1_val)

