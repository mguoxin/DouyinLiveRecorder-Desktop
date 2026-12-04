"""UI 视觉规范回归：锁定方案 A 深色科技风设计令牌。"""
from dlrecorder.presentation.theme import (
    DARK,
    DEFAULT_MODE,
    LIGHT,
    MODE_DARK,
    THEME_MODES,
)


def test_dark_tokens_match_approved_scheme_a() -> None:
    assert DARK.bg == "#101827"
    assert DARK.surface == "#151F30"
    assert DARK.surface_alt == "#1B2638"
    assert DARK.elevated == "#243249"
    assert DARK.accent == "#8065E8"
    assert DARK.accent_fg == "#A78BFA"
    assert DARK.text == "#F1F5F9"
    assert DARK.text_secondary == "#A8B6CA"
    assert DARK.border == "#2C3A4F"
    assert DARK.success == "#3DDC97"
    assert DARK.danger == "#F87171"
    assert DARK.warning == "#F0B429"


def test_default_theme_is_dark_and_light_keeps_brand_accent() -> None:
    assert DEFAULT_MODE == MODE_DARK
    assert THEME_MODES == ("system", "light", "dark")
    # 浅色主题必须是同一紫色品牌的浅色适配，而不是另一套品牌色。
    assert LIGHT.accent == "#6C4FD8"
    assert LIGHT.bg.lstrip("#")[:2] > DARK.bg.lstrip("#")[:2]  # 亮度更高
    assert LIGHT.text != DARK.text
