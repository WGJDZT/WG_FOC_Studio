"""WG-CDNP v2 协议编解码器、数据结构与帧构造函数（纯 Python 零 Qt 依赖，100% 对齐 WG_FOC/comm/wg_cdnp.c）。"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from dataclasses import dataclass

from .blackbox import BlackboxCapture, BlackboxFrame
from .kpcd_protocol import (
    KPCD_MAC_BROADCAST,
    KPCD_MAC_HOST_DEFAULT,
    KPCD_MAC_SLAVE_DEFAULT,
    KpcdFrame,
    pack_kpcd_frame,
)
from .wg_cdnp_defs import (
    WG_BLOB_CMD_COMMIT,
    WG_BLOB_CMD_INFO,
    WG_BLOB_CMD_READ,
    WG_BLOB_CMD_WRITE,
    WG_BLOB_ID_ANTICOG_LUT,
    WG_BLOB_ID_BLACKBOX,
    WG_BLOB_ID_ENC_INL_LUT,
    WG_BLOB_ID_NV_PARAMS,
    WG_BLOB_NAMES,
    WG_CAP_FLOAT,
    WG_CAP_LABELS,
    WG_CDNP_EXT_REG_BASE,
    WG_CDNP_EXT_REG_END,
    WG_CDNP_PORT_BLOB,
    WG_CDNP_PORT_CAPABILITY,
    WG_CDNP_PORT_DIAG,
    WG_CDNP_PORT_NAMES,
    WG_CDNP_PORT_RPC,
    WG_CDNP_PORT_SYNC,
    WG_CDNP_SCHEMA_HASH,
    WG_HW_REV_NAMES,
    WG_HW_REV_WG_DUAL_R5,
    WG_RPC_CMD_ABORT,
    WG_RPC_CMD_START,
    WG_RPC_CMD_STATUS,
    WG_RPC_TASK_NAMES,
    WG_SCOPE_SIGNALS,
    WG_SENSOR_TYPE_ABZ_ENCODER,
    WG_SENSOR_TYPE_DIGITAL_HALL,
    WG_SENSOR_TYPE_LINEAR_HALL,
    WG_SENSOR_TYPE_SPI_ENCODER,
    WG_SYNC_CMD_ARM_TARGET,
    WG_SYNC_CMD_DISARM,
    WG_SYNC_CMD_EXEC_SYNC,
)

WG_CDNP_CAPABILITY_LEN = 32
WG_CDNP_DIAG_LEN = 32
WG_CDNP_BLOB_MAX_CHUNK = 224
WG_BB_WIRE_FRAME_SIZE = 32
WG_SI_TELEMETRY_BASE = 0x0700
WG_SI_TELEMETRY_LEN = 64

WG_CTRL_PATH_NAMES: dict[int, str] = {
    1: "CASCADE_PID",
    2: "HYBRID_LQR",
    3: "ADRC",
}
WG_CTRL_PATH_IDS: dict[str, int] = {v: k for k, v in WG_CTRL_PATH_NAMES.items()}

WG_SENSOR_TYPE_NAMES: dict[int, str] = {
    WG_SENSOR_TYPE_SPI_ENCODER: "SPI 磁编码器 (SPI Encoder)",
    WG_SENSOR_TYPE_LINEAR_HALL: "线性霍尔 (Linear Hall)",
    WG_SENSOR_TYPE_ABZ_ENCODER: "ABZ 正交编码器",
    WG_SENSOR_TYPE_DIGITAL_HALL: "120° 开关霍尔 (Hall120)",
}

WG_RPC_STATE_IDLE = 0
WG_RPC_STATE_RUNNING = 1
WG_RPC_STATE_DONE = 2
WG_RPC_STATE_ERROR = 3

WG_RPC_STATE_NAMES: dict[int, str] = {
    WG_RPC_STATE_IDLE: "空闲 (IDLE)",
    WG_RPC_STATE_RUNNING: "运行中 (RUNNING)",
    WG_RPC_STATE_DONE: "已完成 (DONE)",
    WG_RPC_STATE_ERROR: "出错 (ERROR)",
}

WG_BB_STATE_NAMES: dict[int, str] = {
    0: "循环待命 (ARMED)",
    1: "故障后置采集 (POST)",
    2: "已冻结待导出 (FROZEN)",
}

WG_SCOPE_SIG_BY_ID: dict[int, tuple[str, str]] = {
    sig_id: (name, desc) for sig_id, name, desc in WG_SCOPE_SIGNALS
}

_CAP_STRUCT = struct.Struct("<HBBIIIIBBHHHI")
_DIAG_STRUCT = struct.Struct("<IIIHHBBBBHHHhhBB")
_RPC_STATUS_STRUCT = struct.Struct("<BBBBBffff")
_BLOB_INFO_STRUCT = struct.Struct("<BBIHH")
_BB_FRAME_STRUCT = struct.Struct("<fffffffI")
_SI_TEL_STRUCT = struct.Struct("<ffffffffifffffII")


@dataclass(frozen=True)
class DeviceCapability:
    """端口 0x10 返回的 32 字节设备能力自发现快照。"""

    proto_ver: int
    ctrl_path_id: int
    elec_sensor_type: int
    feature_bits: int
    schema_hash: int
    fast_loop_hz: int
    medium_loop_hz: int
    axis_count: int
    blackbox_depth: int
    anticog_lut_size: int
    enc_inl_lut_size: int
    hw_rev: int
    ext_reg_start: int = WG_CDNP_EXT_REG_BASE
    ext_reg_end: int = WG_CDNP_EXT_REG_END

    @property
    def ctrl_path_name(self) -> str:
        return WG_CTRL_PATH_NAMES.get(self.ctrl_path_id, f"PATH_{self.ctrl_path_id}")

    @property
    def elec_sensor_name(self) -> str:
        return WG_SENSOR_TYPE_NAMES.get(self.elec_sensor_type, f"SENSOR_{self.elec_sensor_type}")

    @property
    def is_float(self) -> bool:
        return bool(self.feature_bits & WG_CAP_FLOAT)

    @property
    def is_wg_dual_r5(self) -> bool:
        return self.hw_rev == WG_HW_REV_WG_DUAL_R5

    @property
    def board_name(self) -> str:
        return WG_HW_REV_NAMES.get(self.hw_rev, f"HW {self.hw_rev_str}")

    @property
    def precision_label(self) -> str:
        return "FLOAT" if self.is_float else "IQ20"

    @property
    def schema_matches(self) -> bool:
        return self.schema_hash == WG_CDNP_SCHEMA_HASH

    @property
    def proto_ver_str(self) -> str:
        return f"v{(self.proto_ver >> 8) & 0xFF}.{self.proto_ver & 0xFF}"

    @property
    def hw_rev_str(self) -> str:
        maj = (self.hw_rev >> 8) & 0xFF
        min_v = (self.hw_rev >> 4) & 0x0F
        patch = self.hw_rev & 0x0F
        if maj > 0:
            return f"v{maj}.{min_v}.{patch}"
        return f"0x{self.hw_rev:04X}"

    def has_feature(self, flag: int) -> bool:
        return bool(self.feature_bits & flag)

    def enabled_feature_names(self) -> list[str]:
        return [name for bit, name, _ in WG_CAP_LABELS if self.feature_bits & bit]

    def summary_badges(self) -> list[str]:
        """生成紧凑能力徽章列表（供侧边栏/状态栏展示）。"""
        khz = f"{self.fast_loop_hz / 1000.0:.0f}kHz" if self.fast_loop_hz >= 1000 else f"{self.fast_loop_hz}Hz"
        hw_badge = f"WG Dual R5 · {self.axis_count}轴" if self.is_wg_dual_r5 else self.hw_rev_str
        return [
            f"WG-CDNP {self.proto_ver_str}",
            self.ctrl_path_name,
            self.precision_label,
            khz,
            hw_badge,
        ]


@dataclass(frozen=True)
class DiagSnapshot:
    """端口 0x13 返回的 32 字节硬件故障、DRV8323RS SPI、温升降额与 ISR 耗时快照。"""

    active_faults: int
    latched_faults: int
    warn_flags: int
    drv8323_reg0: int
    drv8323_reg1: int
    fsm_state: int
    ctrl_mode: int
    bb_state: int
    bb_valid_frames: int
    thermal_derate: float
    isr_avg_us: int
    isr_max_us: int
    temp_mos_c: float
    temp_motor_c: float
    sync_armed: bool

    @property
    def bb_state_name(self) -> str:
        return WG_BB_STATE_NAMES.get(self.bb_state, f"STATE_{self.bb_state}")


@dataclass(frozen=True)
class RpcStatus:
    """端口 0x11 STATUS 子命令返回的异步任务进度与四路 SI 辨识结果。"""

    task_id: int
    state: int
    progress_pct: int
    err_code: int
    results: tuple[float, float, float, float]

    @property
    def task_name(self) -> str:
        return WG_RPC_TASK_NAMES.get(self.task_id, f"TASK_{self.task_id}")

    @property
    def state_name(self) -> str:
        return WG_RPC_STATE_NAMES.get(self.state, f"STATE_{self.state}")


@dataclass(frozen=True)
class BlobInfo:
    """端口 0x12 INFO 子命令返回的大对象元数据。"""

    blob_id: int
    total_bytes: int
    crc16: int
    extra: int

    @property
    def blob_name(self) -> str:
        return WG_BLOB_NAMES.get(self.blob_id, f"BLOB_{self.blob_id}")


@dataclass(frozen=True)
class SiTelemetryBlock:
    """一次读取 0x0700..0x073F (64B) 解析出的全物理 SI 遥测快照。"""

    id_a: float
    iq_a: float
    id_ref_a: float
    iq_ref_a: float
    ud_v: float
    uq_v: float
    elec_angle_rad: float
    mech_angle_rad: float
    mech_turns: int
    mech_speed_rad_s: float
    vbus_v: float
    ibus_a: float
    temp_mos_c: float
    temp_motor_c: float
    fault_flags: int
    isr_us_max: int


# ==================== 二进制编解码器（与 WG_FOC/comm/wg_cdnp.c 逐字节对齐） ====================


def decode_capability(payload: bytes) -> DeviceCapability:
    """解码端口 0x10 32 字节能力自发现应答载荷。"""
    if len(payload) < WG_CDNP_CAPABILITY_LEN:
        raise ValueError(f"CAPABILITY 载荷长度不足: {len(payload)} < {WG_CDNP_CAPABILITY_LEN}")
    (
        proto_ver,
        ctrl_path_id,
        elec_sensor_type,
        feature_bits,
        schema_hash,
        fast_hz,
        med_hz,
        axis_count,
        bb_depth,
        anticog_sz,
        inl_sz,
        hw_rev,
        ext_range,
    ) = _CAP_STRUCT.unpack_from(payload, 0)
    return DeviceCapability(
        proto_ver=proto_ver,
        ctrl_path_id=ctrl_path_id,
        elec_sensor_type=elec_sensor_type,
        feature_bits=feature_bits,
        schema_hash=schema_hash,
        fast_loop_hz=fast_hz,
        medium_loop_hz=med_hz,
        axis_count=axis_count,
        blackbox_depth=bb_depth,
        anticog_lut_size=anticog_sz,
        enc_inl_lut_size=inl_sz,
        hw_rev=hw_rev,
        ext_reg_start=(ext_range >> 16) & 0xFFFF,
        ext_reg_end=ext_range & 0xFFFF,
    )


def encode_capability(cap: DeviceCapability) -> bytes:
    """编码 32 字节端口 0x10 能力自发现应答（供虚拟仿真与测试使用）。"""
    ext_range = ((cap.ext_reg_start & 0xFFFF) << 16) | (cap.ext_reg_end & 0xFFFF)
    return _CAP_STRUCT.pack(
        cap.proto_ver & 0xFFFF,
        cap.ctrl_path_id & 0xFF,
        cap.elec_sensor_type & 0xFF,
        cap.feature_bits & 0xFFFFFFFF,
        cap.schema_hash & 0xFFFFFFFF,
        cap.fast_loop_hz & 0xFFFFFFFF,
        cap.medium_loop_hz & 0xFFFFFFFF,
        cap.axis_count & 0xFF,
        cap.blackbox_depth & 0xFF,
        cap.anticog_lut_size & 0xFFFF,
        cap.enc_inl_lut_size & 0xFFFF,
        cap.hw_rev & 0xFFFF,
        ext_range & 0xFFFFFFFF,
    )


def decode_diag(payload: bytes) -> DiagSnapshot:
    """解码端口 0x13 32 字节诊断快照载荷。"""
    if len(payload) < WG_CDNP_DIAG_LEN:
        raise ValueError(f"DIAG 载荷长度不足: {len(payload)} < {WG_CDNP_DIAG_LEN}")
    (
        active_f,
        latched_f,
        warns,
        drv0,
        drv1,
        fsm_st,
        ctrl_md,
        bb_st,
        bb_cnt,
        derate_q15,
        isr_avg,
        isr_max,
        t_mos_d10,
        t_mot_d10,
        sync_armed,
        _rsv,
    ) = _DIAG_STRUCT.unpack_from(payload, 0)
    return DiagSnapshot(
        active_faults=active_f,
        latched_faults=latched_f,
        warn_flags=warns,
        drv8323_reg0=drv0,
        drv8323_reg1=drv1,
        fsm_state=fsm_st,
        ctrl_mode=ctrl_md,
        bb_state=bb_st,
        bb_valid_frames=bb_cnt,
        thermal_derate=derate_q15 / 32768.0,
        isr_avg_us=isr_avg,
        isr_max_us=isr_max,
        temp_mos_c=t_mos_d10 * 0.1,
        temp_motor_c=t_mot_d10 * 0.1,
        sync_armed=bool(sync_armed),
    )


def encode_diag(diag: DiagSnapshot) -> bytes:
    """编码 32 字节端口 0x13 诊断快照（供虚拟仿真与测试使用）。"""
    derate_q15 = max(0, min(32768, int(round(diag.thermal_derate * 32768.0))))
    return _DIAG_STRUCT.pack(
        diag.active_faults & 0xFFFFFFFF,
        diag.latched_faults & 0xFFFFFFFF,
        diag.warn_flags & 0xFFFFFFFF,
        diag.drv8323_reg0 & 0xFFFF,
        diag.drv8323_reg1 & 0xFFFF,
        diag.fsm_state & 0xFF,
        diag.ctrl_mode & 0xFF,
        diag.bb_state & 0xFF,
        diag.bb_valid_frames & 0xFF,
        derate_q15,
        diag.isr_avg_us & 0xFFFF,
        diag.isr_max_us & 0xFFFF,
        max(-32768, min(32767, int(round(diag.temp_mos_c * 10.0)))),
        max(-32768, min(32767, int(round(diag.temp_motor_c * 10.0)))),
        1 if diag.sync_armed else 0,
        0,
    )


def decode_rpc_status(payload: bytes) -> RpcStatus:
    """解码端口 0x11 STATUS 应答（21 字节: err + task_id + state + progress + err_code + 4*f32）。"""
    if len(payload) < _RPC_STATUS_STRUCT.size:
        raise ValueError(f"RPC STATUS 载荷长度不足: {len(payload)} < {_RPC_STATUS_STRUCT.size}")
    err, task_id, state, progress, err_code, r0, r1, r2, r3 = _RPC_STATUS_STRUCT.unpack_from(payload, 0)
    if err != 0:
        raise ValueError(f"RPC STATUS 返回错误码: {err}")
    return RpcStatus(
        task_id=task_id,
        state=state,
        progress_pct=progress,
        err_code=err_code,
        results=(float(r0), float(r1), float(r2), float(r3)),
    )


def decode_blob_info(payload: bytes) -> BlobInfo:
    """解码端口 0x12 INFO 应答（10 字节: err + blob_id + total_u32 + crc16_u16 + extra_u16）。"""
    if len(payload) < _BLOB_INFO_STRUCT.size:
        raise ValueError(f"BLOB INFO 载荷长度不足: {len(payload)} < {_BLOB_INFO_STRUCT.size}")
    err, blob_id, total_bytes, crc16, extra = _BLOB_INFO_STRUCT.unpack_from(payload, 0)
    if err != 0:
        raise ValueError(f"BLOB INFO 返回错误码: {err}")
    return BlobInfo(blob_id=blob_id, total_bytes=total_bytes, crc16=crc16, extra=extra)


def parse_blackbox_blob(raw: bytes) -> BlackboxCapture:
    """将端口 0x12 BLOB_ID=1 拉取的二进制黑匣子字节流解析为 BlackboxCapture（每帧 32B）。"""
    count = len(raw) // WG_BB_WIRE_FRAME_SIZE
    frames: list[BlackboxFrame] = []
    for idx in range(count):
        id_a, iq_a, ud_v, uq_v, vbus_v, elec_ang, mech_spd, fault = _BB_FRAME_STRUCT.unpack_from(
            raw, idx * WG_BB_WIRE_FRAME_SIZE
        )
        frames.append(
            BlackboxFrame(
                idx=idx,
                id_a=float(id_a),
                iq_a=float(iq_a),
                ud_v=float(ud_v),
                uq_v=float(uq_v),
                vbus_v=float(vbus_v),
                elec_angle_rad=float(elec_ang),
                mech_speed_rad_s=float(mech_spd),
                fault_flags=int(fault),
            )
        )
    return BlackboxCapture(frames=frames)


def pack_blackbox_blob(frames: Sequence[BlackboxFrame]) -> bytes:
    """将 BlackboxFrame 序列打包为标准 32B/帧二进制线缆字节流。"""
    out = bytearray(len(frames) * WG_BB_WIRE_FRAME_SIZE)
    for idx, f in enumerate(frames):
        _BB_FRAME_STRUCT.pack_into(
            out,
            idx * WG_BB_WIRE_FRAME_SIZE,
            float(f.id_a),
            float(f.iq_a),
            float(f.ud_v),
            float(f.uq_v),
            float(f.vbus_v),
            float(f.elec_angle_rad),
            float(f.mech_speed_rad_s),
            int(f.fault_flags) & 0xFFFFFFFF,
        )
    return bytes(out)


def parse_si_telemetry_block(raw64: bytes) -> SiTelemetryBlock:
    """解析 0x0700..0x073F 连续 64 字节全物理 SI 遥测块。"""
    if len(raw64) < WG_SI_TELEMETRY_LEN:
        raise ValueError(f"SI 遥测块长度不足: {len(raw64)} < {WG_SI_TELEMETRY_LEN}")
    vals = _SI_TEL_STRUCT.unpack_from(raw64, 0)
    return SiTelemetryBlock(
        id_a=float(vals[0]),
        iq_a=float(vals[1]),
        id_ref_a=float(vals[2]),
        iq_ref_a=float(vals[3]),
        ud_v=float(vals[4]),
        uq_v=float(vals[5]),
        elec_angle_rad=float(vals[6]),
        mech_angle_rad=float(vals[7]),
        mech_turns=int(vals[8]),
        mech_speed_rad_s=float(vals[9]),
        vbus_v=float(vals[10]),
        ibus_a=float(vals[11]),
        temp_mos_c=float(vals[12]),
        temp_motor_c=float(vals[13]),
        fault_flags=int(vals[14]),
        isr_us_max=int(vals[15]),
    )


# ==================== WG-CDNP v2 端口 0x10..0x14 帧构造函数 ====================


def build_capability_request(
    dst_mac: int = KPCD_MAC_SLAVE_DEFAULT,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x10 设备能力自发现请求帧。"""
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_CAPABILITY, b"")


