"""PySide6 + pyqtgraph 无头 GUI 全链路冒烟测试（覆盖 9 大页签、跨页联动、非阻塞 IAP 与持久化）。"""

from __future__ import annotations

import os
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from wg_foc_studio.ui.main_window import MainWindow
from wg_foc_studio.ui.theme import apply_studio_theme


def _pump_events(app: QApplication, duration_s: float = 0.08) -> None:
    deadline = time.monotonic() + duration_s
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def test_mainwindow_all_nine_tabs_offscreen_smoke(tmp_path: Path) -> None:
    """启动主窗口并全覆盖 9 页签、信号激励、DRV8323 解码、FFT→陷波联动、非阻塞 IAP、黑匣子历史与配置落盘。"""
    app = QApplication.instance() or QApplication([])
    apply_studio_theme(app)

    cfg_path = tmp_path / "settings.json"
    macros_dir = tmp_path / "macros"

    win = MainWindow(auto_sim=True, settings_path=cfg_path, macros_dir=macros_dir)
    win.show()
    try:
        _pump_events(app, 0.25)
        assert win.session.is_connected
        assert win.session.is_simulated
        assert win.tabs.count() == 9

        # 1. 遍历切换全部 9 个页签，确保渲染无异常
        for idx in range(win.tabs.count()):
            win.tabs.setCurrentIndex(idx)
            _pump_events(app, 0.02)

        # 2. 切换【使用者 (5 页)】与【开发者 (9 页)】视角 + 总线节点扫描（无弹窗模式）
        win.view_combo.setCurrentIndex(1)
        _pump_events(app, 0.02)
        assert win.tabs.count() == 5
        win.view_combo.setCurrentIndex(0)
        _pump_events(app, 0.02)
        assert win.tabs.count() == 9
        scanned = win._on_scan_bus(show_dialog=False)
        assert len(scanned) == 1

        # 3. 仪表盘：DRV8323RS 位级解码 + 实时信号发生器启动与急停联动中止
        win.dashboard_tab.decode_drv8323_inputs()
        assert "DRV8323RS" in win.dashboard_tab.fault_detail.toPlainText()
        win.dashboard_tab.btn_sig_run.setChecked(True)
        _pump_events(app, 0.12)
        assert win.dashboard_tab._sig_timer.isActive()
        win.session.emergency_stop()
        _pump_events(app, 0.05)
        assert not win.dashboard_tab._sig_timer.isActive()

        # 4. 示波器：运行 FFT -> 验证“一键填入陷波器”自动跳转至调参台并填充 f0
        win.dashboard_tab.mode_combo.setCurrentIndex(3)
        win.dashboard_tab._apply_mode()
        win.dashboard_tab.target_spin.setValue(14.0)
        win.dashboard_tab._send_target()
        _pump_events(app, 0.30)
        win.scope_tab.run_fft_analysis()
        if win.scope_tab.btn_apply_notch.isEnabled():
            win.scope_tab._emit_apply_notch()
            _pump_events(app, 0.03)
            assert win.tabs.currentWidget() is win.tuning_tab
            assert win.tuning_tab.calc_tabs.currentIndex() == 1

        # 5. 调参台：验证自动发现能力、3 种编译路径视图、陷波直写固件与 WG-CDNP 高级补偿下发
        assert win.session.capability is not None
        assert win.session.capability.schema_matches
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
        assert win.tuning_tab.write_notch0_to_device()
        assert win.tuning_tab.write_wg_advanced()
        assert win.tuning_tab.read_wg_advanced()

        # 6. 六步自校准：一键顺序执行全部六步引导 + 0x12 BLOB 拉取/写回 256 点齿槽表
        win.calib_tab.run_all_steps()
        assert all(b.text() == "已完成" for b in win.calib_tab._step_badges)
        assert win.calib_tab.pull_anticog_blob()
        assert win.calib_tab.push_anticog_blob()

        # 7. 寄存器表刷新、出厂默认值 Diff & 搜索过滤（含 WG-CDNP 130+ 寄存器）
        win.regmap_tab.read_all_registers()
        win.regmap_tab.read_defaults_and_diff()
        win.regmap_tab.search_edit.setText("wg_notch")
        _pump_events(app, 0.03)
        assert win.regmap_tab.table.rowCount() >= 6
        win.regmap_tab.search_edit.setText("pid")
        _pump_events(app, 0.03)
        assert win.regmap_tab.table.rowCount() > 0

        # 8. CAN MIT 关节虚拟使能 + 闭环指令
        win.can_mit_tab._send_special("enable")
        win.can_mit_tab._on_tick()
        assert len(win.can_mit_tab.lbl_hex.text()) > 10
        win.can_mit_tab._send_special("disable")

        # 9. 非阻塞后台 IAP 烧录 4 KB 测试镜像 -> 等待后台线程完成并确认 100% 通过
        win.iap_tab._gen_test_fw()
        win.iap_tab.run_flash_sequence()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and win.iap_tab.is_flashing:
            _pump_events(app, 0.03)
        assert not win.iap_tab.is_flashing
        assert win.iap_tab.progress.value() == 100
        assert "升级校验通过" in win.iap_tab.log.toPlainText()

        # 10. 协议抓包器 & 0x09 调试终端 & 自定义宏保存
        win.inspector_tab._on_debug_text("FOC_DBG: current loop ready")
        assert "FOC_DBG" in win.inspector_tab.debug_console.toPlainText()
        win.inspector_tab._save_current_macro()
        assert any(macros_dir.glob("*.json"))

        # 11. 模拟注入 DRV8323RS 预驱故障 (bit11) -> 验证 64 帧黑匣子自动捕获 + 单总线 0x12 BLOB 拉取 + REARM_BB
        _pump_events(app, 0.25)
        win.dashboard_tab._inject_sim_fault(1 << 11, "DRV8323RS 预驱故障")
        deadline = time.monotonic() + 1.8
        while time.monotonic() < deadline and win.blackbox_tab.table.rowCount() < 64:
            _pump_events(app, 0.04)
        assert win.blackbox_tab.table.rowCount() == 64
        assert win.blackbox_tab.history_count >= 1
        assert win.blackbox_tab.pull_from_device_blob()
        assert win.blackbox_tab.rearm_device_blackbox()
        win.blackbox_tab.table.selectRow(10)
        _pump_events(app, 0.02)
        assert win.blackbox_tab._inspect_lines[0].isVisible()

        # 12. 确认状态栏收到后台链路健康度更新 (RTT / 轮询 / VOFA+)
        deadline = time.monotonic() + 0.8
        while time.monotonic() < deadline and "RTT:" not in win.lbl_link_health.text():
            _pump_events(app, 0.04)
        assert "RTT:" in win.lbl_link_health.text()

        # 13. 示波器专业分析：边沿触发单次捕获 + dq 矢量圆 + 闭环扫频实测 Bode
        win.dashboard_tab._on_clear_fault()
        win.scope_tab.analyzer_tabs.setCurrentIndex(1)
        win.scope_tab._refresh_xy_plots()
        assert "|Is|=" in win.scope_tab.lbl_xy_info.text()

        # 先主动速度闭环制动至低速 (< 1.5 rad/s)，确保后续上升沿严格穿过 4.0 rad/s 触发阈值
        win.dashboard_tab.mode_combo.setCurrentIndex(3)
        win.dashboard_tab._apply_mode()
        win.dashboard_tab.target_spin.setValue(0.0)
        win.dashboard_tab._send_target()
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and abs(win.scope_tab._bode_last_speed) > 1.5:
            _pump_events(app, 0.02)

        win.scope_tab.trig_mode_combo.setCurrentIndex(1)
        win.scope_tab.trig_level_spin.setValue(4.0)
        win.scope_tab.arm_trigger()
        _pump_events(app, 0.05)
        win.dashboard_tab.target_spin.setValue(12.0)
        win.dashboard_tab._send_target()
        deadline = time.monotonic() + 1.8
        while time.monotonic() < deadline and not win.scope_tab._paused:
            _pump_events(app, 0.03)
        assert win.scope_tab._paused
        win.scope_tab.trig_mode_combo.setCurrentIndex(0)
        win.scope_tab.btn_pause.setChecked(False)

        win.scope_tab.start_closed_loop_bode_sweep(duration_s=1.0)
        deadline = time.monotonic() + 2.2
        while time.monotonic() < deadline and win.scope_tab._bode_active:
            _pump_events(app, 0.02)
        assert "实测完成" in win.scope_tab.lbl_bode_result.text()
        assert win.scope_tab.bode_mag_curve.xData is not None
        assert len(win.scope_tab.bode_mag_curve.xData) >= 5

        # 14. 调参台 C 头文件文本生成 + 主窗口一键导出 HTML 调试验收报告
        assert "#define WG_TUNED_IQ_KP" in win.tuning_tab.build_c_header_text()
        report_file = tmp_path / "gui_report.html"
        saved_rep = win.export_commissioning_report(report_file)
        assert saved_rep is not None and report_file.is_file()
        assert "<svg" in report_file.read_text(encoding="utf-8")

        # 15. 切换至【虚拟 3 轴 RS-485】模式并验证自动发现 3 节点与切轴自动识别控制路径 (0x01/0x02/0x03)
        win._toggle_connect()  # 断开单轴
        win.conn_mode_combo.setCurrentIndex(1)  # 虚拟 3 轴 RS-485
        win._toggle_connect()
        _pump_events(app, 0.15)
        assert len(win._discovered_nodes) == 3
        assert win.tuning_tab.path_combo.currentData() == "CASCADE_PID"
        win._select_bus_node(0x02)
        assert win.mac_spin.value() == 0x02
        assert "0x02" in win.lbl_conn_badge.text()
        assert win.tuning_tab.path_combo.currentData() == "HYBRID_LQR"
        win._select_bus_node(0x03)
        assert win.tuning_tab.path_combo.currentData() == "ADRC"

        # 16. 切换至【虚拟 WG Dual R5 双轴】模式：验证双轴扫描、R5 联锁诊断无 DRV8323 误报、一键参数辨识与切轴传感器识别
        win._toggle_connect()  # 断开 3 轴总线
        r5_idx = win.conn_mode_combo.findData("sim_r5")
        assert r5_idx >= 0
        win.conn_mode_combo.setCurrentIndex(r5_idx)
        win._toggle_connect()
        win.tabs.setCurrentWidget(win.dashboard_tab)
        _pump_events(app, 0.25)
        assert len(win._discovered_nodes) == 2
        assert win.session.capability is not None and win.session.capability.is_wg_dual_r5
        assert win.session.capability.elec_sensor_type == 0  # Axis A: SPI Encoder
        assert win.dashboard_tab.lbl_r5_interlock.isVisible()
        assert not win.dashboard_tab.drv_bit_matrix.isVisible()
        assert win.dashboard_tab.dual_sync_box.isVisible()
        # 触发双轴 0x14 SYNC 预装 + 0xFF 广播齐发，验证两轴同时置位 RUNNING 并可一键双轴急停
        assert win.dashboard_tab.execute_dual_sync(mode_code=3, target_a=16.0, target_b=-16.0)
        assert win.session.client is not None
        assert win.session.client.query_diag(mac=0x01).drv8323_reg1 == 0x000F
        assert win.session.client.query_diag(mac=0x02).drv8323_reg1 == 0x000F
        win.dashboard_tab.stop_dual_sync()
        assert win.session.client.query_diag(mac=0x01).drv8323_reg1 == 0x000D
        assert win.session.client.query_diag(mac=0x02).drv8323_reg1 == 0x000D
        # 触发一次 R5 状态字解码，确认健康态 (0x0000, 0x000D) 显示 R5 联锁正常且无 DRV8323 误报
        win.dashboard_tab.decode_drv8323_inputs()
        assert "WG Dual FOC R5" in win.dashboard_tab.fault_detail.toPlainText()
        assert "DRV8323RS" not in win.dashboard_tab.fault_detail.toPlainText()
        # 一键有感全套参数辨识 (0x11 FULL_MOTOR_ID=9) + 电机铭牌回读 + 6 通道斜率拟合 + L0→L4 清单
        assert win.calib_tab.run_full_motor_id()
        assert win.calib_tab.r5_id_progress.value() == 100
        assert "0.5000 Ω" in win.calib_tab.lbl_motor_datasheet.text()
        assert win.calib_tab.right_subtabs.currentIndex() == 1
        win.calib_tab._run_r5_slope_demo()
        assert "bsp_wg_r5_slopes_t" in win.calib_tab.r5_slope_out.toPlainText()
        assert win.calib_tab.btn_slope_copy_c.isEnabled()
        for cb in win.calib_tab.r5_checklist_boxes:
            cb.setChecked(True)
        assert "5 / 5" in win.calib_tab.lbl_r5_check_progress.text()
        # 切换至轴 B (MAC 0x02) 验证自动刷新为 ABZ 正交编码器 (sensor_type=2)
        win._select_bus_node(0x02)
        _pump_events(app, 0.08)
        assert win.session.capability is not None and win.session.capability.elec_sensor_type == 2

        win.toggle_theme()
        _pump_events(app, 0.02)
        win.toggle_theme()
        _pump_events(app, 0.02)
    finally:
        win.close()
        _pump_events(app, 0.05)
        assert not win.session.is_connected
        assert cfg_path.is_file()
