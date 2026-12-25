"""高保真虚拟 CDFOC v4.3.1 + PMSM 仿真驱动后端。

完整复现 WG_FOC 固件外部行为，让用户在无硬件上电时即可体验全部上位机功能：
1. 完整实现 KPCD Rev4.4 端口 0x01（信息/条件查找）、0x05（全寄存器读写与读出厂默认值）、
   0x06（qxchg 快速通道）、0x08（256 KB 虚拟 IAP Flash 擦写读与流式 CRC16）；
2. 后台 200 Hz 连续物理仿真（7 极对 PMSM 动力学、电流/速度/位置/S-T 规划/阻抗模式、
   256 点齿槽纹波与开启 anticog 后的纹波抑制、6 次电谐波脉动、线性霍尔三相正弦 ADC）；
3. 配套独立虚拟 PB10 DBG_TX 流后端：实时推送 VOFA+ JustFloat 4 通道高速波形，并在触发
   故障注入时自动录制并吐出与固件 `foc_app_dump_blackbox()` 完全一致的 64 帧 `BB,...` CSV！
"""

from __future__ import annotations

import math
import queue
import struct
import threading
import time
from collections import deque

from wg_foc_studio.protocol import (
    BB_CSV_HEADER,
    COUNTS_TO_RAD,
    DEFAULT_CUR_SCALE,
    KPCD_IAP_CMD_CAL_CRC,
    KPCD_IAP_CMD_ERASE,
    KPCD_IAP_CMD_READ,
    KPCD_IAP_CMD_WRITE,
    KPCD_IAP_CMD_WRITE_NR,
    KPCD_MAC_BROADCAST,
    KPCD_MAC_SLAVE_DEFAULT,
    KPCD_PORT_IAP,
    KPCD_PORT_INFO,
    KPCD_PORT_QXCHG,
    KPCD_PORT_REG,
    KPCD_REG_CMD_READ,
    KPCD_REG_CMD_READ_DFT,
    KPCD_REG_CMD_WRITE,
    KPCD_REG_CMD_WRITE_NR,
    KPCD_REGISTERS,
    KPCD_STATE_CURRENT,
    KPCD_STATE_IDLE,
    KPCD_STATE_IMPEDANCE,
    KPCD_STATE_OPENLOOP_V,
    KPCD_STATE_POSITION,
    KPCD_STATE_SPEED,
    KPCD_STATE_TP_PROFILE,
    RAD_TO_COUNTS,
    REG_BY_NAME,
    REG_MEM_SIZE,
    TWO_PI,
    BlackboxFrame,
    KpcdFrame,
    KpcdStreamParser,
    crc16_modbus,
    pack_kpcd_frame,
    pack_vofa_justfloat,
)

from .base import AbstractByteTransport


class _QueueByteTransport(AbstractByteTransport):
    """供虚拟 DBG_TX 独立波形/黑匣子通道使用的内存队列字节流。"""

    def __init__(self, label: str = "Virtual DBG_TX (VOFA+ / Blackbox)") -> None:
        self._label = label
        self._q: queue.Queue[bytes] = queue.Queue(maxsize=256)
        self._open = False

    @property
    def name(self) -> str:
        return self._label

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    @property
    def is_open(self) -> bool:
        return self._open

    def push_rx(self, data: bytes) -> None:
        if not self._open or not data:
            return
        try:
            self._q.put_nowait(data)
        except queue.Full:
            try:
                self._q.get_nowait()
                self._q.put_nowait(data)
            except queue.Empty:
                pass

    def write(self, data: bytes) -> int:
        return len(data)

    def read(self, max_bytes: int = 2048, timeout_s: float = 0.02) -> bytes:
        del max_bytes
        if not self._open:
            return b""
        chunks: list[bytes] = []
        try:
            first = self._q.get(timeout=max(0.0, timeout_s))
            chunks.append(first)
        except queue.Empty:
            return b""
        while True:
            try:
                chunks.append(self._q.get_nowait())
            except queue.Empty:
                break
        return b"".join(chunks)


