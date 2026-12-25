"""独立调试验收报告生成器（自包含 HTML + 内联 SVG 图表）与 WG_FOC 固件 C 配置头文件导出器。"""

from __future__ import annotations

import html
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from wg_foc_studio import __version__
from wg_foc_studio.plugins import MacroRunReport
from wg_foc_studio.protocol import (
    KPCD_REGISTERS,
    BlackboxCapture,
    TelemetrySnapshot,
    crc16_modbus,
    decode_kpcd_status_flags,
    format_foc_fault_summary,
    format_reg_physical,
)
from wg_foc_studio.transport import LinkStats


def export_foc_config_c_header(
    params: Mapping[str, float | int],
    *,
    ctrl_path: str = "CASCADE_PID",
    device_info: str = "",
) -> str:
    """将调参台整定好的三环增益、规划器与保护参数导出为可直接粘贴进 WG_FOC 固件的 C 头文件片段。"""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    iq_kp = float(params.get("pid_iq_kp", 0.5))
    iq_ki = float(params.get("pid_iq_ki", 50.0))
    id_kp = float(params.get("pid_id_kp", 0.5))
    id_ki = float(params.get("pid_id_ki", 50.0))
    spd_kp = float(params.get("pid_speed_kp", 0.12))
    spd_ki = float(params.get("pid_speed_ki", 1.5))
    pos_kp = float(params.get("pid_pos_kp", 12.0))
    pos_ki = float(params.get("pid_pos_ki", 0.0))
    max_cur = float(params.get("max_cur_a", 10.0))
    tp_vel = float(params.get("tp_vel_rad_s", 31.42))
    tp_acc = float(params.get("tp_acc_rad_s2", 125.66))
    tp_dec = float(params.get("tp_dec_rad_s2", 125.66))
    vbus_min = float(params.get("vbus_min_v", 10.0))
    vbus_max = float(params.get("vbus_max_v", 54.0))
    temp_max = float(params.get("temp_max_c", 85.0))
    notch_f0 = float(params.get("notch_f0_hz", 120.0))
    notch_bw = float(params.get("notch_bw_hz", 25.0))

    return (
        f"/*\n"
        f" * wg_foc_tuned_params.h - 由 WG_FOC Studio v{__version__} 自动导出\n"
        f" * 导出时间: {stamp}\n"
        f" * 控制路径: {ctrl_path}\n"
        f" * 来源设备: {device_info or 'Offline / Simulation'}\n"
        f" */\n\n"
        f"#ifndef WG_FOC_TUNED_PARAMS_H\n"
        f"#define WG_FOC_TUNED_PARAMS_H\n\n"
        f"/* 电流环 PI 增益 (V/A, V/(A*s)) */\n"
        f"#define WG_TUNED_IQ_KP           ({iq_kp:.6f}f)\n"
        f"#define WG_TUNED_IQ_KI           ({iq_ki:.4f}f)\n"
        f"#define WG_TUNED_ID_KP           ({id_kp:.6f}f)\n"
        f"#define WG_TUNED_ID_KI           ({id_ki:.4f}f)\n\n"
        f"/* 速度/位置外环增益（按所选编译路径映射至 PID / LQI / LADRC） */\n"
        f"#define WG_TUNED_SPEED_KP        ({spd_kp:.6f}f)\n"
        f"#define WG_TUNED_SPEED_KI        ({spd_ki:.6f}f)\n"
        f"#define WG_TUNED_POS_KP          ({pos_kp:.6f}f)\n"
        f"#define WG_TUNED_POS_KI          ({pos_ki:.6f}f)\n\n"
        f"/* 轨迹规划器与机械谐振陷波器 */\n"
        f"#define WG_TUNED_TP_MAX_VEL      ({tp_vel:.4f}f)   /* rad/s */\n"
        f"#define WG_TUNED_TP_MAX_ACC      ({tp_acc:.4f}f)   /* rad/s^2 */\n"
        f"#define WG_TUNED_TP_MAX_DEC      ({tp_dec:.4f}f)   /* rad/s^2 */\n"
        f"#define WG_TUNED_NOTCH_F0_HZ     ({notch_f0:.2f}f)\n"
        f"#define WG_TUNED_NOTCH_BW_HZ     ({notch_bw:.2f}f)\n\n"
        f"/* 安全保护与限幅 */\n"
        f"#define WG_TUNED_MAX_CURRENT_A   ({max_cur:.3f}f)\n"
        f"#define WG_TUNED_VBUS_MIN_V      ({vbus_min:.2f}f)\n"
        f"#define WG_TUNED_VBUS_MAX_V      ({vbus_max:.2f}f)\n"
        f"#define WG_TUNED_TEMP_MAX_C      ({temp_max:.1f}f)\n\n"
        f"#endif /* WG_FOC_TUNED_PARAMS_H */\n"
    )


