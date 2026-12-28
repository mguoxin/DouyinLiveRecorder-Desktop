# 品牌与展示资源

本目录存放项目的原创标识与 README 展示资源，统一采用 D-Loop（字母 D 与播放楔形组合的环形信号）视觉语言。

| 文件 | 用途 |
| --- | --- |
| `app-icon.svg` | 图标矢量源文件（透明背景、D-Loop 标识，项目原创） |
| `app-icon.ico` | Windows 应用/EXE 图标（多尺寸帧） |
| `png/app-icon-*.png` | 16–1024 透明 PNG 图标 |
| `icon-preview.png` | 浅色/深色背景与多尺寸预览 |
| `readme-banner-light.png` | README 首屏横幅（浅色背景，1280×280） |
| `readme-banner-dark.png` | README 首屏横幅（深色背景，1280×280） |
| `icon-on-light.png` | 图标浅色卡片预览（320×320） |
| `icon-on-dark.png` | 图标深色卡片预览（320×320） |

重新生成：

```powershell
.venv\Scripts\python.exe tools\export_brand_icon.py
.venv\Scripts\python.exe tools\render_readme_brand.py
```

说明：

- 标识为项目原创的抽象图形，不使用抖音官方 Logo，也不暗示与抖音官方存在关联或授权。
- `app-icon.ico` / 打包用图标保持与 v1.2.1 发布包一致；README 横幅（版本胶囊读取 `VERSION.txt` 自动生成）与背景预览仅用于仓库展示，不改变程序图标或发布包内容。