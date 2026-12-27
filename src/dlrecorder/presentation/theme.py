"""外观主题：设计令牌、QSS/QPalette 应用与系统主题跟随。

UI 2.0 v2「简洁现代桌面管理应用」采用中性灰阶 + 少量语义色：
- 深色首启：bg #0F1115 / surface #171A20 / accent #3B7BEF；
- 浅色：bg #F4F5F7 / surface #FFFFFF / accent #2F6FE4；
- 首启默认深色、手动选择后锁定、选择跟随系统才响应 Windows 主题变化。

所有页面、弹窗、菜单、表格、图表与自绘控件都只引用语义 Token，不在控件内写死主题色。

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
# 产品默认深色（v2 中性灰阶），仅在用户从未选择过主题时生效。
DEFAULT_MODE = MODE_DARK

UI_FONT_FAMILY = "Microsoft YaHei UI"
UI_FONT_SIZE_PT = 9.5
MONO_FONT_FAMILY = "Cascadia Mono"


@dataclass(frozen=True)
class Spacing:
    """Design System 间距刻度（4px 基线）。"""

    XXS: int = 2
    XS: int = 4
    SM: int = 8
    MD: int = 12
    LG: int = 16
    XL: int = 20
    XXL: int = 24
    XXXL: int = 32


SPACE = Spacing()


@dataclass(frozen=True)
class Radius:
    """Design System 圆角刻度。"""

    XS: int = 4
    SM: int = 6
    MD: int = 8
    LG: int = 10
    XL: int = 12
    PILL: int = 999


RADIUS = Radius()


@dataclass(frozen=True)
class Shadow:
    """Design System 层级规范。

    Qt QSS 不支持 box-shadow，界面以「背景明度 + 1px 边框 + 柔和悬停」
    表达层级；弹层/Toast 通过半透明遮罩与更高明度 surface 体现浮层。
    """

    CARD_BLUR: int = 18
    CARD_OFFSET_Y: int = 4
    DIALOG_BLUR: int = 32
    DIALOG_OFFSET_Y: int = 10
    OVERLAY_ALPHA: float = 0.68


SHADOW = Shadow()


@dataclass(frozen=True)
class Layout:
    """布局常量：侧边栏、顶栏、页面边距与常用尺寸。"""

    SIDEBAR_WIDTH: int = 212
    SIDEBAR_COLLAPSED_WIDTH: int = 64
    TOPBAR_HEIGHT: int = 44
    STATUS_HEIGHT: int = 28
    PAGE_MARGIN_X: int = 26
    PAGE_MARGIN_COMPACT_X: int = 16
    PAGE_MARGIN_TOP: int = 22
    PAGE_MARGIN_BOTTOM: int = 34
    CARD_RADIUS: int = 11
    CONTROL_RADIUS: int = 8
    CONTROL_HEIGHT: int = 32
    ROW_HEIGHT: int = 48
    HEADER_HEIGHT: int = 36
    COMPACT_BREAKPOINT: int = 1100


LAYOUT = Layout()


@dataclass(frozen=True)
class Typography:
    """字体层级（QSS 使用像素，Python 侧保留同一组数值便于自绘控件）。"""

    PAGE_TITLE: int = 20
    PAGE_SUBTITLE: int = 12
    SECTION_TITLE: int = 14
    CARD_TITLE: int = 13
    BODY: int = 13
    CAPTION: int = 11
    TABLE: int = 12
    TABLE_HEADER: int = 11
    METRIC: int = 22
    EYEBROW: int = 10


TYPE = Typography()


@dataclass(frozen=True)
class ThemeTokens:
    """一套主题的语义颜色。所有控件只引用语义名，不直接写死颜色。"""

    bg: str
    bg_alt: str
    sidebar: str
    surface: str
    surface_alt: str
    elevated: str
    input: str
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
    overlay: str
    chart_1: str
    chart_2: str
    chart_3: str
    chart_4: str
    chart_5: str


# v2 深色（首次启动默认）：中性灰阶 + 克制蓝强调色。
DARK = ThemeTokens(
    bg="#0F1115",
    bg_alt="#0B0D11",
    sidebar="#121419",
    surface="#171A20",
    surface_alt="#1C2028",
    elevated="#1C2028",
    input="#12151A",
    border="#262B34",
    border_strong="#343B47",
    text="#EDF0F4",
    text_secondary="#A6AEBB",
    text_muted="#707988",
    accent="#3B7BEF",
    accent_hover="#528BF5",
    accent_pressed="#2F66CC",
    accent_fg="#8AB4FF",
    accent_soft="#1A2A44",
    selection="#1E2A3C",
    hover="#1D2129",
    success="#3BA55D",
    success_soft="#183224",
    warning="#D29922",
    warning_soft="#33290F",
    danger="#D94A43",
    danger_soft="#3A1B19",
    info="#3B7BEF",
    info_soft="#1A2A44",
    overlay="rgba(5, 7, 10, 0.62)",
    chart_1="#3B7BEF",
    chart_2="#3BA55D",
    chart_3="#D29922",
    chart_4="#5FA6F5",
    chart_5="#EF5368",
)

# v2 浅色：浅灰底 + 纯白面板 + 发丝线分层。
LIGHT = ThemeTokens(
    bg="#F4F5F7",
    bg_alt="#ECEEF1",
    sidebar="#ECEEF1",
    surface="#FFFFFF",
    surface_alt="#F7F8FA",
    elevated="#FFFFFF",
    input="#FFFFFF",
    border="#E2E5EA",
    border_strong="#CDD3DC",
    text="#171B22",
    text_secondary="#5B6472",
    text_muted="#8A93A1",
    accent="#2F6FE4",
    accent_hover="#235FD0",
    accent_pressed="#2459BD",
    accent_fg="#1F5FCC",
    accent_soft="#E8F0FD",
    selection="#E8F0FD",
    hover="#F0F2F5",
    success="#1F9D55",
    success_soft="#E3F4EA",
    warning="#B07412",
    warning_soft="#FBF0DA",
    danger="#D5433C",
    danger_soft="#FBEAE9",
    info="#2F6FE4",
    info_soft="#E8F0FD",
    overlay="rgba(18, 24, 34, 0.36)",
    chart_1="#2F6FE4",
    chart_2="#1F9D55",
    chart_3="#B07412",
    chart_4="#4E8DEE",
    chart_5="#DC3E52",
)

_QSS = Template(
    """