def _svg_polyline(
    xs: list[float],
    ys: list[float],
    *,
    width: int = 760,
    height: int = 180,
    stroke: str = "#38BDF8",
    title: str = "",
    y_label: str = "",
    vline_x: float | None = None,
) -> str:
    """生成轻量零依赖的内联 SVG 折线图，供离线 HTML 验收报告直接渲染。"""
    if not xs or len(xs) != len(ys):
        return ""
    pad_l, pad_r, pad_t, pad_b = 52, 18, 24, 24
    pw = width - pad_l - pad_r
    ph = height - pad_t - pad_b
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    if abs(xmax - xmin) < 1e-9:
        xmax = xmin + 1.0
    if abs(ymax - ymin) < 1e-9:
        ymin -= 1.0
        ymax += 1.0

    def tx(x: float) -> float:
        return pad_l + (x - xmin) / (xmax - xmin) * pw

    def ty(y: float) -> float:
        return pad_t + (1.0 - (y - ymin) / (ymax - ymin)) * ph

    pts = " ".join(f"{tx(x):.1f},{ty(y):.1f}" for x, y in zip(xs, ys, strict=False))
    vline_svg = ""
    if vline_x is not None and xmin <= vline_x <= xmax:
        vx = tx(vline_x)
        vline_svg = (
            f'<line x1="{vx:.1f}" y1="{pad_t}" x2="{vx:.1f}" y2="{height - pad_b}" '
            f'stroke="#EF4444" stroke-width="1.8" stroke-dasharray="5,4"/>'
        )
    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" style="background:#0B1120;border:1px solid #334155;border-radius:8px;">'
        f'<text x="{pad_l}" y="16" fill="#CBD5E1" font-size="12" font-weight="700">{html.escape(title)}</text>'
        f'<text x="{pad_l - 6}" y="{pad_t + 8}" fill="#94A3B8" font-size="10" text-anchor="end">{ymax:.2f}</text>'
        f'<text x="{pad_l - 6}" y="{height - pad_b}" fill="#94A3B8" font-size="10" text-anchor="end">{ymin:.2f}</text>'
        f'<text x="12" y="{height // 2}" fill="#64748B" font-size="10" transform="rotate(-90 12,{height // 2})">{html.escape(y_label)}</text>'
        f'<line x1="{pad_l}" y1="{height - pad_b}" x2="{width - pad_r}" y2="{height - pad_b}" stroke="#334155"/>'
        f'<line x1="{pad_l}" y1="{pad_t}" x2="{pad_l}" y2="{height - pad_b}" stroke="#334155"/>'
        f"{vline_svg}"
        f'<polyline fill="none" stroke="{stroke}" stroke-width="2" points="{pts}"/>'
        f"</svg>"
    )