def build_diag_request(
    dst_mac: int = KPCD_MAC_SLAVE_DEFAULT,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x13 实时硬件诊断快照请求帧。"""
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_DIAG, b"")


def build_rpc_start(
    dst_mac: int,
    task_id: int,
    args: bytes = b"",
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x11 启动异步校准/系统任务请求帧。"""
    payload = bytes((WG_RPC_CMD_START, task_id & 0xFF)) + args
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_RPC, payload)


def build_rpc_status(
    dst_mac: int,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x11 查询当前 RPC 任务状态与结果帧。"""
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_RPC, bytes((WG_RPC_CMD_STATUS,)))


def build_rpc_abort(
    dst_mac: int,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x11 中止正在执行的 RPC 任务帧。"""
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_RPC, bytes((WG_RPC_CMD_ABORT,)))


def build_blob_info(
    dst_mac: int,
    blob_id: int,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x12 查询大对象总长度与 CRC16 请求帧。"""
    payload = bytes((WG_BLOB_CMD_INFO, blob_id & 0xFF))
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_BLOB, payload)


def build_blob_read(
    dst_mac: int,
    blob_id: int,
    offset: int,
    length: int,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x12 分片读取请求帧。"""
    payload = struct.pack("<BBHB", WG_BLOB_CMD_READ, blob_id & 0xFF, offset & 0xFFFF, length & 0xFF)
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_BLOB, payload)


