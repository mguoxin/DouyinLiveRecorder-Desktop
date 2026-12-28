"""v1.1.0 UI/UX 改造专项回归：设计令牌、品牌图标、页面与交互。"""
from __future__ import annotations

import struct
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QHeaderView

from dlrecorder.application.settings_service import SettingsService
from dlrecorder.douyin.entry_resolver import (
    STATUS_ERROR,
    STATUS_OK,
    EntryCandidate,
    EntryKind,
    EntryResult,
)
from dlrecorder.infrastructure.config import AppConfig
from dlrecorder.infrastructure.db import Database
from dlrecorder.presentation import icons
from dlrecorder.presentation.components import StatusBadge
from dlrecorder.presentation.overview_page import OverviewPage
from dlrecorder.presentation.pages import HistoryPage, RoomsPage, SettingsPage
from dlrecorder.presentation.theme import DARK, LAYOUT, LIGHT, RADIUS, SHADOW, SPACE
from dlrecorder.presentation.widgets import AddRoomDialog, RoomListWidget, SettingsPanel

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "assets" / "brand"
PNG_SIZES = (1024, 512, 256, 128, 64, 48, 40, 32, 24, 20, 16)
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def _pump_until(predicate, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    QApplication.processEvents()
    return bool(predicate())


def _alpha_at(image: QImage, logical_x: float, logical_y: float) -> int:
    """按 512 逻辑坐标读取缩放后图标像素的 Alpha。"""
    x = min(image.width() - 1, max(0, int(logical_x / 512 * image.width())))
    y = min(image.height() - 1, max(0, int(logical_y / 512 * image.height())))
    return image.pixelColor(x, y).alpha()


# ---------------------------------------------------------------------------
# 设计系统与品牌图标
# ---------------------------------------------------------------------------
def test_design_system_tokens_are_blue_fluent_scales():
    assert LAYOUT.SIDEBAR_WIDTH == 212
    # v1.2.1 移除重复的 44px 内嵌顶部横幅，原生标题栏下不再保留顶栏占位。
    assert not hasattr(LAYOUT, "TOPBAR_HEIGHT")
    assert LAYOUT.CONTROL_HEIGHT == 32
    assert SPACE.SM < SPACE.MD < SPACE.LG < SPACE.XL
    assert RADIUS.SM < RADIUS.MD < RADIUS.LG < RADIUS.PILL
    assert SHADOW.CARD_BLUR > 0 and SHADOW.DIALOG_BLUR > SHADOW.CARD_BLUR
    # UI 2.0 v2 强调色保持蓝色语义，深色/浅色均不再使用旧紫色。
    assert DARK.accent.lower() == "#3b7bef"
    assert LIGHT.accent.lower() == "#2f6fe4"
    assert DARK.bg.lower() == "#0f1115"
    assert LIGHT.bg.lower() == "#f4f5f7"
    assert LIGHT.surface.lower() == "#ffffff"
    for token in (DARK, LIGHT):
        assert token.success and token.warning and token.danger and token.info
        assert token.accent_soft and token.border and token.text_muted


def test_brand_svg_and_png_assets_are_truly_transparent(qt_app):
    svg = (BRAND / "app-icon.svg").read_text(encoding="utf-8")
    assert "viewBox=\"0 0 512 512\"" in svg
    assert "<rect" not in svg  # 不使用完整方形底板
    assert 'fill="none"' in svg

    for size in PNG_SIZES:
        path = BRAND / "png" / f"app-icon-{size}.png"
        assert path.is_file(), path
        image = QImage(str(path))
        assert not image.isNull()
        assert image.width() == size and image.height() == size
        assert image.hasAlphaChannel()
        # 图案四角及外围必须真实透明，不能是白色或纯色伪装。
        for corner in ((0, 0), (511, 0), (0, 511), (511, 511), (10, 256)):
            assert _alpha_at(image, *corner) == 0, (size, corner)
        # 内部孔洞真实镂空（16px 下允许抗锯齿半透明），环体与播放核心不透明。
        if size >= 32:
            assert _alpha_at(image, 200, 256) == 0, size
        else:
            assert _alpha_at(image, 200, 256) < 200, size
        assert _alpha_at(image, 136, 256) > 0, size
        assert _alpha_at(image, 242, 256) > 0, size
        transparent = sum(
            1 for y in range(image.height()) for x in range(image.width())
            if image.pixelColor(x, y).alpha() == 0
        )
        ratio = transparent / (image.width() * image.height())
        assert ratio > 0.35, (size, ratio)


def test_brand_ico_has_independent_frames_and_matches_runtime_icon(qt_app):
    ico = BRAND / "app-icon.ico"
    raw = ico.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", raw, 0)
    assert (reserved, kind) == (0, 1)
    assert count == len(ICO_SIZES)
    frames: dict[int, bytes] = {}
    for index in range(count):
        width, height, _colors, _res, _planes, _bpp, size, offset = struct.unpack_from(
            "<BBBBHHII", raw, 6 + index * 16
        )
        width = width or 256
        height = height or 256
        assert width == height
        frames[width] = raw[offset:offset + size]
    assert set(frames) == set(ICO_SIZES)
    for size, data in frames.items():
        assert data.startswith(b"\x89PNG\r\n\x1a\n"), size
        image = QImage.fromData(data, "PNG")
        assert not image.isNull() and image.width() == size
        assert image.hasAlphaChannel()
        assert _alpha_at(image, 0, 0) == 0
        assert _alpha_at(image, 242, 256) > 0
        if size >= 32:
            assert _alpha_at(image, 200, 256) == 0, size
        else:
            assert _alpha_at(image, 200, 256) < 200, size
    # 打包资产与源资产保持一致。
    packaged = ROOT / "build" / "assets" / "app.ico"
    assert packaged.is_file() and packaged.read_bytes() == raw
    assert (ROOT / "build" / "assets" / "app.svg").read_text(
        encoding="utf-8"
    ) == (BRAND / "app-icon.svg").read_text(encoding="utf-8")

    # 运行时窗口/任务栏图标来自同一透明源，并在 16px 下仍非空。
    app_icon = icons.app_icon()
    assert not app_icon.isNull()
    for size in (16, 24, 32, 48, 64, 256):
        pixmap = icons.logo_pixmap(size)
        assert not pixmap.isNull()
        ratio = pixmap.devicePixelRatio() or 1.0
        assert round(pixmap.width() / ratio) == size
        image = pixmap.toImage()
        assert image.hasAlphaChannel()
        assert image.pixelColor(0, 0).alpha() == 0
        assert _alpha_at(image, 242, 256) > 0
    tiny = icons.logo_pixmap(16).toImage()
    opaque = sum(
        1 for y in range(tiny.height()) for x in range(tiny.width())
        if tiny.pixelColor(x, y).alpha() > 0
    )
    assert opaque >= 20
    assert tiny.pixelColor(0, 0).alpha() == 0


# ---------------------------------------------------------------------------
# 总览：健康徽标、异常提醒与磁盘空间
# ---------------------------------------------------------------------------
def test_overview_reports_disk_and_recording_health(qt_app):
    page = OverviewPage()
    try:
        env = {
            "version": "v1.1.0 · Windows 桌面版",
            "monitor_interval": "120 秒",
            "ffmpeg": "ffmpeg.exe",
            "recordings_dir": "C:/recordings",
            "data_dir": "C:/data",
            "schema_version": "v5",
            "disk_text": "可用 0.5 GB / 100 GB（剩余 0.5%）",
            "disk_summary": "剩余 0.5%",
            "disk_warning": True,
        }
        page.set_summary(
            4,
            4,
            2,
            1,
            auto_record=True,
            recording_errors=1,
            postprocess_failed=1,
        )
        page.set_environment(env)
        assert page.health_badge.isHidden() is False
        assert "3 项需关注" in page.health_badge.text()
        assert page.alert_banner.isHidden() is False
        alert = page.alert_label.text()
        assert "磁盘剩余空间偏低" in alert
        assert "录制任务异常" in alert
        assert "封装失败" in alert
        assert "原始录制文件不会被自动删除" in alert
        labels = [label.text() for label in page.system_card.findChildren(type(page.status_title))]
        assert "磁盘空间" in labels
        assert any("可用 0.5 GB" in text for text in labels)

        page.set_summary(4, 4, 0, 0, auto_record=True)
        env_ok = dict(env, disk_warning=False, disk_text="可用 80 GB / 100 GB")
        page.set_environment(env_ok)
        assert "运行正常" in page.health_badge.text()
        assert page.alert_banner.isHidden() is True
    finally:
        page.deleteLater()


# ---------------------------------------------------------------------------
# 主播管理：自动策略入口、录制来源区分与长昵称
# ---------------------------------------------------------------------------
def test_rooms_page_policy_menu_and_recording_source(qt_app):
    page = RoomsPage()
    try:
        page.room_list.add_room(1, "rid-1", "主播一", auto_monitor=True, auto_record=True)
        page.room_list.add_room(2, "rid-2", "主播二", auto_monitor=False, auto_record=False)
        page.room_list.selectRow(0)
        QApplication.processEvents()
        page.set_action_state(True, True, False)
        assert page.btn_policy.isEnabled() is True
        assert page.action_toggle_auto_monitor.text() == "暂停自动监控"
        assert page.action_toggle_auto_record.text() == "关闭该主播自动录制"

        monitor_events: list[int] = []
        record_events: list[int] = []
        page.room_auto_monitor_toggle_requested.connect(monitor_events.append)
        page.room_auto_record_toggle_requested.connect(record_events.append)
        page.action_toggle_auto_monitor.trigger()
        page.action_toggle_auto_record.trigger()
        assert monitor_events == [1]
        assert record_events == [1]

        page.room_list.set_auto_monitor(1, False)
        page.room_list.set_auto_record(1, False)
        page._sync_policy_menu()
        assert page.action_toggle_auto_monitor.text() == "恢复自动监控"
        assert page.action_toggle_auto_record.text() == "开启该主播自动录制"

        # 自动 / 手动录制来源可区分，重连时保留来源，回到空闲时清除。
        room_list: RoomListWidget = page.room_list
        room_list.set_recording(1, True, source="manual")
        assert room_list.recording_source(1) == "manual"
        assert room_list.item(room_list._room_rows[1], 6).text() == "是"
        room_list.set_recording_state(1, "reconnecting", attempt=1, max_attempts=5)
        assert room_list.recording_source(1) == "manual"
        room_list.set_recording_state(1, "idle")
        assert room_list.recording_source(1) == ""
        room_list.set_recording(1, True, source="auto")
        assert room_list.recording_source(1) == "auto"
        room_list.set_recording(1, False)
        assert room_list.recording_source(1) == ""

        # 超长昵称与缺失头像不破坏列布局。
        room_list.add_room(
            3,
            "rid-3",
            "很长很长的昵称_" * 6,
            nickname="",
            auto_monitor=True,
            auto_record=True,
        )
        page.show()
        QApplication.processEvents()
        assert room_list.columnCount() == 9
        assert (
            room_list.horizontalHeader().sectionResizeMode(2)
            == QHeaderView.ResizeMode.Stretch
        )
        assert room_list.rowCount() == 3
        row = room_list._room_rows[3]
        assert "很长很长" in room_list.item(row, 2).text()
        assert room_list.item(row, 2).toolTip() != ""
    finally:
        page.close()
        page.deleteLater()


# ---------------------------------------------------------------------------
# 录制历史：9 列信息、文件定位与失败原因
# ---------------------------------------------------------------------------
def test_history_page_shows_files_actions_and_failure_reason(tmp_path, qt_app):
    from dlrecorder.infrastructure.db import Database

    db = Database(tmp_path / "history.db")
    source = tmp_path / "recordings" / "source.ts"
    output = tmp_path / "recordings" / "output.mp4"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"source-data")
    output.write_bytes(b"output-data")
    try:
        room_id = db.add_room("rid-history", "历史主播", "history")
        rid_ok = db.start_recording(room_id, str(source))
        db.finish_recording(rid_ok, "completed", 1234)
        db._get_conn().execute(
            "UPDATE recordings SET started_at=?, ended_at=? WHERE id=?",
            ("2026-12-18T10:00:00Z", "2026-12-18T10:02:05Z", rid_ok),
        )
        db._get_conn().commit()
        job = db.create_postprocess_job(rid_ok, str(source), trigger="auto")
        db.update_postprocess_job(
            job, "completed", output_path=str(output), container="mp4"
        )

        rid_failed = db.start_recording(room_id, str(source))
        db.finish_recording(rid_failed, "completed", 4321)
        db._get_conn().execute(
            "UPDATE recordings SET started_at=?, ended_at=? WHERE id=?",
            ("2026-12-18T11:00:00Z", "2026-12-18T11:00:30Z", rid_failed),
        )
        db._get_conn().commit()
        job2 = db.create_postprocess_job(rid_failed, str(source), trigger="auto")
        db.update_postprocess_job(
            job2,
            "failed",
            error="Invalid data found when processing input",
            exit_code=1,
            container="mp4",
        )

        rows = db.attach_postprocess_to_recordings(db.list_recordings(limit=20))
        page = HistoryPage()
        try:
            page.set_records(rows)
            assert page.table.columnCount() == 9
            row_ok = next(index for index, row in enumerate(rows) if row["id"] == rid_ok)
            row_failed = next(index for index, row in enumerate(rows) if row["id"] == rid_failed)
            assert page.table.item(row_ok, 4).text() == "2 分 05 秒"
            assert page.table.item(row_ok, 7).text() == "source.ts"
            assert page.table.item(row_ok, 8).text() == "封装完成"
            assert page.table.item(row_failed, 8).text() == "录制已完成，格式封装失败"

            opened: list[str] = []
            folders: list[str] = []
            page.open_file_requested.connect(opened.append)
            page.open_folder_requested.connect(folders.append)

            page.table.selectRow(row_ok)
            page._update_post_actions()
            assert page.btn_open_source.isEnabled() is True
            assert page.btn_open_output.isEnabled() is True
            assert page.btn_open_folder.isEnabled() is True
            assert page.btn_retry.isEnabled() is False
            assert page.selection_info.isHidden() is False
            info = page.selection_info.text()
            assert "原始文件" in info and "source.ts" in info
            assert "封装文件" in info and "output.mp4" in info
            page.btn_open_output.click()
            page.btn_open_folder.click()
            page.btn_open_source.click()
            assert opened[0] == str(output) and opened[1] == str(source)
            assert folders[-1] == str(output)

            page.table.selectRow(row_failed)
            page._update_post_actions()
            assert page.btn_open_output.isEnabled() is False
            assert page.btn_retry.isEnabled() is True
            assert "失败原因" in page.selection_info.text()
            assert "Invalid data found" in page.selection_info.text()

            # 关键列宽度足够显示时间/时长/大小，末尾列自动填充避免被裁切。
            assert page.table.columnWidth(2) >= 120
            assert page.table.columnWidth(4) >= 82
            assert page.table.columnWidth(6) >= 82
            assert page.table.horizontalHeader().stretchLastSection() is True
        finally:
            page.deleteLater()
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 添加主播：自动识别、Enter 提交与重复保护
# ---------------------------------------------------------------------------
def _result_for(web_rid: str, name: str = "新主播") -> EntryResult:
    candidate = EntryCandidate(
        kind=EntryKind.LIVE_PAGE,
        web_rid=web_rid,
        sec_uid=f"sec-{web_rid}",
        unique_id=f"uid-{web_rid}",
        nickname=name,
        live_status=4,
        verified=True,
    )
    return EntryResult(
        kind=EntryKind.LIVE_PAGE,
        status=STATUS_OK,
        candidates=[candidate],
        raw_input=f"https://live.douyin.com/{web_rid}",
        urls=(f"https://live.douyin.com/{web_rid}",),
    )