def build_commissioning_report_html(
    *,
    device_info: str,
    target_mac: int,
    telemetry: TelemetrySnapshot | None = None,
    link_stats: LinkStats | None = None,
    live_regs: Mapping[str, Any] | None = None,
    default_regs: Mapping[str, Any] | None = None,
    cur_scale: float = 10.0 / 32768.0,
    anticog_lut: list[int] | None = None,
    blackbox: BlackboxCapture | None = None,
    macro_reports: list[MacroRunReport] | None = None,
) -> str:
    """生成单文件自包含 WG_FOC 调试验收与硬件诊断 HTML 报告（支持浏览器直接打印/归档 PDF）。"""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    tel_html = "<p style='color:#94A3B8'>未采集实时遥测。</p>"
    if telemetry is not None:
        errs, warns = decode_kpcd_status_flags(telemetry.error_flag, telemetry.error_flag2, telemetry.warn_flag)
        flt_badge = (
            f"<span class='badge err'>故障: {html.escape('; '.join(errs))}</span>"
            if errs
            else (
                f"<span class='badge warn'>预警: {html.escape('; '.join(warns))}</span>"
                if warns
                else "<span class='badge ok'>系统正常 — 无锁存故障</span>"
            )
        )
        tel_html = (
            f"<div class='grid'>"
            f"<div class='card'><div class='t'>母线电压</div><div class='v'>{telemetry.vbus_v:.2f} V</div></div>"
            f"<div class='card'><div class='t'>相电流 Iq / Id</div><div class='v'>{telemetry.iq_a:+.2f} / {telemetry.id_a:+.2f} A</div></div>"
            f"<div class='card'><div class='t'>实时转速</div><div class='v'>{telemetry.speed_rpm:+.1f} RPM</div></div>"
            f"<div class='card'><div class='t'>多圈位置</div><div class='v'>{telemetry.pos_rev:+.4f} rev</div></div>"
            f"<div class='card'><div class='t'>绕组温度</div><div class='v'>{telemetry.temp_motor_c:.1f} °C</div></div>"
            f"<div class='card'><div class='t'>安全状态</div><div style='margin-top:6px'>{flt_badge}</div></div>"
            f"</div>"
        )

    link_html = ""
    if link_stats is not None:
        link_html = (
            f"<p class='meta'>通信链路健康：TX={link_stats.tx_frames} 帧 | RX={link_stats.rx_frames} 帧 | "
            f"平均 RTT={link_stats.avg_rtt_ms:.2f} ms | 超时={link_stats.timeout_count} | CRC 误码={link_stats.crc_errors}</p>"
        )

    # 寄存器对比表（仅当有 live_regs 时渲染）
    diff_rows: list[str] = []
    if live_regs:
        for r in KPCD_REGISTERS:
            if r.name not in live_regs:
                continue
            lv = live_regs[r.name]
            dv = default_regs.get(r.name, r.default) if default_regs else r.default
            changed = abs(float(lv) - float(dv)) > 1e-6
            if not changed and r.readonly:
                continue
            cls = " class='diff'" if changed else ""
            diff_rows.append(
                f"<tr{cls}><td>0x{r.offset:04X}</td><td><code>{html.escape(r.name)}</code></td>"
                f"<td>{html.escape(r.group)}</td>"
                f"<td>{html.escape(format_reg_physical(r, lv, cur_scale))}</td>"
                f"<td>{html.escape(format_reg_physical(r, dv, cur_scale))}</td>"
                f"<td>{'已修改' if changed else '出厂默认'}</td></tr>"
            )
    reg_section = (
        "<table><thead><tr><th>地址</th><th>寄存器</th><th>分组</th><th>当前物理值</th><th>出厂默认</th><th>状态</th></tr></thead>"
        f"<tbody>{''.join(diff_rows)}</tbody></table>"
        if diff_rows
        else "<p style='color:#94A3B8'>未附带全量寄存器快照。</p>"
    )

    cog_section = ""
    if anticog_lut:
        crc = crc16_modbus(bytes((int(v) & 0xFF) for v in anticog_lut))
        xs = [i * 360.0 / len(anticog_lut) for i in range(len(anticog_lut))]
        ys = [float(v) for v in anticog_lut]
        cog_section = (
            f"<h2>256 点齿槽转矩补偿查找表 (CRC-16 = 0x{crc:04X})</h2>"
            + _svg_polyline(xs, ys, stroke="#F59E0B", title="单圈齿槽前馈曲线 (0° ~ 360°)", y_label="i8 [-127..127]")
        )

    bb_section = ""
    if blackbox is not None and blackbox.frames:
        xs = [float(f.idx) for f in blackbox.frames]
        trig_x = float(blackbox.frames[blackbox.trigger_index].idx) if blackbox.trigger_index is not None else None
        bb_section = (
            f"<h2>64 帧故障黑匣子现场快照 ({html.escape(format_foc_fault_summary(blackbox.combined_fault_mask))})</h2>"
            + _svg_polyline(xs, [f.iq_a for f in blackbox.frames], stroke="#22C55E", title="黑匣子 q 轴电流 Iq (A) — 红虚线为故障触发帧", y_label="Iq (A)", vline_x=trig_x)
            + "<div style='height:8px'></div>"
            + _svg_polyline(xs, [f.vbus_v for f in blackbox.frames], stroke="#A855F7", title="黑匣子母线电压 Vbus (V)", y_label="Vbus (V)", vline_x=trig_x)
        )

    macro_section = ""
    if macro_reports:
        items = []
        for rep in macro_reports:
            badge = "<span class='badge ok'>PASS</span>" if rep.passed else "<span class='badge err'>FAIL</span>"
            logs_esc = html.escape("\n".join(rep.logs))
            items.append(
                f"<div class='macro'>{badge} <strong>{html.escape(rep.recipe_name)}</strong> "
                f"({rep.elapsed_s:.2f} s)<pre>{logs_esc}</pre></div>"
            )
        macro_section = "<h2>自动化闭环验收测试记录</h2>" + "".join(items)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>WG_FOC Studio 调试验收报告 — MAC 0x{target_mac:02X}</title>
