"""高保真虚拟 CDFOC v4.3.1 + PMSM 仿真驱动后端（完整兼容 KPCD Rev4.4 与 WG-CDNP v2）。

完整复现 WG_FOC 固件外部行为，让用户在无硬件上电时即可体验全部上位机功能：
1. 完整实现 KPCD Rev4.4 端口 0x01（信息/条件查找）、0x05（全寄存器读写与读出厂默认值）、
   0x06（qxchg 快速通道）、0x08（256 KB 虚拟 IAP Flash 擦写读与流式 CRC16）；
2. 完整实现 WG-CDNP v2 全部 5 个扩展端口与稀疏 SI 寄存器空间 (0x0500..0x073F)：
   - 0x10 CAPABILITY：32B 设备能力自发现（真实控制路径/编译特征位/Schema 哈希/环路频率）；
   - 0x11 RPC：异步校准、辨识与黑匣子重装 (REARM_BB)；
   - 0x12 BLOB：单总线分片拉取 64 帧二进制黑匣子、读写并校 CRC-16 原子提交 256 点齿槽表与 64 点 INL 表；
   - 0x13 DIAG：32B 实时故障、DRV8323RS SPI 0x00/0x01 故障字、温升降额与快环 ISR 耗时统计；
   - 0x14 SYNC：多轴目标预装 (ARM_TARGET) 与 0xFF 广播静默齐发 (EXEC_SYNC)；
3. 后台 200 Hz 连续物理仿真（7 极对 PMSM 动力学、电流/速度/位置/S-T 规划/阻抗模式、
   256 点齿槽纹波与 anticog 抑制、6 次电谐波与 HPR 抑制、线性霍尔三相正弦 ADC）；
4. 配套独立虚拟 PB10 DBG_TX 流后端：支持动态通道切换的 VOFA+ JustFloat 4 通道高速波形与 64 帧黑匣子 CSV。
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
    KPCD_LEGACY_REGISTERS,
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
    KPCD_STATE_CURRENT,
    KPCD_STATE_IDLE,
    KPCD_STATE_IMPEDANCE,
    KPCD_STATE_OPENLOOP_V,
    KPCD_STATE_POSITION,
    KPCD_STATE_SPEED,
    KPCD_STATE_TP_PROFILE,
    RAD_TO_COUNTS,
    REG_BY_NAME,
    REG_BY_OFFSET,
    REG_MEM_SIZE,
    TWO_PI,
    WG_BLOB_CMD_COMMIT,
    WG_BLOB_CMD_INFO,
    WG_BLOB_CMD_READ,
    WG_BLOB_CMD_WRITE,
    WG_BLOB_ID_ANTICOG_LUT,
    WG_BLOB_ID_BLACKBOX,
    WG_BLOB_ID_ENC_INL_LUT,
    WG_CAP_BLACKBOX,
    WG_CAP_CAN_MIT,
    WG_CAP_COMP,
    WG_CAP_CURRENT_LOOP,
    WG_CAP_DECOUPLING,
    WG_CAP_ENC_INL,
    WG_CAP_ENCODER,
    WG_CAP_FIELD_WEAKENING,
    WG_CAP_FLOAT,
    WG_CAP_FLUX_OBS,
    WG_CAP_FLYING_START,
    WG_CAP_HALL,
    WG_CAP_HARMONIC_PR,
    WG_CAP_HFI,
    WG_CAP_LINEAR_HALL,
    WG_CAP_MOTOR_MODEL,
    WG_CAP_MTPA,
    WG_CAP_NOTCH,
    WG_CAP_NV_LUTS,
    WG_CAP_REGEN_LIMIT,
    WG_CAP_RS_TEMP_COMP,
    WG_CAP_SCOPE,
    WG_CAP_SMO,
    WG_CAP_THERMAL_DERATING,
    WG_CDNP_BLOB_MAX_CHUNK,
    WG_CDNP_EXT_REG_BASE,
    WG_CDNP_EXT_REG_END,
    WG_CDNP_PORT_BLOB,
    WG_CDNP_PORT_CAPABILITY,
    WG_CDNP_PORT_DIAG,
    WG_CDNP_PORT_RPC,
    WG_CDNP_PORT_SYNC,
    WG_CDNP_PROTO_VER,
    WG_CDNP_SCHEMA_HASH,
    WG_CTRL_PATH_IDS,
    WG_EXT_REGISTERS,
    WG_HW_REV_CDFOC_V4,
    WG_HW_REV_WG_DUAL_R5,
    WG_RPC_CMD_ABORT,
    WG_RPC_CMD_START,
    WG_RPC_CMD_STATUS,
    WG_RPC_STATE_DONE,
    WG_RPC_STATE_IDLE,
    WG_RPC_TASK_CALIB_COG,
    WG_RPC_TASK_CALIB_ENC,
    WG_RPC_TASK_CALIB_FLUX,
    WG_RPC_TASK_CALIB_INERTIA,
    WG_RPC_TASK_CALIB_MOTOR,
    WG_RPC_TASK_CALIB_OFFSET,
    WG_RPC_TASK_FULL_MOTOR_ID,
    WG_RPC_TASK_NONE,
    WG_RPC_TASK_REARM_BB,
    WG_RPC_TASK_RECALC_LQR,
    WG_SCOPE_SIG_ELEC_ANGLE,
    WG_SCOPE_SIG_IA_MEAS,
    WG_SCOPE_SIG_IB_MEAS,
    WG_SCOPE_SIG_IBUS_EST,
    WG_SCOPE_SIG_IC_MEAS,
    WG_SCOPE_SIG_ID_MEAS,
    WG_SCOPE_SIG_ID_REF,
    WG_SCOPE_SIG_IQ_MEAS,
    WG_SCOPE_SIG_IQ_REF,
    WG_SCOPE_SIG_MECH_ANGLE,
    WG_SCOPE_SIG_MECH_SPEED,
    WG_SCOPE_SIG_POS_ERR,
    WG_SCOPE_SIG_TEMP_MOTOR,
    WG_SCOPE_SIG_UD_OUT,
    WG_SCOPE_SIG_UQ_OUT,
    WG_SCOPE_SIG_VBUS,
    WG_SENSOR_TYPE_SPI_ENCODER,
    WG_SYNC_CMD_ARM_TARGET,
    WG_SYNC_CMD_DISARM,
    WG_SYNC_CMD_EXEC_SYNC,
    BlackboxFrame,
    DeviceCapability,
    DiagSnapshot,
    KpcdFrame,
    KpcdStreamParser,
    crc16_modbus,
    encode_capability,
    encode_diag,
    pack_blackbox_blob,
    pack_kpcd_frame,
    pack_vofa_justfloat,
)

from .base import AbstractByteTransport

_SIM_DEFAULT_FEATURES: int = (
    WG_CAP_FLOAT
    | WG_CAP_CURRENT_LOOP
    | WG_CAP_MOTOR_MODEL
    | WG_CAP_DECOUPLING
    | WG_CAP_FIELD_WEAKENING
    | WG_CAP_NOTCH
    | WG_CAP_HARMONIC_PR
    | WG_CAP_MTPA
    | WG_CAP_REGEN_LIMIT
    | WG_CAP_THERMAL_DERATING
    | WG_CAP_RS_TEMP_COMP
    | WG_CAP_COMP
    | WG_CAP_ENC_INL
    | WG_CAP_NV_LUTS
    | WG_CAP_BLACKBOX
    | WG_CAP_SCOPE
    | WG_CAP_CAN_MIT
    | WG_CAP_FLYING_START
    | WG_CAP_ENCODER
    | WG_CAP_LINEAR_HALL
    | WG_CAP_SMO
    | WG_CAP_FLUX_OBS
    | WG_CAP_HFI
)

_SIM_ISR_TIMING_BY_PATH: dict[str, tuple[int, int]] = {
    "CASCADE_PID": (13, 17),
    "HYBRID_LQR": (15, 19),
    "ADRC": (16, 21),
}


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
    """高保真虚拟 FOC + PMSM 仿真驱动后端（默认 CDFOC v4.3.1，支持参数化模拟 WG Dual FOC R5）。"""

    def __init__(
        self,
        mac: int = KPCD_MAC_SLAVE_DEFAULT,
        ctrl_path: str = "CASCADE_PID",
        *,
        hw_rev: int = WG_HW_REV_CDFOC_V4,
        axis_count: int = 1,
        elec_sensor_type: int = WG_SENSOR_TYPE_SPI_ENCODER,
        info_str: str | None = None,
        board_label: str | None = None,
        pole_pairs: int = 7,
        rs: float = 0.24,
        ls: float = 0.00022,
        flux: float = 0.012,
        inertia_j: float = 1.6e-4,
        damping_b: float = 2.5e-4,
    ) -> None:
        self._mac = mac & 0xFF
        self._baud = 1000000
        self._ctrl_path = ctrl_path
        self._ctrl_path_id = WG_CTRL_PATH_IDS.get(ctrl_path, 1)
        self._hw_rev = hw_rev & 0xFFFF
        self._axis_count = max(1, int(axis_count))
        self._elec_sensor_type = int(elec_sensor_type) & 0xFF
        self._board_label = board_label
        self._feature_bits = _SIM_DEFAULT_FEATURES | (WG_CAP_HALL if self._hw_rev == WG_HW_REV_WG_DUAL_R5 else 0)
        self._info_str = info_str or (
            f"M: cdfoc_v4_sim; HW: v4.3.1; ENC: TLE5014; BUS: CDCTL01A; PATH: {ctrl_path}; SW: WG_FOC"
        )
        self._open = False
        self._lock = threading.RLock()
        self._rx_parser = KpcdStreamParser()
        self._rx_queue: queue.Queue[bytes] = queue.Queue()
        self.scope_transport = _QueueByteTransport()

        # 传统 KPCD Rev4.4 平坦寄存器镜像与出厂默认镜像 (0x0000..0x04B3)
        self._dft_mem = bytearray(REG_MEM_SIZE)
        for rdef in KPCD_LEGACY_REGISTERS:
            raw = rdef.encode(rdef.default)
            self._dft_mem[rdef.offset : rdef.offset + rdef.size] = raw
        # 默认 qxchg 映射（与 WG_FOC kpcd_regmap.c k_dft_table 一致）
        self._dft_mem[0x0064:0x0068] = bytes((0x50, 0x01, 12, 0))
        self._dft_mem[0x0074:0x0078] = bytes((0x01, 0x04, 1, 0))
        self._dft_mem[0x0078:0x007C] = bytes((0x94, 0x04, 4, 0))

        self._mem = bytearray(self._dft_mem)
        self._mem[0x000F] = self._mac
        self._port05_muted = False

        # WG-CDNP v2 稀疏扩展 SI 寄存器存储与出厂默认表 (0x0500..0x073F)
        self._ext_dfts: dict[int, int | float] = {r.offset: r.default for r in WG_EXT_REGISTERS}
        self._ext_dfts[0x0500] = int(pole_pairs)
        self._ext_dfts[0x0502] = self._elec_sensor_type
        self._ext_dfts[0x0504] = float(rs)
        self._ext_dfts[0x050C] = float(rs)
        self._ext_dfts[0x0510] = float(ls)
        self._ext_dfts[0x0514] = float(ls)
        self._ext_dfts[0x0518] = float(flux)
        self._ext_dfts[0x0528] = float(inertia_j)
        self._ext_dfts[0x052C] = float(damping_b)
        self._ext_regs: dict[int, int | float] = dict(self._ext_dfts)

        # 256 KB 虚拟 IAP Flash
        self._iap_flash = bytearray(b"\xff" * (256 * 1024))
        self.saved_flash_count = 0
        self.reboot_count = 0

        # PMSM 连续物理状态
        self.pole_pairs = int(pole_pairs)
        self.rs = float(rs)
        self.ls = float(ls)
        self.flux = float(flux)
        self.kt = 1.5 * self.pole_pairs * self.flux
        self.inertia_j = float(inertia_j)
        self.damping_b = float(damping_b)
        self.vbus = 24.0
        self.ibus_a = 0.0
        self.temp_mos = 29.5
        self.temp_motor = 27.5
        self.pos_rad = 0.0
        self.speed_rad_s = 0.0
        self.iq_a = 0.0
        self.id_a = 0.0
        self.iq_ref_a = 0.0
        self.id_ref_a = 0.0
        self.ud_v = 0.0
        self.uq_v = 0.0
        self._pos_err_rad = 0.0
        self._spd_int = 0.0
        self._pos_int = 0.0
        self._tp_pos_rad = 0.0
        self._tp_vel_rad_s = 0.0
        self._fault_mask = 0
        self._drv8323_reg0 = 0
        self._drv8323_reg1 = 0
        self._r5_calibrated = True
        self._r5_err = 0
        self._sim_time = 0.0
        self._isr_avg_us, self._isr_max_us = _SIM_ISR_TIMING_BY_PATH.get(ctrl_path, (14, 19))

        # 256 点模拟齿槽查找表 & 64 点磁编码器单圈非线性 INL 补偿表
        self.anticog_lut: list[int] = [
            int(
                round(
                    90.0 * math.sin(14.0 * 2.0 * math.pi * i / 256.0)
                    + 28.0 * math.cos(28.0 * 2.0 * math.pi * i / 256.0)
                )
            )
            for i in range(256)
        ]
        self.enc_inl_lut: list[int] = [
            int(round(65.0 * math.sin(2.0 * math.pi * i / 64.0) + 22.0 * math.cos(4.0 * math.pi * i / 64.0)))
            for i in range(64)
        ]

        # 64 帧循环黑匣子缓冲（触发故障后前 48 帧 + 后 16 帧冻结，同时支持 0x12 BLOB 与 PB10 CSV）
        self._bb_ring: deque[BlackboxFrame] = deque(maxlen=64)
        self._bb_frozen: list[BlackboxFrame] = []
        self._bb_state = 0  # 0=ARMED, 1=POST_CAPTURE, 2=FROZEN
        self._bb_post_countdown = 0

        # WG-CDNP v2 端口 0x11 RPC / 0x12 BLOB / 0x14 SYNC 状态
        self._rpc_task_id = WG_RPC_TASK_NONE
        self._rpc_state = WG_RPC_STATE_IDLE
        self._rpc_progress = 0
        self._rpc_err = 0
        self._rpc_results: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)

        self._blob_stage = bytearray(256)
        self._blob_stage_id = 0
        self._blob_stage_len = 0

        self._sync_armed = False
        self._sync_state = KPCD_STATE_IDLE
        self._sync_target = 0.0
        self._sync_aux = 0.0
        self._sync_last_seq = 0

        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def name(self) -> str:
        if self._board_label:
            return self._board_label
        if self._hw_rev == WG_HW_REV_WG_DUAL_R5:
            return f"Virtual WG Dual FOC R5 (MAC=0x{self._mac:02X}, {self._ctrl_path})"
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

    def inject_fault(
        self,
        fault_bit_mask: int,
        *,
        drv_reg0: int | None = None,
        drv_reg1: int | None = None,
    ) -> None:
        """向虚拟驱动板注入指定 32 位故障（CDFOC 为 DRV8323RS，R5 为板级联锁码），自动触发 64 帧黑匣子冻结！"""
        with self._lock:
            self._fault_mask |= fault_bit_mask
            if self._hw_rev == WG_HW_REV_WG_DUAL_R5:
                if drv_reg0 is not None:
                    self._r5_err = drv_reg0 & 0xFFFF
                elif fault_bit_mask & (1 << 0):
                    self._r5_err = 9  # BSP_WG_R5_ERR_OVERCURRENT
                elif fault_bit_mask & (1 << 2):
                    self._r5_err = 4  # BSP_WG_R5_ERR_BAD_BUS
                elif fault_bit_mask & (1 << 11):
                    self._r5_err = 10  # BSP_WG_R5_ERR_TRIPPED
                else:
                    self._r5_err = 10
            elif fault_bit_mask & (1 << 11):
                self._drv8323_reg0 = 0x0601 if drv_reg0 is None else (drv_reg0 & 0xFFFF)
                self._drv8323_reg1 = 0x0040 if drv_reg1 is None else (drv_reg1 & 0xFFFF)
            elif drv_reg0 is not None or drv_reg1 is not None:
                if drv_reg0 is not None:
                    self._drv8323_reg0 = drv_reg0 & 0xFFFF
                if drv_reg1 is not None:
                    self._drv8323_reg1 = drv_reg1 & 0xFFFF
            self._sync_error_regs_unlocked()
            self._mem[0x0400] = KPCD_STATE_IDLE
            if self._bb_state == 0:
                self._bb_state = 1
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
        self._bb_frozen = [
            BlackboxFrame(
                idx=i,
                id_a=f.id_a,
                iq_a=f.iq_a,
                ud_v=f.ud_v,
                uq_v=f.uq_v,
                vbus_v=f.vbus_v,
                elec_angle_rad=f.elec_angle_rad,
                mech_speed_rad_s=f.mech_speed_rad_s,
                fault_flags=f.fault_flags,
            )
            for i, f in enumerate(self._bb_ring)
        ]
        self._bb_state = 2
        lines = [BB_CSV_HEADER + "\r\n"]
        for f in self._bb_frozen:
            lines.append(
                f"BB,{f.idx},{f.id_a:.2f},{f.iq_a:.2f},{f.ud_v:.2f},{f.uq_v:.2f},"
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

    def _sample_scope_sig_unlocked(self, sig_id: int, elec_ang: float, mech_single: float) -> float:
        if sig_id == WG_SCOPE_SIG_ID_MEAS:
            return self.id_a
        if sig_id == WG_SCOPE_SIG_IQ_MEAS:
            return self.iq_a
        if sig_id == WG_SCOPE_SIG_ELEC_ANGLE:
            return elec_ang
        if sig_id == WG_SCOPE_SIG_MECH_SPEED:
            return self.speed_rad_s
        if sig_id == WG_SCOPE_SIG_ID_REF:
            return self.id_ref_a
        if sig_id == WG_SCOPE_SIG_IQ_REF:
            return self.iq_ref_a
        if sig_id == WG_SCOPE_SIG_UD_OUT:
            return self.ud_v
        if sig_id == WG_SCOPE_SIG_UQ_OUT:
            return self.uq_v
        if sig_id == WG_SCOPE_SIG_MECH_ANGLE:
            return mech_single
        if sig_id == WG_SCOPE_SIG_VBUS:
            return self.vbus
        if sig_id == WG_SCOPE_SIG_IBUS_EST:
            return self.ibus_a
        if sig_id == WG_SCOPE_SIG_TEMP_MOTOR:
            return self.temp_motor
        if sig_id in (WG_SCOPE_SIG_IA_MEAS, WG_SCOPE_SIG_IB_MEAS, WG_SCOPE_SIG_IC_MEAS):
            c, s = math.cos(elec_ang), math.sin(elec_ang)
            ia = self.id_a * c - self.iq_a * s
            ib = -0.5 * ia + 0.8660254 * (self.id_a * s + self.iq_a * c)
            ic = -(ia + ib)
            return ia if sig_id == WG_SCOPE_SIG_IA_MEAS else (ib if sig_id == WG_SCOPE_SIG_IB_MEAS else ic)
        if sig_id == WG_SCOPE_SIG_POS_ERR:
            return self._pos_err_rad
        return 0.0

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
        hpr_en = int(self._ext_regs.get(0x05A0, 0)) != 0

        iq_ref = 0.0
        id_ref = 0.0
        tp_state = -1
        self._pos_err_rad = 0.0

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
            self._pos_err_rad = p_err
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
            self._pos_err_rad = tgt_pos - self.pos_rad
            iq_ref = imp_kp * self._pos_err_rad + imp_kd * (tgt_spd - self.speed_rad_s) + iq_ff

        iq_ref = max(cur_min, min(cur_max, iq_ref))
        self.iq_ref_a = iq_ref
        self.id_ref_a = id_ref

        # 一阶高带宽电流闭环响应 + 真实 6 次电谐波微小脉动（开启 HPR 抑制 85%）
        elec_ang = (self.pos_rad * self.pole_pairs) % TWO_PI
        harm6_amp = 0.0045 if hpr_en else 0.03
        harm6 = harm6_amp * math.sin(6.0 * elec_ang) if state != KPCD_STATE_IDLE else 0.0
        self.iq_a += (iq_ref + harm6 - self.iq_a) * 0.72
        self.id_a += (id_ref - self.id_a) * 0.72

        # 齿槽转矩扰动（启用 anticog 补偿后抑制 88%）
        cog_torque = 0.014 * math.sin(14.0 * self.pos_rad) + 0.004 * math.cos(28.0 * self.pos_rad)
        if anticog_en:
            cog_torque *= 0.12

        torque_em = self.kt * self.iq_a
        acc = (torque_em - self.damping_b * self.speed_rad_s - cog_torque) / self.inertia_j
        self.speed_rad_s += acc * dt
        self.pos_rad += self.speed_rad_s * dt

        elec_spd = self.speed_rad_s * self.pole_pairs
        self.ud_v = self.rs * self.id_a - elec_spd * self.ls * self.iq_a
        self.uq_v = self.rs * self.iq_a + elec_spd * (self.ls * self.id_a + self.flux)
        self.vbus = 24.0 - 0.04 * abs(self.iq_a)
        self.temp_motor += ((26.0 + 1.8 * self.iq_a * self.iq_a) - self.temp_motor) * 0.005
        self.temp_mos += ((28.0 + 1.2 * self.iq_a * self.iq_a) - self.temp_mos) * 0.008

        # 刷新全部只读遥测寄存器
        mech_single = self.pos_rad % TWO_PI
        enc_cnt = int(round(mech_single * RAD_TO_COUNTS)) & 0xFFFF
        raw_pos_cnt = int(round(self.pos_rad * RAD_TO_COUNTS))
        bias_pos_cnt = struct.unpack("<i", self._mem[0x00F4:0x00F8])[0]
        meas_spd_cnt = int(round(self.speed_rad_s * RAD_TO_COUNTS))
        elec_cnt = int(round(elec_ang * RAD_TO_COUNTS)) & 0xFFFF
        self.ibus_a = (self.ud_v * self.id_a + self.uq_v * self.iq_a) / max(self.vbus, 1.0)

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
            max(-32768, min(32767, int(round(self.ibus_a / cur_scale)))),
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

        # 记录循环黑匣子（未冻结时持续写入）
        if self._bb_state != 2:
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

        # 按动态通道映射 wg_scope_ch_sel 推送 4 通道 VOFA+ JustFloat
        ch_sel = int(self._ext_regs.get(0x0650, 0x03020100))
        ch_vals = tuple(
            self._sample_scope_sig_unlocked((ch_sel >> (8 * i)) & 0xFF, elec_ang, mech_single)
            for i in range(4)
        )
        self.scope_transport.push_rx(pack_vofa_justfloat(ch_vals))

    # ==================== WG-CDNP v2 稀疏扩展 SI 寄存器读写 (0x0500..0x073F) ====================

    def _read_ext_live_val_unlocked(self, offset: int) -> int | float:
        if offset == 0x0500:
            return self.pole_pairs
        if offset == 0x0504:
            return self.rs
        if offset == 0x050C:
            t_ref = float(self._ext_regs.get(0x0508, 25.0))
            return self.rs * max(0.5, 1.0 + 0.00393 * (self.temp_motor - t_ref))
        if offset in (0x0510, 0x0514):
            return self.ls
        if offset == 0x0518:
            return self.flux
        if offset == 0x0528:
            return self.inertia_j
        if offset == 0x052C:
            return self.damping_b
        if offset == 0x0624:
            return 1 if self._mem[0x00E0] != 0 else 0
        if offset == 0x0640:
            return struct.unpack("<I", self._mem[0x0154:0x0158])[0] * COUNTS_TO_RAD
        if offset == 0x0644:
            return struct.unpack("<I", self._mem[0x0158:0x015C])[0] * COUNTS_TO_RAD
        if offset == 0x0648:
            return struct.unpack("<I", self._mem[0x015C:0x0160])[0] * COUNTS_TO_RAD
        # 0x0700..0x073F 连续 64B 全 SI 遥测只读区
        if offset == 0x0700:
            return self.id_a
        if offset == 0x0704:
            return self.iq_a
        if offset == 0x0708:
            return self.id_ref_a
        if offset == 0x070C:
            return self.iq_ref_a
        if offset == 0x0710:
            return self.ud_v
        if offset == 0x0714:
            return self.uq_v
        if offset == 0x0718:
            return (self.pos_rad * self.pole_pairs) % TWO_PI
        if offset == 0x071C:
            return self.pos_rad % TWO_PI
        if offset == 0x0720:
            return int(math.floor(self.pos_rad / TWO_PI))
        if offset == 0x0724:
            return self.speed_rad_s
        if offset == 0x0728:
            return self.vbus
        if offset == 0x072C:
            return self.ibus_a
        if offset == 0x0730:
            return self.temp_mos
        if offset == 0x0734:
            return self.temp_motor
        if offset == 0x0738:
            return self._fault_mask
        if offset == 0x073C:
            return self._isr_max_us
        return self._ext_regs.get(offset, 0)

    def _read_ext_bytes_unlocked(self, offset: int, length: int, *, is_default: bool) -> bytes | None:
        if offset < WG_CDNP_EXT_REG_BASE or offset + length > WG_CDNP_EXT_REG_END or length <= 0:
            return None
        out = bytearray(length)
        pos = 0
        while pos < length:
            cur = offset + pos
            rdef = REG_BY_OFFSET.get(cur)
            if rdef is None:
                out[pos] = 0
                pos += 1
                continue
            if pos + rdef.size > length:
                return None
            val = self._ext_dfts[cur] if is_default else self._read_ext_live_val_unlocked(cur)
            out[pos : pos + rdef.size] = rdef.encode(val)
            pos += rdef.size
        return bytes(out)

    def _write_ext_bytes_unlocked(self, offset: int, data: bytes) -> bool:
        if offset < WG_CDNP_EXT_REG_BASE or offset + len(data) > WG_CDNP_EXT_REG_END or not data:
            return False
        pos = 0
        while pos < len(data):
            cur = offset + pos
            rdef = REG_BY_OFFSET.get(cur)
            if rdef is None or pos + rdef.size > len(data) or rdef.readonly:
                return False
            val = rdef.decode(data[pos : pos + rdef.size])
            self._ext_regs[cur] = val
            # 与物理模型和传统寄存器镜像双向联动
            if cur == 0x0500 and int(val) > 0:
                self.pole_pairs = int(val)
                self.kt = 1.5 * self.pole_pairs * self.flux
            elif cur == 0x0504 and float(val) > 1e-6:
                self.rs = float(val)
            elif cur in (0x0510, 0x0514) and float(val) > 1e-9:
                self.ls = float(val)
            elif cur == 0x0518 and float(val) > 1e-9:
                self.flux = float(val)
                self.kt = 1.5 * self.pole_pairs * self.flux
            elif cur == 0x0528 and float(val) > 1e-9:
                self.inertia_j = float(val)
            elif cur == 0x052C and float(val) >= 0.0:
                self.damping_b = float(val)
            elif cur == 0x0540 and float(val) > 1.0:
                omega = TWO_PI * float(val)
                kp = omega * self.ls
                ki = omega * self.rs
                struct.pack_into("<ff", self._mem, 0x0210, kp, ki)
                struct.pack_into("<ff", self._mem, 0x0240, kp, ki)
            elif cur == 0x0624:
                self._mem[0x00E0] = 1 if int(val) else 0
                if self._mem[0x00E0]:
                    lut_bytes = bytes((v & 0xFF) for v in self.anticog_lut)
                    struct.pack_into("<H", self._mem, 0x00E6, crc16_modbus(lut_bytes))
            elif cur == 0x0628:
                cur_scale = struct.unpack("<f", self._mem[0x00A4:0x00A8])[0] or DEFAULT_CUR_SCALE
                cnt = max(0, min(65535, int(round(float(val) / cur_scale))))
                struct.pack_into("<H", self._mem, 0x00E2, cnt)
            elif cur == 0x0640 and float(val) > 0.0:
                struct.pack_into("<I", self._mem, 0x0154, int(round(float(val) * RAD_TO_COUNTS)))
            elif cur == 0x0644 and float(val) > 0.0:
                struct.pack_into("<I", self._mem, 0x0158, int(round(float(val) * RAD_TO_COUNTS)))
            elif cur == 0x0648 and float(val) > 0.0:
                struct.pack_into("<I", self._mem, 0x015C, int(round(float(val) * RAD_TO_COUNTS)))
            pos += rdef.size
        return True

    # ==================== WG-CDNP v2 端口 0x10..0x14 处理器 ====================

    def _build_capability_unlocked(self) -> DeviceCapability:
        return DeviceCapability(
            proto_ver=WG_CDNP_PROTO_VER,
            ctrl_path_id=self._ctrl_path_id,
            elec_sensor_type=int(self._ext_regs.get(0x0502, self._elec_sensor_type)),
            feature_bits=self._feature_bits,
            schema_hash=WG_CDNP_SCHEMA_HASH,
            fast_loop_hz=20000,
            medium_loop_hz=1000,
            axis_count=self._axis_count,
            blackbox_depth=64,
            anticog_lut_size=len(self.anticog_lut),
            enc_inl_lut_size=len(self.enc_inl_lut),
            hw_rev=self._hw_rev,
            ext_reg_start=WG_CDNP_EXT_REG_BASE,
            ext_reg_end=WG_CDNP_EXT_REG_END,
        )

    def _build_diag_unlocked(self) -> DiagSnapshot:
        bb_frames = self._bb_frozen if self._bb_state == 2 else list(self._bb_ring)
        derate = 1.0 if self.temp_motor < 85.0 else max(0.25, 1.0 - (self.temp_motor - 85.0) / 30.0)
        if self._hw_rev == WG_HW_REV_WG_DUAL_R5:
            reg0 = self._r5_err & 0xFFFF
            reg1 = 0
            if self._r5_calibrated:
                reg1 |= 1 << 0
            if self._mem[0x0400] != 0 and self._fault_mask == 0:
                reg1 |= 1 << 1
            if self.temp_mos < 75.0:
                reg1 |= 1 << 2
            if 10.5 <= self.vbus <= 25.5 and not (self._fault_mask & (1 << 2)):
                reg1 |= 1 << 3
        else:
            reg0 = self._drv8323_reg0
            reg1 = self._drv8323_reg1
        return DiagSnapshot(
            active_faults=self._fault_mask,
            latched_faults=self._fault_mask,
            warn_flags=int(self._mem[0x0403]),
            drv8323_reg0=reg0,
            drv8323_reg1=reg1,
            fsm_state=3 if self._fault_mask else (2 if self._mem[0x0400] != 0 else 1),
            ctrl_mode=int(self._mem[0x0400]),
            bb_state=self._bb_state,
            bb_valid_frames=len(bb_frames),
            thermal_derate=derate,
            isr_avg_us=self._isr_avg_us,
            isr_max_us=self._isr_max_us,
            temp_mos_c=self.temp_mos,
            temp_motor_c=self.temp_motor,
            sync_armed=self._sync_armed,
        )

    def _handle_rpc_unlocked(self, f: KpcdFrame) -> None:
        if not f.payload:
            return
        cmd = f.payload[0]
        if cmd == WG_RPC_CMD_START and len(f.payload) >= 2:
            task_id = f.payload[1]
            if task_id == WG_RPC_TASK_REARM_BB:
                self._bb_frozen.clear()
                self._bb_state = 0
                self._bb_post_countdown = 0
                self._rpc_task_id = task_id
                self._rpc_state = WG_RPC_STATE_DONE
                self._rpc_progress = 100
                self._rpc_err = 0
                self._rpc_results = (0.0, 0.0, 0.0, 0.0)
                self._reply(f.src_mac, WG_CDNP_PORT_RPC, f.src_port, bytes((0, task_id)))
                return
            if task_id in (
                WG_RPC_TASK_CALIB_OFFSET,
                WG_RPC_TASK_CALIB_MOTOR,
                WG_RPC_TASK_CALIB_ENC,
                WG_RPC_TASK_CALIB_FLUX,
                WG_RPC_TASK_CALIB_COG,
                WG_RPC_TASK_CALIB_INERTIA,
                WG_RPC_TASK_RECALC_LQR,
                WG_RPC_TASK_FULL_MOTOR_ID,
            ):
                self._rpc_task_id = task_id
                self._rpc_state = WG_RPC_STATE_DONE
                self._rpc_progress = 100
                self._rpc_err = 0
                if task_id == WG_RPC_TASK_CALIB_OFFSET:
                    self._r5_calibrated = True
                    self._rpc_results = (2047.5, 2048.1, 2047.9, 0.0)
                elif task_id == WG_RPC_TASK_CALIB_MOTOR:
                    self._rpc_results = (self.rs, self.ls, self.ls, 0.0)
                elif task_id == WG_RPC_TASK_CALIB_ENC:
                    struct.pack_into("<H", self._mem, 0x00F2, 12345)
                    self._rpc_results = (12345 * COUNTS_TO_RAD, 1.0, float(self.pole_pairs), 0.0)
                elif task_id == WG_RPC_TASK_CALIB_FLUX:
                    self._rpc_results = (self.flux, self.kt, 0.0, 0.0)
                elif task_id == WG_RPC_TASK_CALIB_COG:
                    lut_b = bytes((v & 0xFF) for v in self.anticog_lut)
                    crc = crc16_modbus(lut_b)
                    struct.pack_into("<H", self._mem, 0x00E6, crc)
                    self._mem[0x00E0] = 1
                    self._ext_regs[0x0624] = 1
                    self._rpc_results = (float(self._ext_regs.get(0x0628, 0.22)), float(crc), 0.0, 0.0)
                elif task_id == WG_RPC_TASK_CALIB_INERTIA:
                    self._rpc_results = (self.inertia_j, self.damping_b, 0.0, 0.0)
                elif task_id == WG_RPC_TASK_RECALC_LQR:
                    self._rpc_results = (
                        float(self._ext_regs.get(0x0544, 6.5)),
                        float(self._ext_regs.get(0x0548, 0.68)),
                        float(self._ext_regs.get(0x054C, 4.2)),
                        self.inertia_j / max(self.kt, 1e-6),
                    )
                elif task_id == WG_RPC_TASK_FULL_MOTOR_ID:
                    self._r5_calibrated = True
                    self._mem[0x0400] = KPCD_STATE_IDLE
                    struct.pack_into("<H", self._mem, 0x00F2, 12800)
                    self._ext_regs[0x0500] = self.pole_pairs
                    self._ext_regs[0x0504] = self.rs
                    self._ext_regs[0x050C] = self.rs
                    self._ext_regs[0x0510] = self.ls
                    self._ext_regs[0x0514] = self.ls
                    self._ext_regs[0x0518] = self.flux
                    self._ext_regs[0x0528] = self.inertia_j
                    self._ext_regs[0x052C] = self.damping_b
                    self.saved_flash_count += 1
                    self._mem[0x000D] = 1
                    self._rpc_results = (self.rs, self.ls, self.flux, self.inertia_j)
                self._reply(f.src_mac, WG_CDNP_PORT_RPC, f.src_port, bytes((0, task_id)))
                return
            self._reply(f.src_mac, WG_CDNP_PORT_RPC, f.src_port, bytes((1, task_id)))
        elif cmd == WG_RPC_CMD_STATUS:
            resp = struct.pack(
                "<BBBBBffff",
                0,
                self._rpc_task_id,
                self._rpc_state,
                self._rpc_progress,
                self._rpc_err,
                *self._rpc_results,
            )
            self._reply(f.src_mac, WG_CDNP_PORT_RPC, f.src_port, resp)
        elif cmd == WG_RPC_CMD_ABORT:
            self._rpc_state = WG_RPC_STATE_IDLE
            self._mem[0x0400] = KPCD_STATE_IDLE
            self._reply(f.src_mac, WG_CDNP_PORT_RPC, f.src_port, b"\x00")
        else:
            self._reply(f.src_mac, WG_CDNP_PORT_RPC, f.src_port, b"\x01")

    def _get_blob_bytes_unlocked(self, blob_id: int) -> tuple[bytes, int] | None:
        if blob_id == WG_BLOB_ID_BLACKBOX:
            frames = self._bb_frozen if self._bb_state == 2 else list(self._bb_ring)
            return pack_blackbox_blob(frames), self._bb_state
        if blob_id == WG_BLOB_ID_ANTICOG_LUT:
            raw = struct.pack(f"<{len(self.anticog_lut)}b", *self.anticog_lut)
            return raw, (1 if self._mem[0x00E0] != 0 else 0)
        if blob_id == WG_BLOB_ID_ENC_INL_LUT:
            raw = struct.pack(f"<{len(self.enc_inl_lut)}b", *self.enc_inl_lut)
            return raw, int(self._ext_regs.get(0x062C, 0))
        return None

    def _handle_blob_unlocked(self, f: KpcdFrame) -> None:
        if len(f.payload) < 2:
            return
        cmd, bid = f.payload[0], f.payload[1]
        if cmd == WG_BLOB_CMD_INFO:
            got = self._get_blob_bytes_unlocked(bid)
            if got is None:
                self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, b"\x01")
                return
            raw, extra = got
            crc = crc16_modbus(raw) if raw else 0xFFFF
            resp = struct.pack("<BBIHH", 0, bid, len(raw), crc, extra & 0xFFFF)
            self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, resp)
        elif cmd == WG_BLOB_CMD_READ and len(f.payload) >= 5:
            off, rlen = struct.unpack("<HB", f.payload[2:5])
            got = self._get_blob_bytes_unlocked(bid)
            if got is None or rlen == 0 or rlen > WG_CDNP_BLOB_MAX_CHUNK or off + rlen > len(got[0]):
                self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, b"\x01")
                return
            self._reply(
                f.src_mac,
                WG_CDNP_PORT_BLOB,
                f.src_port,
                struct.pack("<BH", 0, off) + got[0][off : off + rlen],
            )
        elif cmd == WG_BLOB_CMD_WRITE and len(f.payload) > 4:
            off = struct.unpack("<H", f.payload[2:4])[0]
            chunk = f.payload[4:]
            limit = 256 if bid == WG_BLOB_ID_ANTICOG_LUT else (64 if bid == WG_BLOB_ID_ENC_INL_LUT else 0)
            if limit == 0 or off + len(chunk) > limit:
                self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, b"\x01")
                return
            if self._blob_stage_id != bid:
                self._blob_stage[:] = b"\x00" * len(self._blob_stage)
                self._blob_stage_id = bid
                self._blob_stage_len = 0
            self._blob_stage[off : off + len(chunk)] = chunk
            self._blob_stage_len = max(self._blob_stage_len, off + len(chunk))
            self._reply(
                f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, struct.pack("<BHH", 0, off, len(chunk))
            )
        elif cmd == WG_BLOB_CMD_COMMIT and len(f.payload) >= 4:
            exp_crc = struct.unpack("<H", f.payload[2:4])[0]
            if self._blob_stage_id != bid:
                self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, struct.pack("<BH", 1, 0))
                return
            if bid == WG_BLOB_ID_ANTICOG_LUT:
                raw = bytes(self._blob_stage[:256])
                act_crc = crc16_modbus(raw)
                if act_crc != exp_crc:
                    self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, struct.pack("<BH", 2, act_crc))
                    return
                self.anticog_lut = list(struct.unpack("<256b", raw))
                struct.pack_into("<H", self._mem, 0x00E6, act_crc)
                if len(f.payload) >= 8:
                    max_iq = struct.unpack("<f", f.payload[4:8])[0]
                    self._ext_regs[0x0628] = max_iq
                    cur_scale = struct.unpack("<f", self._mem[0x00A4:0x00A8])[0] or DEFAULT_CUR_SCALE
                    struct.pack_into("<H", self._mem, 0x00E2, max(0, min(65535, int(round(max_iq / cur_scale)))))
                self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, struct.pack("<BH", 0, act_crc))
                return
            if bid == WG_BLOB_ID_ENC_INL_LUT:
                raw = bytes(self._blob_stage[:64])
                act_crc = crc16_modbus(raw)
                if act_crc != exp_crc:
                    self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, struct.pack("<BH", 2, act_crc))
                    return
                self.enc_inl_lut = list(struct.unpack("<64b", raw))
                if len(f.payload) >= 8:
                    self._ext_regs[0x0630] = struct.unpack("<f", f.payload[4:8])[0]
                self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, struct.pack("<BH", 0, act_crc))
                return
            self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, struct.pack("<BH", 1, 0))
        else:
            self._reply(f.src_mac, WG_CDNP_PORT_BLOB, f.src_port, b"\x01")

    def _apply_sync_target_unlocked(self, state: int, target: float, aux: float) -> None:
        cur_scale = struct.unpack("<f", self._mem[0x00A4:0x00A8])[0] or DEFAULT_CUR_SCALE
        self._mem[0x0400] = state & 0xFF
        if state == KPCD_STATE_IDLE:
            return
        if state == KPCD_STATE_OPENLOOP_V:
            vq = max(-32768, min(32767, int(round(target / max(self.vbus, 1.0) * 32768.0))))
            struct.pack_into("<hh", self._mem, 0x044C, vq, 0)
        elif state == KPCD_STATE_CURRENT:
            iq_cnt = max(-32768, min(32767, int(round(target / cur_scale))))
            struct.pack_into("<h", self._mem, 0x0448, iq_cnt)
        elif state == KPCD_STATE_SPEED:
            struct.pack_into("<i", self._mem, 0x0444, int(round(target * RAD_TO_COUNTS)))
        elif state == KPCD_STATE_POSITION:
            struct.pack_into("<i", self._mem, 0x0440, int(round(target * RAD_TO_COUNTS)))
        elif state == KPCD_STATE_TP_PROFILE:
            struct.pack_into("<i", self._mem, 0x0150, int(round(target * RAD_TO_COUNTS)))
        elif state == KPCD_STATE_IMPEDANCE:
            struct.pack_into("<i", self._mem, 0x0440, int(round(target * RAD_TO_COUNTS)))
            iq_ff = max(-32768, min(32767, int(round(aux / cur_scale))))
            struct.pack_into("<h", self._mem, 0x0452, iq_ff)

    def _handle_sync_unlocked(self, f: KpcdFrame) -> None:
        if not f.payload:
            return
        is_bcast = f.dst_mac == KPCD_MAC_BROADCAST
        cmd = f.payload[0]
        if cmd == WG_SYNC_CMD_ARM_TARGET and len(f.payload) >= 6:
            self._sync_state = f.payload[1]
            self._sync_target = struct.unpack("<f", f.payload[2:6])[0]
            self._sync_aux = struct.unpack("<f", f.payload[6:10])[0] if len(f.payload) >= 10 else 0.0
            self._sync_armed = True
            if not is_bcast:
                self._reply(f.src_mac, WG_CDNP_PORT_SYNC, f.src_port, bytes((0, 1)))
        elif cmd == WG_SYNC_CMD_EXEC_SYNC:
            seq = struct.unpack("<H", f.payload[1:3])[0] if len(f.payload) >= 3 else 0
            executed = 0
            if self._sync_armed:
                self._sync_armed = False
                self._sync_last_seq = seq
                self._apply_sync_target_unlocked(self._sync_state, self._sync_target, self._sync_aux)
                executed = 1
            if not is_bcast:
                self._reply(f.src_mac, WG_CDNP_PORT_SYNC, f.src_port, struct.pack("<BBH", 0, executed, seq))
        elif cmd == WG_SYNC_CMD_DISARM:
            self._sync_armed = False
            if not is_bcast:
                self._reply(f.src_mac, WG_CDNP_PORT_SYNC, f.src_port, b"\x00")
        elif not is_bcast:
            self._reply(f.src_mac, WG_CDNP_PORT_SYNC, f.src_port, b"\x01")

    # ==================== 字节收发与 KPCD/WG-CDNP 从机协议分发 ====================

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
                if rlen > 250:
                    self._reply(f.src_mac, KPCD_PORT_REG, f.src_port, bytes((self._ret8(1),)))
                    return
                if off >= WG_CDNP_EXT_REG_BASE:
                    ext_data = self._read_ext_bytes_unlocked(
                        off, rlen, is_default=(sub == KPCD_REG_CMD_READ_DFT)
                    )
                    if ext_data is None:
                        self._reply(f.src_mac, KPCD_PORT_REG, f.src_port, bytes((self._ret8(1),)))
                    else:
                        self._reply(f.src_mac, KPCD_PORT_REG, f.src_port, bytes((self._ret8(0),)) + ext_data)
                    return
                if off + rlen > REG_MEM_SIZE:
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
                if off >= WG_CDNP_EXT_REG_BASE:
                    ok = self._write_ext_bytes_unlocked(off, wdata)
                    err = 0 if ok else 1
                elif off + len(wdata) > REG_MEM_SIZE:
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

        elif f.dst_port == WG_CDNP_PORT_CAPABILITY:
            self._reply(
                f.src_mac,
                WG_CDNP_PORT_CAPABILITY,
                f.src_port,
                encode_capability(self._build_capability_unlocked()),
            )

        elif f.dst_port == WG_CDNP_PORT_DIAG:
            self._reply(
                f.src_mac,
                WG_CDNP_PORT_DIAG,
                f.src_port,
                encode_diag(self._build_diag_unlocked()),
            )

        elif f.dst_port == WG_CDNP_PORT_RPC:
            self._handle_rpc_unlocked(f)

        elif f.dst_port == WG_CDNP_PORT_BLOB:
            self._handle_blob_unlocked(f)

        elif f.dst_port == WG_CDNP_PORT_SYNC:
            self._handle_sync_unlocked(f)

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
            self._drv8323_reg0 = 0
            self._drv8323_reg1 = 0
            self._r5_err = 0
            self._mem[0x0402] = 0
        if overlaps(0x03FE, 1):
            cmd = self._mem[0x03FE]
            self._mem[0x03FE] = 0
            if cmd == 0x80:
                raw_pos_cnt = int(round(self.pos_rad * RAD_TO_COUNTS))
                struct.pack_into("<i", self._mem, 0x00F4, raw_pos_cnt)
                struct.pack_into("<i", self._mem, 0x0440, 0)
                struct.pack_into("<i", self._mem, 0x0150, 0)
                self._tp_pos_rad = self.pos_rad
            elif cmd == 0x01:
                struct.pack_into("<H", self._mem, 0x00F2, 12345)
        if overlaps(0x00E0, 4) and self._mem[0x00E0] != 0:
            lut_bytes = bytes((v & 0xFF) for v in self.anticog_lut)
            struct.pack_into("<H", self._mem, 0x00E6, crc16_modbus(lut_bytes))
            if struct.unpack("<H", self._mem[0x00E2:0x00E4])[0] == 0:
                struct.pack_into("<H", self._mem, 0x00E2, 220)
        if overlaps(0x00B0, 1) and self._mem[0x00B0] == 0:
            struct.pack_into("<HHHHHH", self._mem, 0x00B2, 948, 3148, 952, 3144, 946, 3150)

    def get_register_value(self, name: str) -> int | float:
        rdef = REG_BY_NAME[name]
        with self._lock:
            if rdef.offset >= WG_CDNP_EXT_REG_BASE:
                return self._read_ext_live_val_unlocked(rdef.offset)
            return rdef.decode(self._mem[rdef.offset : rdef.offset + rdef.size])
