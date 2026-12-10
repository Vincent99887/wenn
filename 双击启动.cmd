@echo off
chcp 936 >nul
title Wenn健康助手
cd /d "%~dp0"

set PORT=8765

if not exist "python\python.exe" (
  echo.
  echo [文件缺失] 没有找到 python\python.exe
  echo 这个文件夹被移动或解压不完整，请重新解压完整压缩包。
  echo.
  pause
  exit /b 1
)

echo ============================================
echo    Wenn健康助手 正在启动
echo.
echo    浏览器会自动打开： http://127.0.0.1:8765
echo    如果没自动打开，把上面地址复制到浏览器
echo.
echo    关闭这个黑窗口 = 关闭程序
echo ============================================
echo.

"python\python.exe" app.py
pause
