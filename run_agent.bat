@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   RepoCopilot-Lite  Agent 问答
echo   输入问题回车提问，输入 exit 退出
echo ============================================
echo.
".venv\Scripts\python.exe" ask.py
pause