def build_blob_write(
    dst_mac: int,
    blob_id: int,
    offset: int,
    chunk: bytes,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x12 分片写入暂存区请求帧。"""
    payload = struct.pack("<BBH", WG_BLOB_CMD_WRITE, blob_id & 0xFF, offset & 0xFFFF) + chunk
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_BLOB, payload)


def build_blob_commit(
    dst_mac: int,
    blob_id: int,
    expected_crc16: int,
    *,
    opt_f32: float | None = None,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x12 CRC16 校验并原子提交请求帧（可选附带满量程标定 float）。"""
    payload = struct.pack("<BBH", WG_BLOB_CMD_COMMIT, blob_id & 0xFF, expected_crc16 & 0xFFFF)
    if opt_f32 is not None:
        payload += struct.pack("<f", float(opt_f32))
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_BLOB, payload)


def build_sync_arm(
    dst_mac: int,
    kpcd_state: int,
    target_si: float,
    *,
    aux_si: float | None = None,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x14 预装目标模式与物理 SI 目标值请求帧。"""
    payload = struct.pack("<BBf", WG_SYNC_CMD_ARM_TARGET, kpcd_state & 0xFF, float(target_si))
    if aux_si is not None:
        payload += struct.pack("<f", float(aux_si))
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_SYNC, payload)


def build_sync_exec(
    dst_mac: int = KPCD_MAC_BROADCAST,
    seq: int = 0,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x14 同步触发执行帧（默认发往 0xFF 广播地址，所有已预装轴静默齐发）。"""
    payload = struct.pack("<BH", WG_SYNC_CMD_EXEC_SYNC, seq & 0xFFFF)
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_SYNC, payload)


