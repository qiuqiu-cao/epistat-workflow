@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "NODE_EXE=C:\Users\Administrator\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe"
if not exist "%NODE_EXE%" (
    where node >nul 2>nul
    if %ERRORLEVEL% EQU 0 (
        set "NODE_EXE=node"
    ) else (
        echo [错误] 未检测到 Node.js 18+，请检查 config/tool_runtime.json。
        pause
        exit /b 1
    )
)
title Open-Kimi-PPT 本地离线 PPTD 可视化编辑器 (127.0.0.1:55173)
echo ======================================================================
echo   正在启动本地纯离线 PPTD 可视化编辑器 (http://127.0.0.1:55173)
echo   打开页面后点击左上角选择任意包含 .pptd 清单的项目文件夹即可可视化拖拽编辑并导出 PPTX！
echo ======================================================================
"%NODE_EXE%" "%~dp0bin\open-kimi-ppt-skill.js" serve --port 55173 --open
pause