def test_add_room_dialog_auto_resolves_link_and_enter_adds(qt_app):
    calls: list[str] = []

    def resolver(text: str) -> EntryResult:
        calls.append(text)
        return _result_for("123456", "自动识别主播")

    dialog = AddRoomDialog(resolver=resolver)
    try:
        dialog.show()
        dialog.web_rid_edit.setText("https://live.douyin.com/123456")
        assert _pump_until(lambda: dialog._result is not None and not dialog._running)
        assert len(calls) == 1
        assert dialog.name_edit.text() == "自动识别主播"
        assert dialog.ok_button.isEnabled() is True
        assert dialog.ok_button.text() == "添加并监控"
        dialog.web_rid_edit.returnPressed.emit()
        assert dialog.result() == QDialog.DialogCode.Accepted
        assert dialog.selected_candidate is not None
        assert dialog.selected_candidate.web_rid == "123456"
    finally:
        dialog.deleteLater()


def test_add_room_dialog_blocks_duplicate_with_reason(qt_app):
    calls: list[str] = []

    def resolver(text: str) -> EntryResult:
        calls.append(text)
        return _result_for("999888", "已存在主播")

    dialog = AddRoomDialog(
        resolver=resolver,
        existing_checker=lambda rid, sec: (
            f"已存在相同主播“已存在主播”（房间 ID {rid}）" if rid == "999888" else ""
        ),
    )
    try:
        dialog.show()
        dialog.web_rid_edit.setText("https://live.douyin.com/999888")
        assert _pump_until(lambda: dialog._result is not None and not dialog._running)
        assert dialog.ok_button.isEnabled() is False
        assert "已在监控列表" in dialog.ok_button.text()
        assert "已存在相同主播" in dialog.result_hint.text()
        dialog.web_rid_edit.returnPressed.emit()
        assert dialog.result() != QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()