<style>
  body {{ font-family: -apple-system, 'Segoe UI', 'Microsoft YaHei', sans-serif; background:#0F172A; color:#E2E8F0; margin:0; padding:24px; }}
  .wrap {{ max-width:980px; margin:0 auto; }}
  h1 {{ color:#F8FAFC; margin:0 0 6px 0; font-size:24px; }}
  h2 {{ color:#38BDF8; border-bottom:1px solid #1E293B; padding-bottom:6px; margin-top:26px; font-size:17px; }}
  .meta {{ color:#94A3B8; font-size:13px; margin:4px 0; }}
  .grid {{ display:grid; grid-template-columns:repeat(3,1fr); gap:10px; margin-top:10px; }}
  .card {{ background:#111827; border:1px solid #334155; border-radius:8px; padding:12px; }}
  .card .t {{ color:#94A3B8; font-size:12px; }}
  .card .v {{ color:#F8FAFC; font-size:19px; font-weight:700; margin-top:4px; }}
  .badge {{ display:inline-block; padding:3px 8px; border-radius:4px; font-size:12px; font-weight:700; }}
  .badge.ok {{ background:#14532D; color:#86EFAC; }}
  .badge.warn {{ background:#78350F; color:#FDE68A; }}
  .badge.err {{ background:#7F1D1D; color:#FECACA; }}
  table {{ width:100%; border-collapse:collapse; margin-top:8px; font-size:12.5px; }}
  th, td {{ border:1px solid #1E293B; padding:6px 8px; text-align:left; }}
  th {{ background:#1E293B; color:#93C5FD; }}
  tr.diff {{ background:#2A2212; color:#FDE68A; }}
  pre {{ background:#0B1120; border:1px solid #1E293B; padding:10px; border-radius:6px; font-size:12px; overflow:auto; }}
  .macro {{ margin-bottom:12px; }}
  @media print {{ body {{ background:#FFFFFF; color:#0F172A; }} .card, pre {{ background:#F8FAFC; color:#0F172A; }} }}
</style>
</head>
<body>
<div class="wrap">
  <h1>WG_FOC Studio 调试验收与诊断报告</h1>
  <p class="meta">生成时间：{stamp} | 上位机版本：v{__version__} | 目标节点 MAC：0x{target_mac:02X}</p>
  <p class="meta">驱动板标识：{html.escape(device_info or '未知设备')}</p>
  {link_html}
  <h2>实时遥测与健康状态</h2>
  {tel_html}
  {cog_section}
  {bb_section}
  {macro_section}
  <h2>KPCD 关键参数与出厂默认值对比</h2>
  {reg_section}
</div>
</body>
</html>
"""


def save_commissioning_report(path: str | Path, **kwargs: Any) -> Path:
    """生成并保存自包含 HTML 调试验收报告至目标路径。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(build_commissioning_report_html(**kwargs), encoding="utf-8")
    return p
