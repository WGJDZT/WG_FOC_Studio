"""PySide6 + pyqtgraph 无头 GUI 冒烟测试（在 QT_QPA_PLATFORM=offscreen 下完整覆盖全部 9 页签）。"""

from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from wg_foc_studio.ui.main_window import MainWindow
from wg_foc_studio.ui.theme import apply_studio_theme


def _pump_events(app: QApplication, duration_s: float = 0.08) -> None:
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def test_mainwindow_all_nine_tabs_offscreen_smoke() -> None:
    """启动主窗口并逐项驱动 9 大页签、双视角切换、调参计算、IAP 测试镜像与黑匣子捕获。"""
    app = QApplication.instance() or QApplication([])
    apply_studio_theme(app)

    win = MainWindow(auto_sim=True)
    win.show()
    try:
        _pump_events(app, 0.20)
        assert win.session.is_connected
        assert win.session.is_simulated
        assert win.tabs.count() == 9

        # 1. 遍历切换全部 9 个页签，确保渲染无异常
        for idx in range(win.tabs.count()):
            win.tabs.setCurrentIndex(idx)
            _pump_events(app, 0.03)

        # 2. 切换【现场使用者精简 (5 页)】与【开发者全功能 (9 页)】视角
        win.view_combo.setCurrentIndex(1)
        _pump_events(app, 0.03)
        assert win.tabs.count() == 5
        win.view_combo.setCurrentIndex(0)
        _pump_events(app, 0.03)
        assert win.tabs.count() == 9

        # 3. 调参台：依次测试 3 种编译路径视图 + 极零点 / LQR DARE / ADRC / 陷波 Bode
        for p_idx in range(3):
            win.tuning_tab.path_combo.setCurrentIndex(p_idx)
            _pump_events(app, 0.02)
        win.tuning_tab._calc_curr_pi()
        assert "极零点" in win.tuning_tab.lbl_calc_out.text()
        win.tuning_tab._calc_lqr()
        assert "K_pos=" in win.tuning_tab.lbl_calc_out.text()
        win.tuning_tab._calc_adrc()
        assert "adrc_b0_ms" in win.tuning_tab.lbl_calc_out.text()
        win.tuning_tab._update_notch_plot()

        # 4. 寄存器表刷新、出厂默认值 Diff & 搜索过滤
        win.regmap_tab.read_all_registers()
        win.regmap_tab.read_defaults_and_diff()
        win.regmap_tab.search_edit.setText("pid")
        _pump_events(app, 0.03)
        assert win.regmap_tab.table.rowCount() > 0

        # 5. CAN MIT 关节虚拟使能 + 闭环指令
        win.can_mit_tab._send_special("enable")
        win.can_mit_tab._on_tick()
        assert len(win.can_mit_tab.lbl_hex.text()) > 10
        win.can_mit_tab._send_special("disable")

        # 6. IAP 生成 4 KB 测试固件并完整执行 擦除 -> 烧录 -> CRC16 校验
        win.iap_tab._gen_test_fw()
        win.iap_tab.run_flash_sequence()
        _pump_events(app, 0.05)
        assert win.iap_tab.progress.value() == 100

        # 7. 模拟注入 DRV8323RS 预驱故障 (bit11) -> 验证 64 帧黑匣子自动捕获并渲染到黑匣子页签
        _pump_events(app, 0.25)
        win.dashboard_tab._inject_sim_fault(1 << 11, "DRV8323RS 预驱故障")
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and win.blackbox_tab.table.rowCount() < 64:
            _pump_events(app, 0.04)
        assert win.blackbox_tab.table.rowCount() == 64

        # 8. 全局急停并断开连接
        win.session.emergency_stop()
        _pump_events(app, 0.05)
    finally:
        win.close()
        _pump_events(app, 0.05)
        assert not win.session.is_connected
