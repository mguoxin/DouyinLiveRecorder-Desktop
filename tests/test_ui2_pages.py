"""UI 2.0 P2 组件与三态主题行为回归。"""
from dlrecorder.infrastructure.db import Database
from dlrecorder.presentation import theme as theme_module
from dlrecorder.presentation.theme import ThemeManager
from dlrecorder.presentation.v2_pages import MonitorPage, PostProcessPage


def test_theme_three_states_default_dark_lock_manual_and_follow_system(
    qt_app, tmp_path, monkeypatch
) -> None:
    db = Database(tmp_path / "theme.db")
    try:
        manager = ThemeManager(qt_app, db)
        assert manager.mode == "dark"
        assert manager.effective_mode == "dark"

        # 手动模式下 Windows/系统主题变化不得影响生效主题。
        monkeypatch.setattr(theme_module, "detect_system_mode", lambda: "light")
        manager._on_system_scheme_changed()
        assert manager.effective_mode == "dark"

        manager.set_mode("light")
        assert manager.effective_mode == "light"
        assert db.get_setting("appearance.theme", "") == "light"

        manager.set_mode("system")
        assert manager.effective_mode == "light"
        monkeypatch.setattr(theme_module, "detect_system_mode", lambda: "dark")
        manager._on_system_scheme_changed()
        assert manager.effective_mode == "dark"
        assert db.get_setting("appearance.theme", "") == "system"

        # 重新创建 ThemeManager 应恢复持久化的“跟随系统”选择。
        again = ThemeManager(qt_app, db)
        assert again.mode == "system"
    finally:
        db.close()


def test_monitor_page_repeated_refresh_does_not_leave_stale_tiles(qt_app) -> None:
    page = MonitorPage()
    rooms = [
        {"room_id": 1, "display_name": "演示主播 A", "is_live": True, "cover_path": ""},
        {"room_id": 2, "display_name": "演示主播 B", "is_live": False, "cover_path": ""},
    ]
    page.set_rooms(rooms)
    page.set_rooms(rooms)
    # 1 个分组标题 + 2 张卡片，旧卡片必须立即脱离容器而不是残留叠加。
    tiles = [
        page.grid.itemAt(i).widget()
        for i in range(page.grid.count())
        if page.grid.itemAt(i).widget() is not None
        and type(page.grid.itemAt(i).widget()).__name__ == "_MonitorTile"
    ]
    assert len(tiles) == 2
    # deleteLater 尚未处理时也不能有旧卡片残留在容器里。
    remaining = [w for w in page.container.children() if type(w).__name__ == "_MonitorTile"]
    assert len(remaining) == 2
    assert page.grid.count() == 4  # 两个分组标题 + 两张卡片
    assert "1 个正在直播" in page.summary_label.text()


def test_postprocess_page_shows_title_column_and_rows(qt_app) -> None:
    page = PostProcessPage()
    page.set_rows(
        [
            {
                "recording_id": 7,
                "title": "演示主播 A",
                "status_text": "封装完成",
                "tone": "success",
                "container": "mp4",
                "output_path": "/tmp/demo.mp4",
                "error": "",
                "has_job": True,
            }
        ]
    )
    assert page.table.isColumnHidden(0) is False
    assert page.table.item(0, 0).text() == "演示主播 A"
    assert page.table.item(0, 1).text() == "封装完成"
    assert page.stack.currentWidget() is page.table