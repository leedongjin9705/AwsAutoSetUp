@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 1순위: 폴더에 같이 들어 있는 파이썬(runtime) - 설치 없이 바로 실행. PC 에 파이썬이 없어도 됩니다.
if exist "runtime\python\pythonw.exe" (
  start "" "runtime\python\pythonw.exe" -E -s main.py
  exit /b 0
)

rem 2순위: install.bat 으로 만든 전용 환경(.venv)
if exist ".venv\Scripts\pythonw.exe" goto :launch_venv

echo 같이 들어 있는 파이썬(runtime 폴더)도, 전용 환경(.venv)도 없어서 먼저 설치합니다. (처음 한 번만, 인터넷 필요)
echo.
set "NOPAUSE=1"
call "%~dp0install.bat"
echo.
if exist ".venv\Scripts\pythonw.exe" goto :launch_venv
echo 설치가 끝나지 않았습니다. 위 안내를 따른 뒤 run.bat 을 다시 더블클릭하세요.
pause
exit /b 1

:launch_venv
start "" ".venv\Scripts\pythonw.exe" main.py
exit /b 0
