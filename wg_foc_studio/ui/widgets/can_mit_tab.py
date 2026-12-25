"""机器人关节 CAN 8 字节 MIT 运控协议调试台（支持实时 8B 位图可视化、正弦激励与反馈曲线）。"""

from __future__ import annotations

import math
import time
from collections import deque

import pyqtgraph as pg
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from wg_foc_studio.protocol import CanMitCommand, CanMitConfig, pack_mit_command
from wg_foc_studio.transport import CanMitSession
from wg_foc_studio.ui.theme import style_plot_widget


class CanMitTab(QWidget):
    """独立 CAN 8B MIT 关节运控面板（无缝兼容内置虚拟关节仿真与真实 python-can 适配器）。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.can_session = CanMitSession(CanMitConfig())
        self._t0 = time.monotonic()
        self._t_buf: deque[float] = deque(maxlen=400)
        self._pos_buf: deque[float] = deque(maxlen=400)
        self._vel_buf: deque[float] = deque(maxlen=400)
        self._trq_buf: deque[float] = deque(maxlen=400)

        self._build_ui()
        self._timer = QTimer(self)
        self._timer.setInterval(40)  # 25 Hz 实时闭环下发与回采
        self._timer.timeout.connect(self._on_tick)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        # ---- 顶部 CAN 连接栏 ----
        top = QHBoxLayout()
        top.addWidget(QLabel("CAN 后端:"))
        self.iface_combo = QComboBox()
        self.iface_combo.addItem("内置虚拟 MIT 关节仿真 (离线演示)", "virtual")
        self.iface_combo.addItem("Linux SocketCAN (can0)", "socketcan")
        self.iface_combo.addItem("PEAK PCAN (PCAN_USBBUS1)", "pcan")
        self.iface_combo.addItem("GS-USB / CandleLight", "gs_usb")
        top.addWidget(self.iface_combo)

        self.chan_edit = QLineEdit("can0")
        self.chan_edit.setMaximumWidth(120)
        top.addWidget(self.chan_edit)

        top.addWidget(QLabel("节点 ID:"))
        self.id_spin = QSpinBox()
        self.id_spin.setRange(1, 127)
        self.id_spin.setValue(1)
        top.addWidget(self.id_spin)

        btn_conn = QPushButton("连接 CAN")
        btn_conn.setObjectName("primaryBtn")
        btn_conn.clicked.connect(self._connect_can)
        top.addWidget(btn_conn)

        btn_en = QPushButton("使能 (0xFC)")
        btn_en.setObjectName("successBtn")
        btn_en.clicked.connect(lambda: self._send_special("enable"))
        btn_dis = QPushButton("失能 (0xFD)")
        btn_dis.setObjectName("warnBtn")
        btn_dis.clicked.connect(lambda: self._send_special("disable"))
        btn_zero = QPushButton("设零位 (0xFE)")
        btn_zero.clicked.connect(lambda: self._send_special("set_zero"))
        top.addWidget(btn_en)
        top.addWidget(btn_dis)
        top.addWidget(btn_zero)
        top.addStretch(1)
        root.addLayout(top)

        # ---- 主体：左侧 5 参数滑块/指令 + 右侧实时反馈波形 ----
        body = QHBoxLayout()

        left = QGroupBox("MIT 8 字节阻抗指令组包 (pos[16] | vel[12] | kp[12] | kd[12] | tau_ff[12])")
        fl = QFormLayout(left)
        self.sp_pos = self._dspin(-12.5, 12.5, 0.0, 3)
        self.sp_vel = self._dspin(-30.0, 30.0, 0.0, 3)
        self.sp_kp = self._dspin(0.0, 500.0, 25.0, 2)
        self.sp_kd = self._dspin(0.0, 5.0, 0.6, 3)
        self.sp_tau = self._dspin(-18.0, 18.0, 0.0, 3)
        for sp in (self.sp_pos, self.sp_vel, self.sp_kp, self.sp_kd, self.sp_tau):
            sp.valueChanged.connect(self._refresh_hex_preview)

        fl.addRow("目标位置 pos (rad):", self.sp_pos)
        fl.addRow("目标速度 vel (rad/s):", self.sp_vel)
        fl.addRow("刚度 Kp (N·m/rad):", self.sp_kp)
        fl.addRow("阻尼 Kd (N·m·s/rad):", self.sp_kd)
        fl.addRow("前馈力矩 τ_ff (N·m):", self.sp_tau)

        self.chk_sine = QCheckBox("启用正弦往复轨迹激励 (±1.5 rad, 0.5 Hz)")
        fl.addRow(self.chk_sine)

        self.chk_stream = QCheckBox("25 Hz 周期持续下发并采回反馈")
        self.chk_stream.toggled.connect(self._toggle_stream)
        fl.addRow(self.chk_stream)

        btn_once = QPushButton("单次发送当前 8 字节控制帧")
        btn_once.setObjectName("primaryBtn")
        btn_once.clicked.connect(self._on_tick)
        fl.addRow(btn_once)

        self.lbl_hex = QLabel("TX 8B: --")
        self.lbl_hex.setStyleSheet(
            "background-color: #0B1120; border: 1px solid #334155; padding: 6px; font-family: monospace; color: #38BDF8;"
        )
        fl.addRow(self.lbl_hex)

        self.lbl_fb = QLabel("RX 反馈: 等待通信...")
        self.lbl_fb.setWordWrap(True)
        self.lbl_fb.setStyleSheet("color: #BBF7D0; font-weight: 600;")
        fl.addRow(self.lbl_fb)
        body.addWidget(left, 4)

        self.plot = pg.PlotWidget()
        style_plot_widget(self.plot, title="MIT 关节实时反馈曲线（位置 rad / 速度 rad/s / 力矩 N·m）")
        leg = self.plot.addLegend(offset=(10, 8))
        leg.setBrush(pg.mkBrush(10, 17, 32, 185))
        leg.setPen(pg.mkPen("#1F3252"))
        self.c_pos = self.plot.plot([], [], pen=pg.mkPen("#00E5FF", width=2.0), name="位置 (rad)")
        self.c_vel = self.plot.plot([], [], pen=pg.mkPen("#10F5A0", width=2.0), name="速度 (rad/s)")
        self.c_trq = self.plot.plot([], [], pen=pg.mkPen("#FFB020", width=2.0), name="力矩 (N·m)")
        body.addWidget(self.plot, 6)

        root.addLayout(body, 1)
        self._refresh_hex_preview()

    @staticmethod
    def _dspin(lo: float, hi: float, val: float, dec: int) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(dec)
        sp.setValue(val)
        return sp

    def _current_cmd(self) -> CanMitCommand:
        pos = self.sp_pos.value()
        vel = self.sp_vel.value()
        if self.chk_sine.isChecked():
            t = time.monotonic() - self._t0
            w = 2.0 * math.pi * 0.5
            pos = 1.5 * math.sin(w * t)
            vel = 1.5 * w * math.cos(w * t)
        return CanMitCommand(
            pos_rad=pos,
            vel_rad_s=vel,
            kp_nm_rad=self.sp_kp.value(),
            kd_nm_s_rad=self.sp_kd.value(),
            torque_ff_nm=self.sp_tau.value(),
        )

    def _refresh_hex_preview(self) -> None:
        raw = pack_mit_command(self.can_session.cfg, self._current_cmd())
        self.lbl_hex.setText(f"TX 8B: {raw.hex(' ').upper()}")

    def _connect_can(self) -> None:
        self.can_session.cfg.motor_id = self.id_spin.value()
        mode = self.iface_combo.currentData()
        try:
            if mode == "virtual":
                self.can_session.connect_virtual()
                self.lbl_fb.setText("已连接虚拟 MIT 关节仿真器（请点击【使能 (0xFC)】后开启下发）")
            else:
                self.can_session.connect_can(str(mode), self.chan_edit.text().strip())
                self.lbl_fb.setText(f"已连接 CAN 总线 {mode}:{self.chan_edit.text().strip()}")
        except Exception as exc:
            self.lbl_fb.setText(f"❌ CAN 连接失败: {exc}")

    def _send_special(self, kind: str) -> None:
        try:
            fb = (
                self.can_session.send_enable()
                if kind == "enable"
                else self.can_session.send_disable()
                if kind == "disable"
                else self.can_session.send_set_zero()
            )
            if fb is not None:
                self.lbl_fb.setText(
                    f"[{kind.upper()}] ID={fb.motor_id} | Pos={fb.pos_rad:+.3f} rad | Vel={fb.vel_rad_s:+.2f} | "
                    f"τ={fb.torque_nm:+.2f} N·m | T_mos={fb.temp_mos_c:.0f}°C | Fault=0x{fb.fault_low:02X}"
                )
        except Exception as exc:
            self.lbl_fb.setText(f"❌ 发送失败: {exc}")

    def _toggle_stream(self, checked: bool) -> None:
        if checked:
            self._timer.start()
        else:
            self._timer.stop()

    def _on_tick(self) -> None:
        cmd = self._current_cmd()
        try:
            raw, fb = self.can_session.send_command(cmd)
            self.lbl_hex.setText(f"TX 8B: {raw.hex(' ').upper()}")
            if fb is not None:
                t = time.monotonic() - self._t0
                self._t_buf.append(t)
                self._pos_buf.append(fb.pos_rad)
                self._vel_buf.append(fb.vel_rad_s)
                self._trq_buf.append(fb.torque_nm)
                ts = list(self._t_buf)
                self.c_pos.setData(ts, list(self._pos_buf))
                self.c_vel.setData(ts, list(self._vel_buf))
                self.c_trq.setData(ts, list(self._trq_buf))
                self.lbl_fb.setText(
                    f"ID={fb.motor_id} | Pos={fb.pos_rad:+.3f} rad | Vel={fb.vel_rad_s:+.2f} rad/s | "
                    f"τ={fb.torque_nm:+.2f} N·m | MOS={fb.temp_mos_c:.0f}°C"
                )
        except Exception as exc:
            self.lbl_fb.setText(f"❌ MIT 发送异常: {exc}")
            self._timer.stop()
            self.chk_stream.setChecked(False)
