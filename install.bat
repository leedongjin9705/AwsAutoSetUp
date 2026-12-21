@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
echo ==========================================================
echo   서버 자동 셋팅 - 설치
echo ==========================================================
echo.

rem ---- 1. 파이썬(3.8 이상) 찾기
set "PY="
where py >nul 2>&1
if errorlevel 1 goto :try_python
py -3 -c "import sys; sys.exit(0 if sys.version_info[:2]>=(3,8) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
:try_python
if defined PY goto :have_python
where python >nul 2>&1
if errorlevel 1 goto :no_python
python -c "import sys; sys.exit(0 if sys.version_info[:2]>=(3,8) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto :have_python

:no_python
echo [!] 파이썬(3.8 이상)을 찾지 못했습니다.
where winget >nul 2>&1
if errorlevel 1 goto :no_winget
echo.
choice /c YN /m "winget 으로 Python 3.12 를 지금 설치할까요"
if errorlevel 2 goto :no_winget
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto :no_winget
echo.
rem 방금 설치한 파이썬은 이 창의 PATH 에 아직 없으므로 기본 설치 위치에서 바로 찾아 이어서 진행
set "PYX=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%PYX%" set PY="%PYX%"
if defined PY goto :have_python
echo 파이썬 설치가 끝났습니다. 이 창을 닫고 install.bat 을 다시 실행하세요. (새 PATH 를 읽어야 합니다)
if not defined NOPAUSE pause
exit /b 2

:no_winget
echo.
echo   아래 주소에서 Python 3.12 를 설치하세요.
echo     https://www.python.org/downloads/
echo   설치 화면에서 "Add python.exe to PATH" 를 체크하고, 기본 옵션(tcl/tk 포함)으로 설치하세요.
echo   설치가 끝나면 install.bat 을 다시 실행하세요.
if not defined NOPAUSE pause
exit /b 1

:have_python
for /f "tokens=2" %%v in ('%PY% --version') do set "PYV=%%v"
echo [1/4] 파이썬 %PYV% 확인  (%PY%)
%PY% -c "import tkinter" >nul 2>&1
if errorlevel 1 goto :no_tk

rem ---- 2. 프로그램 전용 환경(.venv)
echo [2/4] 프로그램 전용 환경(.venv) 준비
if exist ".venv\Scripts\python.exe" goto :venv_ok
%PY% -m venv .venv
if errorlevel 1 goto :fail
:venv_ok

rem ---- 3. 패키지 설치 (전역 파이썬은 건드리지 않음)
echo [3/4] 필요한 패키지 설치 (처음에는 1~2분 걸립니다)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :fail

rem ---- 4. 확인
echo [4/4] 설치 확인
set "ST=%TEMP%\autosetup_selftest.txt"
if exist "%ST%" del "%ST%"
".venv\Scripts\python.exe" main.py --selftest "%ST%" >nul 2>&1
if not exist "%ST%" goto :fail
type "%ST%"
findstr /c:"SELFTEST OK" "%ST%" >nul
if errorlevel 1 goto :fail
echo.
echo ==========================================================
echo   설치가 끝났습니다.
echo     실행하기  : run.bat 더블클릭
echo     exe 만들기: build.bat
echo ==========================================================
if not defined NOPAUSE pause
exit /b 0

:no_tk
echo [X] 이 파이썬에는 화면 기능(tkinter)이 없습니다.
echo     python.org 설치 프로그램을 다시 실행해 "Modify" 에서 "tcl/tk and IDLE" 를 선택하세요.
if not defined NOPAUSE pause
exit /b 1

:fail
echo.
echo [X] 설치에 실패했습니다. 위 메시지를 확인하세요. (인터넷 연결이 필요합니다)
if not defined NOPAUSE pause
exit /b 1
