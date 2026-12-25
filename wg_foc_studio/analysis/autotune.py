"""多路径离线参数计算与自整定预览引擎（精确对齐 WG_FOC 电流环、LQR DARE、ADRC 与二阶陷波公式）。"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class CurrentPiResult:
    """极零点对消法电流环 PI 增益。"""

    kp_d: float
    ki_d: float
    kp_q: float
    ki_q: float
    bandwidth_hz: float


@dataclass(frozen=True)
class LqrPosResult:
    """三态位置 LQI (HYBRID_LQR) 最优反馈增益（直接映射至 KPCD pid_pos_kp/ki 与 lqr 参数）。"""

    k_pos: float
    k_vel: float
    k_int: float
    k_acc_ff: float
    converged: bool


@dataclass(frozen=True)
class LqrSpeedResult:
    """二态速度 LQI (HYBRID_LQR) 最优反馈增益。"""

    k_vel: float
    k_int: float
    converged: bool


@dataclass(frozen=True)
class AdrcSpeedResult:
    """一阶速度 LADRC 参数换算结果（映射至 KPCD pid_speed_kp=wc_hz, pid_speed_ki=wo_hz 与 adrc_b0_ms）。"""

    wc_hz: float
    wo_hz: float
    b0_ms: float
    b0_si: float


def calc_current_pi_pole_zero(
    rs_ohm: float, ld_h: float, lq_h: float, bandwidth_hz: float
) -> CurrentPiResult:
    """按极零点对消法计算 d/q 轴电流环 PI 增益（与 WG_FOC foc_current_loop_auto_tune 一致）。"""
    wc = 2.0 * math.pi * max(1.0, bandwidth_hz)
    return CurrentPiResult(
        kp_d=ld_h * wc,
        ki_d=rs_ohm * wc,
        kp_q=lq_h * wc,
        ki_q=rs_ohm * wc,
        bandwidth_hz=bandwidth_hz,
    )


def _solve_dare_scalar_u(
    a_mat: np.ndarray,
    b_vec: np.ndarray,
    q_mat: np.ndarray,
    r_val: float,
    max_iter: int = 80,
    tol: float = 1e-12,
) -> tuple[np.ndarray, bool]:
    """保结构加倍法 (SDA) 求解标量输入离散代数黎卡提方程（与 WG_FOC/control/lqr.c 唯一稳定解完全一致）。

    相较逐拍 Riccati 迭代，SDA 具有二次收敛速度（约 12~18 步达双精度极限），
    即便在 1 kHz~20 kHz 高频采样、弱积分权重工况下也能毫秒内稳定收敛。
    """
    n = a_mat.shape[0]
    eye = np.eye(n, dtype=np.float64)
    ak = a_mat.astype(np.float64, copy=True)
    gk = np.outer(b_vec, b_vec) / max(r_val, 1e-15)
    hk = q_mat.astype(np.float64, copy=True)
    converged = False

    for _ in range(max_iter):
        try:
            m_inv = np.linalg.solve(eye + gk @ hk, eye)
        except np.linalg.LinAlgError:
            break
        a_next = ak @ m_inv @ ak
        g_next = gk + ak @ m_inv @ gk @ ak.T
        h_next = hk + ak.T @ hk @ m_inv @ ak
        g_next = 0.5 * (g_next + g_next.T)
        h_next = 0.5 * (h_next + h_next.T)
        if not (np.all(np.isfinite(h_next)) and np.all(np.isfinite(a_next))):
            break
        max_diff = float(np.max(np.abs(h_next - hk)))
        max_h = float(np.max(np.abs(h_next)))
        ak, gk, hk = a_next, g_next, h_next
        if max_diff <= tol * (1.0 + max_h):
            converged = True
            break

    # 单步标准 Riccati 精修以消除微小舍入误差
    p_mat = hk
    denom = float(r_val + b_vec.T @ p_mat @ b_vec)
    k_gain = (b_vec.T @ p_mat @ a_mat) / max(denom, 1e-15)
    return k_gain, converged


def _zoh_kernels(j: float, b: float, ts: float) -> tuple[float, float, float, float]:
    """精确零阶保持离散化积分核 (phi, psi1, psi2, psi3)，弱阻尼区自动切三阶泰勒展开。"""
    a = max(0.0, b) / j
    at = a * ts
    if at > 1e-4:
        phi = math.exp(-at)
        psi1 = (1.0 - phi) / a
        psi2 = (ts - psi1) / a
        psi3 = (0.5 * ts * ts - psi2) / a
    else:
        phi = 1.0 - at + 0.5 * at * at - (at**3) / 6.0
        psi1 = ts * (1.0 - 0.5 * at + (at * at) / 6.0)
        psi2 = (ts * ts) * (0.5 - at / 6.0 + (at * at) / 24.0)
        psi3 = (ts**3) * (1.0 / 6.0 - at / 24.0 + (at * at) / 120.0)
    return phi, psi1, psi2, psi3


def design_lqr_speed(
    inertia_j: float,
    damping_b: float,
    kt: float,
    ts_s: float = 0.001,
    q_vel: float = 10.0,
    q_int: float = 200.0,
    r_iq: float = 1.0,
) -> LqrSpeedResult:
    """计算二态速度 LQI 离散最优反馈增益 (k_vel, k_int)。"""
    j = max(1e-8, inertia_j)
    k_t = max(1e-6, kt)
    phi, psi1, psi2, _ = _zoh_kernels(j, damping_b, ts_s)
    a_mat = np.array([[phi, 0.0], [psi1, 1.0]], dtype=np.float64)
    b_vec = np.array([(k_t / j) * psi1, (k_t / j) * psi2], dtype=np.float64)
    q_mat = np.diag([max(1e-6, q_vel), max(1e-6, q_int)])
    k_gain, ok = _solve_dare_scalar_u(a_mat, b_vec, q_mat, max(1e-6, r_iq))
    return LqrSpeedResult(k_vel=float(k_gain[0]), k_int=float(k_gain[1]), converged=ok)


def design_lqr_pos(
    inertia_j: float,
    damping_b: float,
    kt: float,
    ts_s: float = 0.001,
    q_pos: float = 80.0,
    q_vel: float = 1.0,
    q_int: float = 40.0,
    r_iq: float = 1.0,
) -> LqrPosResult:
    """计算三态位置 LQI 离散最优反馈增益 (k_pos, k_vel, k_int, k_acc_ff)。"""
    j = max(1e-8, inertia_j)
    k_t = max(1e-6, kt)
    phi, psi1, psi2, psi3 = _zoh_kernels(j, damping_b, ts_s)
    a_mat = np.array(
        [
            [1.0, psi1, 0.0],
            [0.0, phi, 0.0],
            [ts_s, psi2, 1.0],
        ],
        dtype=np.float64,
    )
    b_vec = np.array([(k_t / j) * psi2, (k_t / j) * psi1, (k_t / j) * psi3], dtype=np.float64)
    q_mat = np.diag([max(1e-6, q_pos), max(1e-6, q_vel), max(1e-6, q_int)])
    k_gain, ok = _solve_dare_scalar_u(a_mat, b_vec, q_mat, max(1e-6, r_iq))
    return LqrPosResult(
        k_pos=float(k_gain[0]),
        k_vel=float(k_gain[1]),
        k_int=float(k_gain[2]),
        k_acc_ff=j / k_t,
        converged=ok,
    )


def calc_adrc_params(
    inertia_j: float, kt: float, wc_hz: float = 20.0, wo_ratio: float = 4.0
) -> AdrcSpeedResult:
    """根据实测惯量 J 与转矩常数 Kt 推导一阶速度 LADRC 的缩放增益 b0_ms 与观测器带宽 wo。"""
    j = max(1e-8, inertia_j)
    b0_si = kt / j
    b0_ms = b0_si * 1e-3
    wo_hz = max(wc_hz * 2.0, wc_hz * wo_ratio)
    return AdrcSpeedResult(wc_hz=wc_hz, wo_hz=wo_hz, b0_ms=b0_ms, b0_si=b0_si)


def calc_notch_bode(
    center_hz: float, bandwidth_hz: float, fs_hz: float = 1000.0, n_pts: int = 256
) -> tuple[np.ndarray, np.ndarray]:
    """计算二阶机械谐振陷波器的幅频响应曲线（用于调参台直观预览陷波深度与宽度）。"""
    f0 = max(1.0, min(0.48 * fs_hz, center_hz))
    bw = max(0.5, bandwidth_hz)
    w0 = 2.0 * math.pi * f0 / fs_hz
    alpha = math.sin(w0) * math.sinh(math.log(2.0) / 2.0 * (bw / f0) * w0 / max(math.sin(w0), 1e-6))
    a0 = 1.0 + alpha
    b0 = 1.0 / a0
    b1 = (-2.0 * math.cos(w0)) / a0
    b2 = 1.0 / a0
    a1 = (-2.0 * math.cos(w0)) / a0
    a2 = (1.0 - alpha) / a0

    freqs = np.linspace(1.0, 0.49 * fs_hz, n_pts)
    w = 2.0 * math.pi * freqs / fs_hz
    z1 = np.exp(-1j * w)
    z2 = np.exp(-2j * w)
    h = (b0 + b1 * z1 + b2 * z2) / (1.0 + a1 * z1 + a2 * z2)
    mag_db = 20.0 * np.log10(np.maximum(np.abs(h), 1e-6))
    return freqs, mag_db
