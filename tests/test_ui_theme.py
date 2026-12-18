"""UI 视觉规范回归：锁定方案 A 深色科技风设计令牌。"""
from dlrecorder.presentation.theme import (
    DARK,
    DEFAULT_MODE,
    LIGHT,
    MODE_DARK,
    THEME_MODES,
)


def test_dark_tokens_match_approved_blue_fluent_scheme() -> None:
    assert DARK.bg == "#0F141B"
    assert DARK.surface == "#151C26"
    assert DARK.surface_alt == "#1B2431"
    assert DARK.elevated == "#202B3A"
    assert DARK.accent == "#3B82F6"
    assert DARK.accent_fg == "#93C5FD"
    assert DARK.text == "#EDF2F7"
    assert DARK.text_secondary == "#A8B5C7"
    assert DARK.border == "#263241"
    assert DARK.success == "#4ADE80"
    assert DARK.danger == "#F87171"
    assert DARK.warning == "#FBBF24"


def test_default_theme_is_dark_and_light_keeps_brand_accent() -> None:
    assert DEFAULT_MODE == MODE_DARK
    assert THEME_MODES == ("system", "light", "dark")
    # 浅色主题必须是同一蓝色品牌的清爽中性适配，而不是另一套品牌色。
    assert LIGHT.accent == "#2563EB"
    assert LIGHT.bg == "#F5F7FA"
    assert LIGHT.bg.lstrip("#")[:2] > DARK.bg.lstrip("#")[:2]  # 亮度更高
    assert LIGHT.text != DARK.text
