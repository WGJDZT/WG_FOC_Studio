"""pyserial 真实串口 / USB-RS485 / USB-CDBUS 适配器传输后端。"""

from __future__ import annotations

from dataclasses import dataclass

import serial
from serial.tools import list_ports

from .base import AbstractByteTransport


@dataclass(frozen=True)
class SerialPortInfo:
    """串口设备枚举信息。"""

    device: str
    description: str
    hwid: str

    @property
    def display_label(self) -> str:
        return f"{self.device} — {self.description}" if self.description else self.device


def list_serial_ports() -> list[SerialPortInfo]:
    """扫描主机当前全部可用串口与 USB 转串口/RS-485 适配器。"""
    ports = sorted(list_ports.comports(), key=lambda p: p.device)
    return [
        SerialPortInfo(
            device=p.device,
            description=p.description or "",
            hwid=p.hwid or "",
        )
        for p in ports
    ]


class SerialByteTransport(AbstractByteTransport):
    """基于 pyserial 的跨平台串口传输实现（支持动态热切波特率）。"""

    def __init__(self, port: str, baudrate: int = 1000000) -> None:
        self._port = port
        self._baudrate = int(baudrate)
        self._ser: serial.Serial | None = None

    @property
    def name(self) -> str:
        return f"Serial({self._port} @ {self._baudrate})"

    def open(self) -> None:
        if self._ser is not None and self._ser.is_open:
            return
        self._ser = serial.Serial(
            port=self._port,
            baudrate=self._baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=0.02,
            write_timeout=0.5,
        )
        self._ser.reset_input_buffer()
        self._ser.reset_output_buffer()

    def close(self) -> None:
        if self._ser is not None:
            try:
                self._ser.close()
            finally:
                self._ser = None

    @property
    def is_open(self) -> bool:
        return self._ser is not None and self._ser.is_open

    def write(self, data: bytes) -> int:
        if not self.is_open or self._ser is None:
            raise OSError("串口未打开")
        written = self._ser.write(data)
        self._ser.flush()
        return int(written or 0)

    def read(self, max_bytes: int = 1024, timeout_s: float = 0.02) -> bytes:
        if not self.is_open or self._ser is None:
            return b""
        if timeout_s <= 0.0:
            avail = self._ser.in_waiting
            if avail <= 0:
                return b""
            return bytes(self._ser.read(min(avail, max_bytes)))
        self._ser.timeout = timeout_s
        first = self._ser.read(1)
        if not first:
            return b""
        avail = self._ser.in_waiting
        if avail > 0 and max_bytes > 1:
            return bytes(first + self._ser.read(min(avail, max_bytes - 1)))
        return bytes(first)

    def set_baudrate(self, baudrate: int) -> None:
        self._baudrate = int(baudrate)
        if self._ser is not None and self._ser.is_open:
            self._ser.baudrate = self._baudrate
