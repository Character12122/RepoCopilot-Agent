@echo off
cd /d "%~dp0"
echo ============================================
echo   RepoCopilot-Agent 发布到新仓库
echo ============================================
echo.
echo  前提：已在 GitHub 网页建好空仓库 RepoCopilot-Agent
echo  （建仓库时不要勾 README / .gitignore / license，保持空）
echo.
echo  这一步会：切远程地址 -^> 提交 -^> 推送
echo  首次推送会弹 GitHub 登录，用浏览器授权即可。
echo.
pause
git remote set-url origin https://github.com/Character12122/RepoCopilot-Agent.git
if errorlevel 1 goto fail
git add -A
if errorlevel 1 goto fail
git commit -m "feat: agent loop, function calling, cross-session memory and answer-level eval"
if errorlevel 1 goto skipcommit
:push
git push -u origin main
if errorlevel 1 goto fail
echo.
echo [完成] 去 https://github.com/Character12122/RepoCopilot-Agent 刷新看结果。
pause
exit /b 0
:skipcommit
echo [提示] 没有新改动，直接推送已有提交。
goto push
:fail
echo [失败] 把窗口里的报错截图发给我，不用你自己改。
pause
exit /b 1
