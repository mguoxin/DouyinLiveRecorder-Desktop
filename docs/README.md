# 项目文档索引

## 面向用户

- [安装指南](user/INSTALL.md)：下载、校验、首次启动、升级与卸载
- [使用指南](user/USAGE.md)：添加主播、监控/录制、自动封装、历史与主题
- [配置指南](user/CONFIGURATION.md)：设置项、录制目录、Cookie、自动归档
- [常见问题](user/FAQ.md)
- [故障排查](user/TROUBLESHOOTING.md)
- [数据与备份恢复](user/DATA_AND_BACKUP.md)

## 开发与发布

- [架构说明](dev/ARCHITECTURE.md)
- [开发环境与依赖](dev/DEVELOPMENT.md)
- [构建、发布与回滚](dev/BUILD_AND_RELEASE.md)
- [测试指南](dev/TESTING.md)
- [录制引擎集成](dev/RECORDING_ENGINE.md)
- [FFmpeg 生命周期管理](dev/FFMPEG_LIFECYCLE.md)
- [数据库结构](dev/DATABASE.md)

仓库协作与安全：[CONTRIBUTING.md](../CONTRIBUTING.md) · [SECURITY.md](../SECURITY.md)。

## v1.2.1 发布资料

- [发布说明](releases/v1.2.1/V1.2.1-RELEASE-NOTES.md)
- [已知问题与封面验证说明](releases/v1.2.1/KNOWN-ISSUES.md)
- [校验文件](releases/v1.2.1/SHA256SUMS.txt) · [源码提交记录](releases/v1.2.1/SOURCE-COMMIT.txt)
- 界面截图：`docs/screenshots/release-1.2.1/`（8 张，均由 v1.2.1 正式版生产 EXE 在隔离公共演示数据下实际运行窗口采集；演示房间处于暂停监控状态，不包含真实在线直播、录制的真实主播或伪造的录制/封装记录）

| 文件 | 页面 / 主题 |
| --- | --- |
| `01-overview-light.png` | 总览 · 浅色 |
| `02-overview-dark.png` | 总览 · 深色 |
| `03-rooms-light.png` | 主播管理 · 浅色 |
| `04-monitor-dark.png` | 直播监控 · 深色 |
| `05-record-tasks-light.png` | 录制任务 · 浅色 |
| `06-history-light.png` | 录制历史 · 浅色 |
| `07-postprocess-light.png` | 自动封装 · 浅色 |
| `08-settings-light.png` | 设置 · 浅色 |

## 历史与审计档案

以下内容保留作为历史记录，不作为当前版本状态或功能说明的依据：

- [项目状态记录](PROJECT_STATUS.md)
- [v1.2.0 发布说明](releases/v1.2.0/V1.2.0-RELEASE-NOTES.md) 与 [v1.2.0 已知问题](releases/v1.2.0/KNOWN-ISSUES.md)（历史版本，Tag/Release 资产保持不变）
- [v1.1.0 发布说明](releases/v1.1.0/V1.1.0-RELEASE-NOTES.md)
- `docs/design/UI2_P2_ACCEPTANCE_REPORT.md`（v1.2.0-rc.1 候选验收）
- `docs/audit/`、`docs/FOLLOW_UP_ISSUES.md` 以及 `docs/` 根目录下的 0.x / 1.0 / 1.1 阶段验收与发布报告