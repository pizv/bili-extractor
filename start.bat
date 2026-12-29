@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 B站音视频下载链接提取器...
start "" "http://127.0.0.1:8787"
python server.py
pause