def test_add_room_dialog_plain_uid_waits_for_manual_or_enter_resolve(qt_app):
    calls: list[str] = []

    def resolver(text: str) -> EntryResult:
        calls.append(text)
        return _result_for("654321", "手动识别主播")

    dialog = AddRoomDialog(resolver=resolver)
    try:
        dialog.show()
        dialog.web_rid_edit.setText("654321")
        QApplication.processEvents()
        time.sleep(0.65)
        QApplication.processEvents()
        assert calls == []  # 纯数字不自动触发，避免误识别
        dialog.web_rid_edit.returnPressed.emit()
        assert _pump_until(lambda: dialog._result is not None and not dialog._running)
        assert calls == ["654321"]
        assert dialog.ok_button.text() == "添加并监控"
        dialog.web_rid_edit.returnPressed.emit()
        assert dialog.result() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()


def test_add_room_dialog_surfaces_resolve_failure_reason(qt_app):
    dialog = AddRoomDialog(
        resolver=lambda text: EntryResult(
            kind=EntryKind.UNKNOWN,
            status=STATUS_ERROR,
            raw_input=text,
            errors=("链接已失效或直播间不存在，请检查后重试",),
        )
    )
    try:
        dialog.show()
        dialog.web_rid_edit.setText("https://live.douyin.com/000000")
        assert _pump_until(lambda: dialog._result is not None and not dialog._running)
        assert dialog.error_label.isHidden() is False
        assert "失效" in dialog.error_label.text()
        assert dialog.ok_button.isEnabled() is True
        assert dialog.ok_button.text() == "重新识别"
    finally:
        dialog.deleteLater()


