"""实测闭环频响（Empirical Bode）辨识引擎：基于 Welch 互功率谱法估计幅频、相频、相干性与 -3 dB 带宽。

面向电机控制研发场景：配合扫频 Chirp 激励采集 (u_ref[k], y_fbk[k])，无需依赖理论模型即可直接测出
CASCADE_PID / HYBRID_LQR / ADRC 三条路径的真实闭环 -3 dB 带宽、谐振峰 Mr 及相角滞后。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class EmpiricalBodeResult:
    """实测闭环频响分析结果。"""

    freqs_hz: np.ndarray
    mag_db: np.ndarray
    phase_deg: np.ndarray
    coherence: np.ndarray
    bandwidth_3db_hz: float | None
    peak_db: float
    peak_freq_hz: float
    dc_gain_db: float


def _welch_csd(
    x: np.ndarray,
    y: np.ndarray,
    nperseg: int,
    noverlap: int,
) -> np.ndarray:
    """使用汉宁窗计算分段平均互功率谱密度 S_xy(f)（零 SciPy 依赖纯 NumPy 实现）。"""
    x0 = x - float(np.mean(x))
    y0 = y - float(np.mean(y))
    step = max(1, nperseg - noverlap)
    win = np.hanning(nperseg)
    win_norm = float(np.sum(win * win))
    if win_norm <= 1e-18:
        win_norm = 1.0

    n_freq = nperseg // 2 + 1
    acc = np.zeros(n_freq, dtype=np.complex128)
    count = 0
    for start in range(0, x0.size - nperseg + 1, step):
        seg_x = x0[start : start + nperseg]
        seg_y = y0[start : start + nperseg]
        fx = np.fft.rfft(seg_x * win)
        fy = np.fft.rfft(seg_y * win)
        acc += fx * np.conj(fy)
        count += 1

    if count == 0:
        w = np.hanning(x0.size)
        fx = np.fft.rfft(x0 * w)
        fy = np.fft.rfft(y0 * w)
        return (fx * np.conj(fy)) / max(float(np.sum(w * w)), 1e-18)

    return acc / (count * win_norm)


def compute_empirical_bode(
    u_in: np.ndarray | list[float],
    y_out: np.ndarray | list[float],
    fs_hz: float,
    *,
    f_min_hz: float = 0.5,
    f_max_hz: float | None = None,
    nperseg: int | None = None,
) -> EmpiricalBodeResult:
    """由激励输入 u(t) 与系统输出 y(t) 估计经验传递函数 H(jω) = S_yu(f) / S_uu(f)。"""
    u = np.asarray(u_in, dtype=np.float64)
    y = np.asarray(y_out, dtype=np.float64)
    n = min(u.size, y.size)
    if n < 32 or fs_hz <= 0.0:
        empty = np.zeros(0, dtype=np.float64)
        return EmpiricalBodeResult(empty, empty, empty, empty, None, 0.0, 0.0, 0.0)

    u = u[:n]
    y = y[:n]
    if nperseg is None:
        # 选取适中窗长以兼顾低频分辨率与方差抑制（至少覆盖 3~5 段 50% 重叠）
        seg = min(n, max(64, 1 << int(np.floor(np.log2(max(64, n // 2))))))
    else:
        seg = max(32, min(n, int(nperseg)))
    noverlap = seg // 2

    suu = np.real(_welch_csd(u, u, seg, noverlap))
    syy = np.real(_welch_csd(y, y, seg, noverlap))
    syu = _welch_csd(y, u, seg, noverlap)
    freqs = np.fft.rfftfreq(seg, d=1.0 / fs_hz)

    nyquist = 0.48 * fs_hz
    hi = nyquist if f_max_hz is None else min(nyquist, float(f_max_hz))
    lo = max(1e-3, float(f_min_hz))

    valid_u = suu > (float(np.max(suu)) * 1e-6 + 1e-15)
    mask = (freqs >= lo) & (freqs <= hi) & valid_u
    if not np.any(mask):
        empty = np.zeros(0, dtype=np.float64)
        return EmpiricalBodeResult(empty, empty, empty, empty, None, 0.0, 0.0, 0.0)

    f_sel = freqs[mask]
    h_sel = syu[mask] / np.maximum(suu[mask], 1e-18)
    mag = np.abs(h_sel)
    mag_db = 20.0 * np.log10(np.maximum(mag, 1e-6))
    phase_rad = np.unwrap(np.angle(h_sel))
    phase_deg = np.rad2deg(phase_rad)
    coh = (np.abs(syu[mask]) ** 2) / np.maximum(suu[mask] * syy[mask], 1e-18)
    coh = np.clip(np.real(coh), 0.0, 1.0)

    # 低频基准增益取前 3 个高相干频点中位数（典型闭环系统接近 0 dB）
    base_n = min(3, mag_db.size)
    dc_gain_db = float(np.median(mag_db[:base_n]))

    # 谐振峰值 Mr 及对应频率
    pk_idx = int(np.argmax(mag_db))
    peak_db = float(mag_db[pk_idx])
    peak_freq_hz = float(f_sel[pk_idx])

    # -3 dB 带宽：增益首次跌破 (dc_gain_db - 3.0) 的线性插值频率
    thresh = dc_gain_db - 3.0
    bw_hz: float | None = None
    below = np.nonzero(mag_db <= thresh)[0]
    if below.size > 0:
        i1 = int(below[0])
        if i1 == 0:
            bw_hz = float(f_sel[0])
        else:
            i0 = i1 - 1
            y0, y1 = float(mag_db[i0]), float(mag_db[i1])
            if abs(y1 - y0) > 1e-9:
                frac = (thresh - y0) / (y1 - y0)
                bw_hz = float(f_sel[i0] + frac * (f_sel[i1] - f_sel[i0]))
            else:
                bw_hz = float(f_sel[i1])

    return EmpiricalBodeResult(
        freqs_hz=f_sel,
        mag_db=mag_db,
        phase_deg=phase_deg,
        coherence=coh,
        bandwidth_3db_hz=bw_hz,
        peak_db=peak_db,
        peak_freq_hz=peak_freq_hz,
        dc_gain_db=dc_gain_db,
    )
