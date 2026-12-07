@echo off
chcp 65001 >nul 2>nul
cd /d "%~dp0"
setlocal enabledelayedexpansion

echo ============================================
echo  本地 AI 模型下载
echo  两个文件合计约 4.7GB，保存到当前 AI 目录
echo  已经存在的文件会自动跳过
echo ============================================
echo.

set "PART1=qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf"
set "PART2=qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf"
set "BASE=https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main"
set "MIRROR=https://hf-mirror.com/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main"

call :get "%PART1%" 3993201344
if errorlevel 1 goto fail
call :get "%PART2%" 689872288
if errorlevel 1 goto fail

echo.
echo 下载完成，文件位置：%~dp0
echo 重启机器人，或发【AI系统 开】即可。
pause
exit /b 0

:get
set "NAME=%~1"
set "EXPECT=%~2"
if exist "%NAME%" (
  for %%A in ("%NAME%") do set "SIZE=%%~zA"
  if "!SIZE!"=="%EXPECT%" (
    echo [跳过] %NAME%
    exit /b 0
  )
)
echo [下载] %NAME%
call :fetch "%BASE%/%NAME%" "%NAME%"
call :check "%NAME%" "%EXPECT%"
if errorlevel 1 (
  echo [重试] 换镜像
  call :fetch "%MIRROR%/%NAME%" "%NAME%"
  call :check "%NAME%" "%EXPECT%"
  if errorlevel 1 exit /b 1
)
echo [完成] %NAME%
exit /b 0

:fetch
where curl >nul 2>nul
if not errorlevel 1 (
  curl -L -C - --retry 3 --retry-delay 2 -o "%~2" "%~1"
  exit /b 0
)
echo 用 PowerShell 下载...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-BitsTransfer -Source '%~1' -Destination '%~2'"
if errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -Command "$c=New-Object Net.WebClient;$c.DownloadFile('%~1','%~2')"
exit /b 0

:check
if not exist "%~1" exit /b 1
for %%A in ("%~1") do set "SIZE=%%~zA"
if not "!SIZE!"=="%~2" exit /b 1
exit /b 0

:fail
echo.
echo 下载失败。
echo 可以手动到下面地址下载同名文件，放进本目录：
echo   %BASE%
pause
exit /b 1