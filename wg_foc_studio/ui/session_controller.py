"""Qt 会话控制器：非阻塞后台双线程架构（主口 KPCD 遥测/链路诊断 + 独立副口 VOFA+/黑匣子）。"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from wg_foc_studio.protocol import (
    BlackboxCapture,
    BlackboxStreamCollector,
    DeviceCapability,
    DiagSnapshot,
    TelemetrySnapshot,
    VofaJustFloatDemuxer,
)
from wg_foc_studio.transport import (
    AbstractByteTransport,
    DiscoveredDevice,
    KpcdClient,
    LinkStats,
    SerialByteTransport,
    VirtualCdfocTransport,
    VirtualMultiAxisBusTransport,
    VirtualWgDualR5Transport,
)


@dataclass(frozen=True)
class SessionLinkHealth:
    """面向状态栏与诊断仪表的聚合链路健康度快照。"""

    stats: LinkStats
    poll_hz: float
    vofa_hz: float


class StudioSession(QObject):
    """全局设备连接与双通道非阻塞数据分发中枢。

    - 主口（KPCD Rev4.4 + WG-CDNP v2）：独立后台轮询线程以可配频率读取合并遥测与慢周期硬件诊断，
      永不阻塞 Qt 主线程（即使实机 RS-485 断线或拔出 USB，界面与急停按钮依旧毫秒级响应）；
    - 副口（PB10 DBG_TX）：独立后台线程高速解码 VOFA+ JustFloat 浮点流与穿插的 64 帧黑匣子 CSV。
    """

    connectedChanged = Signal(bool, str)
    capabilityUpdated = Signal(object)  # DeviceCapability | None
    diagUpdated = Signal(object)  # DiagSnapshot
    telemetryUpdated = Signal(object)  # TelemetrySnapshot
    scopeSamplesBatch = Signal(list)  # list[tuple[float, ...]]
    blackboxCaptured = Signal(object)  # BlackboxCapture
    packetLogged = Signal(object)  # PacketEvent
    debugTextReceived = Signal(str)
    linkHealthUpdated = Signal(object)  # SessionLinkHealth
    emergencyStopTriggered = Signal()
    statusMessage = Signal(str)
    errorOccurred = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.transport: AbstractByteTransport | None = None
        self.scope_transport: AbstractByteTransport | None = None
        self.client: KpcdClient | None = None
        self.virtual_sim: VirtualCdfocTransport | None = None
        self.virtual_bus: VirtualMultiAxisBusTransport | None = None
        self.device_info: str = ""
        self.capability: DeviceCapability | None = None
        self.last_diag: DiagSnapshot | None = None

        # 主口后台非阻塞遥测线程状态
        self._poll_interval_s = 0.04  # 默认 25 Hz
        self._poll_stop = threading.Event()
        self._poll_pause_lock = threading.Lock()
        self._poll_pause_depth = 0
        self._poll_thread: threading.Thread | None = None
        self._poll_error_streak = 0
        self._poll_ok_count = 0

        # 副口后台 DBG_TX 线程状态
        self._scope_stop = threading.Event()
        self._scope_thread: threading.Thread | None = None
        self._demux = VofaJustFloatDemuxer()
        self._bb_collector = BlackboxStreamCollector()
        self._bb_last_line_t = 0.0
        self._vofa_pkt_count = 0

    @property
    def is_connected(self) -> bool:
        return self.client is not None and self.transport is not None and self.transport.is_open

    @property
    def is_simulated(self) -> bool:
        return (self.virtual_sim is not None or self.virtual_bus is not None) and self.is_connected

    @property
    def poll_interval_ms(self) -> int:
        return int(round(self._poll_interval_s * 1000.0))

    def connect_virtual(self, mac: int = 0xFE, ctrl_path: str = "CASCADE_PID") -> None:
        """一键连接内置高保真虚拟 CDFOC v4.3.1 + PMSM 仿真驱动板（自动绑定虚拟 DBG_TX）。"""
        self.disconnect()
        sim = VirtualCdfocTransport(mac=mac, ctrl_path=ctrl_path)
        sim.open()
        self.virtual_sim = sim
        self.virtual_bus = None
        self.transport = sim
        self.client = KpcdClient(sim, target_mac=mac)
        self._wire_client_listeners()
        self._start_scope_reader(sim.scope_transport)
        self._post_connect_handshake()

    def connect_virtual_multi(self) -> None:
        """一键连接内置 3 轴共享虚拟 RS-485/CDBUS 总线（MAC 0x01/0x02/0x03，免硬件体验多轴切换与广播急停）。"""
        self.disconnect()
        bus = VirtualMultiAxisBusTransport()
        bus.open()
        self.virtual_bus = bus
        self.virtual_sim = bus.active_node
        self.transport = bus
        first_mac = bus.node_macs[0]
        self.client = KpcdClient(bus, target_mac=first_mac)
        self._wire_client_listeners()
        self._start_scope_reader(bus.scope_transport)
        self._post_connect_handshake()

    def connect_virtual_r5(self, ctrl_path: str = "CASCADE_PID") -> None:
        """一键连接内置 WG Dual FOC R5 双轴虚拟板（MAC 0x01 轴 A SPI 磁编 / MAC 0x02 轴 B ABZ，hw_rev=0x0500）。"""
        self.disconnect()
        bus = VirtualWgDualR5Transport(ctrl_path=ctrl_path)
        bus.open()
        self.virtual_bus = bus
        self.virtual_sim = bus.active_node
        self.transport = bus
        first_mac = bus.node_macs[0]
        self.client = KpcdClient(bus, target_mac=first_mac)
        self._wire_client_listeners()
        self._start_scope_reader(bus.scope_transport)
        self._post_connect_handshake()

    def connect_serial(
        self,
        port: str,
        baudrate: int = 1000000,
        target_mac: int = 0xFE,
        scope_port: str = "",
        scope_baud: int = 1000000,
    ) -> None:
        """连接真实串口 / RS-485 CDBUS 主控制口，并可选绑定独立 PB10 DBG_TX 高速示波器口。"""
        self.disconnect()
        tr = SerialByteTransport(port=port, baudrate=baudrate)
        tr.open()
        self.virtual_sim = None
        self.virtual_bus = None
        self.transport = tr
        self.client = KpcdClient(tr, target_mac=target_mac)
        self._wire_client_listeners()

        if scope_port and scope_port != port:
            str_tr = SerialByteTransport(port=scope_port, baudrate=scope_baud)
            str_tr.open()
            self._start_scope_reader(str_tr)

        self._post_connect_handshake()

    def _wire_client_listeners(self) -> None:
        assert self.client is not None
        self.client.add_packet_listener(lambda evt: self.packetLogged.emit(evt))
        self.client.add_dbg_print_listener(self._handle_debug_text)

    def _post_connect_handshake(self) -> None:
        assert self.client is not None and self.transport is not None
        self._poll_error_streak = 0
        try:
            self.device_info = self.client.query_info()
            self.client.refresh_cur_scale()
            self.statusMessage.emit(f"已连接 {self.transport.name} | {self.device_info}")
        except Exception as exc:
            self.device_info = "(未收到端口 0x01 握手，已保持链路打开)"
            self.statusMessage.emit(f"已打开 {self.transport.name}，但握手超时：{exc}")
        self.refresh_capability()
        self.connectedChanged.emit(True, self.device_info)
        self._start_poller()

    def refresh_capability(self) -> DeviceCapability | None:
        """向当前目标节点探测 WG-CDNP v2 端口 0x10 能力快照（老版 KPCD 固件静默回退为 None）。"""
        if self.client is None or not self.is_connected:
            self.capability = None
            self.capabilityUpdated.emit(None)
            return None
        try:
            with self.suspend_polling():
                cap = self.client.query_capability(timeout_s=0.18)
            self.capability = cap
        except Exception:
            self.capability = None
        self.capabilityUpdated.emit(self.capability)
        return self.capability

    def disconnect(self) -> None:
        self._stop_poller()
        self._stop_scope_reader()
        if self.transport is not None:
            try:
                self.transport.close()
            except Exception:
                pass
        self.transport = None
        self.client = None
        self.virtual_sim = None
        self.virtual_bus = None
        self.device_info = ""
        self.capability = None
        self.last_diag = None
        self.capabilityUpdated.emit(None)
        self.connectedChanged.emit(False, "")
        self.statusMessage.emit("已断开设备连接")

    def set_poll_interval_ms(self, ms: int) -> None:
        self._poll_interval_s = max(0.015, min(1.0, float(ms) / 1000.0))

    def set_target_mac(self, mac: int) -> None:
        mac_u8 = mac & 0xFF
        if self.client is not None:
            self.client.target_mac = mac_u8
        if self.virtual_bus is not None:
            node = self.virtual_bus.get_node(mac_u8)
            if node is not None:
                self.virtual_bus.set_active_scope_mac(mac_u8)
                self.virtual_sim = node
                if self.scope_transport is not node.scope_transport:
                    # 仅切换监听对象，不关闭虚拟总线所属节点的底层队列
                    self._switch_scope_reader_soft(node.scope_transport)

    @contextlib.contextmanager
    def suspend_polling(self) -> Iterator[None]:
        """临时挂起主口遥测轮询（用于 IAP 烧录、总线广播扫描、批量读全量寄存器，可嵌套）。"""
        with self._poll_pause_lock:
            self._poll_pause_depth += 1
        try:
            yield
        finally:
            with self._poll_pause_lock:
                self._poll_pause_depth = max(0, self._poll_pause_depth - 1)

    def _is_polling_paused(self) -> bool:
        with self._poll_pause_lock:
            return self._poll_pause_depth > 0

    def scan_bus(self) -> list[DiscoveredDevice]:
        if not self.is_connected or self.client is None:
            return []
        with self.suspend_polling():
            return self.client.scan_devices()

    def emergency_stop(self, *, broadcast_all: bool = True) -> None:
        """全局紧急停机：先中止所有激励源/测试宏，再下发单播+广播 0xFF state=0 悬空封波。"""
        self.emergencyStopTriggered.emit()
        if not self.is_connected or self.client is None:
            return
        try:
            self.client.emergency_stop(broadcast_all=broadcast_all)
            scope_txt = "单播 + 广播 0xFF 全轴" if broadcast_all else "单播目标节点"
            self.statusMessage.emit(f"已下发全局急停 ({scope_txt} state=0 IDLE)！")
        except Exception as exc:
            self.errorOccurred.emit(f"急停发送异常: {exc}")

    # ==================== 主口后台非阻塞轮询线程 ====================

    def _start_poller(self) -> None:
        self._stop_poller()
        self._poll_stop.clear()
        self._poll_ok_count = 0
        self._vofa_pkt_count = 0
        self._poll_thread = threading.Thread(
            target=self._poll_loop, name="KpcdTelemetryPoller", daemon=True
        )
        self._poll_thread.start()

    def _stop_poller(self) -> None:
        self._poll_stop.set()
        if self._poll_thread is not None and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=0.6)
        self._poll_thread = None

    def _poll_loop(self) -> None:
        last_health_t = time.monotonic()
        last_poll_cnt = 0
        last_vofa_cnt = 0

        while not self._poll_stop.is_set():
            t0 = time.monotonic()
            client = self.client
            if client is None or not self.is_connected:
                break

            if not self._is_polling_paused():
                try:
                    snap: TelemetrySnapshot = client.read_telemetry()
                    self._poll_error_streak = 0
                    self._poll_ok_count += 1
                    self.telemetryUpdated.emit(snap)
                except Exception as exc:
                    if self._poll_stop.is_set():
                        break
                    self._poll_error_streak += 1
                    if self._poll_error_streak == 3:
                        self.statusMessage.emit(f"遥测轮询超时 ({exc})，后台持续尝试恢复...")

            now = time.monotonic()
            dt_health = now - last_health_t
            if dt_health >= 0.45:
                cur_poll = self._poll_ok_count
                cur_vofa = self._vofa_pkt_count
                poll_hz = (cur_poll - last_poll_cnt) / dt_health
                vofa_hz = (cur_vofa - last_vofa_cnt) / dt_health
                last_poll_cnt = cur_poll
                last_vofa_cnt = cur_vofa
                last_health_t = now
                try:
                    self.linkHealthUpdated.emit(
                        SessionLinkHealth(
                            stats=client.get_link_stats(),
                            poll_hz=poll_hz,
                            vofa_hz=vofa_hz,
                        )
                    )
                except Exception:
                    pass
                # 若设备支持 WG-CDNP v2，以 ~2 Hz 慢周期同步 32B 硬件诊断快照（DRV8323/ISR耗时/黑匣子）
                if self.capability is not None and not self._is_polling_paused():
                    try:
                        diag = client.query_diag(timeout_s=0.12)
                        self.last_diag = diag
                        self.diagUpdated.emit(diag)
                    except Exception:
                        pass

            sleep_s = self._poll_interval_s - (time.monotonic() - t0)
            if sleep_s > 0.0:
                self._poll_stop.wait(sleep_s)

    # ==================== 独立高速口 (DBG_TX) 线程 ====================

    def _start_scope_reader(self, transport: AbstractByteTransport) -> None:
        self._stop_scope_reader()
        self.scope_transport = transport
        self._demux.reset()
        self._bb_collector = BlackboxStreamCollector()
        self._scope_stop.clear()
        self._scope_thread = threading.Thread(
            target=self._scope_loop, name="DbgTxScopeReader", daemon=True
        )
        self._scope_thread.start()

    def _switch_scope_reader_soft(self, transport: AbstractByteTransport) -> None:
        """多轴虚拟总线切换焦点节点时，仅切换后台读取目标而不关闭其他节点的虚拟队列。"""
        self._scope_stop.set()
        if self._scope_thread is not None and self._scope_thread.is_alive():
            self._scope_thread.join(timeout=0.5)
        self._scope_thread = None
        self.scope_transport = transport
        self._demux.reset()
        self._bb_collector = BlackboxStreamCollector()
        self._scope_stop.clear()
        self._scope_thread = threading.Thread(
            target=self._scope_loop, name="DbgTxScopeReader", daemon=True
        )
        self._scope_thread.start()

    def _stop_scope_reader(self) -> None:
        self._scope_stop.set()
        if self._scope_thread is not None and self._scope_thread.is_alive():
            self._scope_thread.join(timeout=0.5)
        self._scope_thread = None
        if self.scope_transport is not None:
            if self.virtual_bus is None:
                try:
                    self.scope_transport.close()
                except Exception:
                    pass
            self.scope_transport = None

    def _handle_debug_text(self, text: str) -> None:
        self.debugTextReceived.emit(text)
        for line in text.splitlines():
            done = self._bb_collector.feed_line(line)
            if line.strip().startswith("BB,"):
                self._bb_last_line_t = time.monotonic()
            if done is not None:
                self.blackboxCaptured.emit(done)

    def _scope_loop(self) -> None:
        while not self._scope_stop.is_set():
            tr = self.scope_transport
            if tr is None or not tr.is_open:
                break
            chunk = tr.read(4096, timeout_s=0.02)
            if chunk:
                pkts, lines = self._demux.feed(chunk)
                if pkts:
                    self._vofa_pkt_count += len(pkts)
                    self.scopeSamplesBatch.emit([p.values for p in pkts])
                for line in lines:
                    self._handle_debug_text(line)
            # 若黑匣子流已静默超过 120 ms，自动冲刷完结本轮捕获并通知黑匣子回放页
            if (
                self._bb_collector.current_frames
                and self._bb_last_line_t > 0.0
                and (time.monotonic() - self._bb_last_line_t) > 0.12
            ):
                cap: BlackboxCapture | None = self._bb_collector.flush()
                if cap is not None:
                    self.blackboxCaptured.emit(cap)
