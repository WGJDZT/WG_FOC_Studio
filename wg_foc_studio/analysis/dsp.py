"""实时信号分析引擎：FFT 频谱峰值检测（谐振/6次谐波定位）与阶跃响应指标评估。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class SpectrumResult:
    """单边 FFT 频谱分析结果。"""

    freqs_hz: np.ndarray
    mag_linear: np.ndarray
    mag_db: np.ndarray
    peaks: list[tuple[float, float]]  # [(freq_hz, mag_linear), ...]


@dataclass(frozen=True)
class StepMetrics:
    """闭环阶跃响应工程验收指标。"""

    initial_val: float
    target_val: float
    peak_val: float
    overshoot_pct: float
    rise_time_ms: float | None
    settling_time_ms: float | None
    steady_state_err: float


def compute_fft_spectrum(
    samples: np.ndarray | list[float],
    fs_hz: float,
    *,
    remove_dc: bool = True,
    top_peaks: int = 3,
) -> SpectrumResult:
    """使用汉宁窗计算实信号的归一化单边 FFT 频谱并提取前 N 个显著峰值频率。"""
    y = np.asarray(samples, dtype=np.float64)
    n = y.size
    if n < 8 or fs_hz <= 0.0:
        empty = np.zeros(0, dtype=np.float64)
        return SpectrumResult(freqs_hz=empty, mag_linear=empty, mag_db=empty, peaks=[])

    if remove_dc:
        y = y - float(np.mean(y))
    window = np.hanning(n)
    coherent_gain = float(np.sum(window)) / 2.0
    spec = np.abs(np.fft.rfft(y * window)) / max(coherent_gain, 1e-12)
    freqs = np.fft.rfftfreq(n, d=1.0 / fs_hz)
    mag_db = 20.0 * np.log10(np.maximum(spec, 1e-12))

    peaks: list[tuple[float, float]] = []
    if spec.size >= 4:
        # 跳过 DC 仓位，寻找局部极大值
        interior = spec[1:-1]
        is_peak = (interior > spec[:-2]) & (interior >= spec[2:])
        idxs = np.nonzero(is_peak)[0] + 1
        if idxs.size > 0:
            order = idxs[np.argsort(spec[idxs])[::-1]][:top_peaks]
            peaks = [(float(freqs[i]), float(spec[i])) for i in order]

    return SpectrumResult(freqs_hz=freqs, mag_linear=spec, mag_db=mag_db, peaks=peaks)


def analyze_step_response(
    t_s: np.ndarray | list[float],
    y_val: np.ndarray | list[float],
    target: float,
    *,
    initial: float | None = None,
    settling_band: float = 0.02,
) -> StepMetrics:
    """自动评估速度/位置/电流阶跃响应的上升时间 (10%->90%)、超调量、±2% 调节时间与稳态误差。"""
    t = np.asarray(t_s, dtype=np.float64)
    y = np.asarray(y_val, dtype=np.float64)
    if t.size < 4 or y.size != t.size:
        return StepMetrics(0.0, target, 0.0, 0.0, None, None, abs(target))

    y0 = float(y[0]) if initial is None else float(initial)
    delta = target - y0
    if abs(delta) < 1e-6:
        return StepMetrics(y0, target, float(y[-1]), 0.0, 0.0, 0.0, float(target - y[-1]))

    sign = 1.0 if delta > 0 else -1.0
    norm = (y - y0) / delta  # 0.0 -> 1.0 归一化阶跃进度
    t_rel = t - t[0]

    # 1. 上升时间：10% -> 90%
    idx10 = np.nonzero(norm >= 0.1)[0]
    idx90 = np.nonzero(norm >= 0.9)[0]
    rise_ms: float | None = None
    if idx10.size > 0 and idx90.size > 0 and idx90[0] >= idx10[0]:
        rise_ms = float((t_rel[idx90[0]] - t_rel[idx10[0]]) * 1000.0)

    # 2. 峰值与超调百分比
    peak_idx = int(np.argmax(sign * (y - y0)))
    peak_val = float(y[peak_idx])
    overshoot = max(0.0, (float(norm[peak_idx]) - 1.0) * 100.0)

    # 3. 调节时间：最后一次离开 [1 - band, 1 + band] 的时刻
    out_of_band = np.nonzero(np.abs(norm - 1.0) > settling_band)[0]
    if out_of_band.size == 0:
        settling_ms: float | None = 0.0
    elif out_of_band[-1] + 1 < t_rel.size:
        settling_ms = float(t_rel[out_of_band[-1] + 1] * 1000.0)
    else:
        settling_ms = None

    # 4. 稳态误差（末尾 10% 区间均值）
    tail_n = max(1, y.size // 10)
    ss_err = float(target - float(np.mean(y[-tail_n:])))
    return StepMetrics(
        initial_val=y0,
        target_val=target,
        peak_val=peak_val,
        overshoot_pct=overshoot,
        rise_time_ms=rise_ms,
        settling_time_ms=settling_ms,
        steady_state_err=ss_err,
    )
