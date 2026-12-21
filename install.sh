#!/usr/bin/env bash
# 서버 자동 셋팅 - 설치 (Git Bash / Linux / macOS 용).  Windows 는 install.bat 도 있습니다.
set -e
cd "$(dirname "$0")"
echo "=========================================================="
echo "  서버 자동 셋팅 - 설치"
echo "=========================================================="

# 1. 파이썬(3.8 이상) 찾기
PY=""
for c in python3 python "py -3"; do
  if $c -c 'import sys; sys.exit(0 if sys.version_info[:2] >= (3, 8) else 1)' >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  echo "[!] 파이썬(3.8 이상)을 찾지 못했습니다. 아래처럼 설치한 뒤 다시 실행하세요."
  echo "    Windows : winget install -e --id Python.Python.3.12   (또는 https://www.python.org/downloads/)"
  echo "    Ubuntu  : sudo apt install -y python3 python3-venv python3-tk"
  echo "    macOS   : brew install python python-tk"
  exit 1
fi
echo "[1/4] 파이썬 $($PY --version 2>&1 | awk '{print $2}') 확인  ($PY)"
if ! $PY -c 'import tkinter' >/dev/null 2>&1; then
  echo "[X] 이 파이썬에는 화면 기능(tkinter)이 없습니다. (Ubuntu: sudo apt install -y python3-tk)"
  exit 1
fi

# 2. 프로그램 전용 환경
echo "[2/4] 프로그램 전용 환경(.venv) 준비"
if [ ! -x .venv/Scripts/python.exe ] && [ ! -x .venv/bin/python ]; then
  $PY -m venv .venv || { echo "[X] 가상환경을 만들지 못했습니다. (Ubuntu: sudo apt install -y python3-venv)"; exit 1; }
fi
if [ -x .venv/Scripts/python.exe ]; then VPY=.venv/Scripts/python.exe; else VPY=.venv/bin/python; fi

# 3. 패키지 설치 (전역 파이썬은 건드리지 않음)
echo "[3/4] 필요한 패키지 설치 (처음에는 1~2분 걸립니다)"
"$VPY" -m pip install --disable-pip-version-check -q --upgrade pip >/dev/null 2>&1 || true
"$VPY" -m pip install --disable-pip-version-check -r requirements.txt

# 4. 확인 (화면이 없는 환경에서는 가져오기만 확인)
echo "[4/4] 설치 확인"
ST="$(mktemp)"
if [ -n "$DISPLAY" ] || [ -x .venv/Scripts/python.exe ] || [ "$(uname)" = "Darwin" ]; then
  "$VPY" main.py --selftest "$ST" >/dev/null 2>&1 || true
  cat "$ST"; grep -q "SELFTEST OK" "$ST" || { echo "[X] 설치 확인에 실패했습니다."; exit 1; }
else
  "$VPY" -c 'import boto3, paramiko, cryptography, tkinter; print("패키지 가져오기 OK (화면 확인은 건너뜀: DISPLAY 없음)")'
fi
rm -f "$ST"
echo "=========================================================="
echo "  설치가 끝났습니다.   실행하기:  $VPY main.py"
echo "=========================================================="
