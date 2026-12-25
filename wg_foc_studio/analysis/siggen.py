"""实时激励信号发生器（正弦 / 方波 / 三角波 / 对数与线性扫频 Chirp，供辨识与带宽测试）。"""

from __future__ import annotations

import math
from dataclasses import dataclass

SIGNAL_WAVEFORMS: tuple[tuple[str, str], ...] = (
    ("sine", "正弦波 (Sine)"),
    ("square", "方波阶跃 (Square)"),
    ("triangle", "三角波 (Triangle)"),
    ("chirp", "线性扫频 (Chirp 谐振扫频)"),
)


@dataclass
class SignalGenConfig:
    """实时闭环激励信号发生器配置。"""

    waveform: str = "sine"  # "sine" | "square" | "triangle" | "chirp"
    amplitude: float = 5.0
    offset: float = 0.0
    freq_hz: float = 1.0
    chirp_end_hz: float = 25.0
    chirp_duration_s: float = 6.0
    clamp_abs: float = 50.0


def eval_signal_sample(cfg: SignalGenConfig, elapsed_s: float) -> tuple[float, float]:
    """计算指定时刻的激励输出值与瞬时频率 (value, inst_freq_hz)。"""
    t = max(0.0, float(elapsed_s))
    amp = float(cfg.amplitude)
    off = float(cfg.offset)
    f0 = max(0.01, float(cfg.freq_hz))
    wf = cfg.waveform

    if wf == "sine":
        val = off + amp * math.sin(2.0 * math.pi * f0 * t)
        inst_f = f0
    elif wf == "square":
        val = off + (amp if math.sin(2.0 * math.pi * f0 * t) >= 0.0 else -amp)
        inst_f = f0
    elif wf == "triangle":
        phase = (t * f0) % 1.0
        tri = 4.0 * phase if phase < 0.25 else (2.0 - 4.0 * phase if phase < 0.75 else 4.0 * phase - 4.0)
        val = off + amp * tri
        inst_f = f0
    elif wf == "chirp":
        dur = max(0.2, float(cfg.chirp_duration_s))
        f1 = max(f0, float(cfg.chirp_end_hz))
        t_mod = t % dur
        k = (f1 - f0) / dur
        phase = 2.0 * math.pi * (f0 * t_mod + 0.5 * k * t_mod * t_mod)
        val = off + amp * math.sin(phase)
        inst_f = f0 + k * t_mod
    else:
        val = off
        inst_f = 0.0

    lim = abs(float(cfg.clamp_abs))
    if lim > 0.0:
        val = max(-lim, min(lim, val))
    return val, inst_f
