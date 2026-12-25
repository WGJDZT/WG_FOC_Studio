"""WG_FOC 64 帧故障黑匣子（Blackbox）CSV 采集、解析、导入导出与触发帧定位。

严格匹配 WG_FOC/app/motor_app.c foc_app_dump_blackbox() 输出格式：
    BB,idx,id,iq,ud,uq,vbus,elec_ang,spd,fault
    BB,0,0.00,3.25,0.12,4.80,24.00,1.57,12.50,0x00000000
    ...
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

from .fault_codes import format_foc_fault_summary

BB_CSV_HEADER = "BB,idx,id,iq,ud,uq,vbus,elec_ang,spd,fault"


@dataclass(frozen=True)
class BlackboxFrame:
    """单帧故障黑匣子录波记录（与 foc_blackbox_frame_t 逐字段一致）。"""

    idx: int
    id_a: float
    iq_a: float
    ud_v: float
    uq_v: float
    vbus_v: float
    elec_angle_rad: float
    mech_speed_rad_s: float
    fault_flags: int

    @property
    def fault_summary(self) -> str:
        return format_foc_fault_summary(self.fault_flags)


@dataclass
class BlackboxCapture:
    """一次完整的黑匣子事故现场快照（默认 64 帧：前 75% 事故前兆 + 后 25% 演化）。"""

    frames: list[BlackboxFrame]

    @property
    def trigger_index(self) -> int | None:
        """定位首次出现非零故障位图的帧序号（即致命故障触发瞬间）。"""
        for i, f in enumerate(self.frames):
            if f.fault_flags != 0:
                return i
        return None

    @property
    def combined_fault_mask(self) -> int:
        mask = 0
        for f in self.frames:
            mask |= f.fault_flags
        return mask

    def to_csv_lines(self) -> list[str]:
        lines = [BB_CSV_HEADER]
        for f in self.frames:
            lines.append(
                f"BB,{f.idx},{f.id_a:.2f},{f.iq_a:.2f},{f.ud_v:.2f},{f.uq_v:.2f},"
                f"{f.vbus_v:.2f},{f.elec_angle_rad:.2f},{f.mech_speed_rad_s:.2f},"
                f"0x{f.fault_flags:08X}"
            )
        return lines

    def save_csv(self, path: str | Path) -> None:
        p = Path(path)
        with p.open("w", newline="", encoding="utf-8") as fp:
            writer = csv.writer(fp)
            writer.writerow(
                ["idx", "id_A", "iq_A", "ud_V", "uq_V", "vbus_V", "elec_angle_rad", "mech_speed_rad_s", "fault_hex", "fault_zh"]
            )
            for f in self.frames:
                writer.writerow(
                    [
                        f.idx,
                        f"{f.id_a:.2f}",
                        f"{f.iq_a:.2f}",
                        f"{f.ud_v:.2f}",
                        f"{f.uq_v:.2f}",
                        f"{f.vbus_v:.2f}",
                        f"{f.elec_angle_rad:.2f}",
                        f"{f.mech_speed_rad_s:.2f}",
                        f"0x{f.fault_flags:08X}",
                        f.fault_summary,
                    ]
                )


def parse_blackbox_line(line: str) -> BlackboxFrame | None:
    """解析单行 `BB,idx,id,iq,ud,uq,vbus,elec_ang,spd,fault` 文本。"""
    text = line.strip()
    if not text.startswith("BB,"):
        return None
    parts = text.split(",")
    if len(parts) < 10 or parts[1] == "idx":
        return None
    try:
        return BlackboxFrame(
            idx=int(parts[1]),
            id_a=float(parts[2]),
            iq_a=float(parts[3]),
            ud_v=float(parts[4]),
            uq_v=float(parts[5]),
            vbus_v=float(parts[6]),
            elec_angle_rad=float(parts[7]),
            mech_speed_rad_s=float(parts[8]),
            fault_flags=int(parts[9], 0),
        )
    except ValueError:
        return None


def parse_blackbox_text(text: str) -> BlackboxCapture:
    """从一段多行诊断日志或导出的 CSV 文本解析黑匣子快照。"""
    frames: list[BlackboxFrame] = []
    for raw_line in text.splitlines():
        frame = parse_blackbox_line(raw_line)
        if frame is not None:
            frames.append(frame)
            continue
        # 兼容加载 save_csv() 保存的标准无 BB 前缀 CSV
        parts = [p.strip() for p in raw_line.split(",")]
        if len(parts) >= 9 and parts[0].isdigit():
            try:
                frames.append(
                    BlackboxFrame(
                        idx=int(parts[0]),
                        id_a=float(parts[1]),
                        iq_a=float(parts[2]),
                        ud_v=float(parts[3]),
                        uq_v=float(parts[4]),
                        vbus_v=float(parts[5]),
                        elec_angle_rad=float(parts[6]),
                        mech_speed_rad_s=float(parts[7]),
                        fault_flags=int(parts[8], 0),
                    )
                )
            except ValueError:
                pass
    return BlackboxCapture(frames=frames)


class BlackboxStreamCollector:
    """增量收集串口流中持续到达的 `BB,...` 文本行，遇到新表头自动开启新一轮事故现场捕获。"""

    def __init__(self) -> None:
        self._frames: list[BlackboxFrame] = []
        self._completed: list[BlackboxCapture] = []

    def feed_line(self, line: str) -> BlackboxCapture | None:
        text = line.strip()
        if text == BB_CSV_HEADER:
            prev = self.flush()
            return prev
        frame = parse_blackbox_line(text)
        if frame is not None:
            if frame.idx == 0 and self._frames:
                prev = self.flush()
                self._frames.append(frame)
                return prev
            self._frames.append(frame)
        return None

    def flush(self) -> BlackboxCapture | None:
        if not self._frames:
            return None
        cap = BlackboxCapture(frames=list(self._frames))
        self._frames.clear()
        self._completed.append(cap)
        return cap

    @property
    def current_frames(self) -> list[BlackboxFrame]:
        return list(self._frames)
