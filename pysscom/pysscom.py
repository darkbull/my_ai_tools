#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PySSCOM for macOS - 串口与 TCP 调试助手 (PyQt6 + pyserial)

安装依赖:
    pip3 install PyQt6 pyserial

运行:
    python3 pysscom.py
"""

from __future__ import annotations

import json
import re
import socket
import sys
import threading
import time
import zlib
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Optional

# ---------- 依赖检查 ----------
_MISSING: list[str] = []
try:
    import serial
    import serial.tools.list_ports
except ImportError:
    _MISSING.append("pyserial")

try:
    from PyQt6.QtCore import Qt, QTimer, QUrl, pyqtSignal, QObject
    from PyQt6.QtGui import QAction, QDesktopServices, QFont, QIcon, QKeySequence, QTextCursor
    from PyQt6.QtWidgets import (
        QApplication,
        QCheckBox,
        QComboBox,
        QFileDialog,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMessageBox,
        QGridLayout,
        QPlainTextEdit,
        QPushButton,
        QScrollArea,
        QSizePolicy,
        QSpinBox,
        QSplitter,
        QStackedWidget,
        QStatusBar,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )
except ImportError:
    _MISSING.append("PyQt6")

if _MISSING:
    print(
        f"缺少依赖包: {', '.join(_MISSING)}\n"
        f"请先运行以下命令安装:\n"
        f"    pip3 install {' '.join(_MISSING)}",
        file=sys.stderr,
    )
    sys.exit(1)


CONFIG_PATH = Path.home() / ".pysscom_config.json"
APP_BASE_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
LOG_DIR = APP_BASE_DIR / "logs"

# 针对 macOS 浅色/深色模式优化的高对比度按钮样式
BTN_PRIMARY_STYLE = (
    "QPushButton { background-color: #0A84FF; color: #FFFFFF; font-weight: 600; "
    "border: 1px solid #0066CC; border-radius: 6px; padding: 4px 14px; }"
    "QPushButton:hover { background-color: #2B95FF; }"
    "QPushButton:pressed { background-color: #0060DF; }"
)
BTN_DANGER_STYLE = (
    "QPushButton { background-color: #DC3545; color: #FFFFFF; font-weight: 600; "
    "border: 1px solid #B02A37; border-radius: 6px; padding: 4px 14px; }"
    "QPushButton:hover { background-color: #E34D5B; }"
    "QPushButton:pressed { background-color: #B02A37; }"
)
BTN_SEND_STYLE = (
    "QPushButton { background-color: #1F883D; color: #FFFFFF; font-weight: 600; "
    "border: 1px solid #186F31; border-radius: 6px; padding: 4px 10px; }"
    "QPushButton:hover { background-color: #26A149; }"
    "QPushButton:pressed { background-color: #16622B; }"
)

BAUD_RATES = [
    "300", "1200", "2400", "4800", "9600", "14400", "19200", "38400",
    "57600", "115200", "230400", "460800", "921600", "1000000", "1500000", "2000000",
]

PARITY_MAP = {
    "N (无校验)": serial.PARITY_NONE,
    "E (偶校验)": serial.PARITY_EVEN,
    "O (奇校验)": serial.PARITY_ODD,
    "M (标记)": serial.PARITY_MARK,
    "S (空格)": serial.PARITY_SPACE,
}

STOPBITS_MAP = {
    "1": serial.STOPBITS_ONE,
    "1.5": serial.STOPBITS_ONE_POINT_FIVE,
    "2": serial.STOPBITS_TWO,
}

NEWLINE_MAP = {
    "无": b"",
    "CRLF (\\r\\n)": b"\r\n",
    "LF (\\n)": b"\n",
    "CR (\\r)": b"\r",
}

CHECKSUM_OPTIONS = [
    "无",
    "Modbus CRC16 (低前高后)",
    "Modbus CRC16 (高前低后)",
    "CRC16-CCITT (XMODEM)",
    "CRC16-CCITT (FALSE)",
    "CRC16-IBM (ARC)",
    "CRC32 (低前高后)",
    "CRC32 (高前低后)",
    "SUM8 (累加和)",
    "SUM8 取反 (~SUM8)",
    "SUM16 (高前低后)",
    "SUM16 (低前高后)",
    "XOR8 (异或 BCC)",
    "LRC (Modbus ASCII)",
]

ENCODINGS = ["utf-8", "gbk", "ascii", "latin-1"]


# ---------- 校验与纯逻辑工具函数 ----------
def _crc16_reflected(data: bytes, init: int, poly: int) -> int:
    crc = init & 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            if crc & 0x0001:
                crc = (crc >> 1) ^ poly
            else:
                crc >>= 1
    return crc & 0xFFFF


def _crc16_normal(data: bytes, init: int, poly: int) -> int:
    crc = init & 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ poly) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc & 0xFFFF


def crc16_modbus(data: bytes) -> int:
    """标准 Modbus RTU CRC-16 (初值 0xFFFF，反向多项式 0xA001)。"""
    return _crc16_reflected(data, 0xFFFF, 0xA001)


def crc16_ibm_arc(data: bytes) -> int:
    """CRC-16/ARC (IBM) (初值 0x0000，反向多项式 0xA001)。"""
    return _crc16_reflected(data, 0x0000, 0xA001)


def crc16_xmodem(data: bytes) -> int:
    """CRC-16/XMODEM (初值 0x0000，多项式 0x1021)。"""
    return _crc16_normal(data, 0x0000, 0x1021)


def crc16_ccitt_false(data: bytes) -> int:
    """CRC-16/CCITT-FALSE (初值 0xFFFF，多项式 0x1021)。"""
    return _crc16_normal(data, 0xFFFF, 0x1021)


def compute_checksum(data: bytes, mode: str, start_offset: int = 0) -> bytes:
    """计算并返回待附加的校验字节；支持从 start_offset 字节偏移处开始计算。"""
    if not data or mode == "无":
        return b""
    target = data[start_offset:] if 0 <= start_offset < len(data) else b""
    if not target:
        return b""

    if mode == "Modbus CRC16 (低前高后)":
        return crc16_modbus(target).to_bytes(2, "little")
    if mode == "Modbus CRC16 (高前低后)":
        return crc16_modbus(target).to_bytes(2, "big")
    if mode == "CRC16-CCITT (XMODEM)":
        return crc16_xmodem(target).to_bytes(2, "big")
    if mode == "CRC16-CCITT (FALSE)":
        return crc16_ccitt_false(target).to_bytes(2, "big")
    if mode == "CRC16-IBM (ARC)":
        return crc16_ibm_arc(target).to_bytes(2, "little")
    if mode == "CRC32 (低前高后)":
        return (zlib.crc32(target) & 0xFFFFFFFF).to_bytes(4, "little")
    if mode == "CRC32 (高前低后)":
        return (zlib.crc32(target) & 0xFFFFFFFF).to_bytes(4, "big")
    if mode == "SUM8 (累加和)":
        return bytes([sum(target) & 0xFF])
    if mode == "SUM8 取反 (~SUM8)":
        return bytes([(~sum(target)) & 0xFF])
    if mode == "SUM16 (高前低后)":
        return (sum(target) & 0xFFFF).to_bytes(2, "big")
    if mode == "SUM16 (低前高后)":
        return (sum(target) & 0xFFFF).to_bytes(2, "little")
    if mode == "XOR8 (异或 BCC)":
        xor = 0
        for b in target:
            xor ^= b
        return bytes([xor & 0xFF])
    if mode == "LRC (Modbus ASCII)":
        return bytes([(-sum(target)) & 0xFF])
    return b""


def append_checksum(data: bytes, mode: str, start_offset: int = 0) -> bytes:
    """在报文末尾追加计算出的校验字节。"""
    ck = compute_checksum(data, mode, start_offset=start_offset)
    return data + ck if ck else data


def parse_hex_string(text: str) -> bytes:
    """将十六进制字符串解析为 bytes，支持空格、逗号、换行、0x 前缀。"""
    cleaned = re.sub(r"0[xX]", "", text)
    cleaned = re.sub(r"[\s,;:_-]+", "", cleaned)
    if not cleaned:
        return b""
    if not re.fullmatch(r"[0-9a-fA-F]+", cleaned):
        raise ValueError("HEX 输入包含非法字符，仅允许 0-9、A-F 及分隔符")
    if len(cleaned) % 2 != 0:
        raise ValueError("HEX 字符串长度必须为偶数（每字节两位）")
    return bytes.fromhex(cleaned)


def bytes_to_hex(data: bytes) -> str:
    return " ".join(f"{b:02X}" for b in data)


def format_timestamp() -> str:
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def get_local_ips() -> list[str]:
    ips = ["0.0.0.0", "127.0.0.1"]
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


def list_macos_serial_ports(include_tty: bool = False) -> list[tuple[str, str]]:
    """
    扫描串口并针对 macOS 优化排序：
    优先显示 /dev/cu.*（外发调试推荐），并将 USB 转串口设备排在前面。
    """
    results: list[tuple[str, str]] = []
    usb_keywords = ("usbserial", "usbmodem", "wchusb", "slab", "ftdi", "cp210", "ch340", "ch341", "ch9102")

    def sort_key(item: tuple[str, str]) -> tuple[int, int, str]:
        dev, desc = item
        low = (dev + " " + desc).lower()
        is_usb = 0 if any(k in low for k in usb_keywords) else 1
        is_cu = 0 if dev.startswith("/dev/cu.") else 1
        return (is_cu, is_usb, dev)

    for p in serial.tools.list_ports.comports():
        dev = p.device
        if sys.platform == "darwin" and not include_tty and dev.startswith("/dev/tty."):
            continue
        desc = p.description or ""
        if desc and desc != "n/a" and desc != dev:
            label = f"{dev} ({desc})"
        else:
            label = dev
        results.append((dev, label))

    results.sort(key=sort_key)
    return results


@dataclass
class QuickCmd:
    checked: bool = False
    is_hex: bool = False
    data: str = ""
    note: str = ""


# ---------- 线程安全信号桥 ----------
class WorkerSignals(QObject):
    data_received = pyqtSignal(bytes, str)   # payload, source_label
    status_changed = pyqtSignal(bool, str)   # connected, message
    system_log = pyqtSignal(str)             # info / warning text
    clients_changed = pyqtSignal(list)       # list[str] of "ip:port"
    error_occurred = pyqtSignal(str)


# ---------- 传输层实现 ----------
class SerialTransport:
    def __init__(self, signals: WorkerSignals):
        self.signals = signals
        self._ser: Optional[serial.Serial] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return bool(self._ser and self._ser.is_open and self._running)

    def open(
        self,
        port: str,
        baudrate: int,
        bytesize: int,
        parity: str,
        stopbits: float,
        rtscts: bool,
        xonxoff: bool,
        dtr: bool,
        rts: bool,
    ) -> None:
        self.close()
        ser = serial.Serial()
        ser.port = port
        ser.baudrate = baudrate
        ser.bytesize = bytesize
        ser.parity = parity
        ser.stopbits = stopbits
        ser.timeout = 0.05
        ser.write_timeout = 1.0
        ser.rtscts = rtscts
        ser.xonxoff = xonxoff
        ser.dtr = dtr
        ser.rts = rts
        ser.open()

        self._ser = ser
        self._running = True
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()
        self.signals.status_changed.emit(True, f"串口已打开: {port} @ {baudrate}")

    def set_dtr(self, value: bool) -> None:
        with self._lock:
            if self._ser and self._ser.is_open:
                try:
                    self._ser.dtr = value
                except serial.SerialException as e:
                    self.signals.error_occurred.emit(f"设置 DTR 失败: {e}")

    def set_rts(self, value: bool) -> None:
        with self._lock:
            if self._ser and self._ser.is_open:
                try:
                    self._ser.rts = value
                except serial.SerialException as e:
                    self.signals.error_occurred.emit(f"设置 RTS 失败: {e}")

    def send(self, data: bytes) -> int:
        with self._lock:
            if not (self._ser and self._ser.is_open):
                raise RuntimeError("串口未打开")
            return self._ser.write(data)

    def _read_loop(self) -> None:
        while self._running and self._ser and self._ser.is_open:
            try:
                waiting = self._ser.in_waiting
                chunk = self._ser.read(waiting if waiting > 0 else 1)
                if chunk:
                    self.signals.data_received.emit(chunk, "SERIAL")
            except (serial.SerialException, OSError) as e:
                if self._running:
                    self.signals.error_occurred.emit(f"串口读取异常: {e}")
                    self._running = False
                    self.signals.status_changed.emit(False, "串口已断开")
                break
        with self._lock:
            if self._ser:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None

    def close(self) -> None:
        was_open = self._running or (self._ser is not None)
        self._running = False
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=0.5)
        with self._lock:
            if self._ser:
                try:
                    self._ser.close()
                except Exception:
                    pass
                self._ser = None
        if was_open:
            self.signals.status_changed.emit(False, "串口已关闭")


class TcpClientTransport:
    def __init__(self, signals: WorkerSignals):
        self.signals = signals
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._auto_reconnect = False
        self._host = "127.0.0.1"
        self._port = 8080
        self._lock = threading.Lock()

    @property
    def is_connected(self) -> bool:
        return bool(self._sock and self._running)

    def set_auto_reconnect(self, enabled: bool) -> None:
        self._auto_reconnect = enabled

    def connect(self, host: str, port: int, auto_reconnect: bool = False) -> None:
        self.close()
        self._host = host.strip()
        self._port = port
        self._auto_reconnect = auto_reconnect
        self._running = True
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        while self._running:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(3.0)
            try:
                self.signals.system_log.emit(f"正在连接 TCP 服务器 {self._host}:{self._port} ...")
                sock.connect((self._host, self._port))
                sock.settimeout(0.2)
                with self._lock:
                    self._sock = sock
                self.signals.status_changed.emit(True, f"已连接 TCP: {self._host}:{self._port}")

                while self._running:
                    try:
                        data = sock.recv(4096)
                        if not data:
                            self.signals.system_log.emit("远端服务器已关闭连接")
                            break
                        self.signals.data_received.emit(data, f"{self._host}:{self._port}")
                    except socket.timeout:
                        continue
            except OSError as e:
                if self._running:
                    self.signals.error_occurred.emit(f"TCP 连接失败: {e}")
            finally:
                with self._lock:
                    if self._sock is sock:
                        self._sock = None
                try:
                    sock.close()
                except OSError:
                    pass

            if not self._running:
                break
            if self._auto_reconnect:
                self.signals.status_changed.emit(False, "TCP 已断开，2 秒后重连...")
                for _ in range(20):
                    if not self._running:
                        break
                    time.sleep(0.1)
            else:
                self._running = False
                self.signals.status_changed.emit(False, "TCP 已断开")
                break

    def send(self, data: bytes) -> int:
        with self._lock:
            if not self._sock:
                raise RuntimeError("TCP 未连接")
            self._sock.sendall(data)
            return len(data)

    def close(self) -> None:
        was_running = self._running
        self._running = False
        self._auto_reconnect = False
        with self._lock:
            sock = self._sock
            self._sock = None
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        if self._thread and self._thread.is_alive() and self._thread is not threading.current_thread():
            self._thread.join(timeout=0.5)
        if was_running:
            self.signals.status_changed.emit(False, "TCP 客户端已断开")


class TcpServerTransport:
    def __init__(self, signals: WorkerSignals):
        self.signals = signals
        self._server_sock: Optional[socket.socket] = None
        self._accept_thread: Optional[threading.Thread] = None
        self._running = False
        self._clients: dict[str, socket.socket] = {}
        self._lock = threading.Lock()

    @property
    def is_listening(self) -> bool:
        return bool(self._server_sock and self._running)

    def start(self, bind_ip: str, port: int) -> None:
        self.stop()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((bind_ip, port))
        srv.listen(32)
        srv.settimeout(0.3)

        self._server_sock = srv
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()
        self.signals.status_changed.emit(True, f"TCP 服务监听中: {bind_ip}:{port}")
        self._emit_clients()

    def _emit_clients(self) -> None:
        with self._lock:
            keys = sorted(self._clients.keys())
        self.signals.clients_changed.emit(keys)

    def _accept_loop(self) -> None:
        while self._running and self._server_sock:
            try:
                conn, addr = self._server_sock.accept()
                conn.settimeout(0.2)
                key = f"{addr[0]}:{addr[1]}"
                with self._lock:
                    self._clients[key] = conn
                self.signals.system_log.emit(f"客户端接入: {key}")
                self._emit_clients()
                t = threading.Thread(target=self._client_loop, args=(key, conn), daemon=True)
                t.start()
            except socket.timeout:
                continue
            except OSError as e:
                if self._running:
                    self.signals.error_occurred.emit(f"TCP 监听异常: {e}")
                break

    def _client_loop(self, key: str, conn: socket.socket) -> None:
        try:
            while self._running:
                try:
                    data = conn.recv(4096)
                    if not data:
                        break
                    self.signals.data_received.emit(data, key)
                except socket.timeout:
                    continue
        except OSError:
            pass
        finally:
            with self._lock:
                self._clients.pop(key, None)
            try:
                conn.close()
            except OSError:
                pass
            if self._running:
                self.signals.system_log.emit(f"客户端断开: {key}")
            self._emit_clients()

    def send(self, data: bytes, target: str = "ALL") -> int:
        with self._lock:
            if not self._clients:
                raise RuntimeError("当前没有已连接的 TCP 客户端")
            if target == "ALL":
                targets = list(self._clients.items())
            elif target in self._clients:
                targets = [(target, self._clients[target])]
            else:
                raise RuntimeError(f"客户端 {target} 已断开")

        total = 0
        failed: list[str] = []
        for key, conn in targets:
            try:
                conn.sendall(data)
                total += len(data)
            except OSError:
                failed.append(key)

        if failed:
            with self._lock:
                for key in failed:
                    c = self._clients.pop(key, None)
                    if c:
                        try:
                            c.close()
                        except OSError:
                            pass
            self._emit_clients()
        return total

    def stop(self) -> None:
        was_running = self._running or (self._server_sock is not None)
        self._running = False
        if self._server_sock:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        with self._lock:
            clients = list(self._clients.values())
            self._clients.clear()
        for c in clients:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c.close()
            except OSError:
                pass
        if self._accept_thread and self._accept_thread.is_alive() and self._accept_thread is not threading.current_thread():
            self._accept_thread.join(timeout=0.5)
        self._emit_clients()
        if was_running:
            self.signals.status_changed.emit(False, "TCP 服务已停止")


# ---------- 多条快捷命令控件 ----------
class QuickCommandRow(QWidget):
    send_requested = pyqtSignal(int)
    delete_requested = pyqtSignal(int)

    def __init__(self, index: int, cmd: Optional[QuickCmd] = None, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.index = index
        cmd = cmd or QuickCmd()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(4)

        self.chk_loop = QCheckBox()
        self.chk_loop.setToolTip("勾选后参与多条循环发送")
        self.chk_loop.setChecked(cmd.checked)

        self.chk_hex = QCheckBox("H")
        self.chk_hex.setToolTip("以 HEX 格式发送此行")
        self.chk_hex.setChecked(cmd.is_hex)

        self.edit_data = QLineEdit(cmd.data)
        self.edit_data.setPlaceholderText(f"指令 {index + 1}")
        mono = QFont(get_mono_font_name(), 11)
        self.edit_data.setFont(mono)

        self.edit_note = QLineEdit(cmd.note)
        self.edit_note.setPlaceholderText("备注")
        self.edit_note.setMaximumWidth(80)

        self.btn_send = QPushButton("发")
        self.btn_send.setFixedWidth(36)
        self.btn_send.setToolTip("发送此条指令")
        self.btn_send.clicked.connect(lambda: self.send_requested.emit(self.index))

        self.btn_del = QPushButton("×")
        self.btn_del.setFixedWidth(24)
        self.btn_del.setToolTip("删除此行")
        self.btn_del.clicked.connect(lambda: self.delete_requested.emit(self.index))

        layout.addWidget(self.chk_loop)
        layout.addWidget(self.chk_hex)
        layout.addWidget(self.edit_data, 1)
        layout.addWidget(self.edit_note)
        layout.addWidget(self.btn_send)
        layout.addWidget(self.btn_del)

    def to_model(self) -> QuickCmd:
        return QuickCmd(
            checked=self.chk_loop.isChecked(),
            is_hex=self.chk_hex.isChecked(),
            data=self.edit_data.text(),
            note=self.edit_note.text(),
        )


def get_mono_font_name() -> str:
    if sys.platform == "darwin":
        return "Menlo"
    if sys.platform == "win32":
        return "Consolas"
    return "Monospace"


# ---------- 主窗口 ----------
class PySSCOMWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PySSCOM — 串口 / TCP 调试助手")
        self.resize(1220, 760)

        self.signals = WorkerSignals()
        self.serial_tp = SerialTransport(self.signals)
        self.tcp_client_tp = TcpClientTransport(self.signals)
        self.tcp_server_tp = TcpServerTransport(self.signals)

        self.rx_bytes = 0
        self.tx_bytes = 0
        self._frame_buf = bytearray()
        self._frame_source = ""
        self._loop_cursor = 0
        self._cmd_rows: list[QuickCommandRow] = []

        self._frame_timer = QTimer(self)
        self._frame_timer.setSingleShot(True)
        self._frame_timer.timeout.connect(self._flush_frame_buffer)

        self._timed_send_timer = QTimer(self)
        self._timed_send_timer.timeout.connect(self._send_main_input)

        self._loop_send_timer = QTimer(self)
        self._loop_send_timer.timeout.connect(self._loop_send_next)

        self._build_ui()
        self._build_menu()
        self._connect_signals()
        self._load_config()
        self.refresh_serial_ports()
        self._update_checksum_preview()

    # ----- UI 构建 -----
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(8, 8, 8, 6)
        root_layout.setSpacing(6)

        # 顶部模式与连接栏
        top_box = QGroupBox("连接配置")
        top_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        top_layout = QHBoxLayout(top_box)
        top_layout.setContentsMargins(10, 14, 10, 10)
        top_layout.setSpacing(10)

        self.combo_mode = QComboBox()
        self.combo_mode.addItems(["串口 (Serial)", "TCP Client", "TCP Server"])
        self.combo_mode.setMinimumWidth(120)

        self.btn_toggle_conn = QPushButton("打开串口")
        self.btn_toggle_conn.setMinimumWidth(116)
        self.btn_toggle_conn.setFixedHeight(36)
        self.btn_toggle_conn.setStyleSheet(BTN_PRIMARY_STYLE)

        self.mode_stack = QStackedWidget()
        self.mode_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.mode_stack.setMinimumHeight(104)
        self.mode_stack.addWidget(self._build_serial_panel())
        self.mode_stack.addWidget(self._build_tcp_client_panel())
        self.mode_stack.addWidget(self._build_tcp_server_panel())

        mode_col = QVBoxLayout()
        mode_col.setSpacing(6)
        mode_col.addWidget(QLabel("通信模式:"))
        mode_col.addWidget(self.combo_mode)
        mode_col.addSpacing(4)
        mode_col.addWidget(self.btn_toggle_conn)
        mode_col.addStretch(1)

        top_layout.setSpacing(14)
        top_layout.addLayout(mode_col)
        top_layout.addWidget(self.mode_stack, 0, Qt.AlignmentFlag.AlignTop)
        top_layout.addStretch(1)
        root_layout.addWidget(top_box)

        # 中部主分割区域：左侧收发，右侧多条发送
        self.main_splitter = QSplitter(Qt.Orientation.Horizontal)

        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        left_layout.addWidget(self._build_receive_group(), 3)
        left_layout.addWidget(self._build_send_group(), 1)

        self.quick_cmd_panel = self._build_quick_cmd_panel()
        self.main_splitter.addWidget(left_widget)
        self.main_splitter.addWidget(self.quick_cmd_panel)
        self.main_splitter.setStretchFactor(0, 3)
        self.main_splitter.setStretchFactor(1, 1)
        self.main_splitter.setSizes([850, 360])

        root_layout.addWidget(self.main_splitter, 1)

        # 状态栏
        status = QStatusBar()
        self.setStatusBar(status)
        self.lbl_conn_state = QLabel("● 未连接")
        self.lbl_conn_state.setStyleSheet("color: #d9534f; font-weight: 600; padding-right: 12px;")
        self.lbl_rx = QLabel("RX: 0 B")
        self.lbl_tx = QLabel("TX: 0 B")
        self.lbl_clients = QLabel("")
        self.btn_reset_cnt = QPushButton("清零计数")
        self.btn_reset_cnt.clicked.connect(self._reset_counters)

        status.addWidget(self.lbl_conn_state)
        status.addWidget(self.lbl_rx)
        status.addWidget(QLabel("  "))
        status.addWidget(self.lbl_tx)
        status.addWidget(QLabel("  "))
        status.addWidget(self.lbl_clients)
        status.addPermanentWidget(self.btn_reset_cnt)

    def _build_serial_panel(self) -> QWidget:
        w = QWidget()
        w.setMinimumHeight(104)
        layout = QGridLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setHorizontalSpacing(8)
        layout.setVerticalSpacing(8)

        # 第 1 行：端口选择
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        self.combo_port = QComboBox()
        self.combo_port.setFixedWidth(220)
        self.combo_port.setFixedHeight(28)
        self.combo_port.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.btn_refresh_port = QPushButton("刷新")
        self.chk_show_tty = QCheckBox("显示 tty.*")
        self.chk_show_tty.setToolTip("macOS 默认仅显示推荐的 /dev/cu.* 设备")
        row1.addWidget(self.combo_port)
        row1.addWidget(self.btn_refresh_port)
        row1.addWidget(self.chk_show_tty)
        row1.addStretch(1)
        layout.addWidget(QLabel("端口:"), 0, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(row1, 0, 1, 1, 7)

        # 第 2 行：波特率 / 校验方式 / 数据位 / 停止位
        self.combo_baud = QComboBox()
        self.combo_baud.setEditable(True)
        self.combo_baud.addItems(BAUD_RATES)
        self.combo_baud.setCurrentText("115200")
        self.combo_baud.setMinimumWidth(112)
        self.combo_baud.setFixedHeight(28)

        self.combo_parity = QComboBox()
        self.combo_parity.addItems(list(PARITY_MAP.keys()))
        self.combo_parity.setMinimumWidth(124)
        self.combo_parity.setFixedHeight(28)

        self.combo_databits = QComboBox()
        self.combo_databits.addItems(["8", "7", "6", "5"])
        self.combo_databits.setMinimumWidth(62)
        self.combo_databits.setFixedHeight(28)

        self.combo_stopbits = QComboBox()
        self.combo_stopbits.addItems(list(STOPBITS_MAP.keys()))
        self.combo_stopbits.setMinimumWidth(62)
        self.combo_stopbits.setFixedHeight(28)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.addWidget(self.combo_baud)
        row2.addSpacing(8)
        row2.addWidget(QLabel("校验方式:"))
        row2.addWidget(self.combo_parity)
        row2.addSpacing(8)
        row2.addWidget(QLabel("数据位:"))
        row2.addWidget(self.combo_databits)
        row2.addSpacing(8)
        row2.addWidget(QLabel("停止位:"))
        row2.addWidget(self.combo_stopbits)
        row2.addStretch(1)
        layout.addWidget(QLabel("波特率:"), 1, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(row2, 1, 1, 1, 7)

        # 第 3 行：流控与 DTR/RTS
        row3 = QHBoxLayout()
        row3.setSpacing(12)
        self.combo_flow = QComboBox()
        self.combo_flow.addItems(["无", "RTS/CTS", "XON/XOFF"])
        self.combo_flow.setMinimumWidth(112)
        self.combo_flow.setFixedHeight(28)
        self.chk_dtr = QCheckBox("DTR")
        self.chk_rts = QCheckBox("RTS")
        row3.addWidget(self.combo_flow)
        row3.addWidget(self.chk_dtr)
        row3.addWidget(self.chk_rts)
        row3.addStretch(1)
        layout.addWidget(QLabel("流控:"), 2, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(row3, 2, 1, 1, 7)

        return w

    def _build_tcp_client_panel(self) -> QWidget:
        w = QWidget()
        layout = QHBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(QLabel("服务器 IP / 域名:"))
        self.edit_tcp_host = QLineEdit("127.0.0.1")
        self.edit_tcp_host.setMinimumWidth(180)
        layout.addWidget(self.edit_tcp_host, 1)

        layout.addWidget(QLabel("端口:"))
        self.spin_tcp_port = QSpinBox()
        self.spin_tcp_port.setRange(1, 65535)
        self.spin_tcp_port.setValue(8080)
        self.spin_tcp_port.setFixedWidth(84)
        layout.addWidget(self.spin_tcp_port)

        self.chk_auto_reconnect = QCheckBox("断开自动重连")
        layout.addWidget(self.chk_auto_reconnect)
        layout.addStretch(1)
        return w

    def _build_tcp_server_panel(self) -> QWidget:
        w = QWidget()
        layout = QHBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(QLabel("监听 IP:"))
        self.combo_srv_ip = QComboBox()
        self.combo_srv_ip.setEditable(True)
        self.combo_srv_ip.addItems(get_local_ips())
        self.combo_srv_ip.setMinimumWidth(135)
        layout.addWidget(self.combo_srv_ip)

        layout.addWidget(QLabel("端口:"))
        self.spin_srv_port = QSpinBox()
        self.spin_srv_port.setRange(1, 65535)
        self.spin_srv_port.setValue(8080)
        self.spin_srv_port.setFixedWidth(84)
        layout.addWidget(self.spin_srv_port)

        layout.addWidget(QLabel("发送目标:"))
        self.combo_srv_target = QComboBox()
        self.combo_srv_target.addItem("全部客户端 (广播)", "ALL")
        self.combo_srv_target.setMinimumWidth(180)
        layout.addWidget(self.combo_srv_target, 1)
        return w

    def _build_receive_group(self) -> QGroupBox:
        box = QGroupBox("接收区")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        self.chk_rx_hex = QCheckBox("HEX 显示")
        self.chk_timestamp = QCheckBox("时间戳")
        self.chk_timestamp.setChecked(True)
        self.chk_show_tx = QCheckBox("显示发送")
        self.chk_show_tx.setChecked(True)
        self.chk_autoscroll = QCheckBox("自动滚动")
        self.chk_autoscroll.setChecked(True)
        self.chk_pause = QCheckBox("暂停显示")

        bar.addWidget(self.chk_rx_hex)
        bar.addWidget(self.chk_timestamp)
        bar.addWidget(self.chk_show_tx)
        bar.addWidget(self.chk_autoscroll)
        bar.addWidget(self.chk_pause)

        bar.addWidget(QLabel("分包(ms):"))
        self.spin_frame_timeout = QSpinBox()
        self.spin_frame_timeout.setRange(0, 2000)
        self.spin_frame_timeout.setSingleStep(10)
        self.spin_frame_timeout.setValue(20)
        self.spin_frame_timeout.setToolTip("收到字节后等待该毫秒数合并为同一行输出；0 为实时输出")
        self.spin_frame_timeout.setFixedWidth(64)
        bar.addWidget(self.spin_frame_timeout)

        bar.addStretch(1)

        self.edit_search = QLineEdit()
        self.edit_search.setPlaceholderText("搜索关键字...")
        self.edit_search.setMaximumWidth(140)
        self.btn_find = QPushButton("查找")
        self.btn_find.setFixedWidth(48)
        self.chk_auto_log = QCheckBox("自动日志")
        self.chk_auto_log.setChecked(True)
        self.chk_auto_log.setToolTip(f"自动将收发内容按天保存到 {LOG_DIR}/log-YYYY-MM-DD.txt")
        self.btn_open_log_dir = QPushButton("日志目录")
        self.btn_open_log_dir.setFixedWidth(68)
        self.btn_open_log_dir.setToolTip(f"打开日志目录: {LOG_DIR}")
        self.btn_save_log = QPushButton("保存")
        self.btn_save_log.setFixedWidth(48)
        self.btn_clear_rx = QPushButton("清空")
        self.btn_clear_rx.setFixedWidth(48)

        bar.addWidget(self.chk_auto_log)
        bar.addWidget(self.btn_open_log_dir)
        bar.addWidget(self.edit_search)
        bar.addWidget(self.btn_find)
        bar.addWidget(self.btn_save_log)
        bar.addWidget(self.btn_clear_rx)

        self.txt_rx = QPlainTextEdit()
        self.txt_rx.setReadOnly(True)
        self.txt_rx.setMaximumBlockCount(15000)
        self.txt_rx.setFont(QFont(get_mono_font_name(), 12))
        self.txt_rx.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)

        layout.addLayout(bar)
        layout.addWidget(self.txt_rx, 1)
        return box

    def _build_send_group(self) -> QGroupBox:
        box = QGroupBox("发送区")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(5)

        # 第一行：发送格式与定时
        opt_bar = QHBoxLayout()
        opt_bar.setSpacing(8)

        self.chk_tx_hex = QCheckBox("HEX 发送")
        opt_bar.addWidget(self.chk_tx_hex)

        opt_bar.addWidget(QLabel("追加换行:"))
        self.combo_newline = QComboBox()
        self.combo_newline.addItems(list(NEWLINE_MAP.keys()))
        opt_bar.addWidget(self.combo_newline)

        opt_bar.addWidget(QLabel("编码:"))
        self.combo_encoding = QComboBox()
        self.combo_encoding.addItems(ENCODINGS)
        opt_bar.addWidget(self.combo_encoding)

        self.chk_timed_send = QCheckBox("定时发送")
        self.spin_send_interval = QSpinBox()
        self.spin_send_interval.setRange(10, 600000)
        self.spin_send_interval.setValue(1000)
        self.spin_send_interval.setSuffix(" ms")
        self.spin_send_interval.setFixedWidth(96)

        opt_bar.addWidget(self.chk_timed_send)
        opt_bar.addWidget(self.spin_send_interval)
        opt_bar.addStretch(1)
        self.btn_toggle_quick = QPushButton("隐藏快捷发送")
        self.btn_toggle_quick.setToolTip("显示或隐藏右侧多条快捷发送面板 (Cmd+E)")
        opt_bar.addWidget(self.btn_toggle_quick)

        # 第二行：校验 / CRC 附加控制栏（参考 SSCOM）
        ck_bar = QHBoxLayout()
        ck_bar.setSpacing(8)

        ck_bar.addWidget(QLabel("校验算法:"))
        self.combo_checksum = QComboBox()
        self.combo_checksum.addItems(CHECKSUM_OPTIONS)
        self.combo_checksum.setMinimumWidth(170)
        ck_bar.addWidget(self.combo_checksum)

        ck_bar.addWidget(QLabel("起始字节:"))
        self.spin_ck_offset = QSpinBox()
        self.spin_ck_offset.setRange(0, 1024)
        self.spin_ck_offset.setValue(0)
        self.spin_ck_offset.setToolTip("从第 N 字节（0 为开头）开始计算校验，可跳过帧头")
        self.spin_ck_offset.setFixedWidth(56)
        ck_bar.addWidget(self.spin_ck_offset)

        self.chk_auto_append_ck = QCheckBox("发送时自动附加")
        self.chk_auto_append_ck.setToolTip("开启后，发送主发送区和 HEX 快捷指令时自动在末尾附加校验字节")
        self.chk_auto_append_ck.setChecked(True)
        ck_bar.addWidget(self.chk_auto_append_ck)

        self.btn_append_ck = QPushButton("附加到发送框")
        self.btn_append_ck.setToolTip("立即计算校验字节并追加到发送框文本末尾（同时关闭自动附加防重复）")
        ck_bar.addWidget(self.btn_append_ck)

        self.lbl_ck_preview = QLabel("")
        self.lbl_ck_preview.setFont(QFont(get_mono_font_name(), 11))
        self.lbl_ck_preview.setStyleSheet("color: #2a7ae2; padding-left: 4px;")
        ck_bar.addWidget(self.lbl_ck_preview, 1)

        # 第三行：发送输入与按钮
        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self.txt_tx = QTextEdit()
        self.txt_tx.setFont(QFont(get_mono_font_name(), 12))
        self.txt_tx.setPlaceholderText("输入要发送的内容（支持 Cmd+Enter 发送；HEX 示例: 01 03 00 00 00 02）")
        self.txt_tx.setMinimumHeight(74)

        btn_col = QVBoxLayout()
        self.btn_send = QPushButton("发送")
        self.btn_send.setFixedSize(88, 44)
        self.btn_send.setStyleSheet(BTN_SEND_STYLE)
        self.btn_clear_tx = QPushButton("清空发送")
        self.btn_clear_tx.setFixedWidth(88)
        btn_col.addWidget(self.btn_send)
        btn_col.addWidget(self.btn_clear_tx)
        btn_col.addStretch(1)

        input_row.addWidget(self.txt_tx, 1)
        input_row.addLayout(btn_col)

        layout.addLayout(opt_bar)
        layout.addLayout(ck_bar)
        layout.addLayout(input_row, 1)
        return box

    def _build_quick_cmd_panel(self) -> QGroupBox:
        box = QGroupBox("多条快捷发送 (SSCOM 扩展)")
        outer = QVBoxLayout(box)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(6)

        top = QHBoxLayout()
        self.chk_loop_send = QCheckBox("循环发送")
        self.spin_loop_interval = QSpinBox()
        self.spin_loop_interval.setRange(20, 600000)
        self.spin_loop_interval.setValue(1000)
        self.spin_loop_interval.setSuffix(" ms")
        self.spin_loop_interval.setFixedWidth(90)
        top.addWidget(self.chk_loop_send)
        top.addWidget(self.spin_loop_interval)
        top.addStretch(1)

        self.scroll_cmds = QScrollArea()
        self.scroll_cmds.setWidgetResizable(True)
        self.cmd_container = QWidget()
        self.cmd_layout = QVBoxLayout(self.cmd_container)
        self.cmd_layout.setContentsMargins(2, 2, 2, 2)
        self.cmd_layout.setSpacing(2)
        self.cmd_layout.addStretch(1)
        self.scroll_cmds.setWidget(self.cmd_container)

        bottom = QHBoxLayout()
        self.btn_add_cmd = QPushButton("+ 添加行")
        self.btn_import_cmds = QPushButton("导入")
        self.btn_export_cmds = QPushButton("导出")
        bottom.addWidget(self.btn_add_cmd)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_import_cmds)
        bottom.addWidget(self.btn_export_cmds)

        outer.addLayout(top)
        outer.addWidget(self.scroll_cmds, 1)
        outer.addLayout(bottom)
        return box

    def _build_menu(self) -> None:
        menu_bar = self.menuBar()
        file_menu = menu_bar.addMenu("文件")

        act_save = QAction("保存接收日志...", self)
        act_save.setShortcut(QKeySequence("Ctrl+S"))
        act_save.triggered.connect(self._save_log)
        file_menu.addAction(act_save)

        act_export = QAction("导出快捷指令...", self)
        act_export.triggered.connect(self._export_commands)
        file_menu.addAction(act_export)

        act_import = QAction("导入快捷指令...", self)
        act_import.triggered.connect(self._import_commands)
        file_menu.addAction(act_import)

        edit_menu = menu_bar.addMenu("操作")
        act_send = QAction("发送数据", self)
        act_send.setShortcut(QKeySequence("Ctrl+Return"))
        act_send.triggered.connect(self._send_main_input)
        edit_menu.addAction(act_send)

        act_clear = QAction("清空接收区", self)
        act_clear.setShortcut(QKeySequence("Ctrl+K"))
        act_clear.triggered.connect(self.txt_rx.clear)
        edit_menu.addAction(act_clear)

        act_refresh = QAction("刷新串口列表", self)
        act_refresh.setShortcut(QKeySequence("Ctrl+R"))
        act_refresh.triggered.connect(self.refresh_serial_ports)
        edit_menu.addAction(act_refresh)

        act_find = QAction("查找接收内容", self)
        act_find.setShortcut(QKeySequence("Ctrl+F"))
        act_find.triggered.connect(self.edit_search.setFocus)
        edit_menu.addAction(act_find)

        act_toggle_quick = QAction("显示/隐藏多条快捷发送", self)
        act_toggle_quick.setShortcut(QKeySequence("Ctrl+E"))
        act_toggle_quick.triggered.connect(self._toggle_quick_panel)
        edit_menu.addAction(act_toggle_quick)

    def _connect_signals(self) -> None:
        self.combo_mode.currentIndexChanged.connect(self._on_mode_changed)
        self.btn_refresh_port.clicked.connect(self.refresh_serial_ports)
        self.chk_show_tty.toggled.connect(self.refresh_serial_ports)
        self.btn_toggle_conn.clicked.connect(self._toggle_connection)

        self.chk_dtr.toggled.connect(self.serial_tp.set_dtr)
        self.chk_rts.toggled.connect(self.serial_tp.set_rts)
        self.chk_auto_reconnect.toggled.connect(self.tcp_client_tp.set_auto_reconnect)

        self.btn_send.clicked.connect(self._send_main_input)
        self.btn_clear_tx.clicked.connect(self.txt_tx.clear)
        self.btn_clear_rx.clicked.connect(self.txt_rx.clear)
        self.btn_save_log.clicked.connect(self._save_log)
        self.btn_open_log_dir.clicked.connect(self._open_log_dir)
        self.btn_find.clicked.connect(self._find_next)
        self.edit_search.returnPressed.connect(self._find_next)

        self.btn_append_ck.clicked.connect(self._append_checksum_to_tx)
        self.txt_tx.textChanged.connect(self._update_checksum_preview)
        self.chk_tx_hex.toggled.connect(self._update_checksum_preview)
        self.combo_checksum.currentIndexChanged.connect(self._update_checksum_preview)
        self.spin_ck_offset.valueChanged.connect(self._update_checksum_preview)
        self.combo_encoding.currentIndexChanged.connect(self._update_checksum_preview)
        self.combo_newline.currentIndexChanged.connect(self._update_checksum_preview)

        self.chk_timed_send.toggled.connect(self._toggle_timed_send)
        self.spin_send_interval.valueChanged.connect(self._update_timed_send_interval)

        self.chk_loop_send.toggled.connect(self._toggle_loop_send)
        self.spin_loop_interval.valueChanged.connect(
            lambda v: self._loop_send_timer.setInterval(v) if self._loop_send_timer.isActive() else None
        )
        self.btn_toggle_quick.clicked.connect(self._toggle_quick_panel)
        self.btn_add_cmd.clicked.connect(lambda: self._add_cmd_row(QuickCmd()))
        self.btn_import_cmds.clicked.connect(self._import_commands)
        self.btn_export_cmds.clicked.connect(self._export_commands)

        # 工作线程信号
        self.signals.data_received.connect(self._on_data_received)
        self.signals.status_changed.connect(self._on_status_changed)
        self.signals.system_log.connect(self._append_system_log)
        self.signals.clients_changed.connect(self._on_clients_changed)
        self.signals.error_occurred.connect(self._on_error)

    # ----- 连接控制 -----
    def _is_active_mode_connected(self) -> bool:
        mode = self.combo_mode.currentIndex()
        if mode == 0:
            return self.serial_tp.is_open
        if mode == 1:
            return self.tcp_client_tp.is_connected
        return self.tcp_server_tp.is_listening

    def _on_mode_changed(self, index: int) -> None:
        self.mode_stack.setCurrentIndex(index)
        self._update_toggle_button()

    def _update_toggle_button(self) -> None:
        mode = self.combo_mode.currentIndex()
        connected = self._is_active_mode_connected()
        if mode == 0:
            self.btn_toggle_conn.setText("关闭串口" if connected else "打开串口")
        elif mode == 1:
            self.btn_toggle_conn.setText("断开连接" if connected else "连接服务器")
        else:
            self.btn_toggle_conn.setText("停止监听" if connected else "启动监听")
        self.btn_toggle_conn.setStyleSheet(BTN_DANGER_STYLE if connected else BTN_PRIMARY_STYLE)

    def refresh_serial_ports(self) -> None:
        prev = self.combo_port.currentData()
        self.combo_port.clear()
        ports = list_macos_serial_ports(include_tty=self.chk_show_tty.isChecked())
        for dev, label in ports:
            self.combo_port.addItem(label, dev)
        if prev:
            idx = self.combo_port.findData(prev)
            if idx >= 0:
                self.combo_port.setCurrentIndex(idx)
        if not ports:
            self.combo_port.addItem("未检测到串口设备", "")

    def _toggle_connection(self) -> None:
        mode = self.combo_mode.currentIndex()
        if self._is_active_mode_connected():
            self.chk_timed_send.setChecked(False)
            self.chk_loop_send.setChecked(False)
            if mode == 0:
                self.serial_tp.close()
            elif mode == 1:
                self.tcp_client_tp.close()
            else:
                self.tcp_server_tp.stop()
            return

        try:
            if mode == 0:
                port = self.combo_port.currentData()
                if not port:
                    raise RuntimeError("请先选择有效的串口设备")
                baud = int(self.combo_baud.currentText().strip())
                databits = int(self.combo_databits.currentText())
                parity = PARITY_MAP[self.combo_parity.currentText()]
                stopbits = STOPBITS_MAP[self.combo_stopbits.currentText()]
                flow = self.combo_flow.currentText()
                self.serial_tp.open(
                    port=port,
                    baudrate=baud,
                    bytesize=databits,
                    parity=parity,
                    stopbits=stopbits,
                    rtscts=(flow == "RTS/CTS"),
                    xonxoff=(flow == "XON/XOFF"),
                    dtr=self.chk_dtr.isChecked(),
                    rts=self.chk_rts.isChecked(),
                )
            elif mode == 1:
                host = self.edit_tcp_host.text().strip()
                if not host:
                    raise RuntimeError("请输入服务器 IP 或域名")
                port = self.spin_tcp_port.value()
                self.tcp_client_tp.connect(host, port, self.chk_auto_reconnect.isChecked())
                self.btn_toggle_conn.setText("断开连接")
            else:
                bind_ip = self.combo_srv_ip.currentText().strip() or "0.0.0.0"
                port = self.spin_srv_port.value()
                self.tcp_server_tp.start(bind_ip, port)
        except Exception as e:
            self._on_error(str(e))

    def _on_status_changed(self, connected: bool, message: str) -> None:
        color = "#28a745" if connected else "#d9534f"
        self.lbl_conn_state.setText(f"● {message}")
        self.lbl_conn_state.setStyleSheet(f"color: {color}; font-weight: 600; padding-right: 12px;")
        self._update_toggle_button()
        self._append_system_log(message)

    def _on_clients_changed(self, clients: list[str]) -> None:
        prev = self.combo_srv_target.currentData()
        self.combo_srv_target.clear()
        self.combo_srv_target.addItem(f"全部客户端 (广播 {len(clients)})", "ALL")
        for c in clients:
            self.combo_srv_target.addItem(c, c)
        if prev:
            idx = self.combo_srv_target.findData(prev)
            if idx >= 0:
                self.combo_srv_target.setCurrentIndex(idx)
        if self.combo_mode.currentIndex() == 2 and self.tcp_server_tp.is_listening:
            self.lbl_clients.setText(f"在线客户端: {len(clients)}")
        else:
            self.lbl_clients.setText("")

    def _on_error(self, msg: str) -> None:
        self._append_system_log(f"错误: {msg}")
        self.statusBar().showMessage(msg, 5000)

    # ----- 接收与显示 -----
    def _on_data_received(self, data: bytes, source: str) -> None:
        self.rx_bytes += len(data)
        self.lbl_rx.setText(f"RX: {self.rx_bytes} B")
        timeout_ms = self.spin_frame_timeout.value()
        if timeout_ms <= 0:
            self._render_packet(data, "RX", source)
            return

        if self._frame_buf and self._frame_source != source:
            self._flush_frame_buffer()
        self._frame_buf.extend(data)
        self._frame_source = source
        self._frame_timer.start(timeout_ms)

    def _flush_frame_buffer(self) -> None:
        if not self._frame_buf:
            return
        data = bytes(self._frame_buf)
        src = self._frame_source
        self._frame_buf.clear()
        self._render_packet(data, "RX", src)

    def _format_payload(self, data: bytes) -> str:
        if self.chk_rx_hex.isChecked():
            return bytes_to_hex(data)
        enc = self.combo_encoding.currentText()
        return data.decode(enc, errors="replace")

    def _append_text(self, text: str, ensure_newline: bool = True) -> None:
        cursor = self.txt_rx.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if ensure_newline and text and not text.endswith("\n"):
            text += "\n"
        cursor.insertText(text)
        if self.chk_autoscroll.isChecked():
            self.txt_rx.setTextCursor(cursor)
            self.txt_rx.ensureCursorVisible()

    def _write_daily_log(self, line: str) -> None:
        if not self.chk_auto_log.isChecked():
            return
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            log_path = LOG_DIR / f"log-{datetime.now().strftime('%Y-%m-%d')}.txt"
            text = line if line.endswith("\n") else line + "\n"
            with log_path.open("a", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            self.statusBar().showMessage(f"写入日志失败: {e}", 4000)

    def _open_log_dir(self) -> None:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_DIR)))
        except OSError as e:
            QMessageBox.warning(self, "无法打开日志目录", str(e))

    def _render_packet(self, data: bytes, direction: str, source: str = "", show_in_ui: bool = True) -> None:
        payload = self._format_payload(data)
        log_src = f"{direction} {source}" if (source and source != "SERIAL") else direction
        self._write_daily_log(f"[{format_timestamp()}] [{log_src}] {payload}")
        if not show_in_ui or self.chk_pause.isChecked():
            return
        parts: list[str] = []
        if self.chk_timestamp.isChecked():
            parts.append(f"[{format_timestamp()}]")
        if source and source != "SERIAL":
            parts.append(f"[{direction} {source}]")
        elif self.chk_timestamp.isChecked() or self.chk_show_tx.isChecked():
            parts.append(f"[{direction}]")
        prefix = (" ".join(parts) + " ") if parts else ""
        if prefix:
            self._append_text(prefix + payload, ensure_newline=True)
        else:
            self._append_text(payload, ensure_newline=self.chk_rx_hex.isChecked())

    def _append_system_log(self, text: str) -> None:
        line = f"[{format_timestamp()}] [SYS] {text}"
        self._write_daily_log(line)
        if self.chk_pause.isChecked():
            return
        self._append_text(line, ensure_newline=True)

    # ----- 校验预览与发送逻辑 -----
    def _build_raw_payload(self, text: str, is_hex: bool, use_newline: bool = True) -> bytes:
        if is_hex:
            return parse_hex_string(text)
        enc = self.combo_encoding.currentText()
        data = text.encode(enc, errors="replace")
        if use_newline:
            data += NEWLINE_MAP[self.combo_newline.currentText()]
        return data

    def _build_payload(self, text: str, is_hex: bool, use_newline: bool = True) -> bytes:
        data = self._build_raw_payload(text, is_hex, use_newline=use_newline)
        mode = self.combo_checksum.currentText()
        if self.chk_auto_append_ck.isChecked() and mode != "无":
            data = append_checksum(data, mode, start_offset=self.spin_ck_offset.value())
        return data

    def _update_checksum_preview(self) -> None:
        mode = self.combo_checksum.currentText()
        if mode == "无":
            self.lbl_ck_preview.setText("")
            return
        text = self.txt_tx.toPlainText()
        if not text.strip():
            self.lbl_ck_preview.setText("校验预览: —")
            return
        try:
            raw = self._build_raw_payload(text, self.chk_tx_hex.isChecked(), use_newline=True)
            offset = self.spin_ck_offset.value()
            if offset >= len(raw):
                self.lbl_ck_preview.setText("偏移超出长度")
                self.lbl_ck_preview.setStyleSheet("color: #d9534f; padding-left: 4px;")
                return
            ck = compute_checksum(raw, mode, start_offset=offset)
            self.lbl_ck_preview.setText(f"校验预览: {bytes_to_hex(ck)}")
            self.lbl_ck_preview.setStyleSheet("color: #2a7ae2; padding-left: 4px;")
        except ValueError:
            self.lbl_ck_preview.setText("HEX 格式有误")
            self.lbl_ck_preview.setStyleSheet("color: #d9534f; padding-left: 4px;")

    def _append_checksum_to_tx(self) -> None:
        mode = self.combo_checksum.currentText()
        if mode == "无":
            self.statusBar().showMessage("请先在下拉框中选择一种校验算法", 3000)
            return
        if not self.chk_tx_hex.isChecked():
            self.statusBar().showMessage("附加校验字节到发送框仅在 HEX 发送模式下可用", 3500)
            return
        text = self.txt_tx.toPlainText()
        try:
            raw = parse_hex_string(text)
        except ValueError as e:
            self._on_error(str(e))
            return
        if not raw:
            self.statusBar().showMessage("发送框为空，无法计算校验", 3000)
            return
        ck = compute_checksum(raw, mode, start_offset=self.spin_ck_offset.value())
        if not ck:
            self.statusBar().showMessage("起始偏移超出当前数据长度", 3000)
            return
        # 规范化显示并追加校验字节，同时关闭自动附加以免发送时重复附加
        self.txt_tx.setPlainText(bytes_to_hex(raw + ck))
        if self.chk_auto_append_ck.isChecked():
            self.chk_auto_append_ck.setChecked(False)
        self.statusBar().showMessage(f"已附加 {mode}: {bytes_to_hex(ck)}（已自动关闭“发送时自动附加”避免重复）", 4500)

    def _send_bytes(self, data: bytes) -> None:
        if not data:
            return
        mode = self.combo_mode.currentIndex()
        try:
            if mode == 0:
                sent = self.serial_tp.send(data)
                src = "SERIAL"
            elif mode == 1:
                sent = self.tcp_client_tp.send(data)
                src = f"{self.edit_tcp_host.text()}:{self.spin_tcp_port.value()}"
            else:
                target = self.combo_srv_target.currentData() or "ALL"
                sent = self.tcp_server_tp.send(data, target)
                src = target
            self.tx_bytes += sent
            self.lbl_tx.setText(f"TX: {self.tx_bytes} B")
            self._render_packet(data, "TX", src, show_in_ui=self.chk_show_tx.isChecked())
        except Exception as e:
            self._on_error(str(e))
            if self._timed_send_timer.isActive():
                self.chk_timed_send.setChecked(False)
            if self._loop_send_timer.isActive():
                self.chk_loop_send.setChecked(False)

    def _send_main_input(self) -> None:
        text = self.txt_tx.toPlainText()
        if not text:
            return
        try:
            payload = self._build_payload(text, self.chk_tx_hex.isChecked(), use_newline=True)
        except ValueError as e:
            self._on_error(str(e))
            if self._timed_send_timer.isActive():
                self.chk_timed_send.setChecked(False)
            return
        self._send_bytes(payload)

    def _toggle_timed_send(self, enabled: bool) -> None:
        if enabled:
            self._timed_send_timer.start(self.spin_send_interval.value())
        else:
            self._timed_send_timer.stop()

    def _update_timed_send_interval(self, ms: int) -> None:
        if self._timed_send_timer.isActive():
            self._timed_send_timer.setInterval(ms)

    def _set_quick_panel_visible(self, visible: bool) -> None:
        self.quick_cmd_panel.setVisible(visible)
        self.btn_toggle_quick.setText("隐藏快捷发送" if visible else "显示快捷发送")
        if visible:
            total = max(self.main_splitter.width(), 1000)
            self.main_splitter.setSizes([int(total * 0.7), int(total * 0.3)])

    def _toggle_quick_panel(self) -> None:
        self._set_quick_panel_visible(not self.quick_cmd_panel.isVisible())

    # ----- 多条快捷发送 -----
    def _reindex_cmd_rows(self) -> None:
        for i, row in enumerate(self._cmd_rows):
            row.index = i
            row.edit_data.setPlaceholderText(f"指令 {i + 1}")

    def _add_cmd_row(self, cmd: QuickCmd) -> None:
        row = QuickCommandRow(len(self._cmd_rows), cmd)
        row.send_requested.connect(self._send_quick_cmd)
        row.delete_requested.connect(self._delete_cmd_row)
        self._cmd_rows.append(row)
        self.cmd_layout.insertWidget(self.cmd_layout.count() - 1, row)

    def _delete_cmd_row(self, index: int) -> None:
        if 0 <= index < len(self._cmd_rows):
            row = self._cmd_rows.pop(index)
            self.cmd_layout.removeWidget(row)
            row.deleteLater()
            self._reindex_cmd_rows()

    def _send_quick_cmd(self, index: int) -> None:
        if not (0 <= index < len(self._cmd_rows)):
            return
        model = self._cmd_rows[index].to_model()
        if not model.data:
            return
        try:
            payload = self._build_payload(model.data, model.is_hex, use_newline=True)
        except ValueError as e:
            self._on_error(f"指令 {index + 1}: {e}")
            return
        self._send_bytes(payload)

    def _toggle_loop_send(self, enabled: bool) -> None:
        if enabled:
            self._loop_cursor = 0
            self._loop_send_timer.start(self.spin_loop_interval.value())
        else:
            self._loop_send_timer.stop()

    def _loop_send_next(self) -> None:
        checked = [i for i, r in enumerate(self._cmd_rows) if r.chk_loop.isChecked() and r.edit_data.text().strip()]
        if not checked:
            self._on_error("请先勾选至少一条非空快捷指令")
            self.chk_loop_send.setChecked(False)
            return
        idx = checked[self._loop_cursor % len(checked)]
        self._loop_cursor = (self._loop_cursor + 1) % len(checked)
        self._send_quick_cmd(idx)

    # ----- 搜索 / 保存 / 计数 -----
    def _find_next(self) -> None:
        kw = self.edit_search.text()
        if not kw:
            return
        found = self.txt_rx.find(kw)
        if not found:
            cursor = self.txt_rx.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            self.txt_rx.setTextCursor(cursor)
            if not self.txt_rx.find(kw):
                self.statusBar().showMessage(f"未找到关键字: {kw}", 3000)

    def _save_log(self) -> None:
        default_name = f"sscom_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存接收日志", str(Path.home() / default_name), "Text Files (*.txt *.log);;All Files (*)"
        )
        if not path:
            return
        try:
            Path(path).write_text(self.txt_rx.toPlainText(), encoding="utf-8")
            self.statusBar().showMessage(f"日志已保存: {path}", 4000)
        except OSError as e:
            QMessageBox.warning(self, "保存失败", str(e))

    def _reset_counters(self) -> None:
        self.rx_bytes = 0
        self.tx_bytes = 0
        self.lbl_rx.setText("RX: 0 B")
        self.lbl_tx.setText("TX: 0 B")

    # ----- 配置持久化 -----
    def _collect_config(self) -> dict:
        return {
            "mode": self.combo_mode.currentIndex(),
            "baud": self.combo_baud.currentText(),
            "databits": self.combo_databits.currentText(),
            "parity": self.combo_parity.currentText(),
            "stopbits": self.combo_stopbits.currentText(),
            "flow": self.combo_flow.currentText(),
            "show_tty": self.chk_show_tty.isChecked(),
            "tcp_host": self.edit_tcp_host.text(),
            "tcp_port": self.spin_tcp_port.value(),
            "srv_ip": self.combo_srv_ip.currentText(),
            "srv_port": self.spin_srv_port.value(),
            "rx_hex": self.chk_rx_hex.isChecked(),
            "timestamp": self.chk_timestamp.isChecked(),
            "show_tx": self.chk_show_tx.isChecked(),
            "auto_log": self.chk_auto_log.isChecked(),
            "frame_timeout": self.spin_frame_timeout.value(),
            "tx_hex": self.chk_tx_hex.isChecked(),
            "newline": self.combo_newline.currentText(),
            "checksum": self.combo_checksum.currentText(),
            "ck_offset": self.spin_ck_offset.value(),
            "auto_append_ck": self.chk_auto_append_ck.isChecked(),
            "encoding": self.combo_encoding.currentText(),
            "send_interval": self.spin_send_interval.value(),
            "loop_interval": self.spin_loop_interval.value(),
            "show_quick_panel": self.quick_cmd_panel.isVisible(),
            "main_tx": self.txt_tx.toPlainText(),
            "commands": [asdict(r.to_model()) for r in self._cmd_rows],
        }

    def _apply_commands(self, cmds: list[dict]) -> None:
        while self._cmd_rows:
            row = self._cmd_rows.pop()
            self.cmd_layout.removeWidget(row)
            row.deleteLater()
        for item in cmds:
            self._add_cmd_row(
                QuickCmd(
                    checked=bool(item.get("checked", False)),
                    is_hex=bool(item.get("is_hex", False)),
                    data=str(item.get("data", "")),
                    note=str(item.get("note", "")),
                )
            )

    def _default_commands(self) -> list[dict]:
        return [
            asdict(QuickCmd(False, False, "AT", "测试AT")),
            asdict(QuickCmd(False, False, "AT+GMR", "查看版本")),
            asdict(QuickCmd(False, True, "01 03 00 00 00 02", "Modbus读保持")),
            asdict(QuickCmd(False, True, "01 04 00 00 00 02", "Modbus读输入")),
        ] + [asdict(QuickCmd()) for _ in range(8)]

    def _load_config(self) -> None:
        if not CONFIG_PATH.exists():
            self._apply_commands(self._default_commands())
            return
        try:
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            self._apply_commands(self._default_commands())
            return

        self.combo_mode.setCurrentIndex(int(cfg.get("mode", 0)))
        self.combo_baud.setCurrentText(str(cfg.get("baud", "115200")))
        self.combo_databits.setCurrentText(str(cfg.get("databits", "8")))
        self.combo_parity.setCurrentText(str(cfg.get("parity", "N (无校验)")))
        self.combo_stopbits.setCurrentText(str(cfg.get("stopbits", "1")))
        self.combo_flow.setCurrentText(str(cfg.get("flow", "无")))
        self.chk_show_tty.setChecked(bool(cfg.get("show_tty", False)))
        self.edit_tcp_host.setText(str(cfg.get("tcp_host", "127.0.0.1")))
        self.spin_tcp_port.setValue(int(cfg.get("tcp_port", 8080)))
        self.combo_srv_ip.setCurrentText(str(cfg.get("srv_ip", "0.0.0.0")))
        self.spin_srv_port.setValue(int(cfg.get("srv_port", 8080)))
        self.chk_rx_hex.setChecked(bool(cfg.get("rx_hex", False)))
        self.chk_timestamp.setChecked(bool(cfg.get("timestamp", True)))
        self.chk_show_tx.setChecked(bool(cfg.get("show_tx", True)))
        self.chk_auto_log.setChecked(bool(cfg.get("auto_log", True)))
        self.spin_frame_timeout.setValue(int(cfg.get("frame_timeout", 20)))
        self.chk_tx_hex.setChecked(bool(cfg.get("tx_hex", False)))
        self.combo_newline.setCurrentText(str(cfg.get("newline", "无")))
        self.combo_checksum.setCurrentText(str(cfg.get("checksum", "无")))
        self.spin_ck_offset.setValue(int(cfg.get("ck_offset", 0)))
        self.chk_auto_append_ck.setChecked(bool(cfg.get("auto_append_ck", True)))
        self.combo_encoding.setCurrentText(str(cfg.get("encoding", "utf-8")))
        self.spin_send_interval.setValue(int(cfg.get("send_interval", 1000)))
        self.spin_loop_interval.setValue(int(cfg.get("loop_interval", 1000)))
        self.txt_tx.setPlainText(str(cfg.get("main_tx", "")))
        self._set_quick_panel_visible(bool(cfg.get("show_quick_panel", True)))
        cmds = cfg.get("commands") or self._default_commands()
        self._apply_commands(cmds)

    def _save_config(self) -> None:
        try:
            CONFIG_PATH.write_text(
                json.dumps(self._collect_config(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError:
            pass

    def _export_commands(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "导出快捷指令预设", str(Path.home() / "pysscom_commands.json"), "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            data = [asdict(r.to_model()) for r in self._cmd_rows]
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            self.statusBar().showMessage(f"已导出指令: {path}", 4000)
        except OSError as e:
            QMessageBox.warning(self, "导出失败", str(e))

    def _import_commands(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入快捷指令预设", str(Path.home()), "JSON Files (*.json)"
        )
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(data, list):
                raise ValueError("JSON 文件格式应为指令数组")
            self._apply_commands(data)
            self.statusBar().showMessage(f"已导入 {len(data)} 条指令", 4000)
        except Exception as e:
            QMessageBox.warning(self, "导入失败", str(e))

    def closeEvent(self, event) -> None:
        self._timed_send_timer.stop()
        self._loop_send_timer.stop()
        self._frame_timer.stop()
        self._save_config()
        self.serial_tp.close()
        self.tcp_client_tp.close()
        self.tcp_server_tp.stop()
        super().closeEvent(event)


def get_resource_path(filename: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / filename


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("PySSCOM")

    icon_path = get_resource_path("icon.png")
    icon = QIcon(str(icon_path)) if icon_path.exists() else None
    if icon is not None:
        app.setWindowIcon(icon)

    win = PySSCOMWindow()
    if icon is not None:
        win.setWindowIcon(icon)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()