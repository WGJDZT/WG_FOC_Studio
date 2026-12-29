"""WG Dual FOC R5 6 通道 DC 电流/母线斜率拟合器与 L0→L4 回板安全验收清单（零 Qt 依赖）。

数学模型与初筛规则严格对齐 `WG_FOC/hardware/WG-Dual-R5/05_WG_FOC/fit_slopes.py`：
  - 6 路相电流采样（A_U, A_V, A_W, B_U, B_V, B_W）：标称 50 mV/A（G=10, R=5 mΩ），
    普通最小二乘（OLS）拟合斜率须落在 [45.0, 55.0] mV/A、零偏截距码落在 [1800, 2296]、
    正负对称偏差 ≤ 2.0 mV/A、最大线性残差 ≤ 0.8 mV；
  - 母线分压采样（VDC，147k/10k 标称 15.7）：过原点 OLS 拟合分压比须落在 [15.2, 16.2]、
    非零截距 ≤ 3.0 mV、最大线性残差 ≤ 2.0 mV；
  - 拟合通过后直接导出可粘贴至固件启动代码的 `bsp_wg_r5_slopes_t` C 代码片段。
"""

from __future__ import annotations

import csv
import io
import math
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

R5_SLOPE_CHANNELS: tuple[str, ...] = ("A_U", "A_V", "A_W", "B_U", "B_V", "B_W", "VDC")
R5_SLOPE_CSV_HEADER: tuple[str, ...] = (
    "board_id",
    "channel",
    "point",
    "reference_A_or_V",
    "vref_V",
    "adc_mean",
    "adc_sigma",
    "samples",
)


@dataclass(frozen=True)
class R5ChannelFit:
    """单个 R5 模拟通道的 OLS 标定拟合结果。"""

    channel: str
    samples: int
    slope_mv_per_unit: float
    amp_per_count: float
    intercept_mv: float
    r2: float
    residual_max_mv: float
    rmse_mv: float


@dataclass(frozen=True)
class R5SlopeFitReport:
    """整板 R5 6 通道电流斜率 + 母线分压比标定报告。"""

    board_id: str
    vref_mean_v: float
    bus_ratio: float
    mv_per_amp: tuple[tuple[float, float, float], tuple[float, float, float]]
    channels: dict[str, R5ChannelFit]

    def to_c_snippet(self, symbol: str = "r5_slopes") -> str:
        """生成可直接嵌入 R5 固件 `wg_dual_r5_app_apply_slopes()` 的 C99 结构体代码。"""
        a_u, a_v, a_w = self.mv_per_amp[0]
        b_u, b_v, b_w = self.mv_per_amp[1]
        return (
            f"/* WG Dual FOC R5 实板标定斜率 ({self.board_id}, Vref={self.vref_mean_v:.4f} V) */\n"
            f"static const bsp_wg_r5_slopes_t {symbol} = {{\n"
            f"\t.mv_per_amp = {{\n"
            f"\t\t{{{a_u:.4f}f, {a_v:.4f}f, {a_w:.4f}f}}, /* Axis A: U, V, W (mV/A) */\n"
            f"\t\t{{{b_u:.4f}f, {b_v:.4f}f, {b_w:.4f}f}}, /* Axis B: U, V, W (mV/A) */\n"
            f"\t}},\n"
            f"\t.bus_ratio = {self.bus_ratio:.4f}f,\n"
            f"}};\n"
            f"/* 在 wg_dual_r5_app_init() 之后、首次采样前调用： */\n"
            f"(void)wg_dual_r5_app_apply_slopes(&g_r5_app, &{symbol});\n"
        )

    def format_summary_zh(self) -> str:
        """格式化紧凑可读的中文拟合验收报告。"""
        lines = [
            f"✅ 实板 {self.board_id} 全部 7 通道通过 R5 标定门禁 | Vref均值={self.vref_mean_v:.4f} V | 母线分压比={self.bus_ratio:.4f}",
            "通道   | 斜率(mV/单位) | 系数(A/cnt) |   R²     | 最大残差(mV) | RMSE(mV)",
            "-------+---------------+-------------+----------+--------------+---------",
        ]
        for ch in R5_SLOPE_CHANNELS:
            c = self.channels[ch]
            unit_str = f"{c.amp_per_count:.6f}" if ch != "VDC" else "   (Vbus)"
            lines.append(
                f"{ch:<6s} | {c.slope_mv_per_unit:13.4f} | {unit_str:>11s} | {c.r2:8.6f} | "
                f"{c.residual_max_mv:12.4f} | {c.rmse_mv:8.4f}"
            )
        return "\n".join(lines)


