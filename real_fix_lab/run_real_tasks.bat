@echo off
chcp 65001 >nul
cd /d %~dp0
set PY=..\.venv\Scripts\python.exe
echo === R1 ===
"%PY%" repair_agent.py R1
echo.
echo === R2 ===
"%PY%" repair_agent.py R2
echo.
echo done, see results folder
pause
