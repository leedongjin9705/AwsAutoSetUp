@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto :have_env
echo 설치가 안 되어 있어서 먼저 설치합니다.
set "NOPAUSE=1"
call install.bat
if errorlevel 1 goto :err
:have_env
echo [1/2] exe 빌드 도구 설치
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q pyinstaller
if errorlevel 1 goto :err
echo [2/2] exe 빌드 (1~2분)
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --onefile --windowed --name AutoSetup main.py
if errorlevel 1 goto :err
if exist config.json copy /Y config.json dist\config.json >nul
if exist dist\templates rmdir /s /q dist\templates
xcopy /E /I /Y templates dist\templates >nul
if exist build rmdir /s /q build
if exist AutoSetup.spec del /q AutoSetup.spec
echo.
echo 완료: dist\AutoSetup.exe
echo (exe 를 옮길 때는 config.json 과 templates 폴더를 같은 폴더에 함께 두세요)
pause
exit /b 0
:err
echo 빌드 실패
pause
exit /b 1
