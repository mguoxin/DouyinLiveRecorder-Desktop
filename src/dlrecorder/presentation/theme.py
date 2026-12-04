"""外观主题：设计令牌、QSS/QPalette 应用与系统主题跟随。

设计语言参考同门产品 BiliRecorder（侧边栏 / 顶栏 / 卡片 / 胶囊状态 /
表格 / 弹窗 / 主题切换），但品牌配色使用 DouyinLiveRecorder 独立的
「方案 A」深色科技风：深蓝黑底 + 紫蓝强调色。

只影响 GUI 呈现，不触碰录制、解析、监控与数据库业务逻辑。
主题偏好保存在既有 settings 表的 ``appearance.theme`` 键中。
"""
from __future__ import annotations

import ctypes
import logging
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Optional

from PySide6.QtCore import (
    QLibraryInfo,
    QObject,
    QStandardPaths,
    Qt,
    QTranslator,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory, QWidget

from ..infrastructure.db import Database

logger = logging.getLogger(__name__)

THEME_SETTING_KEY = "appearance.theme"
MODE_SYSTEM = "system"
MODE_LIGHT = "light"
MODE_DARK = "dark"
THEME_MODES = (MODE_SYSTEM, MODE_LIGHT, MODE_DARK)
MODE_LABELS = {
    MODE_SYSTEM: "跟随系统",
    MODE_LIGHT: "浅色",
    MODE_DARK: "深色",
}
# 产品默认深色（方案 A），仅在用户从未选择过主题时生效。
DEFAULT_MODE = MODE_DARK

UI_FONT_FAMILY = "Microsoft YaHei UI"
UI_FONT_SIZE_PT = 9.5
MONO_FONT_FAMILY = "Cascadia Mono"


@dataclass(frozen=True)
class ThemeTokens:
    """一套主题的语义颜色。所有控件只引用语义名，不直接写死颜色。"""

    bg: str
    bg_alt: str
    surface: str
    surface_alt: str
    elevated: str
    border: str
    border_strong: str
    text: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_fg: str
    accent_soft: str
    selection: str
    hover: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str
    info: str
    info_soft: str


# 方案 A：深色科技风（主背景 #101827 / 面板 #1B2638 / 强调 #8065E8 / #A78BFA）
DARK = ThemeTokens(
    bg="#101827",
    bg_alt="#0B1220",
    surface="#151F30",
    surface_alt="#1B2638",
    elevated="#243249",
    border="#2C3A4F",
    border_strong="#3B4C66",
    text="#F1F5F9",
    text_secondary="#A8B6CA",
    text_muted="#74839B",
    accent="#8065E8",
    accent_hover="#9179F0",
    accent_pressed="#6A4FD2",
    accent_fg="#A78BFA",
    accent_soft="#2A2450",
    selection="#27324B",
    hover="#1E2A3E",
    success="#3DDC97",
    success_soft="#123A2C",
    warning="#F0B429",
    warning_soft="#3A2D14",
    danger="#F87171",
    danger_soft="#3B1D26",
    info="#60A5FA",
    info_soft="#172740",
)

# 浅色：同一品牌色的浅色适配，不引入第二套品牌。
LIGHT = ThemeTokens(
    bg="#F4F3FA",
    bg_alt="#ECEAF6",
    surface="#FFFFFF",
    surface_alt="#F7F6FC",
    elevated="#FFFFFF",
    border="#E2DFF0",
    border_strong="#CFC9E4",
    text="#1A1730",
    text_secondary="#5C5775",
    text_muted="#8B86A1",
    accent="#6C4FD8",
    accent_hover="#7B5EE6",
    accent_pressed="#5A3EC2",
    accent_fg="#5B3FC4",
    accent_soft="#EFEAFF",
    selection="#E8E2FB",
    hover="#F1EFFA",
    success="#15803D",
    success_soft="#E4F5EA",
    warning="#B45309",
    warning_soft="#FDF1DF",
    danger="#C62828",
    danger_soft="#FCE8E8",
    info="#1D4ED8",
    info_soft="#E7EEFD",
)

_QSS = Template(
    """
QWidget {
    color: $text;
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
}
QMainWindow, QDialog {
    background: $bg;
}
QToolTip {
    background: $elevated;
    color: $text;
    border: 1px solid $border_strong;
    border-radius: 6px;
    padding: 5px 8px;
}
QWidget#Root {
    background: $bg;
}
QWidget#ContentRoot {
    background: $bg;
}

/* ---------------- 侧边栏 ---------------- */
QWidget#Sidebar {
    background: $surface;
    border-right: 1px solid $border;
}
QLabel#BrandTitle {
    font-size: 14px;
    font-weight: 600;
    color: $text;
}
QLabel#BrandSubtitle {
    font-size: 8px;
    letter-spacing: 1px;
    color: $text_muted;
}
QLabel#SidebarSection {
    font-size: 9px;
    font-weight: 600;
    letter-spacing: 1px;
    color: $text_muted;
    padding: 0 12px;
}
QPushButton[nav="true"] {
    text-align: left;
    padding: 0 12px;
    min-height: 38px;
    border: none;
    border-radius: 8px;
    background: transparent;
    color: $text_secondary;
    font-size: 12px;
    font-weight: 500;
}
QPushButton[nav="true"]:hover {
    background: $hover;
    color: $text;
}
QPushButton[nav="true"]:checked {
    background: $accent_soft;
    color: $accent_fg;
    font-weight: 600;
}
QFrame#TrayCard {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 9px;
}
QLabel#TrayCardTitle {
    font-size: 12px;
    font-weight: 600;
    color: $text;
}
QLabel#TrayCardText {
    font-size: 10px;
    color: $text_secondary;
}
QLabel#TrayCardStats {
    font-size: 10px;
    color: $text_muted;
}
QFrame#ThemeSwitch {
    background: $bg;
    border: 1px solid $border;
    border-radius: 7px;
}
QPushButton[theme="true"] {
    border: none;
    border-radius: 5px;
    background: transparent;
    color: $text_muted;
    padding: 4px 7px;
    font-size: 10px;
}
QPushButton[theme="true"]:hover {
    color: $text;
}
QPushButton[theme="true"]:checked {
    color: $accent_fg;
    background: $surface;
    border: 1px solid $border_strong;
}
QLabel#SidebarVersion {
    font-size: 9px;
    color: $text_muted;
}

/* ---------------- 顶栏 / 页头 ---------------- */
QFrame#Topbar {
    background: $surface;
    border: none;
    border-bottom: 1px solid $border;
}
QLabel#BreadcrumbRoot {
    font-size: 12px;
    color: $text_muted;
}
QLabel#BreadcrumbSlash {
    font-size: 12px;
    color: $border_strong;
}
QLabel#BreadcrumbCurrent {
    font-size: 12px;
    color: $text_secondary;
}
QLabel#ConnectionPill {
    font-size: 10px;
    color: $text_secondary;
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 7px;
    padding: 5px 9px;
}
QLabel#PageEyebrow {
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1.4px;
    color: $accent_fg;
}
QLabel#PageTitle {
    font-size: 21px;
    font-weight: 600;
    color: $text;
}
QLabel#PageSubtitle {
    font-size: 12px;
    color: $text_secondary;
}
QLabel#SectionTitle {
    font-size: 13px;
    font-weight: 600;
    color: $text;
}
QLabel#DialogTitle {
    font-size: 17px;
    font-weight: 600;
    color: $text;
}
QLabel#DialogLead {
    font-size: 10px;
    color: $text_muted;
}
QLabel#FieldLabel {
    font-size: 11px;
    font-weight: 500;
    color: $text_secondary;
}
QFrame#DialogBanner {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 8px;
}
QFrame#DialogBanner[tone="warning"] {
    background: $warning_soft;
    border-color: $warning;
}
QFrame#DialogBanner[tone="danger"] {
    background: $danger_soft;
    border-color: $danger;
}
QFrame#DialogBanner QLabel {
    font-size: 10px;
    color: $text_secondary;
}
QLabel#CardHint {
    font-size: 10px;
    color: $text_muted;
}
QLabel#Muted {
    color: $text_muted;
    font-size: 10px;
}
QLabel#Secondary {
    color: $text_secondary;
}
QLabel#ErrorLabel {
    color: $danger;
    font-size: 11px;
}
QLabel#SuccessLabel {
    color: $success;
    font-size: 11px;
}
QLabel#WarningLabel {
    color: $warning;
    font-size: 11px;
}
QLabel#EmptyTitle {
    font-size: 15px;
    font-weight: 600;
    color: $text;
}
QLabel#EmptyText {
    font-size: 11px;
    color: $text_muted;
}
QFrame#Divider {
    background: $border;
    border: none;
    max-height: 1px;
    min-height: 1px;
}
QFrame#VDivider {
    background: $border;
    border: none;
    max-width: 1px;
    min-width: 1px;
}

/* ---------------- 卡片 ---------------- */
QFrame#Card {
    background: $surface;
    border: 1px solid $border;
    border-radius: 11px;
}
QFrame#ToolbarCard {
    background: $surface;
    border: 1px solid $border;
    border-radius: 11px;
}
QFrame[MetricCard="true"] {
    background: $surface;
    border: 1px solid $border;
    border-radius: 11px;
}
QLabel[MetricTitle="true"] {
    font-size: 11px;
    color: $text_secondary;
}
QLabel[MetricValue="true"] {
    font-size: 23px;
    font-weight: 600;
    color: $text;
}
QLabel[MetricHint="true"] {
    font-size: 10px;
    color: $text_muted;
}
QLabel[MetricIcon="accent"] { color: $accent_fg; }
QLabel[MetricIcon="success"] { color: $success; }
QLabel[MetricIcon="warning"] { color: $warning; }
QLabel[MetricIcon="info"] { color: $info; }

/* ---------------- 按钮 ---------------- */
QPushButton {
    background: $surface;
    border: 1px solid $border_strong;
    border-radius: 7px;
    padding: 6px 12px;
    min-height: 32px;
    color: $text;
    font-size: 12px;
    font-weight: 500;
}
QPushButton:hover {
    background: $hover;
    border-color: $border_strong;
}
QPushButton:pressed {
    background: $selection;
}
QPushButton:disabled {
    color: $text_muted;
    background: $surface_alt;
    border-color: $border;
}
QPushButton:focus {
    outline: none;
    border-color: $accent;
}
QPushButton[variant="primary"] {
    background: $accent;
    border-color: $accent;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[variant="primary"]:hover {
    background: $accent_hover;
    border-color: $accent_hover;
}
QPushButton[variant="primary"]:pressed {
    background: $accent_pressed;
    border-color: $accent_pressed;
}
QPushButton[variant="primary"]:disabled {
    background: $border_strong;
    border-color: $border_strong;
    color: $surface;
}
QPushButton[variant="danger"] {
    color: $danger;
    border-color: $border;
    background: transparent;
}
QPushButton[variant="danger"]:hover {
    background: $danger_soft;
    border-color: $danger;
}
QPushButton[variant="ghost"] {
    background: transparent;
    border-color: transparent;
    color: $text_secondary;
}
QPushButton[variant="ghost"]:hover {
    background: $hover;
    color: $text;
}
QPushButton[variant="ghost"]:pressed {
    background: $selection;
}
QPushButton[segment="true"] {
    border-radius: 7px;
    border: 1px solid $border;
    background: $bg;
    padding: 5px 14px;
    color: $text_secondary;
}
QPushButton[segment="true"]:hover {
    color: $text;
}
QPushButton[segment="true"]:checked {
    background: $surface;
    border-color: $accent;
    color: $accent_fg;
    font-weight: 600;
}
QPushButton[iconOnly="true"] {
    padding: 4px;
    min-width: 30px;
    max-width: 30px;
    min-height: 30px;
    max-height: 30px;
    border-color: transparent;
    background: transparent;
    color: $text_secondary;
}
QPushButton[iconOnly="true"]:hover {
    background: $hover;
    border-color: $border;
    color: $text;
}

/* ---------------- 输入控件 ---------------- */
QLineEdit, QSpinBox, QComboBox {
    background: $surface;
    border: 1px solid $border_strong;
    border-radius: 7px;
    padding: 5px 24px 5px 9px;
    min-height: 24px;
    color: $text;
    selection-background-color: $accent;
    selection-color: #FFFFFF;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: 22px;
    border: none;
    background: transparent;
}
QComboBox::down-arrow {
    image: url("$chevron");
    width: 12px;
    height: 12px;
}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover {
    border-color: $border_strong;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: $accent;
    background: $surface;
}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {
    background: $surface_alt;
    color: $text_muted;
    border-color: $border;
}
QSpinBox::up-button, QSpinBox::down-button {
    width: 0px;
    border: none;
    background: transparent;
}
QComboBox QAbstractItemView {
    background: $elevated;
    border: 1px solid $border_strong;
    border-radius: 7px;
    padding: 4px;
    outline: 0;
    selection-background-color: $accent_soft;
    selection-color: $text;
}
QCheckBox {
    color: $text;
    spacing: 7px;
    font-size: 11px;
}
QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid $border_strong;
    border-radius: 4px;
    background: $surface;
}
QCheckBox::indicator:hover {
    border-color: $accent;
}
QCheckBox::indicator:checked {
    background: $accent;
    border-color: $accent;
}
QCheckBox:disabled {
    color: $text_muted;
}

/* ---------------- 表格 ---------------- */
QTableWidget {
    background: $surface;
    alternate-background-color: $surface_alt;
    border: none;
    gridline-color: transparent;
    selection-background-color: $selection;
    selection-color: $text;
    outline: 0;
    font-size: 11px;
}
QTableWidget::item {
    padding: 8px 12px;
    border-bottom: 1px solid $border;
}
QTableWidget::item:hover {
    background: $hover;
}
QTableWidget::item:selected {
    background: $selection;
    color: $text;
}
QHeaderView::section {
    background: $surface_alt;
    color: $text_secondary;
    border: none;
    border-bottom: 1px solid $border;
    padding: 8px 12px;
    font-size: 10px;
    font-weight: 600;
}
QTableCornerButton::section {
    background: $surface_alt;
    border: none;
}
QPlainTextEdit {
    background: $bg_alt;
    border: 1px solid $border;
    border-radius: 9px;
    padding: 9px;
    color: $text_secondary;
    selection-background-color: $accent;
    selection-color: #FFFFFF;
}
QScrollArea {
    border: none;
    background: transparent;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: $border_strong;
    border-radius: 4px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: $text_muted;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: $border_strong;
    border-radius: 4px;
    min-width: 28px;
}
QScrollBar::handle:horizontal:hover {
    background: $text_muted;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
QStatusBar {
    background: $surface;
    border-top: 1px solid $border;
    color: $text_secondary;
    font-size: 10px;
}
QStatusBar::item {
    border: none;
}
QMenu {
    background: $elevated;
    border: 1px solid $border_strong;
    border-radius: 8px;
    padding: 5px;
}
QMenu::item {
    padding: 6px 26px 6px 12px;
    border-radius: 5px;
    color: $text;
    font-size: 11px;
}
QMenu::item:selected {
    background: $accent_soft;
    color: $text;
}
QMenu::separator {
    height: 1px;
    background: $border;
    margin: 4px 6px;
}
QMessageBox {
    background: $bg;
}
QMessageBox QLabel {
    color: $text;
}
QFileDialog {
    background: $bg;
}
QProgressBar {
    background: $bg_alt;
    border: 1px solid $border;
    border-radius: 5px;
    max-height: 8px;
}
QProgressBar::chunk {
    background: $accent;
    border-radius: 5px;
}
QProgressDialog {
    background: $bg;
}
"""
)


def detect_system_mode() -> str:
    """返回 Windows 当前应用主题：``light`` 或 ``dark``。"""
    try:
        hints = QGuiApplication.styleHints()
        scheme = hints.colorScheme()
        if scheme == Qt.ColorScheme.Dark:
            return MODE_DARK
        if scheme == Qt.ColorScheme.Light:
            return MODE_LIGHT
    except Exception:  # noqa: BLE001 - 老版本 Qt 无 colorScheme
        pass
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return MODE_LIGHT if int(value) else MODE_DARK
        except (OSError, ValueError):
            pass
    return MODE_LIGHT


def install_chinese_translations(app: QApplication) -> None:
    """加载 Qt 自带中文翻译，使标准按钮与文件对话框显示中文。"""
    if getattr(app, "_dlr_qt_translator", None) is not None:
        return
    translator = QTranslator(app)
    path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load("qtbase_zh_CN", path):
        app.installTranslator(translator)
        app._dlr_qt_translator = translator  # type: ignore[attr-defined]
        logger.debug("已加载 Qt 中文翻译: %s", path)
    else:
        logger.debug("未找到 Qt 中文翻译，使用默认文案")


def apply_title_bar(widget: QWidget, dark: bool) -> None:
    """让 Windows 原生标题栏跟随深浅主题（尽力而为，不影响功能）。"""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return
        value = ctypes.c_int(1 if dark else 0)
        applied = False
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE / 旧版
            result = ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                applied = True
                break
        if not applied:
            return
        # 已显示的窗口需触发非客户区重绘，否则标题栏颜色不会立即更新。
        flags = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # FRAMECHANGED
        ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, flags)
        # Windows 11 的窗口边框也跟随主题；不支持时忽略返回值。
        border = ctypes.c_int(0x001A1715 if dark else -1)  # COLORREF (#101827 / 默认)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 34, ctypes.byref(border), ctypes.sizeof(border)
        )
    except Exception:  # noqa: BLE001 - 标题栏美化失败不应影响窗口
        logger.debug("设置标题栏深色模式失败", exc_info=True)