/* ================= 全局 ================= */
QWidget {
    color: $text;
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog {
    background: $bg;
}
QToolTip {
    background: $elevated;
    color: $text;
    border: 1px solid $border_strong;
    border-radius: 6px;
    padding: 6px 9px;
    font-size: 12px;
}
QWidget#Root, QWidget#Workspace, QWidget#ContentRoot, QWidget#Page {
    background: $bg;
}
QWidget#Page {
    background: transparent;
}
QScrollArea {
    border: none;
    background: transparent;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QWidget#PageScroll {
    background: $bg;
}
QSplitter::handle {
    background: $border;
}

/* ================= 侧边栏 ================= */
QWidget#Sidebar {
    background: $sidebar;
    border-right: 1px solid $border;
}
QWidget#SidebarContent {
    background: $sidebar;
}
QScrollArea#SidebarScroll, QScrollArea#SidebarScroll > QWidget > QWidget {
    background: $sidebar;
    border: none;
}
QLabel#BrandTitle {
    font-size: 15px;
    font-weight: 600;
    color: $text;
}
QLabel#BrandSubtitle {
    font-size: 8px;
    font-weight: 600;
    letter-spacing: 0.3px;
    color: $text_muted;
}
QLabel#SidebarSection {
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.2px;
    color: $text_muted;
    padding: 0 12px;
}
QPushButton[nav="true"] {
    text-align: left;
    padding: 0 12px 0 11px;
    min-height: 38px;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 8px;
    background: transparent;
    color: $text_secondary;
    font-size: 13px;
    font-weight: 500;
}
QPushButton[nav="true"]:hover {
    background: $hover;
    color: $text;
}
QPushButton[nav="true"]:pressed {
    background: $selection;
}
QPushButton[nav="true"]:checked {
    background: $accent_soft;
    border-left: 3px solid $accent;
    color: $accent_fg;
    font-weight: 600;
}
QPushButton[nav="true"]:focus {
    border-left: 3px solid $accent;
}
QPushButton[nav="true"]:disabled {
    color: $text_muted;
}
QWidget#Sidebar[collapsed="true"] QPushButton[nav="true"] {
    padding: 0;
    border-left: 3px solid transparent;
    text-align: center;
}
QWidget#Sidebar[collapsed="true"] QPushButton[nav="true"]:checked {
    border-left: 3px solid $accent;
}
QPushButton#SidebarToggle {
    padding: 0;
    min-width: 28px;
    max-width: 28px;
    min-height: 28px;
    max-height: 28px;
    border: 1px solid transparent;
    background: transparent;
    color: $text_muted;
}
QPushButton#SidebarToggle:hover {
    background: $hover;
    border-color: $border;
    color: $text;
}
QPushButton#SidebarToggle:pressed {
    background: $selection;
}
QFrame#TrayCard {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
}
QLabel#TrayCardTitle {
    font-size: 12px;
    font-weight: 600;
    color: $text;
}
QLabel#TrayCardText {
    font-size: 11px;
    color: $text_secondary;
}
QLabel#TrayCardStats {
    font-size: 11px;
    color: $text_muted;
}
QFrame#ThemeSwitch {
    background: $bg_alt;
    border: 1px solid $border;
    border-radius: 8px;
}
QPushButton[theme="true"] {
    border: none;
    border-radius: 6px;
    background: transparent;
    color: $text_muted;
    padding: 3px 6px;
    min-height: 22px;
    font-size: 11px;
}
QPushButton[theme="true"]:hover {
    color: $text;
    background: $hover;
}
QPushButton[theme="true"]:checked {
    color: $accent_fg;
    background: $surface;
    border: 1px solid $border_strong;
}
QLabel#SidebarVersion {
    font-size: 10px;
    color: $text_muted;
}
QLabel#SidebarUser {
    font-size: 11px;
    color: $text_secondary;
}

