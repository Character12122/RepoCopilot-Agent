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
echo === R3 ===
"%PY%" repair_agent.py R3
echo.
echo === R4 ===
"%PY%" repair_agent.py R4
echo.
echo === R5 ===
"%PY%" repair_agent.py R5
echo.
echo === R6 ===
"%PY%" repair_agent.py R6
echo.
echo done, see results
pause
