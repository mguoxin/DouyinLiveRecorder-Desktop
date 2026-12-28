"""v1.2.1 顶部横幅移除与简洁页头回归。"""
from PySide6.QtWidgets import QFrame, QLabel

from dlrecorder.presentation.components import PageHeader
from dlrecorder.presentation.pages import Sidebar


def test_sidebar_status_pill_is_integrated_and_version_label_removed(qt_app) -> None:
    sidebar = Sidebar()
    pill = sidebar.findChild(QFrame, "GlobalStatusPill")
    assert pill is sidebar.global_status_pill
    assert sidebar.status_label.parent() is pill
    assert "正在载入" in sidebar.status_label.text()
    assert not hasattr(sidebar, "version_label")
    assert sidebar.findChild(QLabel, "SidebarVersion") is None
    assert sidebar.tray_card.isHidden()
    sidebar.set_collapsed(True, animate=False)
    assert sidebar.global_status_pill.isHidden()
    sidebar.set_collapsed(False, animate=False)
    assert not sidebar.global_status_pill.isHidden()


def test_page_header_has_no_decorative_eyebrow(qt_app) -> None:
    header = PageHeader("总览", "监控状态、录制任务与最近结果。", eyebrow="Overview")
    assert header.title_label.text() == "总览"
    assert header.subtitle_label.text() == "监控状态、录制任务与最近结果。"
    assert header.findChild(QLabel, "PageEyebrow") is None