/* ================= 顶栏 / 页头 ================= */
QFrame#Topbar {
    background: $surface;
    border: none;
    border-bottom: 1px solid $border;
}
QLabel#BreadcrumbRoot {
    font-size: 13px;
    color: $text_muted;
}
QLabel#BreadcrumbSlash {
    font-size: 13px;
    color: $border_strong;
}
QLabel#BreadcrumbCurrent {
    font-size: 13px;
    font-weight: 600;
    color: $text;
}
QLabel#ConnectionPill {
    font-size: 12px;
    font-weight: 500;
    color: $text_secondary;
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
    padding: 5px 12px;
}
QFrame#StatusPill {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
}
QFrame#StatusPill QLabel {
    font-size: 12px;
    color: $text_secondary;
}
QFrame#PageHeader {
    background: transparent;
}
QLabel#PageEyebrow {
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.4px;
    color: $accent_fg;
}
QLabel#PageTitle {
    font-size: 22px;
    font-weight: 600;
    color: $text;
}
QLabel#PageSubtitle {
    font-size: 13px;
    color: $text_secondary;
}
QLabel#SectionTitle {
    font-size: 14px;
    font-weight: 600;
    color: $text;
}
QLabel#CardTitle {
    font-size: 13px;
    font-weight: 600;
    color: $text;
}
QLabel#CardSubtitle {
    font-size: 11px;
    color: $text_muted;
}
QLabel#DialogTitle {
    font-size: 18px;
    font-weight: 600;
    color: $text;
}
QLabel#DialogLead {
    font-size: 12px;
    color: $text_secondary;
}
QLabel#FieldLabel {
    font-size: 12px;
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
QFrame#DialogBanner[tone="info"] {
    background: $info_soft;
    border-color: $info;
}
QFrame#DialogBanner QLabel {
    font-size: 12px;
    color: $text_secondary;
}
QLabel#CardHint {
    font-size: 11px;
    color: $text_muted;
}
QLabel#Muted {
    color: $text_muted;
    font-size: 11px;
}
QLabel#Secondary {
    color: $text_secondary;
    font-size: 12px;
}
QLabel#BodyText {
    color: $text;
    font-size: 13px;
}
QLabel#ErrorLabel {
    color: $danger;
    font-size: 12px;
}
QLabel#SuccessLabel {
    color: $success;
    font-size: 12px;
}
QLabel#WarningLabel {
    color: $warning;
    font-size: 12px;
}
QLabel#InfoLabel {
    color: $info;
    font-size: 12px;
}
QLabel#EmptyTitle {
    font-size: 16px;
    font-weight: 600;
    color: $text;
}
QLabel#EmptyText {
    font-size: 12px;
    color: $text_muted;
}
QFrame#EmptyIcon {
    background: $accent_soft;
    border: 1px solid $border;
    border-radius: 18px;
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

