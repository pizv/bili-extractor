# B站音视频下载链接提取器 (Bilibili Media Extractor)

一个轻量的本地网页工具，输入 BV 号、av 号、完整 B 站视频链接或 `b23.tv` 短链，即可提取音画合一 MP4、纯音频流与 DASH 高清视频轨的下载链接，并支持通过本地代理直接下载（自动处理跨域与 Referer 防盗链）。

## 页面效果图

![页面效果图](docs/preview.png)

## 特性

- **零外部依赖**：后端仅使用 Python 3 标准库（`http.server` + `urllib`），无需 `pip install`。
- **多格式输入**：支持 BV 号、av 号、`bilibili.com` 链接、`b23.tv` 短链、含分 P 参数的链接及 App 分享文案。
- **完整流提取**：
  - **音画合一 MP4（一键无损自动合并）**：自动将 4K / 1080P / 720P / 480P / 360P DASH 视频轨与高音质音频轨在本地通过 FFmpeg 无损封装为单文件 MP4 直接下载，同时保留官方原生 MP4 直链
  - 纯音频流（`.m4a` / Hi-Res `.flac` / 杜比全景声）
  - DASH 高清视频轨（支持多编码 AVC / HEVC / AV1）
- **一键工具**：支持本地代理直接下载、一键合并下载、复制直链、复制带 `Referer` 的 `curl` 命令及最高画质 `ffmpeg` 音视频合并命令。
- **可选高画质**：在页面「高级选项」中填入 `SESSDATA` Cookie 可解锁 1080P+ / 4K 画质。

> 如需使用「一键合并下载」功能，请确保本机已安装 `ffmpeg`（或执行 `pip install imageio-ffmpeg` 自动内置）。

## 快速开始

### Windows
直接双击 `start.bat`，会自动启动本地服务并打开浏览器访问 `http://127.0.0.1:8787`。

### 命令行
```bash
python server.py
```
然后在浏览器打开 `http://127.0.0.1:8787`。
