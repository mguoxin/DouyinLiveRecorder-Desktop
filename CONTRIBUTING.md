# 参与贡献

感谢你愿意改进 DouyinLiveRecorder-Desktop！

## 开始之前

1. 阅读 [README.md](README.md)、[架构说明](docs/dev/ARCHITECTURE.md) 与 [开发环境](docs/dev/DEVELOPMENT.md)。
2. 搜索已有 Issue / PR，避免重复。
3. 安全问题请按 [SECURITY.md](SECURITY.md) 私下报告，不要公开粘贴敏感信息。

## 开发流程

1. 从 `develop/v1.2`（或维护者指定的开发分支）创建特性/修复分支，保持提交聚焦、可回滚。
2. 同步修改版本元数据与文档（如涉及用户可见行为，更新 `CHANGELOG.md` 与相关文档）。
3. 运行定向测试与全量测试（见 [测试指南](docs/dev/TESTING.md)）；不通过删减/放宽业务断言让测试变绿。
4. 提交 PR 时填写模板，说明变更、验证证据、已知限制与回滚方式。

## 代码与数据安全约束

- 不提交 `.venv/`、`data/`、`dist/`、`release/`、`tools/ffmpeg/bin/*.exe|dll`、Cookie、日志、真实用户数据库、测试录制文件或本机私人路径。
- 不把未验证功能、模拟封面或演示数据描述为真实功能/真实直播验证结果；真实在线封面端到端当前为 `BLOCKED`，若未实际验证请继续标明。
- 不修改或删除历史发布物、候选包、审计证据、既有 Git 标签；不重写公共历史、不使用强制推送。
- 不更改项目 MIT 许可证或第三方组件（FFmpeg/Qt 等）的授权范围；涉及打包内容变更时保留全部许可与第三方声明。
- 数据库 Schema 变更必须评估备份、迁移、回滚与兼容性；优先选择低风险方案（如需要可先用侧车文件实现）。

## 本地检查清单

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
```

提交前确认 `git diff --check` 无空白错误，并且 `git status` 中没有误加入的临时文件或个人数据。