# ---------------------------------------------------------------------------
# 设置：层级分组与版本信息
# ---------------------------------------------------------------------------
def test_settings_sections_and_version_info(tmp_path, qt_app):
    db = Database(tmp_path / "settings.db")
    try:
        config = AppConfig.from_base_dir(tmp_path, source="测试目录")
        service = SettingsService(db, config)
        panel = SettingsPanel(service, service.load())
        try:
            assert panel.version_label.text().startswith("v")
            assert "Windows 桌面版" in panel.version_label.text()
            sub_titles = {
                label.text()
                for label in panel.findChildren(type(panel.version_label))
                if label.property("SubSectionTitle") is True
            }
            assert "FFmpeg 与录制质量" in sub_titles
            assert "监控行为" in sub_titles
            assert "录制后处理与文件安全" in sub_titles
            assert panel.chk_auto_monitor_default.isChecked() is True
            assert panel.chk_postprocess_enabled.isChecked() is True
            assert panel.chk_keep_source.isChecked() is True
        finally:
            panel.deleteLater()
    finally:
        db.close()

    labels = [label for _key, label, _icon in SettingsPage.SECTION_SPECS]
    assert "录制与监控" in labels
    assert "存储与归档" in labels
    assert "运行环境与版本" in labels
    assert "诊断与数据安全" in labels
    assert labels.index("录制与监控") < labels.index("运行环境与版本")
    assert labels.index("运行环境与版本") < labels.index("诊断与数据安全")
    keys = [key for key, _label, _icon in SettingsPage.SECTION_SPECS]
    assert len(keys) == len(set(keys))


