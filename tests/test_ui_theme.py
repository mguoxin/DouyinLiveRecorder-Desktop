"""UI 视觉规范回归：锁定已批准的 UI 2.0 v2 简洁现代设计令牌。"""
from dlrecorder.presentation.theme import (
    DARK,
    DEFAULT_MODE,
    LIGHT,
    MODE_DARK,
    THEME_MODES,
)


def test_dark_tokens_match_approved_v2_scheme() -> None:
    assert DARK.bg == "#0F1115"
    assert DARK.surface == "#171A20"
    assert DARK.surface_alt == "#1C2028"
    assert DARK.elevated == "#1C2028"
    assert DARK.accent == "#3B7BEF"
    assert DARK.accent_fg == "#8AB4FF"
    assert DARK.text == "#EDF0F4"
    assert DARK.text_secondary == "#A6AEBB"
    assert DARK.border == "#262B34"
    assert DARK.success == "#3BA55D"
    assert DARK.danger == "#D94A43"
    assert DARK.warning == "#D29922"


def test_default_theme_is_dark_and_light_keeps_brand_accent() -> None:
    assert DEFAULT_MODE == MODE_DARK
    assert THEME_MODES == ("system", "light", "dark")
    # 浅色主题与深色共享蓝色强调色语义，采用浅灰底 + 纯白面板。
    assert LIGHT.accent == "#2F6FE4"
    assert LIGHT.bg == "#F4F5F7"
    assert LIGHT.surface == "#FFFFFF"


def test_v2_theme_tokens_have_contrast_and_semantic_separation() -> None:
    for token in (DARK, LIGHT):
        assert token.text != token.text_secondary != token.text_muted
        assert token.accent not in (token.success, token.warning, token.danger)
        assert token.surface != token.surface_alt
        assert token.border != token.border_strong
        assert token.accent_soft != token.surface
    assert LIGHT.bg.lstrip("#")[:2] > DARK.bg.lstrip("#")[:2]  # 亮度更高
    assert LIGHT.text != DARK.text
