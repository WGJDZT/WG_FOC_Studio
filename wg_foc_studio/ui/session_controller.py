"""Qt 会话控制器：桥接主控制口（KPCD Rev4.4）与独立高速诊断口（VOFA+ / 64 帧黑匣子）。"""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal

from wg_foc_studio.protocol import (
    BlackboxCapture,
    BlackboxStreamCollector,
    TelemetrySnapshot,
    VofaJustFloatDemuxer,
)
from wg_foc_studio.transport import (
    AbstractByteTransport,
    DiscoveredDevice,
    KpcdClient,
    SerialByteTransport,
    VirtualCdfocTransport,
)


class StudioSession(QObject):
    """全局设备连接与双通道数据分发中枢。

    - 主口（KPCD Rev4.4）：支持虚拟 CDFOC 仿真或真实串口/RS-485，定时采集遥测并响应读写请求；
    - 副口（PB10 DBG_TX）：后台独立线程高速接收 VOFA+ JustFloat 浮点流与穿插的 `BB,...` 64 帧黑匣子 CSV。
    """

    connectedChanged = Signal(bool, str)
    telemetryUpdated = Signal(object)  # TelemetrySnapshot
    scopeSamplesBatch = Signal(list)  # list[tuple[float, ...]]
    blackboxCaptured = Signal(object)  # BlackboxCapture
    packetLogged = Signal(object)  # PacketEvent
    debugTextReceived = Signal(str)
    statusMessage = Signal(str)
    errorOccurred = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.transport: AbstractByteTransport | None = None
        self.scope_transport: AbstractByteTransport | None = None
        self.client: KpcdClient | None = None
        self.virtual_sim: VirtualCdfocTransport | None = None
        self.device_info: str = ""

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(40)  # 默认 25 Hz 主遥测刷新
        self._poll_timer.timeout.connect(self._on_poll_tick)

        self._scope_stop = threading.Event()
        self._scope_thread: threading.Thread | None = None
        self._demux = VofaJustFloatDemuxer()
        self._bb_collector = BlackboxStreamCollector()
        self._bb_last_line_t = 0.0
        self._poll_error_streak = 0

    @property
    def is_connected(self) -> bool:
        return self.client is not None and self.transport is not None and self.transport.is_open

    @property
    def is_simulated(self) -> bool:
        return self.virtual_sim is not None and self.is_connected

    def connect_virtual(self, mac: int = 0xFE, ctrl_path: str = "CASCADE_PID") -> None:
        """一键连接内置高保真虚拟 CDFOC v4.3.1 + PMSM 仿真驱动板（自动绑定虚拟 DBG_TX）。"""
        self.disconnect()
        sim = VirtualCdfocTransport(mac=mac, ctrl_path=ctrl_path)
        sim.open()
        self.virtual_sim = sim
        self.transport = sim
        self.client = KpcdClient(sim, target_mac=mac)
        self._wire_client_listeners()
        self._start_scope_reader(sim.scope_transport)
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
        self.connectedChanged.emit(True, self.device_info)
        self._poll_timer.start()

    def disconnect(self) -> None:
        self._poll_timer.stop()
        self._stop_scope_reader()
        if self.transport is not None:
            try:
                self.transport.close()
            except Exception:
                pass
        self.transport = None
        self.client = None
        self.virtual_sim = None
        self.device_info = ""
        self.connectedChanged.emit(False, "")
        self.statusMessage.emit("已断开设备连接")

    def set_poll_interval_ms(self, ms: int) -> None:
        self._poll_timer.setInterval(max(15, min(1000, int(ms))))

    def set_target_mac(self, mac: int) -> None:
        if self.client is not None:
            self.client.target_mac = mac & 0xFF

    def scan_bus(self) -> list[DiscoveredDevice]:
        if not self.is_connected or self.client is None:
            return []
        was_running = self._poll_timer.isActive()
        self._poll_timer.stop()
        try:
            return self.client.scan_devices()
        finally:
            if was_running:
                self._poll_timer.start()

    def emergency_stop(self) -> None:
        if not self.is_connected or self.client is None:
            return
        try:
            self.client.emergency_stop()
            self.statusMessage.emit("🛑 已下发全局急停 (state=0 IDLE)！")
        except Exception as exc:
            self.errorOccurred.emit(f"急停发送异常: {exc}")

    def _on_poll_tick(self) -> None:
        if not self.is_connected or self.client is None:
            return
        try:
            snap: TelemetrySnapshot = self.client.read_telemetry()
            self._poll_error_streak = 0
            self.telemetryUpdated.emit(snap)
        except Exception as exc:
            self._poll_error_streak += 1
            if self._poll_error_streak == 3:
                self.statusMessage.emit(f"遥测轮询超时 ({exc})，等待链路恢复...")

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

    def _stop_scope_reader(self) -> None:
        self._scope_stop.set()
        if self._scope_thread is not None and self._scope_thread.is_alive():
            self._scope_thread.join(timeout=0.5)
        self._scope_thread = None
        if self.scope_transport is not None:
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