@dataclass(frozen=True)
class R5BringupStage:
    """WG Dual FOC R5 回板 L0→L4 渐进式安全调试阶段说明。"""

    code: str
    title: str
    gate: str
    actions: str


R5_BRINGUP_STAGES: tuple[R5BringupStage, ...] = (
    R5BringupStage(
        code="L0",
        title="L0 断电冷测与线序核查",
        gate="母线/3.3V/5V/12V 对地无短路，J7/J8 编码器供电与相线无虚焊",
        actions="万用表测 J6 母线及 U/V/W 相间阻抗，确认 R5 选焊 50 mV/A 与 CDCTL01A/USB-C 链路跳线。",
    ),
    R5BringupStage(
        code="L1",
        title="L1 限流低压上电与联锁体检",
        gate="稳压源 24V/0.2A 限流无过流；0x10 能力=0x0500 且 0x13 DIAG 正常",
        actions="上电核验 EN=0/ARM=0/INHx=0，用 Studio 或 wg-foc-cli 扫描 0x01/0x02 并确认 bus_ok & ntc_ok。",
    ),
    R5BringupStage(
        code="L2",
        title="L2 1024 帧静态零偏 & 6 通道 DC 斜率标定",
        gate="三相零偏均值 [1800, 2296]、sigma ≤ 4、pp ≤ 32；7 通道拟合残差达标",
        actions="执行 0x11 零偏校准，采集 ±0.9A 6 通道与 12~24V 母线点导入左侧拟合器并粘贴斜率代码。",
    ),
    R5BringupStage(
        code="L3",
        title="L3 低能量守护 (2.5A) 单轴一键有感参数辨识",
        gate="轴 A/B 分别完成 0x11 FULL_MOTOR_ID，极对数/Rs/Ls/ψf/J 全部落盘 Flash",
        actions="空载保持 peak_guard=2.5A，先轴 A 后轴 B 点击一键有感全套参数辨识并核对铭牌与重启回读。",
    ),
    R5BringupStage(
        code="L4",
        title="L4 0x14 SYNC 双轴单边沿 ARM 齐发与带载验收",
        gate="双轴零偏就绪后 0xFF 广播齐发零故障，黑匣子与 CAN2 ES0003 验证通过",
        actions="在仪表盘双轴 SYNC 控制台先低速反向联调，确认温升与 ISR 耗时后按需提高 peak_guard 带载。",
    ),
)