/* ================= 卡片 ================= */
QFrame#Card,
QFrame#ToolbarCard,
QFrame#SectionCard,
QFrame#MetricCard,
QFrame[MetricCard="true"] {
    background: $surface;
    border: 1px solid $border;
    border-radius: 10px;
}
QFrame#ToolbarCard {
    background: $surface;
}
QFrame#SubtleCard {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
}
QFrame#InfoBanner {
    background: $info_soft;
    border: 1px solid $border_strong;
    border-radius: 10px;
}
QFrame#InfoBanner[tone="warning"] {
    background: $warning_soft;
    border-color: $warning;
}
QFrame#InfoBanner[tone="danger"] {
    background: $danger_soft;
    border-color: $danger;
}
QFrame#InfoBanner[tone="success"] {
    background: $success_soft;
    border-color: $success;
}
QFrame#InfoBanner QLabel {
    color: $text_secondary;
    font-size: 12px;
}
QFrame#ChartCard {
    background: $surface;
    border: 1px solid $border;
    border-radius: 10px;
}
QLabel[MetricTitle="true"] {
    font-size: 12px;
    color: $text_secondary;
}
QLabel[MetricValue="true"] {
    font-size: 24px;
    font-weight: 600;
    color: $text;
}
QLabel[CompactValue="true"] {
    font-size: 19px;
    font-weight: 600;
    color: $text;
}
QLabel[SubSectionTitle="true"] {
    font-size: 12px;
    font-weight: 600;
    color: $text_secondary;
    padding-top: 6px;
}
QLabel#SelectionInfo {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 8px 10px;
    color: $text_secondary;
    font-size: 12px;
}
QLabel#SelectionInfo[tone="danger"] {
    background: $danger_soft;
    border-color: $danger;
    color: $danger;
}
QLabel#SelectionInfo[tone="warning"] {
    background: $warning_soft;
    border-color: $warning;
    color: $warning;
}
QLabel[MetricHint="true"] {
    font-size: 11px;
    color: $text_muted;
}
QLabel[MetricIcon="accent"] { color: $accent_fg; }
QLabel[MetricIcon="success"] { color: $success; }
QLabel[MetricIcon="warning"] { color: $warning; }
QLabel[MetricIcon="info"] { color: $info; }
QLabel[MetricIcon="danger"] { color: $danger; }

