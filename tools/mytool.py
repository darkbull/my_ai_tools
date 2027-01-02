#!/usr/bin/env python3
"""
MyTool - PyQt6 常用开发小工具集
功能：
1. 时间戳转换
   - 时间戳 -> 日期字符串（默认东八区 UTC+8，支持自动识别 s/ms/µs/ns 与十六进制）
   - 日期字符串 -> 时间戳（秒 / 毫秒 / 十六进制）
   - 顶部实时时钟与一键复制 / 填入
   - 批量多行时间戳转换
2. JSON 工具
   - JSON 格式化（可选缩进、按 Key 排序、保留中文）
   - JSON 最小化（压缩去除空白）
   - 语法高亮、合法性校验与错误行列定位、支持撤销 (Cmd/Ctrl+Z)
3. HTML 工具
   - HTML 格式化 / 最小化 / Base64 简单混淆
4. MacOS工具
   - 端口占用查询：输入端口号，查看当前系统占用该端口的进程信息
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from PyQt6.QtCore import QRegularExpression, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QIntValidator,
    QPalette,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
)
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


WEEKDAYS_CN = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]

TIMEZONE_OPTIONS: list[tuple[str, timezone | None]] = [
    ("UTC+08:00  东八区 (北京 / 上海 / 台北)", timezone(timedelta(hours=8))),
    ("UTC+00:00  协调世界时 (UTC / GMT)", timezone.utc),
    ("本地系统时区", None),
    ("UTC+09:00  东九区 (东京 / 首尔)", timezone(timedelta(hours=9))),
    ("UTC+07:00  东七区 (曼谷 / 雅加达)", timezone(timedelta(hours=7))),
    ("UTC+05:30  印度标准时间 (IST)", timezone(timedelta(hours=5, minutes=30))),
    ("UTC+01:00  中欧时间 (CET)", timezone(timedelta(hours=1))),
    ("UTC-05:00  美东标准时间 (EST)", timezone(timedelta(hours=-5))),
    ("UTC-08:00  太平洋标准时间 (PST)", timezone(timedelta(hours=-8))),
]

# 补充其余整点时区
_EXISTING_OFFSETS = {
    tz.utcoffset(None) for _, tz in TIMEZONE_OPTIONS if tz is not None
}
for _h in range(-12, 15):
    _td = timedelta(hours=_h)
    if _td not in _EXISTING_OFFSETS:
        _sign = "+" if _h >= 0 else "-"
        _label = f"UTC{_sign}{abs(_h):02d}:00"
        TIMEZONE_OPTIONS.append((_label, timezone(_td)))

FORMAT_PRESETS: list[tuple[str, str]] = [
    ("标准格式 (YYYY-MM-DD HH:MM:SS)", "%Y-%m-%d %H:%M:%S"),
    ("含毫秒 (YYYY-MM-DD HH:MM:SS.fff)", "%Y-%m-%d %H:%M:%S.%f"),
    ("ISO 8601 (YYYY-MM-DDTHH:MM:SS+HH:MM)", "ISO8601"),
    ("斜杠格式 (YYYY/MM/DD HH:MM:SS)", "%Y/%m/%d %H:%M:%S"),
    ("中文格式 (YYYY年MM月DD日 HH:MM:SS)", "%Y年%m月%d日 %H:%M:%S"),
    ("紧凑格式 (YYYYMMDD_HHMMSS)", "%Y%m%d_%H%M%S"),
    ("仅日期 (YYYY-MM-DD)", "%Y-%m-%d"),
]

UNIT_OPTIONS = [
    ("自动识别", "auto"),
    ("秒 (s)", "s"),
    ("毫秒 (ms)", "ms"),
    ("微秒 (µs)", "us"),
    ("纳秒 (ns)", "ns"),
]

JSON_INDENT_OPTIONS: list[tuple[str, int | str]] = [
    ("2 空格", 2),
    ("4 空格", 4),
    ("Tab", "\t"),
]


def get_local_tz() -> timezone:
    return datetime.now().astimezone().tzinfo  # type: ignore[return-value]


def parse_timestamp_value(raw: str, unit_mode: str = "auto") -> tuple[float, str, int]:
    """
    解析时间戳字符串，返回 (秒级浮点时间戳, 识别到的单位标签, 原始整数/浮点对应的整数秒)。
    支持十进制整数、浮点数、负数以及 0x 开头的十六进制。
    """
    text = raw.strip()
    if not text:
        raise ValueError("请输入时间戳")

    cleaned = text.replace(",", "").replace("_", "").strip()

    is_hex = bool(re.fullmatch(r"[+-]?0[xX][0-9a-fA-F]+", cleaned))
    if is_hex:
        num = float(int(cleaned, 16))
    else:
        try:
            num = float(cleaned)
        except ValueError as exc:
            raise ValueError("无法识别的时间戳格式（支持十进制或 0x 十六进制）") from exc

    abs_num = abs(num)
    if unit_mode == "auto":
        if abs_num < 1e11:
            detected = "s"
        elif abs_num < 1e14:
            detected = "ms"
        elif abs_num < 1e17:
            detected = "us"
        else:
            detected = "ns"
    else:
        detected = unit_mode

    divisors = {"s": 1.0, "ms": 1e3, "us": 1e6, "ns": 1e9}
    unit_names = {"s": "秒 (s)", "ms": "毫秒 (ms)", "us": "微秒 (µs)", "ns": "纳秒 (ns)"}
    sec = num / divisors[detected]
    label = unit_names[detected] + (" · 十六进制" if is_hex else "")
    return sec, label, int(sec)


def format_datetime(dt: datetime, fmt: str) -> str:
    if fmt == "ISO8601":
        return dt.isoformat(timespec="seconds")
    if "%f" in fmt:
        ms = f"{dt.microsecond // 1000:03d}"
        return dt.strftime(fmt.replace("%f", ms))
    return dt.strftime(fmt)


def format_relative_time(target_sec: float) -> str:
    diff = time.time() - target_sec
    suffix = "前" if diff >= 0 else "后"
    secs = abs(diff)
    if secs < 60:
        return f"{int(secs)} 秒{suffix}"
    if secs < 3600:
        return f"{int(secs // 60)} 分钟{suffix}"
    if secs < 86400:
        hours = int(secs // 3600)
        mins = int((secs % 3600) // 60)
        return f"{hours} 小时 {mins} 分钟{suffix}"
    days = int(secs // 86400)
    if days < 365:
        return f"{days} 天{suffix}"
    years = days // 365
    rem_days = days % 365
    return f"{years} 年 {rem_days} 天{suffix}"


def parse_date_string(raw: str, tz: timezone) -> datetime:
    """解析常见日期字符串，若输入未带时区信息则附加所选时区。"""
    text = raw.strip()
    if not text:
        raise ValueError("请输入日期字符串")

    iso_candidate = text.replace("Z", "+00:00").replace("z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso_candidate)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=tz)
    except ValueError:
        pass

    patterns = [
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S.%f",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y/%m/%d",
        "%Y年%m月%d日 %H:%M:%S",
        "%Y年%m月%d日 %H:%M",
        "%Y年%m月%d日",
        "%Y%m%d_%H%M%S",
        "%Y%m%d%H%M%S",
        "%Y%m%d",
    ]
    for p in patterns:
        try:
            return datetime.strptime(text, p).replace(tzinfo=tz)
        except ValueError:
            continue

    raise ValueError("无法解析该日期格式，示例：2026-12-28 23:26:25")


class JsonSyntaxHighlighter(QSyntaxHighlighter):
    """轻量 JSON 语法高亮（兼顾浅色与深色模式可读性）。"""

    def __init__(self, document) -> None:
        super().__init__(document)
        self._rules: list[tuple[QRegularExpression, QTextCharFormat]] = []

        # 字符串值
        str_fmt = QTextCharFormat()
        str_fmt.setForeground(QColor("#2e8b57"))
        self._rules.append((QRegularExpression(r'"(?:\\.|[^"\\])*"'), str_fmt))

        # 键名（覆盖前面的字符串高亮）
        key_fmt = QTextCharFormat()
        key_fmt.setForeground(QColor("#2b7de9"))
        key_fmt.setFontWeight(QFont.Weight.DemiBold)
        self._rules.append((QRegularExpression(r'"(?:\\.|[^"\\])*"(?=\s*:)'), key_fmt))

        # 数字
        num_fmt = QTextCharFormat()
        num_fmt.setForeground(QColor("#d97706"))
        self._rules.append(
            (QRegularExpression(r"(?<![A-Za-z0-9_])-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"), num_fmt)
        )

        # 布尔与 null
        kw_fmt = QTextCharFormat()
        kw_fmt.setForeground(QColor("#9333ea"))
        kw_fmt.setFontWeight(QFont.Weight.DemiBold)
        self._rules.append((QRegularExpression(r"\b(?:true|false|null)\b"), kw_fmt))

    def highlightBlock(self, text: str) -> None:
        for pattern, fmt in self._rules:
            it = pattern.globalMatch(text)
            while it.hasNext():
                match = it.next()
                self.setFormat(match.capturedStart(), match.capturedLength(), fmt)


class _HtmlFormatter(HTMLParser):
    """轻量 HTML 格式化器，保留标签原文与 script/style 内容。"""
    BLOCK_TAGS = {"html", "head", "body", "div", "section", "article", "header", "footer", "main", "nav", "form", "ul", "ol", "li", "table", "thead", "tbody", "tr", "h1", "h2", "h3", "p", "pre", "script", "style"}
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.depth = 0
        self.line_start = True

    def _write(self, value: str, indent: bool = False) -> None:
        if indent and self.line_start:
            self.parts.append("  " * max(0, self.depth))
        self.parts.append(value)
        self.line_start = value.endswith("\n")

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in self.BLOCK_TAGS and not self.line_start:
            self.parts.append("\n"); self.line_start = True
        self._write(self.get_starttag_text(), True)
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n"); self.line_start = True
        if tag not in self.VOID_TAGS:
            self.depth += 1

    def handle_startendtag(self, tag: str, attrs) -> None:
        self._write(self.get_starttag_text(), True)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.VOID_TAGS:
            return
        self.depth = max(0, self.depth - 1)
        if tag in self.BLOCK_TAGS and not self.line_start:
            self.parts.append("\n"); self.line_start = True
        self._write(f"</{tag}>", True)
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n"); self.line_start = True

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self.get_starttag_text() is None and self.getpos():
            pass
        if data.isspace():
            if not self.line_start and self.parts and not self.parts[-1].endswith((" ", "\n")):
                self.parts.append(" ")
            return
        self._write(data, not self.line_start and self.parts and self.parts[-1].endswith("\n"))

    def handle_entityref(self, name: str) -> None:
        self._write(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._write(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        self._write(f"<!--{data}-->", True)

    def handle_decl(self, decl: str) -> None:
        self._write(f"<!{decl}>", True)

    def result(self) -> str:
        return "".join(self.parts).strip() + "\n"


class _HtmlMinifier(HTMLParser):
    """移除标签间多余空白，保留 script/style/pre/textarea 内文。"""
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []

    def minify(self, source: str) -> str:
        self.feed(source); self.close()
        return "".join(self.parts).strip()

    def handle_starttag(self, tag: str, attrs) -> None:
        self.parts.append(self.get_starttag_text())

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag: str) -> None:
        self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self.cdata_elem:
            self.parts.append(data)
        else:
            self.parts.append(re.sub(r"\s+", " ", data))

    def handle_entityref(self, name: str) -> None:
        self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.parts.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        self.parts.append(f"<!--{data}-->")

    def handle_decl(self, decl: str) -> None:
        self.parts.append(f"<!{decl}>")


def _unescape_lsof(value: str) -> str:
    """将 lsof 输出中的 \\xHH 转义序列还原为可读文本。"""
    return re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), value)


def query_macos_port_processes(
    port: int,
    protocol: str = "all",
    listen_only: bool = False,
) -> list[dict[str, str]]:
    """使用 macOS 系统 lsof + ps 查询占用指定端口的进程信息。"""
    if not (1 <= port <= 65535):
        raise ValueError("端口号必须在 1 ~ 65535 之间")

    lsof_bin = shutil.which("lsof") or ("/usr/sbin/lsof" if os.path.exists("/usr/sbin/lsof") else None)
    if not lsof_bin:
        raise FileNotFoundError("未找到 lsof 命令（仅支持 macOS / Unix 环境）")

    cmd = [lsof_bin, "-nP", "-F", "pLcfPtTn"]
    if protocol == "tcp":
        cmd.append(f"-iTCP:{port}")
    elif protocol == "udp":
        cmd.append(f"-iUDP:{port}")
    else:
        cmd.append(f"-i:{port}")

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
    if proc.returncode not in (0, 1) and proc.stderr.strip():
        raise RuntimeError(proc.stderr.strip())

    raw_rows: list[dict[str, str]] = []
    cur_pid = ""
    cur_cmd = ""
    cur_user = ""
    cur_fd: dict[str, str] | None = None

    def _flush() -> None:
        nonlocal cur_fd
        if cur_fd is not None and (cur_fd["name"] or cur_fd["protocol"]):
            raw_rows.append(cur_fd)
        cur_fd = None

    for line in proc.stdout.splitlines():
        if not line:
            continue
        tag, val = line[0], line[1:]
        if tag == "p":
            _flush()
            cur_pid = val
            cur_cmd = ""
            cur_user = ""
        elif tag == "c":
            cur_cmd = _unescape_lsof(val)
        elif tag == "L":
            cur_user = val
        elif tag == "f":
            _flush()
            cur_fd = {
                "pid": cur_pid,
                "command": cur_cmd,
                "user": cur_user,
                "fd": val,
                "type": "",
                "protocol": "",
                "name": "",
                "state": "",
                "full_cmd": "",
            }
        elif cur_fd is not None:
            if tag == "t":
                cur_fd["type"] = val
            elif tag == "P":
                cur_fd["protocol"] = val
            elif tag == "n":
                cur_fd["name"] = val
            elif tag == "T" and val.startswith("ST="):
                cur_fd["state"] = val[3:]
    _flush()

    seen: set[tuple[str, str, str, str, str]] = set()
    records: list[dict[str, str]] = []
    for row in raw_rows:
        if listen_only and row["state"].upper() != "LISTEN":
            continue
        key = (row["pid"], row["protocol"], row["type"], row["state"], row["name"])
        if key in seen:
            continue
        seen.add(key)
        records.append(row)

    # 统计每个进程的 socket 连接数量，并通过 ps 补全完整命令行
    pids = sorted({r["pid"] for r in records if r["pid"].isdigit()}, key=int)
    pid_to_args: dict[str, str] = {}
    pid_to_sock_stats: dict[str, dict[str, int]] = {}
    if pids:
        try:
            sock_proc = subprocess.run(
                [lsof_bin, "-nP", "-a", "-p", ",".join(pids), "-i", "-F", "pfPtT"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            s_pid = ""
            s_has_fd = False
            s_state = ""

            def _flush_sock() -> None:
                nonlocal s_has_fd, s_state
                if s_pid and s_has_fd:
                    st = pid_to_sock_stats.setdefault(s_pid, {"total": 0, "established": 0, "listen": 0})
                    st["total"] += 1
                    upper = s_state.upper()
                    if upper == "ESTABLISHED":
                        st["established"] += 1
                    elif upper == "LISTEN":
                        st["listen"] += 1
                s_has_fd = False
                s_state = ""

            for s_line in sock_proc.stdout.splitlines():
                if not s_line:
                    continue
                stag, sval = s_line[0], s_line[1:]
                if stag == "p":
                    _flush_sock()
                    s_pid = sval
                elif stag == "f":
                    _flush_sock()
                    s_has_fd = True
                elif stag == "T" and sval.startswith("ST="):
                    s_state = sval[3:]
            _flush_sock()
        except (OSError, subprocess.SubprocessError):
            pass

        ps_bin = shutil.which("ps") or ("/bin/ps" if os.path.exists("/bin/ps") else None)
        if ps_bin:
            try:
                ps_proc = subprocess.run(
                    [ps_bin, "-p", ",".join(pids), "-o", "pid=,args="],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                )
                for ps_line in ps_proc.stdout.splitlines():
                    parts = ps_line.strip().split(None, 1)
                    if len(parts) == 2:
                        pid_to_args[parts[0]] = parts[1]
            except (OSError, subprocess.SubprocessError):
                pass

    for row in records:
        row["full_cmd"] = pid_to_args.get(row["pid"], row["command"])
        stats = pid_to_sock_stats.get(row["pid"])
        if stats is not None:
            total = stats["total"]
            est = stats["established"]
            lis = stats["listen"]
            other = max(0, total - est - lis)
            row["conn_count"] = str(total)
            row["conn_detail"] = (
                f"该进程网络 Socket 总数: {total}（ESTABLISHED: {est}，LISTEN: {lis}，其他: {other}）"
            )
        else:
            row["conn_count"] = "0"
            row["conn_detail"] = "未获取到该进程的 Socket 连接统计"

    records.sort(
        key=lambda r: (
            0 if r["state"].upper() == "LISTEN" else 1,
            int(r["pid"]) if r["pid"].isdigit() else 0,
            r["protocol"],
            r["name"],
        )
    )
    return records


class MyToolWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("MyTool")
        self.resize(820, 620)
        self.setMinimumSize(680, 520)

        self._clock_paused = False
        self._mono_font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)

        self._init_ui()
        self._apply_styles()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._update_live_clock)
        self._timer.start(250)
        self._update_live_clock()

        # 初始填入当前秒级时间戳，方便打开即看到效果
        self.ts_input.setText(str(int(time.time())))

    def _init_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(14, 12, 14, 12)
        root_layout.setSpacing(10)

        self.main_tabs = QTabWidget()
        self.main_tabs.addTab(self._build_timestamp_module(), "时间戳转换")
        self.main_tabs.addTab(self._build_json_module(), "JSON 工具")
        self.main_tabs.addTab(self._build_html_module(), "HTML 工具")
        self.main_tabs.addTab(self._build_macos_module(), "MacOS工具")
        root_layout.addWidget(self.main_tabs, stretch=1)

        self.statusBar().showMessage("就绪 · 默认时区：东八区 (UTC+08:00)")

    # =========================================================================
    # 模块 1：时间戳转换
    # =========================================================================

    def _build_timestamp_module(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(12)

        layout.addWidget(self._build_live_bar())
        layout.addWidget(self._build_settings_bar())

        self.ts_tabs = QTabWidget()
        self.ts_tabs.addTab(self._build_single_tab(), "实时转换")
        self.ts_tabs.addTab(self._build_batch_tab(), "批量转换")
        layout.addWidget(self.ts_tabs, stretch=1)

        return page

    def _build_live_bar(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("liveBar")
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        title = QLabel("当前时间")
        title.setObjectName("liveTitle")
        layout.addWidget(title)

        self.live_ts_label = QLabel("--")
        self.live_ts_label.setFont(self._mono_font)
        self.live_ts_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.live_ts_label)

        sep = QLabel("|")
        sep.setObjectName("mutedText")
        layout.addWidget(sep)

        self.live_dt_label = QLabel("--")
        self.live_dt_label.setFont(self._mono_font)
        self.live_dt_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.live_dt_label, stretch=1)

        btn_copy_s = QPushButton("复制秒")
        btn_copy_s.clicked.connect(lambda: self._copy_text(str(int(time.time())), "当前秒级时间戳"))
        layout.addWidget(btn_copy_s)

        btn_copy_ms = QPushButton("复制毫秒")
        btn_copy_ms.clicked.connect(
            lambda: self._copy_text(str(int(time.time() * 1000)), "当前毫秒级时间戳")
        )
        layout.addWidget(btn_copy_ms)

        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setCheckable(True)
        self.btn_pause.clicked.connect(self._toggle_clock)
        layout.addWidget(self.btn_pause)

        return frame

    def _build_settings_bar(self) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        layout.addWidget(QLabel("时区:"))
        self.tz_combo = QComboBox()
        for label, tz in TIMEZONE_OPTIONS:
            self.tz_combo.addItem(label, tz)
        self.tz_combo.setCurrentIndex(0)  # 默认 UTC+08:00 东八区
        self.tz_combo.currentIndexChanged.connect(self._on_settings_changed)
        layout.addWidget(self.tz_combo, stretch=3)

        layout.addWidget(QLabel("输出格式:"))
        self.fmt_combo = QComboBox()
        self.fmt_combo.setEditable(True)
        for label, fmt in FORMAT_PRESETS:
            self.fmt_combo.addItem(label, fmt)
        self.fmt_combo.setCurrentIndex(0)
        self.fmt_combo.currentIndexChanged.connect(self._on_settings_changed)
        self.fmt_combo.editTextChanged.connect(self._on_settings_changed)
        layout.addWidget(self.fmt_combo, stretch=3)

        return widget

    def _build_single_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(14)

        # --- 上半区：时间戳 -> 日期字符串 ---
        ts_group = QGroupBox("时间戳 → 日期字符串")
        ts_layout = QVBoxLayout(ts_group)
        ts_layout.setSpacing(10)

        input_row = QHBoxLayout()
        self.ts_input = QLineEdit()
        self.ts_input.setFont(self._mono_font)
        self.ts_input.setPlaceholderText("输入时间戳，如 1735399585、1735399585123 或 0x67701234")
        self.ts_input.setClearButtonEnabled(True)
        self.ts_input.textChanged.connect(self._convert_ts_to_date)
        input_row.addWidget(self.ts_input, stretch=3)

        self.unit_combo = QComboBox()
        for label, code in UNIT_OPTIONS:
            self.unit_combo.addItem(label, code)
        self.unit_combo.currentIndexChanged.connect(self._convert_ts_to_date)
        input_row.addWidget(self.unit_combo, stretch=1)

        btn_now = QPushButton("当前时间")
        btn_now.clicked.connect(self._fill_now_ts)
        input_row.addWidget(btn_now)

        btn_paste = QPushButton("粘贴")
        btn_paste.clicked.connect(self._paste_ts)
        input_row.addWidget(btn_paste)

        ts_layout.addLayout(input_row)

        result_row = QHBoxLayout()
        self.date_output = QLineEdit()
        self.date_output.setObjectName("primaryOutput")
        self.date_output.setReadOnly(True)
        out_font = QFont(self._mono_font)
        out_font.setPointSize(16)
        out_font.setBold(True)
        self.date_output.setFont(out_font)
        self.date_output.setPlaceholderText("转换结果将在此显示")
        result_row.addWidget(self.date_output, stretch=1)

        btn_copy_date = QPushButton("复制结果")
        btn_copy_date.setObjectName("primaryButton")
        btn_copy_date.clicked.connect(lambda: self._copy_text(self.date_output.text(), "日期字符串"))
        result_row.addWidget(btn_copy_date)

        ts_layout.addLayout(result_row)

        self.ts_meta_label = QLabel("")
        self.ts_meta_label.setObjectName("metaLabel")
        self.ts_meta_label.setWordWrap(True)
        self.ts_meta_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ts_layout.addWidget(self.ts_meta_label)

        layout.addWidget(ts_group)

        # --- 下半区：日期字符串 -> 时间戳 ---
        dt_group = QGroupBox("日期字符串 → 时间戳")
        dt_layout = QVBoxLayout(dt_group)
        dt_layout.setSpacing(10)

        dt_input_row = QHBoxLayout()
        self.date_input = QLineEdit()
        self.date_input.setFont(self._mono_font)
        self.date_input.setPlaceholderText("输入日期，如 2026-12-28 23:26:25 或 2026-12-28T23:26:25+08:00")
        self.date_input.setClearButtonEnabled(True)
        self.date_input.textChanged.connect(self._convert_date_to_ts)
        dt_input_row.addWidget(self.date_input, stretch=1)

        btn_fill_now_dt = QPushButton("当前日期")
        btn_fill_now_dt.clicked.connect(self._fill_now_date)
        dt_input_row.addWidget(btn_fill_now_dt)

        dt_layout.addLayout(dt_input_row)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)

        self.out_sec = self._make_readonly_field()
        self.out_ms = self._make_readonly_field()
        self.out_hex = self._make_readonly_field()

        rows = [
            ("秒 (s):", self.out_sec, "秒级时间戳"),
            ("毫秒 (ms):", self.out_ms, "毫秒级时间戳"),
            ("十六进制:", self.out_hex, "十六进制时间戳"),
        ]
        for idx, (label_text, field, copy_name) in enumerate(rows):
            grid.addWidget(QLabel(label_text), idx, 0)
            grid.addWidget(field, idx, 1)
            btn = QPushButton("复制")
            btn.clicked.connect(lambda _, f=field, n=copy_name: self._copy_text(f.text(), n))
            grid.addWidget(btn, idx, 2)

        grid.setColumnStretch(1, 1)
        dt_layout.addLayout(grid)

        self.dt_error_label = QLabel("")
        self.dt_error_label.setObjectName("errorLabel")
        dt_layout.addWidget(self.dt_error_label)

        layout.addWidget(dt_group)
        layout.addStretch(1)
        return tab

    def _build_batch_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        top_row = QHBoxLayout()
        hint = QLabel("每行输入一个时间戳（自动识别秒/毫秒/微秒/纳秒及 0x 十六进制）：")
        hint.setObjectName("mutedText")
        top_row.addWidget(hint, stretch=1)

        btn_convert = QPushButton("重新转换")
        btn_convert.clicked.connect(self._convert_batch)
        top_row.addWidget(btn_convert)

        btn_copy_all = QPushButton("复制全部结果")
        btn_copy_all.setObjectName("primaryButton")
        btn_copy_all.clicked.connect(
            lambda: self._copy_text(self.batch_output.toPlainText(), "批量转换结果")
        )
        top_row.addWidget(btn_copy_all)

        btn_clear = QPushButton("清空")
        btn_clear.clicked.connect(self._clear_batch)
        top_row.addWidget(btn_clear)

        layout.addLayout(top_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.batch_input = QPlainTextEdit()
        self.batch_input.setFont(self._mono_font)
        self.batch_input.setPlaceholderText("1735399585\n1735399585123\n0x67701234")
        self.batch_input.textChanged.connect(self._convert_batch)

        self.batch_output = QPlainTextEdit()
        self.batch_output.setFont(self._mono_font)
        self.batch_output.setReadOnly(True)
        self.batch_output.setPlaceholderText("批量转换结果...")

        splitter.addWidget(self.batch_input)
        splitter.addWidget(self.batch_output)
        splitter.setSizes([340, 420])
        layout.addWidget(splitter, stretch=1)

        return tab

    # =========================================================================
    # 模块 2：JSON 工具（格式化 / 最小化）
    # =========================================================================

    def _build_json_module(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        # 第一行：主操作按钮 + 选项
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        btn_format = QPushButton("格式化")
        btn_format.setObjectName("primaryButton")
        btn_format.clicked.connect(self._format_json)
        toolbar.addWidget(btn_format)

        btn_minify = QPushButton("最小化")
        btn_minify.setObjectName("primaryButton")
        btn_minify.clicked.connect(self._minify_json)
        toolbar.addWidget(btn_minify)

        toolbar.addSpacing(6)
        toolbar.addWidget(QLabel("缩进:"))
        self.json_indent_combo = QComboBox()
        for label, val in JSON_INDENT_OPTIONS:
            self.json_indent_combo.addItem(label, val)
        self.json_indent_combo.setCurrentIndex(0)  # 默认 2 空格
        toolbar.addWidget(self.json_indent_combo)

        self.json_sort_keys_cb = QCheckBox("按 Key 排序")
        toolbar.addWidget(self.json_sort_keys_cb)

        self.json_keep_cn_cb = QCheckBox("保留中文")
        self.json_keep_cn_cb.setChecked(True)
        toolbar.addWidget(self.json_keep_cn_cb)

        toolbar.addStretch(1)

        btn_paste = QPushButton("粘贴")
        btn_paste.clicked.connect(self._paste_json)
        toolbar.addWidget(btn_paste)

        btn_copy = QPushButton("复制")
        btn_copy.clicked.connect(lambda: self._copy_text(self.json_editor.toPlainText(), "JSON 内容"))
        toolbar.addWidget(btn_copy)

        btn_clear = QPushButton("清空")
        btn_clear.clicked.connect(self._clear_json)
        toolbar.addWidget(btn_clear)

        layout.addLayout(toolbar)

        # 主 JSON 编辑区
        self.json_editor = QPlainTextEdit()
        self.json_editor.setFont(self._mono_font)
        self.json_editor.setTabStopDistance(28)
        self.json_editor.setPlaceholderText(
            '粘贴或输入 JSON 文本，点击上方「格式化」或「最小化」...\n\n示例：\n{"name":"MyTool","version":1,"tags":["timestamp","json"]}'
        )
        self.json_editor.textChanged.connect(self._update_json_stats)
        self._json_highlighter = JsonSyntaxHighlighter(self.json_editor.document())
        layout.addWidget(self.json_editor, stretch=1)

        # 底部状态与统计栏
        info_row = QHBoxLayout()
        self.json_status_label = QLabel("输入 JSON 后点击「格式化」或「最小化」")
        self.json_status_label.setObjectName("metaLabel")
        self.json_status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_row.addWidget(self.json_status_label, stretch=1)

        self.json_stats_label = QLabel("0 字符 · 0 B")
        self.json_stats_label.setObjectName("mutedText")
        self.json_stats_label.setFont(self._mono_font)
        info_row.addWidget(self.json_stats_label)

        layout.addLayout(info_row)
        return page

    def _replace_json_editor_text(self, new_text: str) -> None:
        """通过 QTextCursor 替换全文，保留 Cmd/Ctrl+Z 撤销历史。"""
        cursor = self.json_editor.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(new_text)
        cursor.endEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.json_editor.setTextCursor(cursor)

    def _jump_to_json_error(self, lineno: int, colno: int) -> None:
        block = self.json_editor.document().findBlockByNumber(max(0, lineno - 1))
        if block.isValid():
            pos = block.position() + max(0, min(colno - 1, block.length() - 1))
            cursor = self.json_editor.textCursor()
            cursor.setPosition(pos)
            self.json_editor.setTextCursor(cursor)
            self.json_editor.centerCursor()
            self.json_editor.setFocus()

    def _parse_json_editor(self) -> object | None:
        raw = self.json_editor.toPlainText().strip()
        if not raw:
            self.json_status_label.setStyleSheet("")
            self.json_status_label.setText("请输入 JSON 内容")
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError as exc:
            self.json_status_label.setStyleSheet("color: #d93025;")
            self.json_status_label.setText(
                f"JSON 语法错误 (第 {exc.lineno} 行, 第 {exc.colno} 列): {exc.msg}"
            )
            self._jump_to_json_error(exc.lineno, exc.colno)
            return None

    def _format_json(self) -> None:
        obj = self._parse_json_editor()
        if obj is None:
            return
        indent = self.json_indent_combo.currentData()
        sort_keys = self.json_sort_keys_cb.isChecked()
        ensure_ascii = not self.json_keep_cn_cb.isChecked()
        formatted = json.dumps(
            obj,
            indent=indent,
            sort_keys=sort_keys,
            ensure_ascii=ensure_ascii,
        )
        self._replace_json_editor_text(formatted)
        self.json_status_label.setStyleSheet("color: #1e8e3e;")
        self.json_status_label.setText("✓ 格式化完成")
        self.statusBar().showMessage("JSON 已格式化", 2000)

    def _minify_json(self) -> None:
        obj = self._parse_json_editor()
        if obj is None:
            return
        sort_keys = self.json_sort_keys_cb.isChecked()
        ensure_ascii = not self.json_keep_cn_cb.isChecked()
        before_bytes = len(self.json_editor.toPlainText().encode("utf-8"))
        minified = json.dumps(
            obj,
            separators=(",", ":"),
            sort_keys=sort_keys,
            ensure_ascii=ensure_ascii,
        )
        self._replace_json_editor_text(minified)
        after_bytes = len(minified.encode("utf-8"))
        saved = before_bytes - after_bytes
        self.json_status_label.setStyleSheet("color: #1e8e3e;")
        if saved > 0:
            self.json_status_label.setText(f"✓ 最小化完成（减少 {saved} B）")
        else:
            self.json_status_label.setText("✓ 最小化完成")
        self.statusBar().showMessage("JSON 已最小化", 2000)

    def _paste_json(self) -> None:
        clip = QApplication.clipboard()
        if clip is not None:
            text = clip.text()
            if text:
                self._replace_json_editor_text(text)
                self.json_status_label.setStyleSheet("")
                self.json_status_label.setText("已粘贴，点击「格式化」或「最小化」处理")

    def _clear_json(self) -> None:
        self.json_editor.clear()
        self.json_status_label.setStyleSheet("")
        self.json_status_label.setText("已清空")

    def _update_json_stats(self) -> None:
        text = self.json_editor.toPlainText()
        chars = len(text)
        byte_len = len(text.encode("utf-8"))
        if byte_len >= 1024:
            size_str = f"{byte_len / 1024:.2f} KB"
        else:
            size_str = f"{byte_len} B"
        self.json_stats_label.setText(f"{chars} 字符 · {size_str}")

    # =========================================================================
    # 模块 3：HTML 工具（格式化 / 最小化 / 简单混淆）
    # =========================================================================

    def _build_html_module(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        for title, handler in (("格式化", self._format_html), ("最小化", self._minify_html), ("混淆", self._obfuscate_html)):
            button = QPushButton(title)
            button.setObjectName("primaryButton")
            button.clicked.connect(handler)
            toolbar.addWidget(button)
        toolbar.addStretch(1)
        for title, handler in (("粘贴", self._paste_html), ("复制", lambda: self._copy_text(self.html_editor.toPlainText(), "HTML 内容")), ("清空", self._clear_html)):
            button = QPushButton(title)
            button.clicked.connect(handler)
            toolbar.addWidget(button)
        layout.addLayout(toolbar)

        self.html_editor = QPlainTextEdit()
        self.html_editor.setFont(self._mono_font)
        self.html_editor.setTabStopDistance(28)
        self.html_editor.setPlaceholderText("粘贴或输入 HTML，点击上方按钮处理…")
        self.html_editor.textChanged.connect(self._update_html_stats)
        layout.addWidget(self.html_editor, stretch=1)

        info_row = QHBoxLayout()
        self.html_status_label = QLabel("输入 HTML 后选择格式化、最小化或混淆")
        self.html_status_label.setObjectName("metaLabel")
        info_row.addWidget(self.html_status_label, stretch=1)
        self.html_stats_label = QLabel("0 字符 · 0 B")
        self.html_stats_label.setObjectName("mutedText")
        self.html_stats_label.setFont(self._mono_font)
        info_row.addWidget(self.html_stats_label)
        layout.addLayout(info_row)
        return page

    def _replace_html_editor_text(self, new_text: str) -> None:
        cursor = self.html_editor.textCursor()
        cursor.beginEditBlock()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(new_text)
        cursor.endEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.html_editor.setTextCursor(cursor)

    def _format_html(self) -> None:
        raw = self.html_editor.toPlainText()
        if not raw.strip():
            self.html_status_label.setText("请输入 HTML 内容")
            return
        parser = _HtmlFormatter()
        try:
            parser.feed(raw)
            parser.close()
        except Exception as exc:
            self.html_status_label.setStyleSheet("color: #d93025;")
            self.html_status_label.setText(f"HTML 解析失败：{exc}")
            return
        self._replace_html_editor_text(parser.result())
        self.html_status_label.setStyleSheet("color: #1e8e3e;")
        self.html_status_label.setText("✓ 格式化完成")
        self.statusBar().showMessage("HTML 已格式化", 2000)

    def _minify_html(self) -> None:
        raw = self.html_editor.toPlainText()
        if not raw.strip():
            self.html_status_label.setText("请输入 HTML 内容")
            return
        compact = _HtmlMinifier().minify(raw)
        saved = len(raw.encode("utf-8")) - len(compact.encode("utf-8"))
        self._replace_html_editor_text(compact)
        self.html_status_label.setStyleSheet("color: #1e8e3e;")
        self.html_status_label.setText(f"✓ 最小化完成（减少 {saved} B）" if saved > 0 else "✓ 最小化完成")
        self.statusBar().showMessage("HTML 已最小化", 2000)

    def _obfuscate_html(self) -> None:
        raw = self.html_editor.toPlainText()
        if not raw.strip():
            self.html_status_label.setText("请输入 HTML 内容")
            return
        encoded = base64.b64encode(raw.encode("utf-8")).decode("ascii")
        result = "<!doctype html>\n<meta charset=\"utf-8\">\n<script>document.write(decodeURIComponent(escape(atob(\"" + encoded + "\"))));</script>"
        self._replace_html_editor_text(result)
        self.html_status_label.setStyleSheet("color: #b7791f;")
        self.html_status_label.setText("✓ 已混淆：Base64 包装，仅隐藏源码，不是安全加密")
        self.statusBar().showMessage("HTML 已混淆（Base64）", 2500)

    def _paste_html(self) -> None:
        clip = QApplication.clipboard()
        if clip is not None and clip.text():
            self._replace_html_editor_text(clip.text())
            self.html_status_label.setStyleSheet("")
            self.html_status_label.setText("已粘贴，选择处理方式")

    def _clear_html(self) -> None:
        self.html_editor.clear()
        self.html_status_label.setStyleSheet("")
        self.html_status_label.setText("已清空")

    def _update_html_stats(self) -> None:
        text = self.html_editor.toPlainText()
        size = len(text.encode("utf-8"))
        size_str = f"{size / 1024:.2f} KB" if size >= 1024 else f"{size} B"
        self.html_stats_label.setText(f"{len(text)} 字符 · {size_str}")

    # =========================================================================
    # 模块 4：MacOS工具（端口占用查询）
    # =========================================================================

    def _build_macos_module(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        self.macos_tabs = QTabWidget()
        self.macos_tabs.addTab(self._build_port_check_tab(), "端口占用查询")
        layout.addWidget(self.macos_tabs, stretch=1)
        return page

    def _build_port_check_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        toolbar.addWidget(QLabel("端口号:"))
        self.port_input = QLineEdit()
        self.port_input.setFont(self._mono_font)
        self.port_input.setValidator(QIntValidator(1, 65535, self))
        self.port_input.setPlaceholderText("输入端口号 (1-65535)，如 8080、3000")
        self.port_input.setClearButtonEnabled(True)
        self.port_input.returnPressed.connect(self._query_port_usage)
        toolbar.addWidget(self.port_input, stretch=2)

        self.port_proto_combo = QComboBox()
        self.port_proto_combo.addItem("全部 (TCP/UDP)", "all")
        self.port_proto_combo.addItem("仅 TCP", "tcp")
        self.port_proto_combo.addItem("仅 UDP", "udp")
        toolbar.addWidget(self.port_proto_combo)

        self.port_listen_only_cb = QCheckBox("仅 LISTEN")
        toolbar.addWidget(self.port_listen_only_cb)

        btn_query = QPushButton("查询")
        btn_query.setObjectName("primaryButton")
        btn_query.clicked.connect(self._query_port_usage)
        toolbar.addWidget(btn_query)

        btn_copy_result = QPushButton("复制结果")
        btn_copy_result.clicked.connect(self._copy_port_results)
        toolbar.addWidget(btn_copy_result)

        btn_copy_sudo = QPushButton("复制 sudo 命令")
        btn_copy_sudo.clicked.connect(self._copy_port_sudo_cmd)
        toolbar.addWidget(btn_copy_sudo)

        layout.addLayout(toolbar)

        self.port_table = QTableWidget(0, 9)
        self.port_table.setHorizontalHeaderLabels(
            ["进程名", "PID", "用户", "协议", "类型", "状态", "连接数量", "地址 / 连接", "完整命令"]
        )
        self.port_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.port_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.port_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.port_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.port_table.customContextMenuRequested.connect(self._show_port_table_context_menu)
        self.port_table.setAlternatingRowColors(True)
        self.port_table.setSortingEnabled(True)
        self.port_table.verticalHeader().setVisible(False)
        self.port_table.cellDoubleClicked.connect(self._on_port_cell_double_clicked)

        header = self.port_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.port_table.setColumnWidth(0, 120)
        self.port_table.setColumnWidth(1, 70)
        self.port_table.setColumnWidth(2, 75)
        self.port_table.setColumnWidth(3, 55)
        self.port_table.setColumnWidth(4, 55)
        self.port_table.setColumnWidth(5, 95)
        self.port_table.setColumnWidth(6, 75)
        self.port_table.setColumnWidth(7, 175)
        layout.addWidget(self.port_table, stretch=1)

        info_row = QHBoxLayout()
        self.port_status_label = QLabel("输入端口号后按回车或点击「查询」（双击单元格复制，选中行右键可 Kill）")
        self.port_status_label.setObjectName("metaLabel")
        self.port_status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_row.addWidget(self.port_status_label, stretch=1)

        self.port_count_label = QLabel("0 条记录 · 0 个进程")
        self.port_count_label.setObjectName("mutedText")
        self.port_count_label.setFont(self._mono_font)
        info_row.addWidget(self.port_count_label)
        layout.addLayout(info_row)

        return tab

    def _query_port_usage(self) -> None:
        raw = self.port_input.text().strip()
        if not raw:
            self.port_status_label.setStyleSheet("color: #d93025;")
            self.port_status_label.setText("请输入端口号（1 ~ 65535）")
            self.port_input.setFocus()
            return

        try:
            port = int(raw)
            if not (1 <= port <= 65535):
                raise ValueError
        except ValueError:
            self.port_status_label.setStyleSheet("color: #d93025;")
            self.port_status_label.setText("端口号无效，请输入 1 ~ 65535 之间的整数")
            return

        protocol = str(self.port_proto_combo.currentData())
        listen_only = self.port_listen_only_cb.isChecked()

        try:
            records = query_macos_port_processes(port, protocol=protocol, listen_only=listen_only)
        except Exception as exc:
            self.port_table.setRowCount(0)
            self.port_count_label.setText("0 条记录 · 0 个进程")
            self.port_status_label.setStyleSheet("color: #d93025;")
            self.port_status_label.setText(f"查询失败：{exc}")
            return

        self.port_table.setSortingEnabled(False)
        self.port_table.setRowCount(len(records))
        for row_idx, rec in enumerate(records):
            values = [
                rec["command"],
                rec["pid"],
                rec["user"],
                rec["protocol"],
                rec["type"],
                rec["state"],
                rec.get("conn_count", "0"),
                rec["name"],
                rec["full_cmd"],
            ]
            for col_idx, val in enumerate(values):
                item = QTableWidgetItem()
                if col_idx in (1, 6) and val.isdigit():
                    item.setData(Qt.ItemDataRole.DisplayRole, int(val))
                else:
                    item.setText(val)
                if col_idx in (1, 3, 4, 5, 6, 7, 8):
                    item.setFont(self._mono_font)
                if col_idx in (1, 6):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if col_idx == 6 and rec.get("conn_detail"):
                    item.setToolTip(rec["conn_detail"])
                if col_idx == 8 and val:
                    item.setToolTip(val)
                self.port_table.setItem(row_idx, col_idx, item)
        self.port_table.setSortingEnabled(True)

        unique_pids = {rec["pid"] for rec in records if rec["pid"]}
        self.port_count_label.setText(f"{len(records)} 条记录 · {len(unique_pids)} 个进程")

        if records:
            self.port_status_label.setStyleSheet("color: #1e8e3e;")
            self.port_status_label.setText(
                f"✓ 端口 {port} 当前有 {len(unique_pids)} 个进程占用（共 {len(records)} 条连接/监听记录）"
            )
            self.statusBar().showMessage(f"端口 {port} 查询完成：{len(unique_pids)} 个进程", 2500)
        else:
            self.port_status_label.setStyleSheet("")
            self.port_status_label.setText(
                f"未发现当前用户下占用端口 {port} 的进程（系统/root 进程可使用「复制 sudo 命令」在终端查看）"
            )
            self.statusBar().showMessage(f"端口 {port} 未发现占用进程", 2500)

    def _on_port_cell_double_clicked(self, row: int, col: int) -> None:
        item = self.port_table.item(row, col)
        if item is not None and item.text():
            header_item = self.port_table.horizontalHeaderItem(col)
            col_name = header_item.text() if header_item is not None else "单元格"
            self._copy_text(item.text(), col_name)

    def _copy_port_results(self) -> None:
        row_count = self.port_table.rowCount()
        col_count = self.port_table.columnCount()
        if row_count == 0:
            self.statusBar().showMessage("当前没有可复制的查询结果", 2000)
            return
        headers = [
            self.port_table.horizontalHeaderItem(c).text()
            if self.port_table.horizontalHeaderItem(c) is not None
            else ""
            for c in range(col_count)
        ]
        lines = ["\t".join(headers)]
        for r in range(row_count):
            row_vals = [
                self.port_table.item(r, c).text() if self.port_table.item(r, c) is not None else ""
                for c in range(col_count)
            ]
            lines.append("\t".join(row_vals))
        self._copy_text("\n".join(lines), "端口占用结果")

    def _selected_port_processes(self) -> list[tuple[int, str]]:
        """返回当前选中行对应的去重 (pid, 进程名) 列表。"""
        seen: set[int] = set()
        targets: list[tuple[int, str]] = []
        for idx in self.port_table.selectionModel().selectedRows():
            row = idx.row()
            pid_item = self.port_table.item(row, 1)
            cmd_item = self.port_table.item(row, 0)
            if pid_item is None:
                continue
            pid_text = pid_item.text().strip()
            if not pid_text.isdigit():
                continue
            pid = int(pid_text)
            if pid in seen:
                continue
            seen.add(pid)
            cmd_name = cmd_item.text().strip() if cmd_item is not None else ""
            targets.append((pid, cmd_name))
        return targets

    def _show_port_table_context_menu(self, pos) -> None:
        item = self.port_table.itemAt(pos)
        if item is None:
            return
        # 若右键点在未选中的行上，先选中该行
        if not self.port_table.selectionModel().isRowSelected(item.row()):
            self.port_table.selectRow(item.row())

        targets = self._selected_port_processes()
        if not targets:
            return

        menu = QMenu(self)
        if len(targets) == 1:
            pid, name = targets[0]
            act_kill = menu.addAction(f"Kill ({name or 'PID'} {pid})")
            act_force_kill = menu.addAction(f"强制 Kill -9 ({name or 'PID'} {pid})")
        else:
            act_kill = menu.addAction(f"Kill 选中的 {len(targets)} 个进程")
            act_force_kill = menu.addAction(f"强制 Kill -9 选中的 {len(targets)} 个进程")
        menu.addSeparator()
        act_copy_pid = menu.addAction("复制 PID")

        chosen = menu.exec(self.port_table.viewport().mapToGlobal(pos))
        if chosen is None:
            return
        if chosen is act_kill:
            self._kill_selected_port_processes(targets, force=False)
        elif chosen is act_force_kill:
            self._kill_selected_port_processes(targets, force=True)
        elif chosen is act_copy_pid:
            self._copy_text(" ".join(str(pid) for pid, _ in targets), "PID")

    def _kill_selected_port_processes(self, targets: list[tuple[int, str]], force: bool = False) -> None:
        sig = signal.SIGKILL if force else signal.SIGTERM
        action_label = "强制终止 (SIGKILL / -9)" if force else "终止 (SIGTERM)"

        if len(targets) == 1:
            pid, name = targets[0]
            msg = f"确定要{action_label}进程 {name} (PID: {pid}) 吗？"
        else:
            lines = "\n".join(f"• {name or '未知进程'} (PID: {pid})" for pid, name in targets)
            msg = f"确定要{action_label}以下 {len(targets)} 个进程吗？\n\n{lines}"

        reply = QMessageBox.question(
            self,
            "确认 Kill 进程",
            msg,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        killed: list[str] = []
        already_gone: list[str] = []
        errors: list[str] = []

        for pid, name in targets:
            label = f"{name}({pid})" if name else str(pid)
            try:
                os.kill(pid, sig)
                killed.append(label)
            except ProcessLookupError:
                already_gone.append(label)
            except PermissionError:
                errors.append(f"{label}: 权限不足（可尝试 sudo kill {'-9 ' if force else ''}{pid}）")
            except OSError as exc:
                errors.append(f"{label}: {exc}")

        if errors:
            self.port_status_label.setStyleSheet("color: #d93025;")
            self.port_status_label.setText("Kill 失败：" + "；".join(errors))
            self.statusBar().showMessage("部分或全部进程 Kill 失败", 3000)
        else:
            done = killed + already_gone
            self.port_status_label.setStyleSheet("color: #1e8e3e;")
            self.port_status_label.setText(f"✓ 已发送{'强制 ' if force else ''}终止信号：{', '.join(done)}")
            self.statusBar().showMessage(f"已终止 {len(done)} 个进程", 2500)

        if killed or already_gone:
            QTimer.singleShot(350, self._query_port_usage)

    def _copy_port_sudo_cmd(self) -> None:
        raw = self.port_input.text().strip()
        if raw and raw.isdigit() and 1 <= int(raw) <= 65535:
            cmd = f"sudo lsof -nP -i :{int(raw)}"
        else:
            cmd = "sudo lsof -nP -i :<端口号>"
        self._copy_text(cmd, "终端查询命令")

    # =========================================================================
    # 时间戳转换逻辑与公共方法
    # =========================================================================

    def _make_readonly_field(self) -> QLineEdit:
        edit = QLineEdit()
        edit.setReadOnly(True)
        edit.setFont(self._mono_font)
        return edit

    def _current_tz(self) -> timezone:
        tz = self.tz_combo.currentData()
        return get_local_tz() if tz is None else tz

    def _current_format(self) -> str:
        idx = self.fmt_combo.currentIndex()
        current_text = self.fmt_combo.currentText()
        if idx >= 0 and self.fmt_combo.itemText(idx) == current_text:
            return str(self.fmt_combo.itemData(idx))
        return current_text.strip() or "%Y-%m-%d %H:%M:%S"

    def _update_live_clock(self) -> None:
        if self._clock_paused:
            return
        now = time.time()
        tz = self._current_tz()
        dt = datetime.fromtimestamp(now, tz=tz)
        self.live_ts_label.setText(f"{int(now)} s")
        self.live_dt_label.setText(dt.strftime("%Y-%m-%d %H:%M:%S"))

    def _toggle_clock(self, checked: bool) -> None:
        self._clock_paused = checked
        self.btn_pause.setText("继续" if checked else "暂停")

    def _on_settings_changed(self) -> None:
        self._update_live_clock()
        self._convert_ts_to_date()
        self._convert_date_to_ts()
        self._convert_batch()

    def _fill_now_ts(self) -> None:
        unit = self.unit_combo.currentData()
        now = time.time()
        if unit == "ms":
            self.ts_input.setText(str(int(now * 1000)))
        elif unit == "us":
            self.ts_input.setText(str(int(now * 1_000_000)))
        elif unit == "ns":
            self.ts_input.setText(str(int(now * 1_000_000_000)))
        else:
            self.ts_input.setText(str(int(now)))

    def _paste_ts(self) -> None:
        clip = QApplication.clipboard()
        if clip is not None:
            text = clip.text().strip()
            if text:
                self.ts_input.setText(text)

    def _fill_now_date(self) -> None:
        dt = datetime.now(self._current_tz())
        self.date_input.setText(dt.strftime("%Y-%m-%d %H:%M:%S"))

    def _convert_ts_to_date(self) -> None:
        raw = self.ts_input.text().strip()
        if not raw:
            self.date_output.clear()
            self.ts_meta_label.setText("")
            return

        unit_mode = str(self.unit_combo.currentData())
        tz = self._current_tz()
        fmt = self._current_format()

        try:
            sec, unit_label, sec_int = parse_timestamp_value(raw, unit_mode)
            dt = datetime.fromtimestamp(sec, tz=tz)
            dt_utc = datetime.fromtimestamp(sec, tz=timezone.utc)
            formatted = format_datetime(dt, fmt)
            weekday = WEEKDAYS_CN[dt.weekday()]
            rel = format_relative_time(sec)

            self.date_output.setText(formatted)
            self.ts_meta_label.setStyleSheet("")
            self.ts_meta_label.setText(
                f"单位: {unit_label}  |  {weekday}  |  {rel}\n"
                f"UTC: {dt_utc.strftime('%Y-%m-%d %H:%M:%S')}  |  Hex(s): 0x{sec_int & 0xFFFFFFFF:08X}"
                if 0 <= sec_int <= 0xFFFFFFFF
                else f"单位: {unit_label}  |  {weekday}  |  {rel}\n"
                f"UTC: {dt_utc.strftime('%Y-%m-%d %H:%M:%S')}  |  Hex(s): {hex(sec_int)}"
            )
        except (ValueError, OSError, OverflowError) as exc:
            self.date_output.clear()
            self.ts_meta_label.setStyleSheet("color: #d93025;")
            self.ts_meta_label.setText(f"错误: {exc}")

    def _convert_date_to_ts(self) -> None:
        raw = self.date_input.text().strip()
        if not raw:
            self.out_sec.clear()
            self.out_ms.clear()
            self.out_hex.clear()
            self.dt_error_label.setText("")
            return

        tz = self._current_tz()
        try:
            dt = parse_date_string(raw, tz)
            ts = dt.timestamp()
            sec_int = int(ts)
            ms_int = int(round(ts * 1000))
            self.out_sec.setText(str(sec_int))
            self.out_ms.setText(str(ms_int))
            self.out_hex.setText(
                f"0x{sec_int & 0xFFFFFFFF:08X}" if 0 <= sec_int <= 0xFFFFFFFF else hex(sec_int)
            )
            self.dt_error_label.setText("")
        except (ValueError, OSError, OverflowError) as exc:
            self.out_sec.clear()
            self.out_ms.clear()
            self.out_hex.clear()
            self.dt_error_label.setText(f"错误: {exc}")

    def _convert_batch(self) -> None:
        lines = self.batch_input.toPlainText().splitlines()
        tz = self._current_tz()
        fmt = self._current_format()
        results: list[str] = []

        for line in lines:
            stripped = line.strip()
            if not stripped:
                results.append("")
                continue
            try:
                sec, _, _ = parse_timestamp_value(stripped, "auto")
                dt = datetime.fromtimestamp(sec, tz=tz)
                results.append(format_datetime(dt, fmt))
            except (ValueError, OSError, OverflowError) as exc:
                results.append(f"[错误: {exc}]")

        self.batch_output.setPlainText("\n".join(results))

    def _clear_batch(self) -> None:
        self.batch_input.clear()
        self.batch_output.clear()

    def _copy_text(self, text: str, label: str) -> None:
        if not text:
            self.statusBar().showMessage("没有可复制的内容", 2000)
            return
        clip = QApplication.clipboard()
        if clip is not None:
            clip.setText(text)
            preview = text.replace("\n", " ")[:60]
            self.statusBar().showMessage(f"已复制{label}: {preview}", 2500)

    def _apply_styles(self) -> None:
        is_dark = self.palette().color(QPalette.ColorRole.Window).lightness() < 128
        if is_dark:
            muted = "#9ca3af"
            btn_bg = "#3a3a3c"
            btn_fg = "#f2f2f7"
            btn_border = "#5a5a5e"
            btn_hover_bg = "#48484a"
            btn_hover_border = "#7c7c80"
            btn_pressed_bg = "#2c2c2e"
            btn_checked_bg = "#5c4310"
            btn_checked_border = "#d97706"
            btn_checked_fg = "#fde68a"
            primary_bg = "#0a84ff"
            primary_border = "#3399ff"
            primary_hover = "#2693ff"
            primary_pressed = "#0066d6"
            out_bg = "#262629"
            out_border = "#4a4a4e"
        else:
            muted = "#57606a"
            btn_bg = "#ffffff"
            btn_fg = "#1f2328"
            btn_border = "#c5ccd6"
            btn_hover_bg = "#f3f5f8"
            btn_hover_border = "#8c959f"
            btn_pressed_bg = "#e5e9f0"
            btn_checked_bg = "#fff3cd"
            btn_checked_border = "#d97706"
            btn_checked_fg = "#92400e"
            primary_bg = "#007aff"
            primary_border = "#0066d6"
            primary_hover = "#0066d6"
            primary_pressed = "#0051a8"
            out_bg = "#f8fafc"
            out_border = "#cbd5e1"

        self.setStyleSheet(
            f"""
            QFrame#liveBar {{
                background-color: rgba(128, 128, 128, 0.10);
                border: 1px solid rgba(128, 128, 128, 0.24);
                border-radius: 8px;
            }}
            QLabel#liveTitle {{
                font-weight: 600;
            }}
            QLabel#mutedText, QLabel#metaLabel {{
                color: {muted};
                font-size: 12px;
            }}
            QLabel#errorLabel {{
                color: #d93025;
                font-size: 12px;
            }}
            QLineEdit#primaryOutput {{
                background-color: {out_bg};
                border: 1px solid {out_border};
                padding: 8px 10px;
                border-radius: 6px;
            }}
            QPushButton {{
                background-color: {btn_bg};
                color: {btn_fg};
                border: 1px solid {btn_border};
                border-radius: 6px;
                padding: 5px 12px;
                min-height: 18px;
            }}
            QPushButton:hover {{
                background-color: {btn_hover_bg};
                border-color: {btn_hover_border};
            }}
            QPushButton:pressed {{
                background-color: {btn_pressed_bg};
            }}
            QPushButton:checked {{
                background-color: {btn_checked_bg};
                border-color: {btn_checked_border};
                color: {btn_checked_fg};
            }}
            QPushButton#primaryButton {{
                background-color: {primary_bg};
                color: #ffffff;
                border: 1px solid {primary_border};
                font-weight: 600;
            }}
            QPushButton#primaryButton:hover {{
                background-color: {primary_hover};
                border-color: {primary_hover};
            }}
            QPushButton#primaryButton:pressed {{
                background-color: {primary_pressed};
                border-color: {primary_pressed};
            }}
            """
        )


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("MyTool")
    win = MyToolWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
