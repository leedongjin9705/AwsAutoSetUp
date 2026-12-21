# AutoSetup

**AWS 인스턴스 생성부터 서버 환경 셋팅, 배포까지 버튼 몇 번으로 끝내는 Windows용 GUI 도구**입니다.

새 서버를 받을 때마다 PuTTY로 접속해서 계정 만들고, 패키지 깔고, Docker 띄우고, 설정 파일을 손으로 고치던 반복 작업을 줄이려고 **편의를 위해 만들었습니다.**
입력값을 파일로 저장해 두었다가 불러오면, 다음 서버는 같은 구성으로 바로 셋팅할 수 있습니다.

---

## 할 수 있는 일

### ① AWS 인스턴스 생성
AWS 콘솔을 클릭하는 대신 boto3(AWS API)로 만듭니다.

- EC2 인스턴스 (Ubuntu, 인스턴스 타입·디스크 크기 선택)
- 탄력적 IP(Elastic IP) 할당·연결
- 보안 그룹: SSH는 지정한 IP만, 웹 포트는 전체, DB 포트(5432 / 1521)는 지정한 IP만
- 만들기 전에 확인창으로 무엇을 만들지 보여 주고, **기존 리소스는 지우거나 해제하지 않습니다**
- 다 만들면 접속 정보를 ② 서버 셋팅 화면으로 넘겨 줍니다

필요한 IAM 권한은 [`iam-policy.json`](iam-policy.json) (EC2 권한 14개)에 있습니다.

### ② 서버 환경 셋팅 (SSH)
키 파일(.pem / .ppk) 또는 비밀번호로 접속해서 아래 단계를 차례로 실행합니다. 단계별로 켜고 끌 수 있습니다.

| 단계 | 내용 |
|---|---|
| 1 | root 비밀번호 설정 |
| 2 | 작업 계정 / sudo 설정 |
| 3 | 리눅스 업데이트 (apt / dnf 자동 구분) |
| 4 | 로케일 / 시간대 (ko_KR.UTF-8, Asia/Seoul) |
| 5 | Java 11 · Ant · Maven |
| 6 | Docker 설치 |
| 7 | SSH 키 생성 → Git 서버 등록 |
| 8 | 저장소 clone |
| 9 | Maven 빌드 |
| 10 | 배포 (Docker 컨테이너) |
| 11 | DB 백업 복원 |

- **지원 OS:** Ubuntu 24.04, Rocky Linux 9 (모드를 나눠서 값을 따로 저장)
- **배포 구성:** Apache(로드밸런서) + Tomcat 1~4대 × 프로젝트 1~2개 + DB 컨테이너
  - 도메인이 있으면 80 포트 하나로 도메인별 분기, 없으면 프로젝트별 포트(80/81)
  - HTTPS 인증서(fullchain / privkey)를 고르면 443 포트와 http → https 전환까지
- **DB:** PostgreSQL 또는 Oracle 무료판 컨테이너를 새로 만들거나, **이미 있는 DB에 연결만** 할 수 있습니다
  - PostgreSQL: 버전 선택, 메모리 기준(2/4/8GB) 설정, `pg_restore` 복원
  - Oracle: 23ai Free / 21 XE / 18 XE, `impdp` 복원(스키마 이름 바꿔 넣기)
- **프로젝트 환경 파일 자동 생성:** SiteEnv(앱 설정) 복사 후 DB 이름만 변경, DB 접속 prop 파일, log4j2.xml, 재배포 스크립트(`redeploy.sh`), 서버 정보 문서
- **안전장치:** 기존 배포 파일은 덮어쓰지 않고 `_auto` 이름으로 추가, 톰캣은 한 대씩 재시작하며 기동·DB 연결 확인
- 셋팅이 끝나면 서버 접속·계정·DB 정보를 정리한 **환경정보 파일**을 만들어 줍니다

---

## 실행 방법

1. 이 저장소를 받습니다.
2. `run.bat`을 더블클릭합니다.
   - Python이 없으면 `install.bat`이 Python 설치와 필요한 패키지 설치를 알아서 합니다.
3. 맨 위에서 **① AWS 인스턴스 생성** 또는 **② 서버 환경 설정**을 고르고, 위에서부터 차례로 입력합니다.
   - 각 칸 아래에 "이 값이 무엇이 되는지" 설명이 적혀 있습니다.
4. **💾 입력값 저장**으로 저장해 두면, 다음에는 **📂 불러오기**로 바로 씁니다. (비밀번호 포함 여부는 저장할 때 고릅니다)

### 요구 사항
- Windows 10 / 11
- Python 3.8 이상 (없으면 `install.bat`이 설치)
- 패키지: `paramiko`, `boto3` ([`requirements.txt`](requirements.txt))

### 실행 파일(exe)로 만들기
```
build.bat
```
`dist\AutoSetup.exe`가 만들어집니다. exe를 옮길 때는 `config.json`, `templates` 폴더를 같은 곳에 함께 두세요.

---

## 테스트 서버 (Docker)
실제 서버 없이 시험해 볼 수 있도록, AWS에서 막 만든 서버와 비슷한 빈 서버를 Docker로 띄웁니다.

| | Ubuntu 24.04 | Rocky Linux 9 |
|---|---|---|
| 실행 | `test-server\start.bat` | `test-server\rocky\start.bat` |
| 접속 | `127.0.0.1 : 2222` / `ubuntu` | `127.0.0.1 : 2224` / `rocky` |

키 파일은 처음 실행할 때 `test-server\make_keys.py`가 `test-server\keys\`에 새로 만듭니다. 테스트 서버 전용이며 저장소에는 올라가지 않습니다.

---

## 폴더 구조

```
main.py          시작 화면 (① AWS 생성 / ② 서버 셋팅 선택)
aws_page.py      ① AWS 인스턴스 생성 화면
awsstage.py      ① AWS 작업 (boto3)
app.py           ② 서버 셋팅 화면
steps.py         ② 셋팅 단계 (SSH로 실행할 스크립트)
deploygen.py     배포 파일 생성 (Apache / Tomcat / DB 설정, 쉘)
sshrunner.py     SSH 접속·실행 (paramiko, .ppk 지원)
summary.py       환경정보 파일 작성
templates/       배포에 쓰는 설정 파일 템플릿
test-server/     Docker 테스트 서버
```

---

## 주의
- 이 저장소에는 **키 파일, 접속 정보, 실행 결과 파일이 들어 있지 않습니다.** (`.gitignore` 참고)
  실행하면 PC에 `profiles/`(입력값), `properties/`(환경정보), `logs/`가 생기는데, 비밀번호가 들어갈 수 있으니 올리지 마세요.
- AWS에서 인스턴스·탄력적 IP를 만들면 **요금이 발생**합니다. 확인창 내용을 보고 진행하세요.
- 사내 환경(Git 서버, 프로젝트 구조, 프레임워크)에 맞춰 만든 부분이 있어서, 다른 환경에서는 템플릿과 기본값을 맞게 고쳐서 쓰세요.
