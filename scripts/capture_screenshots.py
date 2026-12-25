"""自动离屏渲染 WG_FOC Studio 核心 7 大功能界面高清截图至 docs/images/（供 README 展示）。

用法：
    QT_QPA_PLATFORM=offscreen python scripts/capture_screenshots.py
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from wg_foc_studio.ui.main_window import MainWindow
from wg_foc_studio.ui.theme import apply_studio_theme

ROOT = Path(__file__).resolve().parents[1]
IMG_DIR = ROOT / "docs" / "images"


def _pump(app: QApplication, duration_s: float = 0.15) -> None:
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.015)


def capture_all(out_dir: Path = IMG_DIR) -> list[Path]:
    """在内置 3 轴虚拟 RS-485 仿真环境下依次渲染并保存 7 张代表性实机画面。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []

    app = QApplication.instance() or QApplication([])
    apply_studio_theme(app)

    with tempfile.TemporaryDirectory() as td:
        win = MainWindow(
            auto_sim=False,
            settings_path=Path(td) / "settings.json",
            macros_dir=Path(td) / "macros",
        )
        # 选择【虚拟 3 轴 RS-485】模式并连接（自动扫描出 0x01 / 0x02 / 0x03 节点）
        win.conn_mode_combo.setCurrentIndex(1)
        win._toggle_connect()
        win.show()
        _pump(app, 0.55)

        # 1. 总控仪表盘：先阶跃变速积攒 Sparkline 实时走势与矢量罗盘动态，再展示 DRV8323RS 位级芯片灯阵
        win.dashboard_tab.mode_combo.setCurrentIndex(3)
        win.dashboard_tab._apply_mode()
        win.dashboard_tab.target_spin.setValue(8.0)
        win.dashboard_tab._send_target()
        _pump(app, 0.35)
        win.dashboard_tab.target_spin.setValue(18.0)
        win.dashboard_tab._send_target()
        win.dashboard_tab.decode_drv8323_inputs()
        _pump(app, 0.55)
        win.tabs.setCurrentIndex(0)
        _pump(app, 0.08)
        p1 = out_dir / "01_dashboard.png"
        win.grab().save(str(p1), "PNG", 9)
        saved.append(p1)

        # 2. 示波器：在速度闭环稳态下执行一键闭环 Chirp 扫频实测 Bode（高相干度与精准 -3 dB 带宽）
        win.tabs.setCurrentIndex(1)
        win.scope_tab.start_closed_loop_bode_sweep(duration_s=1.8)
        deadline = time.monotonic() + 3.2
        while time.monotonic() < deadline and win.scope_tab._bode_active:
            _pump(app, 0.03)
        _pump(app, 0.10)
        p2 = out_dir / "02_scope_bode.png"
        win.grab().save(str(p2), "PNG", 9)
        saved.append(p2)

        # 3. 示波器：给一个短暂温和的转矩电流脉冲，让 dq 空间矢量圆呈现清晰绿色矢量射线与轨迹，且主波不飙飞
        win.scope_tab.analyzer_tabs.setCurrentIndex(1)
        win.dashboard_tab.mode_combo.setCurrentIndex(2)
        win.dashboard_tab._apply_mode()
        win.dashboard_tab.target_spin.setValue(2.6)
        win.dashboard_tab._send_target()
        _pump(app, 0.12)
        win.scope_tab._refresh_xy_plots()
        _pump(app, 0.06)
        p3 = out_dir / "03_scope_dq_hall.png"
        win.grab().save(str(p3), "PNG", 9)
        saved.append(p3)
        win.dashboard_tab.mode_combo.setCurrentIndex(3)
        win.dashboard_tab._apply_mode()
        win.dashboard_tab.target_spin.setValue(18.0)
        win.dashboard_tab._send_target()

        # 4. 多路径调参台：HYBRID_LQR 路径 + 双精度 SDA DARE 最优增益求解与理论闭环阶跃预览
        win.tabs.setCurrentIndex(2)
        win.tuning_tab._calc_lqr()
        win.tuning_tab._update_notch_plot()
        _pump(app, 0.10)
        p4 = out_dir / "04_tuning_lqr.png"
        win.grab().save(str(p4), "PNG", 9)
        saved.append(p4)

        # 5. 六步自校准 & 补偿：全 6 步完成徽章 + 256 点齿槽曲线 + 线性霍尔三色进度条与极值回读
        win.tabs.setCurrentIndex(3)
        win.calib_tab.run_all_steps()
        win.calib_tab._set_hall_cali(0)
        _pump(app, 0.15)
        p5 = out_dir / "05_calib_anticog.png"
        win.grab().save(str(p5), "PNG", 9)
        saved.append(p5)

        # 6. 协议抓包 & 自动化宏：先执行一次健康巡检宏并产生真实 TX/RX 抓包记录
        win.tabs.setCurrentIndex(8)
        win.inspector_tab.macro_combo.setCurrentIndex(2)
        win.inspector_tab._start_macro()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not win.inspector_tab.btn_run_macro.isEnabled():
            _pump(app, 0.03)
        _pump(app, 0.12)
        p7 = out_dir / "07_inspector_macro.png"
        win.grab().save(str(p7), "PNG", 9)
        saved.append(p7)

        # 7. 故障黑匣子 (64 帧)：高速运行中注入 DRV8323RS 预驱故障，捕获 64 帧并联动青色定位游标
        win.dashboard_tab.mode_combo.setCurrentIndex(3)
        win.dashboard_tab._apply_mode()
        win.dashboard_tab.target_spin.setValue(18.0)
        win.dashboard_tab._send_target()
        _pump(app, 0.40)
        win.dashboard_tab._inject_sim_fault(1 << 11, "DRV8323RS 预驱故障")
        deadline = time.monotonic() + 2.2
        while time.monotonic() < deadline and win.blackbox_tab.table.rowCount() < 64:
            _pump(app, 0.04)
        win.tabs.setCurrentIndex(4)
        win.blackbox_tab.table.selectRow(24)
        _pump(app, 0.10)
        p6 = out_dir / "06_blackbox_64f.png"
        win.grab().save(str(p6), "PNG", 9)
        saved.append(p6)

        win.close()
        _pump(app, 0.05)

    return sorted(saved)


if __name__ == "__main__":
    files = capture_all()
    for f in files:
        print(f"Saved: {f.relative_to(ROOT)} ({f.stat().st_size / 1024:.1f} KB)")