/* ================= 按钮 ================= */
QPushButton {
    background: $surface;
    border: 1px solid $border_strong;
    border-radius: 8px;
    padding: 0 14px;
    min-height: 34px;
    color: $text;
    font-size: 13px;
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
QPushButton[variant="primary"]:focus {
    border: 2px solid $accent_fg;
    padding: 0 13px;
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
QPushButton[variant="danger"]:pressed {
    background: $danger_soft;
    border-color: $danger;
}
QPushButton[variant="danger"]:focus {
    border-color: $danger;
}
QPushButton[variant="dangerSolid"] {
    background: $danger;
    border-color: $danger;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton[variant="dangerSolid"]:hover {
    background: $danger;
    border-color: $danger;
}
QPushButton[variant="dangerSolid"]:pressed {
    background: $danger;
    border-color: $danger;
}
QPushButton[variant="ghost"] {
    background: transparent;
    border-color: transparent;
    color: $text_secondary;
}
QPushButton[variant="ghost"]:hover {
    background: $hover;
    border-color: $border;
    color: $text;
}
QPushButton[variant="ghost"]:pressed {
    background: $selection;
}
QPushButton[variant="ghost"]:focus {
    border-color: $accent;
}
QPushButton[segment="true"] {
    border-radius: 8px;
    border: 1px solid $border;
    background: $bg_alt;
    padding: 0 16px;
    color: $text_secondary;
}
QPushButton[segment="true"]:hover {
    color: $text;
    border-color: $border_strong;
}
QPushButton[segment="true"]:checked {
    background: $surface;
    border-color: $accent;
    color: $accent_fg;
    font-weight: 600;
}
QPushButton[segment="true"]:focus {
    border-color: $accent;
}
QPushButton[iconOnly="true"] {
    padding: 4px;
    min-width: 32px;
    max-width: 32px;
    min-height: 32px;
    max-height: 32px;
    border-color: transparent;
    background: transparent;
    color: $text_secondary;
}
QPushButton[iconOnly="true"]:hover {
    background: $hover;
    border-color: $border;
    color: $text;
}
QPushButton[iconOnly="true"]:pressed {
    background: $selection;
}
QPushButton[iconOnly="true"]:focus {
    border-color: $accent;
}
QPushButton[iconOnly="true"]:disabled {
    background: transparent;
    border-color: transparent;
    color: $text_muted;
}

/* ================= 输入控件 ================= */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTimeEdit {
    background: $input;
    border: 1px solid $border_strong;
    border-radius: 8px;
    padding: 5px 10px;
    min-height: 24px;
    color: $text;
    font-size: 13px;
    selection-background-color: $accent;
    selection-color: #FFFFFF;
}
QComboBox, QTimeEdit {
    padding-right: 28px;
}
QLineEdit#SearchInput {
    padding-left: 32px;
}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover,
QComboBox:hover, QTimeEdit:hover {
    border-color: $text_muted;
    background: $input;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus, QTimeEdit:focus {
    border: 1px solid $accent;
    background: $surface;
}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled,
QComboBox:disabled, QTimeEdit:disabled {
    background: $surface_alt;
    color: $text_muted;
    border-color: $border;
}
QLineEdit:read-only {
    background: $surface_alt;
}
QComboBox::drop-down, QTimeEdit::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: center right;
    width: 26px;
    border: none;
    background: transparent;
}
QComboBox::down-arrow {
    image: url("$chevron");
    width: 12px;
    height: 12px;
}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button,
QTimeEdit::up-button, QTimeEdit::down-button {
    width: 0px;
    border: none;
    background: transparent;
}
QComboBox QAbstractItemView {
    background: $elevated;
    border: 1px solid $border_strong;
    border-radius: 8px;
    padding: 5px;
    outline: 0;
    selection-background-color: $accent_soft;
    selection-color: $text;
    font-size: 13px;
}
QComboBox QAbstractItemView::item {
    padding: 6px 8px;
    min-height: 24px;
    border-radius: 5px;
}
QCheckBox, QRadioButton {
    color: $text;
    spacing: 8px;
    font-size: 12px;
    min-height: 22px;
}
QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid $border_strong;
    border-radius: 4px;
    background: $input;
}
QRadioButton::indicator {
    border-radius: 8px;
}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {
    border-color: $accent;
}
QCheckBox::indicator:checked {
    background: $accent;
    border-color: $accent;
    image: url("$check");
}
QCheckBox::indicator:checked:disabled {
    background: $border_strong;
    border-color: $border_strong;
}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {
    border-color: $accent;
}
QCheckBox:disabled, QRadioButton:disabled {
    color: $text_muted;
}
QGroupBox {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
    margin-top: 14px;
    padding: 14px 12px 12px 12px;
    font-size: 12px;
    font-weight: 600;
    color: $text_secondary;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
}

/* ================= 表格 ================= */
QTableWidget, QTableView {
    background: $surface;
    alternate-background-color: $surface;
    border: none;
    gridline-color: transparent;
    selection-background-color: $selection;
    selection-color: $text;
    outline: 0;
    font-size: 12px;
}
QTableWidget::item, QTableView::item {
    padding: 7px 10px;
    border-bottom: 1px solid $border;
}
QTableWidget::item:hover, QTableView::item:hover {
    background: $hover;
}
QTableWidget::item:selected, QTableView::item:selected {
    background: $selection;
    color: $text;
}
QTableWidget::item:focus {
    outline: 0;
}
QHeaderView::section {
    background: $surface_alt;
    color: $text_secondary;
    border: none;
    border-bottom: 1px solid $border;
    padding: 0 10px;
    font-size: 11px;
    font-weight: 600;
}
QTableCornerButton::section {
    background: $surface_alt;
    border: none;
}
QListWidget {
    background: $input;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 4px;
    outline: 0;
}
QListWidget::item {
    padding: 6px 8px;
    border-radius: 6px;
}
QListWidget::item:hover {
    background: $hover;
}
QListWidget::item:selected {
    background: $selection;
    color: $text;
}
QPlainTextEdit, QTextEdit {
    background: $bg_alt;
    border: 1px solid $border;
    border-radius: 10px;
    padding: 10px;
    color: $text_secondary;
    selection-background-color: $accent;
    selection-color: #FFFFFF;
    font-size: 12px;
}
QPlainTextEdit#LogView {
    background: $bg_alt;
    border: 1px solid $border;
    border-radius: 10px;
    padding: 8px 12px;
}
QPlainTextEdit:focus, QTextEdit:focus {
    border-color: $accent;
}

