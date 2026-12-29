"""信号分析与控制器自整定引擎导出。"""

from .autotune import (
    AdrcSpeedResult,
    CurrentPiResult,
    LqrPosResult,
    LqrSpeedResult,
    calc_adrc_params,
    calc_current_pi_pole_zero,
    calc_notch_bode,
    design_lqr_pos,
    design_lqr_speed,
)
from .bode import EmpiricalBodeResult, compute_empirical_bode
from .dsp import SpectrumResult, StepMetrics, analyze_step_response, compute_fft_spectrum
from .r5_calibration import (
    R5_BRINGUP_STAGES,
    R5_SLOPE_CHANNELS,
    R5_SLOPE_CSV_HEADER,
    R5BringupStage,
    R5ChannelFit,
    R5SlopeFitReport,
    fit_r5_slopes_csv,
    fit_r5_slopes_rows,
    make_r5_slope_csv_template,
    make_r5_synthetic_slope_csv,
)
from .siggen import SIGNAL_WAVEFORMS, SignalGenConfig, eval_signal_sample

__all__ = [
    "AdrcSpeedResult",
    "CurrentPiResult",
    "EmpiricalBodeResult",
    "LqrPosResult",
    "LqrSpeedResult",
    "R5_BRINGUP_STAGES",
    "R5_SLOPE_CHANNELS",
    "R5_SLOPE_CSV_HEADER",
    "R5BringupStage",
    "R5ChannelFit",
    "R5SlopeFitReport",
    "SIGNAL_WAVEFORMS",
    "SignalGenConfig",
    "SpectrumResult",
    "StepMetrics",
    "analyze_step_response",
    "calc_adrc_params",
    "calc_current_pi_pole_zero",
    "calc_notch_bode",
    "compute_empirical_bode",
    "compute_fft_spectrum",
    "design_lqr_pos",
    "design_lqr_speed",
    "eval_signal_sample",
    "fit_r5_slopes_csv",
    "fit_r5_slopes_rows",
    "make_r5_slope_csv_template",
    "make_r5_synthetic_slope_csv",
]