def app_is_dark() -> bool:
    """根据当前应用调色板判断是否处于深色主题。"""
    app = QApplication.instance()
    if app is None:
        return False
    return app.palette().color(QPalette.ColorRole.Window).lightness() < 128


def _chevron_png(color: str) -> str:
    """生成下拉箭头 PNG（QSS 无法用纯样式绘制三角），并返回正斜杠路径。"""
    from . import icons

    base = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.CacheLocation
    )
    directory = Path(base or tempfile.gettempdir()) / "dlr-ui"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"chevron-{color.lstrip('#')}.png"
        if not target.exists():
            icons.pixmap("chevron-down", color, 12).save(str(target), "PNG")
        return target.as_posix()
    except OSError:
        logger.debug("生成下拉箭头图标失败", exc_info=True)
        return ""


class ThemeManager(QObject):
    """主题解析、应用与持久化。"""

    mode_changed = Signal(str)
    theme_changed = Signal(str)  # 实际生效的 light / dark

    def __init__(
        self,
        app: QApplication,
        database: Optional[Database] = None,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._app = app
        self._database = database
        self._mode = DEFAULT_MODE
        self._effective = MODE_DARK
        self._load_mode()

        app.setStyle(QStyleFactory.create("Fusion"))
        font = QFont(UI_FONT_FAMILY)
        font.setPointSizeF(UI_FONT_SIZE_PT)
        app.setFont(font)

        hints = QGuiApplication.styleHints()
        try:
            hints.colorSchemeChanged.connect(self._on_system_scheme_changed)
        except AttributeError:
            logger.debug("当前 Qt 不支持 colorSchemeChanged 信号")

        # 对话框等运行期新建的顶层窗口在 showEvent 中单独同步标题栏，
        # 不使用全局事件过滤器，避免拖慢大量 Qt 事件的分发。
        self.apply()

    # ---------- 状态 ----------
    @property
    def mode(self) -> str:
        return self._mode

    @property
    def effective_mode(self) -> str:
        return self._effective

    @property
    def is_dark(self) -> bool:
        return self._effective == MODE_DARK

    @property
    def tokens(self) -> ThemeTokens:
        return DARK if self.is_dark else LIGHT

    def effective_label(self) -> str:
        label = MODE_LABELS.get(self._mode, MODE_LABELS[DEFAULT_MODE])
        if self._mode == MODE_SYSTEM:
            return f"{label} · {MODE_LABELS[self._effective]}"
        return label

    # ---------- 设置 ----------
    def set_mode(self, mode: str) -> None:
        if mode not in THEME_MODES:
            raise ValueError(f"未知主题模式: {mode}")
        if mode == self._mode:
            return
        self._mode = mode
        self._persist_mode()
        self.apply()
        self.mode_changed.emit(mode)
        logger.info("主题模式已切换为 %s", mode)

    def _load_mode(self) -> None:
        raw = ""
        if self._database is not None:
            try:
                raw = self._database.get_setting(THEME_SETTING_KEY, "")
            except Exception:  # noqa: BLE001 - 主题读取失败不得阻止启动
                logger.debug("读取主题设置失败", exc_info=True)
        self._mode = raw if raw in THEME_MODES else DEFAULT_MODE

    def _persist_mode(self) -> None:
        if self._database is None:
            return
        try:
            self._database.set_setting(THEME_SETTING_KEY, self._mode)
        except Exception:  # noqa: BLE001 - 持久化失败只影响下次启动
            logger.warning("保存主题设置失败", exc_info=True)

    # ---------- 应用 ----------
    def apply(self) -> None:
        self._effective = (
            detect_system_mode() if self._mode == MODE_SYSTEM else self._mode
        )
        tokens = self.tokens
        self._app.setPalette(self._palette(tokens))
        values = dict(tokens.__dict__)
        values["chevron"] = _chevron_png(tokens.text_muted)
        self._app.setStyleSheet(_QSS.substitute(values))
        self._refresh_title_bars()
        self.theme_changed.emit(self._effective)

    def _on_system_scheme_changed(self, _scheme: object = None) -> None:
        if self._mode != MODE_SYSTEM:
            return
        before = self._effective
        self.apply()
        if before != self._effective:
            logger.info("系统主题变化，已自动切换为 %s", self._effective)

    def _refresh_title_bars(self) -> None:
        dark = self.is_dark
        for widget in QApplication.topLevelWidgets():
            if widget.isVisible():
                apply_title_bar(widget, dark)

    def refresh_title_bar(self, widget: QWidget) -> None:
        apply_title_bar(widget, self.is_dark)

    @staticmethod
    def _palette(tokens: ThemeTokens) -> QPalette:
        palette = QPalette()
        role = QPalette.ColorRole
        group = QPalette.ColorGroup
        palette.setColor(role.Window, QColor(tokens.bg))
        palette.setColor(role.WindowText, QColor(tokens.text))
        palette.setColor(role.Base, QColor(tokens.surface))
        palette.setColor(role.AlternateBase, QColor(tokens.surface_alt))
        palette.setColor(role.Text, QColor(tokens.text))
        palette.setColor(role.Button, QColor(tokens.surface))
        palette.setColor(role.ButtonText, QColor(tokens.text))
        palette.setColor(role.BrightText, QColor("#FFFFFF"))
        palette.setColor(role.Highlight, QColor(tokens.accent))
        palette.setColor(role.HighlightedText, QColor("#FFFFFF"))
        palette.setColor(role.ToolTipBase, QColor(tokens.elevated))
        palette.setColor(role.ToolTipText, QColor(tokens.text))
        palette.setColor(role.PlaceholderText, QColor(tokens.text_muted))
        palette.setColor(role.Link, QColor(tokens.accent_fg))
        palette.setColor(role.LinkVisited, QColor(tokens.accent_fg))
        palette.setColor(role.Mid, QColor(tokens.border))
        palette.setColor(role.Dark, QColor(tokens.border_strong))
        for disabled_role, color in (
            (role.WindowText, tokens.text_muted),
            (role.Text, tokens.text_muted),
            (role.ButtonText, tokens.text_muted),
            (role.Base, tokens.surface_alt),
            (role.Button, tokens.surface_alt),
        ):
            palette.setColor(group.Disabled, disabled_role, QColor(color))
        return palette
