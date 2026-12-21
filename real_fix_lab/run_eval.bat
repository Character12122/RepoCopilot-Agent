@echo off
chcp 65001 >nul
cd /d %~dp0
set PY=..\.venv\Scripts\python.exe
echo Full eval: 6 tasks x 3 samples + 2 ablations, ~3 min, calls DeepSeek
"%PY%" eval_batch.py
echo.
echo done, see results\eval_summary.json
pause
