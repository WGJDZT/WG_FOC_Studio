"""机器人关节 CAN 8 字节 MIT 协议传输会话（支持 python-can 实机总线与内置虚拟关节仿真）。"""

from __future__ import annotations

import math
import time
from typing import Any

from wg_foc_studio.protocol import (
    CAN_MIT_CMD_DISABLE,
    CAN_MIT_CMD_ENABLE,
    CAN_MIT_CMD_SET_ZERO,
    CanMitCommand,
    CanMitConfig,
    CanMitFeedback,
    pack_mit_command,
    pack_mit_feedback,
    unpack_mit_command,
    unpack_mit_feedback,
)


class CanMitSession:
    """统一封装真实 CAN 适配器（SocketCAN / PCAN / GS-USB）与离线虚拟 MIT 关节模拟器。"""

    def __init__(self, cfg: CanMitConfig | None = None) -> None:
        self.cfg = cfg or CanMitConfig()
        self._bus: Any = None
        self._sim_mode = True
        self._sim_enabled = False
        self._sim_pos = 0.0
        self._sim_vel = 0.0
        self._sim_torque = 0.0
        self._sim_temp = 32.0
        self._sim_last_t = time.monotonic()

    @property
    def is_connected(self) -> bool:
        return self._sim_mode or (self._bus is not None)

    @property
    def is_simulated(self) -> bool:
        return self._sim_mode

    def connect_virtual(self) -> None:
        self.disconnect()
        self._sim_mode = True
        self._sim_last_t = time.monotonic()

    def connect_can(self, interface: str, channel: str, bitrate: int = 1000000) -> None:
        import can

        self.disconnect()
        self._bus = can.Bus(interface=interface, channel=channel, bitrate=bitrate)
        self._sim_mode = False

    def disconnect(self) -> None:
        if self._bus is not None:
            try:
                self._bus.shutdown()
            finally:
                self._bus = None

    def send_enable(self) -> CanMitFeedback | None:
        return self.exchange_raw(CAN_MIT_CMD_ENABLE)

    def send_disable(self) -> CanMitFeedback | None:
        return self.exchange_raw(CAN_MIT_CMD_DISABLE)

    def send_set_zero(self) -> CanMitFeedback | None:
        return self.exchange_raw(CAN_MIT_CMD_SET_ZERO)

    def send_command(self, cmd: CanMitCommand) -> tuple[bytes, CanMitFeedback | None]:
        raw = pack_mit_command(self.cfg, cmd)
        fb = self.exchange_raw(raw)
        return raw, fb

    def exchange_raw(self, payload: bytes, timeout_s: float = 0.05) -> CanMitFeedback | None:
        if self._sim_mode:
            return self._sim_handle_frame(payload)

        import can

        if self._bus is None:
            raise OSError("CAN 总线未连接")
        msg = can.Message(arbitration_id=self.cfg.motor_id, data=payload, is_extended_id=False)
        self._bus.send(msg)
        rx = self._bus.recv(timeout=timeout_s)
        if rx is None or len(rx.data) != 8:
            return None
        return unpack_mit_feedback(self.cfg, bytes(rx.data))

    def _sim_handle_frame(self, payload: bytes) -> CanMitFeedback:
        now = time.monotonic()
        dt = max(0.001, min(0.05, now - self._sim_last_t))
        self._sim_last_t = now

        ftype, cmd = unpack_mit_command(self.cfg, payload)
        if ftype == "enable":
            self._sim_enabled = True
        elif ftype == "disable":
            self._sim_enabled = False
            self._sim_torque = 0.0
        elif ftype == "set_zero":
            self._sim_pos = 0.0
        elif ftype == "control" and cmd is not None and self._sim_enabled:
            # 模拟 MIT 关节二阶动力学：tau = Kp*(p_ref - p) + Kd*(v_ref - v) + tau_ff
            tau = (
                cmd.kp_nm_rad * (cmd.pos_rad - self._sim_pos)
                + cmd.kd_nm_s_rad * (cmd.vel_rad_s - self._sim_vel)
                + cmd.torque_ff_nm
            )
            tau = max(self.cfg.t_min, min(self.cfg.t_max, tau))
            j_inertia = 0.008
            b_damping = 0.02
            # 分小步积分防高刚度发散
            sub_steps = 8
            h = dt / sub_steps
            for _ in range(sub_steps):
                t_sub = (
                    cmd.kp_nm_rad * (cmd.pos_rad - self._sim_pos)
                    + cmd.kd_nm_s_rad * (cmd.vel_rad_s - self._sim_vel)
                    + cmd.torque_ff_nm
                )
                t_sub = max(self.cfg.t_min, min(self.cfg.t_max, t_sub))
                acc = (t_sub - b_damping * self._sim_vel - 0.04 * math.sin(7.0 * self._sim_pos)) / j_inertia
                self._sim_vel += acc * h
                self._sim_pos += self._sim_vel * h
            self._sim_torque = tau
            self._sim_temp = min(85.0, 32.0 + 0.8 * abs(tau))
        else:
            # 失能自由滑行阻尼
            self._sim_vel *= math.exp(-3.0 * dt)
            self._sim_pos += self._sim_vel * dt
            self._sim_torque = 0.0

        fb_raw = pack_mit_feedback(
            self.cfg, self._sim_pos, self._sim_vel, self._sim_torque, self._sim_temp, 0
        )
        return unpack_mit_feedback(self.cfg, fb_raw)