def build_sync_disarm(
    dst_mac: int = KPCD_MAC_BROADCAST,
    *,
    src_mac: int = KPCD_MAC_HOST_DEFAULT,
    src_port: int = 0x40,
) -> bytes:
    """构造端口 0x14 撤销预装目标帧。"""
    return pack_kpcd_frame(src_mac, dst_mac, src_port, WG_CDNP_PORT_SYNC, bytes((WG_SYNC_CMD_DISARM,)))


def describe_wg_cdnp_frame(frame: KpcdFrame) -> str | None:
    """将 WG-CDNP v2 端口 0x10..0x14 帧解码为人类可读中文摘要（供协议抓包器使用）。"""
    sport = frame.service_port
    if sport not in WG_CDNP_PORT_NAMES:
        return None
    pname = WG_CDNP_PORT_NAMES[sport]
    p = frame.payload

    if sport == WG_CDNP_PORT_CAPABILITY:
        if frame.is_reply and len(p) >= WG_CDNP_CAPABILITY_LEN:
            cap = decode_capability(p)
            return (
                f"{pname} 应答: {cap.ctrl_path_name}/{cap.precision_label} "
                f"{cap.fast_loop_hz // 1000}kHz hash=0x{cap.schema_hash:08X} {cap.hw_rev_str}"
            )
        return f"{pname} 查询设备编译能力与 Schema 哈希"

    if sport == WG_CDNP_PORT_DIAG:
        if frame.is_reply and len(p) >= WG_CDNP_DIAG_LEN:
            d = decode_diag(p)
            return (
                f"{pname} 应答: flt=0x{d.latched_faults:08X} DRV=0x{d.drv8323_reg0:04X}/0x{d.drv8323_reg1:04X} "
                f"ISR={d.isr_avg_us}/{d.isr_max_us}μs BB={d.bb_valid_frames}帧"
            )
        return f"{pname} 查询实时硬件诊断快照"

    if sport == WG_CDNP_PORT_RPC and p:
        if frame.is_reply:
            if len(p) >= _RPC_STATUS_STRUCT.size and p[0] == 0:
                st = decode_rpc_status(p)
                return f"{pname} 状态: {st.task_name} {st.state_name} {st.progress_pct}%"
            return f"{pname} 应答 err={p[0]} ({len(p)}B)"
        cmd = p[0]
        if cmd == WG_RPC_CMD_START and len(p) >= 2:
            tname = WG_RPC_TASK_NAMES.get(p[1], f"TASK_{p[1]}")
            return f"{pname} START [{p[1]}: {tname}]"
        if cmd == WG_RPC_CMD_STATUS:
            return f"{pname} STATUS 查询进度"
        if cmd == WG_RPC_CMD_ABORT:
            return f"{pname} ABORT 中止任务"

    if sport == WG_CDNP_PORT_BLOB and p:
        if frame.is_reply:
            return f"{pname} 应答 err={p[0]} data={len(p) - 1}B"
        if len(p) >= 2:
            cmd, bid = p[0], p[1]
            bmap = {
                WG_BLOB_ID_BLACKBOX: "BLACKBOX",
                WG_BLOB_ID_ANTICOG_LUT: "ANTICOG_LUT",
                WG_BLOB_ID_ENC_INL_LUT: "ENC_INL_LUT",
                WG_BLOB_ID_NV_PARAMS: "NV_PARAMS",
            }
            bname = bmap.get(bid, f"ID={bid}")
            if cmd == WG_BLOB_CMD_INFO:
                return f"{pname} INFO {bname}"
            if cmd == WG_BLOB_CMD_READ and len(p) >= 5:
                off, rlen = struct.unpack("<HB", p[2:5])
                return f"{pname} READ {bname} off={off} len={rlen}B"
            if cmd == WG_BLOB_CMD_WRITE and len(p) >= 4:
                off = struct.unpack("<H", p[2:4])[0]
                return f"{pname} WRITE {bname} off={off} len={len(p) - 4}B"
            if cmd == WG_BLOB_CMD_COMMIT and len(p) >= 4:
                crc = struct.unpack("<H", p[2:4])[0]
                return f"{pname} COMMIT {bname} crc=0x{crc:04X}"

    if sport == WG_CDNP_PORT_SYNC and p:
        if frame.is_reply:
            return f"{pname} 应答 err={p[0]} ({len(p)}B)"
        cmd = p[0]
        if cmd == WG_SYNC_CMD_ARM_TARGET and len(p) >= 6:
            st, tgt = struct.unpack("<Bf", p[1:6])
            return f"{pname} ARM state={st} target={tgt:.4g}"
        if cmd == WG_SYNC_CMD_EXEC_SYNC:
            seq = struct.unpack("<H", p[1:3])[0] if len(p) >= 3 else 0
            bcast = " [广播齐发]" if frame.dst_mac == KPCD_MAC_BROADCAST else ""
            return f"{pname} EXEC seq={seq}{bcast}"
        if cmd == WG_SYNC_CMD_DISARM:
            return f"{pname} DISARM 撤销预装"

    return f"{pname} payload={len(p)}B"