# ---------------------------------------------------------------------------
# 空状态：高 DPI 换行说明文字不得被操作按钮遮挡（L-03 回归）
# ---------------------------------------------------------------------------
def test_empty_state_wrapped_text_not_clipped_by_action_button(qt_app):
    """大字号导致说明文字折行时，说明标签必须完整位于主按钮上方。"""
    from dlrecorder.presentation.widgets import EmptyState

    state = EmptyState(
        "当前没有录制任务",
        "在主播管理页开始录制后，这里会显示实时写入状态、速度与文件。" * 3,
        action_text="前往主播管理",
        action_icon="rooms",
        icon_name="record",
    )
    # 不依赖 setFont：完整套件运行时 QApplication 样式表会覆盖控件字体；
    # 用足够长的文案保证在 460px 内必然折成多行（与 DPI 无关）。
    state.resize(1000, 620)
    state.show()
    qt_app.processEvents()
    try:
        label = state.text_label
        button = state.action_button
        metrics = label.fontMetrics()
        needed = metrics.boundingRect(
            0, 0, label.width(), 0, int(Qt.TextFlag.TextWordWrap), label.text()
        ).height()
        assert needed > metrics.lineSpacing() * 1.5, "前置条件：文字必须折成多行"
        assert label.height() >= needed
        label_bottom = label.mapTo(state, label.rect().bottomLeft()).y()
        button_top = button.mapTo(state, button.rect().topLeft()).y()
        assert label_bottom < button_top, "说明文字被下方按钮遮挡/重叠"
    finally:
        state.close()
        state.deleteLater()