/* ================= 滚动条 ================= */
QScrollBar:vertical {
    background: transparent;
    width: 11px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: $border_strong;
    border-radius: 4px;
    min-height: 30px;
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
    height: 11px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: $border_strong;
    border-radius: 4px;
    min-width: 30px;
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

/* ================= 状态栏 / 菜单 / 弹窗 ================= */
QStatusBar {
    background: $surface;
    border-top: 1px solid $border;
    color: $text_secondary;
    font-size: 11px;
    min-height: 26px;
}
QStatusBar QLabel {
    color: $text_secondary;
    font-size: 11px;
    padding: 0 6px;
}
QStatusBar::item {
    border: none;
}
QMenu {
    background: $elevated;
    border: 1px solid $border_strong;
    border-radius: 9px;
    padding: 5px;
}
QMenu::item {
    padding: 7px 28px 7px 12px;
    border-radius: 6px;
    color: $text;
    font-size: 12px;
}
QMenu::item:selected {
    background: $accent_soft;
    color: $text;
}
QMenu::item:disabled {
    color: $text_muted;
}
QMenu::separator {
    height: 1px;
    background: $border;
    margin: 5px 6px;
}
QMenu::icon {
    padding-left: 8px;
}
QMessageBox, QFileDialog, QInputDialog, QProgressDialog {
    background: $bg;
}
QMessageBox QLabel {
    color: $text;
    font-size: 13px;
}
QFileDialog QLabel {
    color: $text;
}
QProgressBar {
    background: $bg_alt;
    border: 1px solid $border;
    border-radius: 5px;
    max-height: 8px;
    text-align: center;
}
QProgressBar::chunk {
    background: $accent;
    border-radius: 5px;
}
QFrame#ClosingOverlay {
    background-color: $overlay;
}
QLabel#ClosingOverlayText {
    color: #FFFFFF;
    font-size: 15px;
    font-weight: 600;
}
QFrame#Toast {
    background: $elevated;
    border: 1px solid $border_strong;
    border-radius: 10px;
}
QLabel#ToastText {
    color: $text;
    font-size: 12px;
}
QWidget#BusyBar {
    background: transparent;
}
QFrame#SettingsNav {
    background: $surface;
    border: 1px solid $border;
    border-radius: 12px;
}
QPushButton[settingsNav="true"] {
    text-align: left;
    padding: 0 12px;
    min-height: 38px;
    border: none;
    border-radius: 8px;
    background: transparent;
    color: $text_secondary;
    font-size: 13px;
}
QPushButton[settingsNav="true"]:hover {
    background: $hover;
    color: $text;
}
QPushButton[settingsNav="true"]:checked {
    background: $accent_soft;
    color: $accent_fg;
    font-weight: 600;
}
QPushButton[settingsNav="true"]:focus {
    border: 1px solid $accent;
}
QLabel#Preview {
    background: $bg_alt;
    border: 1px solid $border;
    border-radius: 8px;
    color: $text_muted;
    font-size: 11px;
}
QFrame#StatTile {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 9px;
}
QLabel#StatTileLabel {
    color: $text_muted;
    font-size: 11px;
}
QLabel#StatTileValue {
    color: $text;
    font-size: 14px;
    font-weight: 600;
}
QLabel#Badge {
    padding: 2px 9px;
    border-radius: 10px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#Badge[tone="success"] { background: $success_soft; color: $success; }
QLabel#Badge[tone="warning"] { background: $warning_soft; color: $warning; }
QLabel#Badge[tone="danger"] { background: $danger_soft; color: $danger; }
QLabel#Badge[tone="info"] { background: $info_soft; color: $info; }
QLabel#Badge[tone="accent"] { background: $accent_soft; color: $accent_fg; }
QLabel#Badge[tone="neutral"] { background: $surface_alt; color: $text_secondary; }
QFrame#ActivityRow {
    background: transparent;
    border-bottom: 1px solid $border;
}
QFrame#QuickAction {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
}
QFrame#QuickAction:hover {
    background: $hover;
    border-color: $border_strong;
}