__all__ = [
    "BlobInfo",
    "DeviceCapability",
    "DiagSnapshot",
    "RpcStatus",
    "SiTelemetryBlock",
    "WG_BB_STATE_NAMES",
    "WG_BB_WIRE_FRAME_SIZE",
    "WG_CDNP_BLOB_MAX_CHUNK",
    "WG_CDNP_CAPABILITY_LEN",
    "WG_CDNP_DIAG_LEN",
    "WG_CTRL_PATH_IDS",
    "WG_CTRL_PATH_NAMES",
    "WG_RPC_STATE_DONE",
    "WG_RPC_STATE_ERROR",
    "WG_RPC_STATE_IDLE",
    "WG_RPC_STATE_NAMES",
    "WG_RPC_STATE_RUNNING",
    "WG_SCOPE_SIG_BY_ID",
    "WG_SENSOR_TYPE_NAMES",
    "WG_SI_TELEMETRY_BASE",
    "WG_SI_TELEMETRY_LEN",
    "build_blob_commit",
    "build_blob_info",
    "build_blob_read",
    "build_blob_write",
    "build_capability_request",
    "build_diag_request",
    "build_rpc_abort",
    "build_rpc_start",
    "build_rpc_status",
    "build_sync_arm",
    "build_sync_disarm",
    "build_sync_exec",
    "decode_blob_info",
    "decode_capability",
    "decode_diag",
    "decode_rpc_status",
    "describe_wg_cdnp_frame",
    "encode_capability",
    "encode_diag",
    "pack_blackbox_blob",
    "parse_blackbox_blob",
    "parse_si_telemetry_block",
]