class VirtualCdfocTransport(AbstractByteTransport):
    """虚拟 CDFOC v4.3.1 (STM32G431 + DRV8323RS + TLE5014 + CDCTL01A) 完整仿真后端。"""

    def __init__(self, mac: int = KPCD_MAC_SLAVE_DEFAULT, ctrl_path: str = "CASCADE_PID") -> None:
        self._mac = mac & 0xFF
        self._baud = 1000000
        self._ctrl_path = ctrl_path
        self._info_str = (
            f"M: cdfoc_v4_sim; HW: v4.3.1; ENC: TLE5014; BUS: CDCTL01A; PATH: {ctrl_path}; SW: WG_FOC"
        )
        self._open = False
        self._lock = threading.RLock()
        self._rx_parser = KpcdStreamParser()
        self._rx_queue: queue.Queue[bytes] = queue.Queue()
        self.scope_transport = _QueueByteTransport()

        # 寄存器镜像与出厂默认镜像
        self._dft_mem = bytearray(REG_MEM_SIZE)
        for rdef in KPCD_REGISTERS:
            raw = rdef.encode(rdef.default)
            self._dft_mem[rdef.offset : rdef.offset + rdef.size] = raw
        # 默认 qxchg 映射（与 WG_FOC kpcd_regmap.c k_dft_table 一致）
        self._dft_mem[0x0064:0x0068] = bytes((0x50, 0x01, 12, 0))
        self._dft_mem[0x0074:0x0078] = bytes((0x01, 0x04, 1, 0))
        self._dft_mem[0x0078:0x007C] = bytes((0x94, 0x04, 4, 0))

        self._mem = bytearray(self._dft_mem)
        self._mem[0x000F] = self._mac
        self._port05_muted = False

        # 256 KB 虚拟 IAP Flash
        self._iap_flash = bytearray(b"\xff" * (256 * 1024))
        self.saved_flash_count = 0
        self.reboot_count = 0

        # PMSM 连续物理状态
        self.pole_pairs = 7
        self.rs = 0.24
        self.ls = 0.00022
        self.flux = 0.012
        self.kt = 1.5 * self.pole_pairs * self.flux
        self.inertia_j = 1.6e-4
        self.damping_b = 2.5e-4
        self.vbus = 24.0
        self.temp_motor = 27.5
        self.pos_rad = 0.0
        self.speed_rad_s = 0.0
        self.iq_a = 0.0
        self.id_a = 0.0
        self.ud_v = 0.0
        self.uq_v = 0.0
        self._spd_int = 0.0
        self._pos_int = 0.0
        self._tp_pos_rad = 0.0
        self._tp_vel_rad_s = 0.0
        self._fault_mask = 0
        self._sim_time = 0.0

        # 256 点模拟齿槽查找表（用于抗齿槽曲线展示）
        self.anticog_lut: list[int] = [
            int(round(90.0 * math.sin(14.0 * 2.0 * math.pi * i / 256.0) + 28.0 * math.cos(28.0 * 2.0 * math.pi * i / 256.0)))
            for i in range(256)
        ]

        # 64 帧循环黑匣子缓冲（触发故障后前 48 帧 + 后 16 帧冻结并吐出 CSV）
        self._bb_ring: deque[BlackboxFrame] = deque(maxlen=64)
        self._bb_post_countdown = 0

        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def name(self) -> str:
        return f"Virtual CDFOC v4.3.1 (MAC=0x{self._mac:02X}, {self._ctrl_path})"

    def open(self) -> None:
        if self._open:
            return
        self._open = True
        self.scope_transport.open()
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._sim_loop, name="VirtualPMSM", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._open = False
        self._stop_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None
        self.scope_transport.close()

    @property
    def is_open(self) -> bool:
        return self._open

    def set_baudrate(self, baudrate: int) -> None:
        self._baud = int(baudrate)

    def inject_fault(self, fault_bit_mask: int) -> None:
        """向虚拟驱动板注入指定 32 位故障（例如 DRV8323RS 预驱故障/过流），自动触发 64 帧黑匣子吐出！"""
        with self._lock:
            self._fault_mask |= fault_bit_mask
            self._sync_error_regs_unlocked()
            self._mem[0x0400] = KPCD_STATE_IDLE
            self._bb_post_countdown = 16

    def _sync_error_regs_unlocked(self) -> None:
        ef = 0
        m = self._fault_mask
        if m & (1 << 0):
            ef |= 1 << 0
        if m & (1 << 12):
            ef |= 1 << 1
        if m & (1 << 3):
            ef |= 1 << 2
        if m & (1 << 2):
            ef |= 1 << 3
        if m & ((1 << 6) | (1 << 13)):
            ef |= 1 << 4
        if m & (1 << 11):
            ef |= 1 << 6
        if m & ((1 << 4) | (1 << 5)):
            ef |= 1 << 7
        self._mem[0x0401] = ef

    def _dump_blackbox_to_scope_unlocked(self) -> None:
        lines = [BB_CSV_HEADER + "\r\n"]
        for i, f in enumerate(self._bb_ring):
            lines.append(
                f"BB,{i},{f.id_a:.2f},{f.iq_a:.2f},{f.ud_v:.2f},{f.uq_v:.2f},"
                f"{f.vbus_v:.2f},{f.elec_angle_rad:.2f},{f.mech_speed_rad_s:.2f},"
                f"0x{f.fault_flags:08X}\r\n"
            )
        self.scope_transport.push_rx("".join(lines).encode("ascii"))

    # ==================== 物理仿真主循环（200 Hz） ====================

    def _sim_loop(self) -> None:
        dt = 0.005
        next_t = time.monotonic()
        while not self._stop_evt.is_set():
            with self._lock:
                self._step_physics_unlocked(dt)
            next_t += dt
            sleep_s = next_t - time.monotonic()
            if sleep_s > 0:
                time.sleep(sleep_s)
            else:
                next_t = time.monotonic()

    def _step_physics_unlocked(self, dt: float) -> None:
        self._sim_time += dt
        state = self._mem[0x0400]
        cur_scale = struct.unpack("<f", self._mem[0x00A4:0x00A8])[0] or DEFAULT_CUR_SCALE
        cur_min = struct.unpack("<h", self._mem[0x01EC:0x01EE])[0] * cur_scale
        cur_max = struct.unpack("<h", self._mem[0x01EE:0x01F0])[0] * cur_scale
        if cur_min >= cur_max:
            cur_min, cur_max = -10.0, 10.0

        pos_kp = struct.unpack("<f", self._mem[0x01B0:0x01B4])[0]
        pos_ki = struct.unpack("<f", self._mem[0x01B4:0x01B8])[0]
        spd_kp = struct.unpack("<f", self._mem[0x01E0:0x01E4])[0]
        spd_ki = struct.unpack("<f", self._mem[0x01E4:0x01E8])[0]
        anticog_en = self._mem[0x00E0] != 0

        iq_ref = 0.0
        id_ref = 0.0
        tp_state = -1

        if self._fault_mask != 0 or state == KPCD_STATE_IDLE:
            iq_ref = 0.0
            self._spd_int = 0.0
            self._pos_int = 0.0
            self._tp_pos_rad = self.pos_rad
            self._tp_vel_rad_s = 0.0
        elif state == KPCD_STATE_OPENLOOP_V:
            vq_raw = struct.unpack("<h", self._mem[0x044C:0x044E])[0]
            vd_raw = struct.unpack("<h", self._mem[0x044E:0x0450])[0]
            uq_cmd = (vq_raw / 32768.0) * self.vbus
            ud_cmd = (vd_raw / 32768.0) * self.vbus
            elec_spd = self.speed_rad_s * self.pole_pairs
            iq_ref = max(cur_min, min(cur_max, (uq_cmd - elec_spd * self.flux) / self.rs))
            id_ref = max(cur_min, min(cur_max, ud_cmd / self.rs))
        elif state == KPCD_STATE_CURRENT:
            iq_ref = struct.unpack("<h", self._mem[0x0448:0x044A])[0] * cur_scale
        elif state == KPCD_STATE_SPEED:
            tgt_spd = struct.unpack("<i", self._mem[0x0444:0x0448])[0] * COUNTS_TO_RAD
            err = tgt_spd - self.speed_rad_s
            self._spd_int = max(cur_min, min(cur_max, self._spd_int + spd_ki * err * dt))
            iq_ref = spd_kp * err + self._spd_int
        elif state in (KPCD_STATE_POSITION, KPCD_STATE_TP_PROFILE):
            bias_pos = struct.unpack("<i", self._mem[0x00F4:0x00F8])[0]
            if state == KPCD_STATE_TP_PROFILE:
                tgt_cnt = struct.unpack("<i", self._mem[0x0150:0x0154])[0] + bias_pos
                tgt_pos = tgt_cnt * COUNTS_TO_RAD
                v_max = max(0.5, struct.unpack("<I", self._mem[0x0154:0x0158])[0] * COUNTS_TO_RAD)
                a_max = max(1.0, struct.unpack("<I", self._mem[0x0158:0x015C])[0] * COUNTS_TO_RAD)
                # 平滑梯形速度规划步进
                dist = tgt_pos - self._tp_pos_rad
                stop_v = math.sqrt(2.0 * a_max * abs(dist))
                v_des = math.copysign(min(v_max, stop_v), dist)
                dv = v_des - self._tp_vel_rad_s
                dv_lim = a_max * dt
                self._tp_vel_rad_s += max(-dv_lim, min(dv_lim, dv))
                self._tp_pos_rad += self._tp_vel_rad_s * dt
                if abs(dist) < 0.002 and abs(self._tp_vel_rad_s) < 0.05:
                    self._tp_pos_rad = tgt_pos
                    self._tp_vel_rad_s = 0.0
                active_pos = self._tp_pos_rad
                vel_ff = self._tp_vel_rad_s
                tp_state = 1 if abs(self._tp_vel_rad_s) > 0.01 else 0
            else:
                tgt_cnt = struct.unpack("<i", self._mem[0x0440:0x0444])[0] + bias_pos
                active_pos = tgt_cnt * COUNTS_TO_RAD
                vel_ff = 0.0
            p_err = max(-100.0, min(100.0, active_pos - self.pos_rad))
            self._pos_int = max(-20.0, min(20.0, self._pos_int + pos_ki * p_err * dt))
            spd_cmd = pos_kp * p_err + self._pos_int + vel_ff
            s_err = spd_cmd - self.speed_rad_s
            self._spd_int = max(cur_min, min(cur_max, self._spd_int + spd_ki * s_err * dt))
            iq_ref = spd_kp * s_err + self._spd_int
        elif state == KPCD_STATE_IMPEDANCE:
            bias_pos = struct.unpack("<i", self._mem[0x00F4:0x00F8])[0]
            tgt_pos = (struct.unpack("<i", self._mem[0x0440:0x0444])[0] + bias_pos) * COUNTS_TO_RAD
            tgt_spd = struct.unpack("<i", self._mem[0x0444:0x0448])[0] * COUNTS_TO_RAD
            imp_kp = struct.unpack("<f", self._mem[0x01C4:0x01C8])[0] * cur_scale * RAD_TO_COUNTS
            imp_kd = struct.unpack("<f", self._mem[0x01C8:0x01CC])[0] * cur_scale * RAD_TO_COUNTS
            iq_ff = struct.unpack("<h", self._mem[0x0452:0x0454])[0] * cur_scale
            iq_ref = imp_kp * (tgt_pos - self.pos_rad) + imp_kd * (tgt_spd - self.speed_rad_s) + iq_ff

        iq_ref = max(cur_min, min(cur_max, iq_ref))
        # 一阶高带宽电流闭环响应 + 真实 6 次电谐波微小脉动
        elec_ang = (self.pos_rad * self.pole_pairs) % TWO_PI
        harm6 = 0.03 * math.sin(6.0 * elec_ang) if state != KPCD_STATE_IDLE else 0.0
        self.iq_a += (iq_ref + harm6 - self.iq_a) * 0.72
        self.id_a += (id_ref - self.id_a) * 0.72

        # 齿槽转矩扰动（启用 anticog 补偿后抑制 88%）
        cog_torque = (0.014 * math.sin(14.0 * self.pos_rad) + 0.004 * math.cos(28.0 * self.pos_rad))
        if anticog_en:
            cog_torque *= 0.12

        torque_em = self.kt * self.iq_a
        acc = (torque_em - self.damping_b * self.speed_rad_s - cog_torque) / self.inertia_j
        self.speed_rad_s += acc * dt
        self.pos_rad += self.speed_rad_s * dt

        elec_spd = self.speed_rad_s * self.pole_pairs
        self.ud_v = self.rs * self.id_a - elec_spd * self.ls * self.iq_a
        self.uq_v = self.rs * self.iq_a + elec_spd * (self.ls * self.id_a + self.flux)
        v_mod = math.hypot(self.ud_v, self.uq_v)
        self.vbus = 24.0 - 0.04 * abs(self.iq_a)
        self.temp_motor += ((26.0 + 1.8 * self.iq_a * self.iq_a) - self.temp_motor) * 0.005

        # 刷新全部只读遥测寄存器
        mech_single = self.pos_rad % TWO_PI
        enc_cnt = int(round(mech_single * RAD_TO_COUNTS)) & 0xFFFF
        raw_pos_cnt = int(round(self.pos_rad * RAD_TO_COUNTS))
        bias_pos_cnt = struct.unpack("<i", self._mem[0x00F4:0x00F8])[0]
        meas_spd_cnt = int(round(self.speed_rad_s * RAD_TO_COUNTS))
        elec_cnt = int(round(elec_ang * RAD_TO_COUNTS)) & 0xFFFF
        ibus_a = (self.ud_v * self.id_a + self.uq_v * self.iq_a) / max(self.vbus, 1.0)

        # 三相 120° 线性霍尔模拟原始 ADC (中点 2048，幅值 ±1100)
        ha = int(round(2048 + 1100 * math.sin(elec_ang)))
        hb = int(round(2048 + 1100 * math.sin(elec_ang - 2.0 * math.pi / 3.0)))
        hc = int(round(2048 + 1100 * math.sin(elec_ang + 2.0 * math.pi / 3.0)))

        struct.pack_into("<HHHH", self._mem, 0x0480, elec_cnt, ha, hb, hc)
        struct.pack_into("<H", self._mem, 0x0490, enc_cnt)
        struct.pack_into("<ii", self._mem, 0x0494, raw_pos_cnt - bias_pos_cnt, meas_spd_cnt)
        struct.pack_into(
            "<hhhhh",
            self._mem,
            0x049C,
            max(-32768, min(32767, int(round(self.iq_a / cur_scale)))),
            max(-32768, min(32767, int(round(self.id_a / cur_scale)))),
            max(-32768, min(32767, int(round(ibus_a / cur_scale)))),
            int(round(self.vbus * 10.0)),
            int(round(self.temp_motor * 10.0)),
        )
        struct.pack_into("<H", self._mem, 0x0450, elec_cnt)
        struct.pack_into("<bi", self._mem, 0x017F, tp_state, int(round(self._tp_vel_rad_s * RAD_TO_COUNTS)))

        # 温度告警位
        temp_warn = struct.unpack("<H", self._mem[0x0132:0x0134])[0]
        if temp_warn > 0 and self.temp_motor * 10.0 >= temp_warn:
            self._mem[0x0403] |= 0x80
        else:
            self._mem[0x0403] &= 0x7F

        # 记录循环黑匣子并推流 VOFA+ 4 通道 (id, iq, elec_angle, mech_speed) + v_mod 额外诊断
        frame = BlackboxFrame(
            idx=len(self._bb_ring),
            id_a=self.id_a,
            iq_a=self.iq_a,
            ud_v=self.ud_v,
            uq_v=self.uq_v,
            vbus_v=self.vbus,
            elec_angle_rad=elec_ang,
            mech_speed_rad_s=self.speed_rad_s,
            fault_flags=self._fault_mask,
        )
        self._bb_ring.append(frame)
        if self._bb_post_countdown > 0:
            self._bb_post_countdown -= 1
            if self._bb_post_countdown == 0:
                self._dump_blackbox_to_scope_unlocked()

        # 向虚拟 PB10 DBG_TX 推送 4 通道 VOFA+ JustFloat（与 foc_app_fast_isr 通道顺序 100% 一致）
        _ = v_mod
        self.scope_transport.push_rx(
            pack_vofa_justfloat((self.id_a, self.iq_a, elec_ang, self.speed_rad_s))
        )

    # ==================== 字节收发与 KPCD 从机协议实现 ====================

    def write(self, data: bytes) -> int:
        if not self._open:
            raise OSError("虚拟仿真通道未打开")
        with self._lock:
            for frame in self._rx_parser.feed(data):
                self._handle_kpcd_frame_unlocked(frame)
        return len(data)

    def read(self, max_bytes: int = 1024, timeout_s: float = 0.02) -> bytes:
        del max_bytes
        if not self._open:
            return b""
        try:
            first = self._rx_queue.get(timeout=max(0.0, timeout_s))
        except queue.Empty:
            return b""
        buf = bytearray(first)
        while True:
            try:
                buf.extend(self._rx_queue.get_nowait())
            except queue.Empty:
                break
        return bytes(buf)

    def _reply(self, dst_mac: int, src_port: int, dst_port: int, payload: bytes) -> None:
        raw = pack_kpcd_frame(self._mac, dst_mac, src_port, dst_port, payload)
        self._rx_queue.put(raw)

    def _ret8(self, err: int = 0) -> int:
        ret = err & 0x0F
        if self._mem[0x0401] or self._mem[0x0402]:
            ret |= 0x80
        if self._mem[0x0403]:
            ret |= 0x40
        return ret

    def _handle_kpcd_frame_unlocked(self, f: KpcdFrame) -> None:
        if f.dst_mac not in (self._mac, KPCD_MAC_BROADCAST):
            return
        if f.src_port < 0x40 or f.dst_port >= 0x40:
            return

        if f.dst_port == KPCD_PORT_INFO:
            if not f.payload:
                self._port05_muted = False
                self._reply(f.src_mac, KPCD_PORT_INFO, f.src_port, self._info_str.encode("utf-8"))
            elif f.payload[0] == 0x10 and len(f.payload) >= 5:
                _, mac_s, mac_e = struct.unpack("<HBB", f.payload[1:5])
                needle = f.payload[5:].decode("ascii", errors="ignore")
                if mac_s <= self._mac <= mac_e and (not needle or needle in self._info_str):
                    self._port05_muted = False
                    self._reply(f.src_mac, KPCD_PORT_INFO, f.src_port, self._info_str.encode("utf-8"))
                else:
                    self._port05_muted = True

        elif f.dst_port == KPCD_PORT_REG:
            if self._port05_muted or len(f.payload) < 3:
                return
            sub = f.payload[0]
            off = struct.unpack("<H", f.payload[1:3])[0]
            if sub in (KPCD_REG_CMD_READ, KPCD_REG_CMD_READ_DFT) and len(f.payload) >= 4:
                rlen = f.payload[3]
                if off + rlen > REG_MEM_SIZE or rlen > 250:
                    self._reply(f.src_mac, KPCD_PORT_REG, f.src_port, bytes((self._ret8(1),)))
                    return
                src_mem = self._dft_mem if sub == KPCD_REG_CMD_READ_DFT else self._mem
                self._reply(
                    f.src_mac,
                    KPCD_PORT_REG,
                    f.src_port,
                    bytes((self._ret8(0),)) + bytes(src_mem[off : off + rlen]),
                )
            elif sub in (KPCD_REG_CMD_WRITE, KPCD_REG_CMD_WRITE_NR):
                wdata = f.payload[3:]
                err = 0
                if off + len(wdata) > REG_MEM_SIZE:
                    err = 1
                elif wdata:
                    self._mem[off : off + len(wdata)] = wdata
                    self._apply_reg_side_effects_unlocked(off, len(wdata))
                if sub == KPCD_REG_CMD_WRITE:
                    self._reply(f.src_mac, KPCD_PORT_REG, f.src_port, bytes((self._ret8(err),)))
                # 与固件一致：ACK 发出后再应用新 MAC 与波特率
                self._mac = self._mem[0x000F]
                new_baud = struct.unpack("<I", self._mem[0x0010:0x0014])[0]
                if 9600 <= new_baud <= 10_000_000:
                    self._baud = new_baud

        elif f.dst_port == KPCD_PORT_QXCHG:
            no_reply = bool(f.src_port & 0x08)
            in_ptr = 0
            for i in range(4):
                e_off = 0x0064 + i * 4
                reg_off, reg_len = struct.unpack("<HH", self._mem[e_off : e_off + 4])
                if reg_len == 0 or in_ptr >= len(f.payload):
                    break
                chunk = f.payload[in_ptr : in_ptr + reg_len]
                self._mem[reg_off : reg_off + len(chunk)] = chunk
                self._apply_reg_side_effects_unlocked(reg_off, len(chunk))
                in_ptr += len(chunk)
            if no_reply:
                return
            resp = bytearray()
            for i in range(5):
                e_off = 0x0074 + i * 4
                reg_off, reg_len = struct.unpack("<HH", self._mem[e_off : e_off + 4])
                if reg_len == 0:
                    break
                resp.extend(self._mem[reg_off : reg_off + reg_len])
            self._reply(f.src_mac, KPCD_PORT_QXCHG, f.src_port, bytes(resp))

        elif f.dst_port == KPCD_PORT_IAP and len(f.payload) >= 5:
            sub = f.payload[0]
            addr = struct.unpack("<I", f.payload[1:5])[0]
            off = addr % len(self._iap_flash)
            if sub == KPCD_IAP_CMD_ERASE and len(f.payload) >= 9:
                elen = struct.unpack("<I", f.payload[5:9])[0]
                if off + elen <= len(self._iap_flash):
                    self._iap_flash[off : off + elen] = b"\xff" * elen
                    self._reply(f.src_mac, KPCD_PORT_IAP, f.src_port, b"\x00")
                else:
                    self._reply(f.src_mac, KPCD_PORT_IAP, f.src_port, b"\x01")
            elif sub in (KPCD_IAP_CMD_WRITE, KPCD_IAP_CMD_WRITE_NR):
                chunk = f.payload[5:]
                ok = off + len(chunk) <= len(self._iap_flash)
                if ok:
                    self._iap_flash[off : off + len(chunk)] = chunk
                if sub == KPCD_IAP_CMD_WRITE:
                    self._reply(f.src_mac, KPCD_PORT_IAP, f.src_port, b"\x00" if ok else b"\x01")
            elif sub == KPCD_IAP_CMD_READ and len(f.payload) >= 6:
                rlen = f.payload[5]
                if off + rlen <= len(self._iap_flash):
                    self._reply(
                        f.src_mac, KPCD_PORT_IAP, f.src_port, b"\x00" + bytes(self._iap_flash[off : off + rlen])
                    )
                else:
                    self._reply(f.src_mac, KPCD_PORT_IAP, f.src_port, b"\x01")
            elif sub == KPCD_IAP_CMD_CAL_CRC and len(f.payload) >= 9:
                clen = struct.unpack("<I", f.payload[5:9])[0]
                if off + clen <= len(self._iap_flash):
                    crc = crc16_modbus(self._iap_flash[off : off + clen])
                    self._reply(f.src_mac, KPCD_PORT_IAP, f.src_port, b"\x00" + struct.pack("<H", crc))
                else:
                    self._reply(f.src_mac, KPCD_PORT_IAP, f.src_port, b"\x01")

    def _apply_reg_side_effects_unlocked(self, offset: int, length: int) -> None:
        def overlaps(addr: int, size: int) -> bool:
            return offset < (addr + size) and addr < (offset + length)

        if overlaps(0x0007, 1) and self._mem[0x0007] == 1:
            self._mem[0x0007] = 0
            self.saved_flash_count += 1
            self._mem[0x0004] = 1  # conf_from = Flash
        if overlaps(0x0005, 1) and self._mem[0x0005] != 0:
            self._mem[0x0005] = 0
            self._mem[0x0400] = KPCD_STATE_IDLE
            self.reboot_count += 1
        if overlaps(0x0401, 1) and self._mem[0x0401] == 0:
            self._fault_mask = 0
            self._mem[0x0402] = 0
        if overlaps(0x03FE, 1):
            cmd = self._mem[0x03FE]
            self._mem[0x03FE] = 0
            if cmd == 0x80:
                # 设当前机械位置为零点
                raw_pos_cnt = int(round(self.pos_rad * RAD_TO_COUNTS))
                struct.pack_into("<i", self._mem, 0x00F4, raw_pos_cnt)
                struct.pack_into("<i", self._mem, 0x0440, 0)
                struct.pack_into("<i", self._mem, 0x0150, 0)
                self._tp_pos_rad = self.pos_rad
            elif cmd == 0x01:
                # 模拟编码器电角度零偏自校准完成
                struct.pack_into("<H", self._mem, 0x00F2, 12345)
        if overlaps(0x00E0, 4) and self._mem[0x00E0] != 0:
            # 生成有效的 256 点齿槽表 CRC16
            lut_bytes = bytes((v & 0xFF) for v in self.anticog_lut)
            struct.pack_into("<H", self._mem, 0x00E6, crc16_modbus(lut_bytes))
            if struct.unpack("<H", self._mem[0x00E2:0x00E4])[0] == 0:
                struct.pack_into("<H", self._mem, 0x00E2, 220)
        if overlaps(0x00B0, 1) and self._mem[0x00B0] == 0:
            # 结束线性霍尔量程标定时回填三路典型极值
            struct.pack_into("<HHHHHH", self._mem, 0x00B2, 948, 3148, 952, 3144, 946, 3150)

    def get_register_value(self, name: str) -> int | float:
        rdef = REG_BY_NAME[name]
        with self._lock:
            return rdef.decode(self._mem[rdef.offset : rdef.offset + rdef.size])