def _require(ok: bool, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


def make_r5_slope_csv_template() -> str:
    """生成与 hardware/WG-Dual-R5/05_WG_FOC/fit_slopes.py 完全兼容的空白标定 CSV 模板。"""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(R5_SLOPE_CSV_HEADER)
    for ch in R5_SLOPE_CHANNELS:
        tags = ("low", "mid", "high") if ch == "VDC" else ("negative2", "negative1", "zero", "positive1", "positive2")
        for tag in tags:
            w.writerow(["R5-SN001", ch, tag, "", "3.300", "", "1.2", "1024"])
    return buf.getvalue()


def make_r5_synthetic_slope_csv(board_id: str = "R5-DEMO-01") -> str:
    """生成一份符合 R5 硬件物理规格的合成 7 通道标定 CSV（用于离线演示与单元测试）。"""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(R5_SLOPE_CSV_HEADER)
    for idx, ch in enumerate(R5_SLOPE_CHANNELS):
        pts = (12.0, 17.5, 23.5) if ch == "VDC" else (-0.9, -0.45, 0.0, 0.45, 0.9)
        tags = ("low", "mid", "high") if ch == "VDC" else ("negative2", "negative1", "zero", "positive1", "positive2")
        for tag, x in zip(tags, pts, strict=True):
            if ch == "VDC":
                y_v = x / 15.68
            else:
                slope_v = 0.0492 + 0.00035 * idx
                y_v = 1.65 + 0.0012 * (idx - 2) + x * slope_v
            adc_mean = y_v * 4096.0 / 3.3
            w.writerow([board_id, ch, tag, f"{x:.4f}", "3.3000", f"{adc_mean:.3f}", "1.1", "1024"])
    return buf.getvalue()


def fit_r5_slopes_rows(rows: Iterable[Sequence[str]]) -> R5SlopeFitReport:
    """对 CSV 数据行（不含表头）执行 R5 6 通道电流 + 母线分压 OLS 拟合与严格门禁校验。"""
    curves: dict[str, list[tuple[float, float, float]]] = {ch: [] for ch in R5_SLOPE_CHANNELS}
    board_ids: set[str] = set()
    vrefs: list[float] = []

    for row_idx, raw_row in enumerate(rows, start=2):
        row = [cell.strip() for cell in raw_row]
        if not any(row):
            continue
        _require(len(row) == len(R5_SLOPE_CSV_HEADER), f"第 {row_idx} 行列数错误（应为 {len(R5_SLOPE_CSV_HEADER)} 列）")
        bid, ch, tag = row[0], row[1], row[2]
        _require(bool(bid) and bool(tag) and ch in curves, f"第 {row_idx} 行缺样板号、标定点名或通道名无效 ({ch})")
        board_ids.add(bid)
        try:
            x, vref, adc_mean, adc_sigma, n_samp = (float(v) for v in row[3:])
        except ValueError:
            raise ValueError(f"第 {row_idx} 行存在非数字或空值") from None

        _require(
            all(math.isfinite(k) for k in (x, vref, adc_mean, adc_sigma, n_samp)),
            f"第 {row_idx} 行包含 NaN/Inf 非有限数",
        )
        _require(
            n_samp.is_integer() and 256 <= n_samp <= 1_000_000 and 0.0 <= adc_sigma <= 4.0 and 3.15 <= vref <= 3.45,
            f"第 {row_idx} 行样本数/噪声/VREF 超出初筛范围",
        )
        if ch == "VDC":
            _require(12.0 <= x <= 24.0 and 850.0 <= adc_mean <= 2100.0, f"第 {row_idx} 行母线电压标定点超限")
        else:
            _require(abs(x) <= 1.0 and 1700.0 <= adc_mean <= 2400.0, f"第 {row_idx} 行偏离 ±1A 低电流标定范围")
        vrefs.append(vref)
        curves[ch].append((x, adc_mean, vref))

    _require(len(board_ids) == 1, "每份标定文件仅允许包含同一块实板编号 (board_id)")
    _require(max(vrefs) - min(vrefs) <= 0.0050001, "VREF 漂移超过 5 mV，请复查基准电压测量")

    vref_mean = statistics.mean(vrefs)
    fitted: dict[str, R5ChannelFit] = {}
    bus_ratio = 15.7

    for ch in R5_SLOPE_CHANNELS:
        pts = sorted(curves[ch], key=lambda item: item[0])
        is_bus = ch == "VDC"
        _require(len(pts) >= (3 if is_bus else 5), f"{ch} 有效标定点不足")
        xs = [p[0] for p in pts]
        ys = [p[1] * p[2] * 1000.0 / 4096.0 for p in pts]
        min_dx = 2.0 if is_bus else 0.15
        _require(all(b - a >= min_dx - 1e-8 for a, b in zip(xs, xs[1:], strict=False)), f"{ch} 参考点间距过密或重复")
        _require(all(b > a for a, b in zip(ys, ys[1:], strict=False)), f"{ch} 符号、相序或单调性错误")

        if is_bus:
            _require(max(xs) - min(xs) >= 6.0, f"{ch} 标定电压跨度不足 6 V")
        else:
            _require(
                min(xs) <= -0.65
                and max(xs) >= 0.65
                and sum(1 for t in xs if t < -0.01) >= 2
                and sum(1 for t in xs if t > 0.01) >= 2
                and min(abs(t) for t in xs) <= 0.005,
                f"{ch} 缺正负双方向点、零点或 ±0.65A 量程不足",
            )

        xm = statistics.mean(xs)
        ym = statistics.mean(ys)
        sxx = sum((a - xm) ** 2 for a in xs)
        slope = sum((a - xm) * (b - ym) for a, b in zip(xs, ys, strict=True)) / sxx
        intercept = ym - slope * xm

        if is_bus:
            _require(abs(intercept) <= 3.0, f"{ch} 非零截距异常 ({intercept:.2f} mV)，请核对参考表与接线")
            slope = sum(a * b for a, b in zip(xs, ys, strict=True)) / sum(a * a for a in xs)
            bus_ratio = 1000.0 / slope
            _require(15.2 <= bus_ratio <= 16.2, f"{ch} 分压比 {bus_ratio:.3f} 超出 [15.2, 16.2] 范围")
            resids = [b - slope * a for a, b in zip(xs, ys, strict=True)]
            amp_per_count = 0.0
        else:
            _require(45.0 <= slope <= 55.0, f"{ch} 灵敏度 {slope:.3f} mV/A 超出 [45, 55] 门禁")
            zero_code = intercept * 4096.0 / (vref_mean * 1000.0)
            _require(1800.0 <= zero_code <= 2296.0, f"{ch} 零偏截距码 {zero_code:.1f} 偏离 [1800, 2296]")
            resids = [b - slope * a - intercept for a, b in zip(xs, ys, strict=True)]
            side_slopes: list[float] = []
            for sign in (-1.0, 1.0):
                q_x, q_y = max(((a * sign, b) for a, b in zip(xs, ys, strict=True)), key=lambda t: t[0])
                side_slopes.append((q_y - intercept) * sign / q_x)
            _require(abs(side_slopes[0] - side_slopes[1]) <= 2.0, f"{ch} 正负两端斜率对称偏差 > 2.0 mV/A")
            amp_per_count = (vref_mean * 1000.0 / 4096.0) / slope

        worst = max(abs(r) for r in resids)
        _require(worst <= (2.0 if is_bus else 0.8), f"{ch} 最大线性残差 {worst:.3f} mV 超限")
        ss_tot = sum((b - ym) ** 2 for b in ys)
        ss_res = sum(r * r for r in resids)
        r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-12 else 1.0
        rmse = math.sqrt(statistics.mean(r * r for r in resids))
        fitted[ch] = R5ChannelFit(
            channel=ch,
            samples=len(xs),
            slope_mv_per_unit=slope,
            amp_per_count=amp_per_count,
            intercept_mv=intercept,
            r2=r2,
            residual_max_mv=worst,
            rmse_mv=rmse,
        )

    slopes_a = (
        fitted["A_U"].slope_mv_per_unit,
        fitted["A_V"].slope_mv_per_unit,
        fitted["A_W"].slope_mv_per_unit,
    )
    slopes_b = (
        fitted["B_U"].slope_mv_per_unit,
        fitted["B_V"].slope_mv_per_unit,
        fitted["B_W"].slope_mv_per_unit,
    )
    return R5SlopeFitReport(
        board_id=next(iter(board_ids)),
        vref_mean_v=vref_mean,
        bus_ratio=bus_ratio,
        mv_per_amp=(slopes_a, slopes_b),
        channels=fitted,
    )


def fit_r5_slopes_csv(csv_text: str) -> R5SlopeFitReport:
    """解析完整 R5 标定 CSV 文本（含 UTF-8 BOM 兼容与表头校验）并返回拟合报告。"""
    cleaned = csv_text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(cleaned))
    header = next(reader, None)
    _require(
        header is not None and tuple(c.strip() for c in header) == R5_SLOPE_CSV_HEADER,
        f"CSV 表头不匹配，期望: {','.join(R5_SLOPE_CSV_HEADER)}",
    )
    return fit_r5_slopes_rows(reader)