/* ================= UI 2.0 v2 简洁现代覆盖层 ================= */
QWidget#Sidebar {
    background: $sidebar;
    border-right: 1px solid $border;
}
QLabel#SidebarSection {
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0.6px;
    color: $text_muted;
    padding: 0 12px;
}
QPushButton[nav="true"] {
    text-align: left;
    padding: 0 12px 0 10px;
    min-height: 36px;
    border: none;
    border-left: 0;
    border-radius: 8px;
    background: transparent;
    color: $text_secondary;
    font-size: 13px;
    font-weight: 500;
}
QPushButton[nav="true"]:hover { background: $hover; color: $text; }
QPushButton[nav="true"]:pressed { background: $selection; }
QPushButton[nav="true"]:checked {
    background: $accent_soft;
    border-left: 0;
    color: $accent_fg;
    font-weight: 600;
}
QPushButton[nav="true"]:focus { border-left: 0; }
QWidget#Sidebar[collapsed="true"] QPushButton[nav="true"]:checked { border-left: 0; }
QFrame#Topbar {
    background: $bg;
    border: none;
    border-bottom: 1px solid $border;
}
QLabel#PageEyebrow { max-height: 0px; font-size: 0px; color: transparent; }
QLabel#PageTitle { font-size: 20px; font-weight: 600; color: $text; }
QLabel#PageSubtitle { font-size: 12px; color: $text_secondary; }
QFrame#Card, QFrame#ToolbarCard, QFrame#SectionCard, QFrame#MetricCard,
QFrame[MetricCard="true"], QFrame#ChartCard {
    border-radius: 11px;
}
QPushButton { min-height: 32px; padding: 0 13px; }
QLabel[MetricValue="true"] { font-size: 22px; }
QLabel#EmptyTitle { font-size: 15px; }

/* 44px 融合标题栏（无边框模式）；原生标题栏回退时该栏作为应用顶栏。 */
QFrame#TitleBar {
    background: $bg_alt;
    border: none;
    border-bottom: 1px solid $border;
}
QLabel#TitleBrandMark {
    background: transparent;
}
QLabel#TitleBrandText {
    font-size: 13px;
    font-weight: 600;
    color: $text;
}
QFrame#GlobalStatusPill {
    background: $surface;
    border: 1px solid $border;
    border-radius: 11px;
}
QFrame#GlobalStatusPill QLabel {
    font-size: 11px;
    color: $text_secondary;
}
QFrame#GlobalStatusPill[state="live"] {
    background: $success_soft;
    border-color: $success;
}
QFrame#GlobalStatusPill[state="live"] QLabel { color: $success; }
QFrame#GlobalStatusPill[state="recording"] {
    background: $danger_soft;
    border-color: $danger;
}
QFrame#GlobalStatusPill[state="recording"] QLabel { color: $danger; }
QPushButton[titleBarButton="true"] {
    background: transparent;
    border: none;
    border-radius: 0;
    min-height: 44px;
    max-height: 44px;
    padding: 0;
    color: $text_secondary;
    font-size: 13px;
}
QPushButton[titleBarButton="true"]:hover { background: $hover; color: $text; }
QPushButton[titleBarButton="close"]:hover { background: #D94A43; color: #FFFFFF; }
QLabel#TitlePrototypeTag {
    font-size: 10px;
    color: $warning;
    background: $warning_soft;
    border: 1px solid $warning;
    border-radius: 8px;
    padding: 2px 7px;
}

/* 直播监控卡片与真实封面 / 头像 */
QFrame#MonitorTile {
    background: $surface;
    border: 1px solid $border;
    border-radius: 11px;
}
QFrame#MonitorTile:hover { border-color: $border_strong; background: $surface_alt; }
QFrame#MonitorCover {
    background: $surface_alt;
    border: 1px solid $border;
    border-radius: 9px;
}
QLabel#MonitorCoverHint {
    font-size: 11px;
    color: $text_muted;
    background: transparent;
}
QLabel#MonitorName {
    font-size: 13px;
    font-weight: 600;
    color: $text;
    background: transparent;
}
QLabel#MonitorMeta {
    font-size: 11px;
    color: $text_muted;
    background: transparent;
}
QFrame#MonitorGroupHeader {
    background: transparent;
    border: none;
}
QLabel#MonitorGroupTitle {
    font-size: 14px;
    font-weight: 600;
    color: $text;
}
QFrame#SidecarFooter {
    background: transparent;
    border-top: 1px solid $border;
}

