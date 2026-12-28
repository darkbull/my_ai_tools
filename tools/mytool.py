#!/usr/bin/env python3
"""
PyQt6 时间戳转换工具
功能：
- 时间戳 -> 日期字符串（默认东八区 UTC+8，支持自动识别 s/ms/µs/ns 与十六进制）
- 日期字符串 -> 时间戳（秒 / 毫秒 / 十六进制）
- 顶部实时时钟与一键复制 / 填入
- 批量多行时间戳转换
"""

from __future__ import annotations

import re
import sys
import time
from datetime import datetime, timedelta, timezone

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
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

    # 去除常见分隔符（逗号、下划线、空格）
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
        # 默认将 6 位微秒截断为 3 位毫秒更贴合日常习惯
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

    # 优先尝试 ISO 8601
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


class TimestampConverterWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("时间戳转换工具")
        self.resize(740, 560)
        self.setMinimumSize(620, 480)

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
        root_layout.setContentsMargins(16, 14, 16, 14)
        root_layout.setSpacing(12)

        # 1. 顶部实时时间栏
        root_layout.addWidget(self._build_live_bar())

        # 2. 全局时区与输出格式设置栏
        root_layout.addWidget(self._build_settings_bar())

        # 3. 主功能标签页（单条转换 / 批量转换）
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_single_tab(), "实时转换")
        self.tabs.addTab(self._build_batch_tab(), "批量转换")
        root_layout.addWidget(self.tabs, stretch=1)

        # 底部状态栏
        self.statusBar().showMessage("默认时区：东八区 (UTC+08:00)")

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

        # 主结果展示行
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

        # 辅助信息行（识别单位 / 星期 / UTC / 相对时间 / Hex）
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
        splitter.setSizes([320, 380])
        layout.addWidget(splitter, stretch=1)

        return tab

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
            self.statusBar().showMessage(f"已复制{label}: {text[:60]}", 2500)

    def _apply_styles(self) -> None:
        self.setStyleSheet(
            """
            QFrame#liveBar {
                background-color: rgba(128, 128, 128, 0.10);
                border: 1px solid rgba(128, 128, 128, 0.22);
                border-radius: 8px;
            }
            QLabel#liveTitle {
                font-weight: 600;
            }
            QLabel#mutedText, QLabel#metaLabel {
                color: #666666;
                font-size: 12px;
            }
            QLabel#errorLabel {
                color: #d93025;
                font-size: 12px;
            }
            QLineEdit#primaryOutput {
                padding: 8px 10px;
                border-radius: 6px;
            }
            QPushButton {
                padding: 5px 12px;
                border-radius: 5px;
            }
            QPushButton#primaryButton {
                font-weight: 600;
            }
            """
        )


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("TimestampConverter")
    win = TimestampConverterWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