/* 关于页 */
QFrame#AboutHero {
    background: $surface;
    border: 1px solid $border;
    border-radius: 14px;
}
QLabel#AboutTitle { font-size: 22px; font-weight: 600; color: $text; }
QLabel#AboutVersion { font-size: 12px; color: $text_muted; }
QLabel#AboutLead { font-size: 13px; color: $text_secondary; }

/* 表格与工具条 v2 细节 */
QTableWidget, QTableView {
    gridline-color: transparent;
    border: none;
    background: $surface;
    alternate-background-color: $surface;
    selection-background-color: $selection;
    selection-color: $text;
    outline: 0;
}
QHeaderView::section {
    background: $surface;
    color: $text_muted;
    border: none;
    border-bottom: 1px solid $border;
    padding: 0 10px;
    font-size: 11px;
    font-weight: 600;
}
QTableWidget::item { padding: 0 6px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical {
    background: $border_strong; border-radius: 4px; min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: $text_muted; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal {
    background: $border_strong; border-radius: 4px; min-width: 28px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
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


def _title_bar_apis():
    """显式声明 Win32 原型：64 位下 HWND 必须按指针宽度传递。

    未设置 argtypes 时 ctypes 默认把 Python int 转成 32 位 c_int，HWND 被截断
    或符号扩展后会向 user32/dwmapi 传入无效句柄，可能触发原生访问冲突。
    """
    from ctypes import wintypes

    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
    set_attribute = dwmapi.DwmSetWindowAttribute
    set_attribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    set_attribute.restype = ctypes.c_long
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    set_window_pos = user32.SetWindowPos
    set_window_pos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    set_window_pos.restype = wintypes.BOOL
    return set_attribute, set_window_pos


def apply_title_bar(widget: QWidget, dark: bool) -> None:
    """让 Windows 原生标题栏跟随深浅主题（尽力而为，不影响功能）。"""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return
        set_attribute, set_window_pos = _title_bar_apis()
        value = ctypes.c_int(1 if dark else 0)
        applied = False
        for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE / 旧版
            result = set_attribute(
                hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)
            )
            if result == 0:
                applied = True
                break
        if not applied:
            return
        # 已显示的窗口需触发非客户区重绘，否则标题栏颜色不会立即更新。
        flags = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # FRAMECHANGED
        set_window_pos(hwnd, None, 0, 0, 0, 0, flags)
        # Windows 11 的窗口边框也跟随主题；不支持时忽略返回值。
        border = ctypes.c_int(0x191412 if dark else -1)  # COLORREF (chrome #121419)
        set_attribute(hwnd, 34, ctypes.byref(border), ctypes.sizeof(border))
    except Exception:  # noqa: BLE001 - 标题栏美化失败不应影响窗口
        logger.debug("设置标题栏深色模式失败", exc_info=True)


def app_is_dark() -> bool:
    """根据当前应用调色板判断是否处于深色主题。"""
    app = QApplication.instance()
    if app is None:
        return False
    return app.palette().color(QPalette.ColorRole.Window).lightness() < 128


def _theme_asset(name: str, color: str, size: int) -> str:
    """生成 QSS 所需的着色 PNG（下拉箭头/复选勾），返回正斜杠路径。"""
    from . import icons

    base = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.CacheLocation
    )
    directory = Path(base or tempfile.gettempdir()) / "dlr-ui-v2"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{name}-{color.lstrip('#')}-{size}.png"
        if not target.exists():
            icons.pixmap(name, color, size).save(str(target), "PNG")
        return target.as_posix()
    except OSError:
        logger.debug("生成主题 QSS 资源失败: %s", name, exc_info=True)
        return ""


def _chevron_png(color: str) -> str:
    return _theme_asset("chevron-down", color, 12)


def _check_png(color: str) -> str:
    return _theme_asset("check", color, 12)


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
        values["check"] = _check_png("#FFFFFF")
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
