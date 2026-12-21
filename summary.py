"""셋팅이 끝나면 AutoSetup\properties 폴더에 '{프로젝트1} 환경정보.txt' 를 남긴다.
나중에 알아야 할 정보(접속, 계정/비밀번호, DB, 컨테이너, 주소)를 한 파일에 정리."""
import ctypes
import datetime
import json
import os
import re
import sys
import unicodedata
import uuid

import deploygen


def properties_dir():
    """결과 파일(환경정보 / AWS 정보)을 모으는 폴더: 프로그램 옆의 properties (없으면 만듦)."""
    d = os.path.join(BASE_DIR, "properties")
    os.makedirs(d, exist_ok=True)
    return d


def downloads_dir():
    """윈도우 '다운로드' 폴더 (사용자가 위치를 옮겼어도 실제 위치)."""
    try:
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD), ("d4", ctypes.c_ubyte * 8)]
        g = GUID()
        ctypes.memmove(ctypes.byref(g), uuid.UUID("{374DE290-123F-4565-9164-39C4925E467B}").bytes_le, 16)
        p = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) == 0:
            path = p.value
            ctypes.windll.ole32.CoTaskMemFree(p)
            if path and os.path.isdir(path):
                return path
    except Exception:
        pass
    d = os.path.join(os.path.expanduser("~"), "Downloads")
    os.makedirs(d, exist_ok=True)
    return d


BASE_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
STATE_DIR = os.path.join(BASE_DIR, "servers")   # 서버별로 지금까지 셋팅한 기록 (일부 단계만 다시 돌려도 정보 유지)


def _width(s):
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def _pad(s, w):
    return s + " " * max(w - _width(s), 0)


def _state_path(c):
    return os.path.join(STATE_DIR, "%s_%s.json" % (_safe(c.get("host") or "server"), c.get("port") or "22"))


def update_state(c, results, run_keys):
    """이번 실행 결과를 서버별 기록에 합친다. 반환: 합쳐진 기록"""
    path = _state_path(c)
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except Exception:
        st = {}
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    steps = st.setdefault("steps", {})
    for key in run_keys:
        status = results.get(key, "실행 안 됨")
        if status == "완료":
            steps[key] = {"status": "완료", "at": now}
            if key == "root_pw" and c.get("root_pw"):
                st["root_pw"] = {"value": c["root_pw"], "at": now}
            if key == "user" and c.get("work_pw"):
                st["work_pw"] = {"value": c["work_pw"], "at": now}
            if key == "restore" and c.get("backup"):
                st["restore"] = {"value": c["backup"], "at": now}
        elif status == "실패" or key not in steps or steps[key].get("status") != "완료":
            steps[key] = {"status": status, "at": now}
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    return st


def _safe(s):
    return re.sub(r'[\\/:*?"<>|]', "_", s).strip() or "서버"


def render(c, st, step_titles, facts, log_path, mode_name):
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    title = (c.get("project1") or c.get("host") or "서버").strip()
    L = []
    add = L.append

    def sec(name):
        add("")
        add("[%s]" % name)

    def kv(k, v):
        add("  %s: %s" % (_pad(k, 18), v))

    add("=" * 64)
    add("  %s 환경정보" % title)
    add("  생성: %s   (AutoSetup, 모드: %s)" % (now, mode_name))
    add("=" * 64)
    add("※ 이 파일에는 비밀번호가 들어 있습니다. 공유할 때 주의하세요.")

    steps = st.get("steps", {})
    ok = lambda key: steps.get(key, {}).get("status") == "완료"
    key_auth = c.get("auth") == "key"

    sec("서버 접속")
    kv("서버 IP / 포트", "%s / %s" % (c.get("host"), c.get("port") or "22"))
    kv("접속 계정", c.get("user"))
    if key_auth:
        kv("인증 방식", "키 파일")
        kv("키 파일", c.get("key_path"))
        if c.get("key_pass"):
            kv("키 암호", c.get("key_pass"))
    else:
        kv("인증 방식", "비밀번호")
        kv("로그인 비밀번호", c.get("password"))
    kv("PuTTY 접속", "Host %s, Port %s%s" % (
        c.get("host"), c.get("port") or "22",
        ", Connection > SSH > Auth > Credentials 에 키 파일(.ppk) 지정" if key_auth else ""))

    sec("계정")
    if st.get("root_pw"):
        kv("root 비밀번호", "%s   (%s 에 설정)" % (st["root_pw"]["value"], st["root_pw"]["at"]))
    else:
        kv("root 비밀번호", "AutoSetup 으로 설정한 적 없음 (처음 만든 서버라면 root 는 잠겨 있음)")
    kv("root 로 바꾸기", "%s 로 접속 후  su - root  (또는 sudo -i)" % c.get("user"))
    wu = c.get("work_user") or c.get("user")
    kv("작업 계정", "%s   (홈: /home/%s, workspace·docker·빌드 실행 계정)" % (wu, wu))
    if st.get("work_pw"):
        kv("작업 계정 비밀번호", "%s   (%s 에 설정)" % (st["work_pw"]["value"], st["work_pw"]["at"]))
    elif not key_auth and wu == c.get("user"):
        kv("작업 계정 비밀번호", "%s   (접속 비밀번호와 같음)" % c.get("password"))
    else:
        kv("작업 계정 비밀번호", "변경하지 않음")
    kv("sudo 비밀번호", "묻지 않음 (NOPASSWD)" if c.get("nopasswd") and ok("user") else "서버 기본 설정대로")

    sec("Git / 소스")
    kv("Git 서버", "%s@%s:%s" % (c.get("git_user"), c.get("git_host"), c.get("git_base")))
    kv("Git 비밀번호", c.get("git_pw") or "(비어 있음)")
    kv("workspace", "/home/%s/workspace" % wu)
    projects = [p for p in (c.get("project1"), c.get("project2")) if p]
    kv("프로젝트", ", ".join(projects) or "(없음)")
    kv("프레임워크", c.get("fw_repo"))
    if c.get("extra_repos"):
        kv("기타 저장소", c.get("extra_repos"))

    template = c.get("deploy_mode", "template") == "template"
    plan = None
    if template:
        try:
            plan = deploygen.plan(c)
        except Exception:
            plan = None
    sec("웹 / 톰캣")
    if plan:
        scheme = "https" if plan["ssl"] else "http"
        kv("아파치", "%s  (내부 IP %s, 포트 80%s%s)" % (
            c.get("apache_name") or "apache2", deploygen.IP["apache"], "/81" if plan.get("by_port") else "",
            "/443" if plan["ssl"] else ""))
        for s in plan["sites"]:
            if plan.get("by_port") or not s["domain"]:
                url = "%s://%s%s/" % (scheme, c.get("host"), "" if s["port"] == 80 else ":%d" % s["port"])
                if s["port"] != 80:
                    url += "   (AWS 보안 그룹에서 %d 포트를 열어야 함)" % s["port"]
            else:
                url = "%s://%s/" % (scheme, s["domain"])
            kv("프로젝트 %d" % s["no"], "%s   →  접속 주소 %s" % (s["project"], url))
            for t in plan["tomcats"]:
                if t["site"] is s:
                    add("      - %s  (내부 IP %s, 로그 ~/sharedir/logs/%s)" % (t["name"], t["ip"], t["name"]))
        kv("톰캣 메모리", "%s (DirectMemory %s), 이미지 %s" % (plan["heap"], plan["direct"], c.get("tomcat_image")))
        kv("HTTPS", "사용 (인증서: %s)" % c.get("ssl_cert") if plan["ssl"] else "사용 안 함 (http)")
        dd = deploygen.remote_deploy_dir(c)
        kv("배포 파일", "~/%s   (이름 끝에 _auto 를 붙여 추가, 기존 파일은 그대로)" % dd)
        for s in plan["sites"]:
            kv("앱 환경 파일", "%s/%s   (DB_DEFAULT_NAME = %s)" % (
                s["project"], ("SiteEnv_%s.properties ← 기준 %s" % (s["kind"], deploygen.siteenv_label(s))) if s["kind"] else "없음",
                c.get("db_name")))
        kv("다시 배포", "cd ~/workspace/{프로젝트} && ./redeploy.sh   (git pull + 컴파일 + 환경 적용 + 재시작, 컴파일 없이는 --apply)")
        kv("전체 다시 실행", "bash ~/%s/run_all_auto.sh" % dd)
    elif template:
        add("  (입력값 확인 필요 - 배포 정보를 만들지 못했습니다)")
    else:
        kv("배포 방식", "프로젝트 안의 배포 쉘 실행: %s" % ", ".join(c.get("scripts") or []))

    ora = c.get("db_type") == "oracle"
    sec("DB (%s)" % ("Oracle" if ora else "PostgreSQL"))
    if c.get("db_where") == "external":
        port = str(c.get("db_port") or deploygen.DB_PORT["oracle" if ora else "postgres"]).strip()
        kv("DB 위치", "기존 DB 에 연결만  %s:%s  (컨테이너·사용자 생성, 복원 안 함)" % (c.get("db_host"), port))
        if ora:
            sid = (c.get("ora_conn") or "sid") == "sid"
            kv("접속", "%s %s   (JDBC: jdbc:oracle:thin:@%s:%s%s%s)" % ("SID" if sid else "서비스", c.get("ora_ext_name"),
                                                                     c.get("db_host"), port, ":" if sid else "/", c.get("ora_ext_name")))
        else:
            kv("접속", "DB %s   (JDBC: jdbc:postgresql://%s:%s/%s)" % (c.get("db_name"), c.get("db_host"), port, c.get("db_name")))
        kv("DB 설정 이름", "%s   (DB_DEFAULT_NAME)" % c.get("db_name"))
        kv("DB 사용자", deploygen.db_user(c))
        ora = None   # 아래 컨테이너 설명은 건너뜀
    pgc = deploygen.db_container(c) if (c.get("db_type") or "postgres") in deploygen.DB_TYPES else c.get("db_container")
    if ora is None:
        pass
    elif ora:
        try:
            svc, img = deploygen.ora_service(c), deploygen.ora_image(c)
        except deploygen.SetupError:
            svc, img = "?", c.get("ora_image")
        kv("컨테이너", "%s  (내부 IP %s, 외부 포트 1521, 이미지 %s)" % (pgc, deploygen.IP["oracle"], img))
        if c.get("db_name"):
            dbu = deploygen.db_user(c).upper()
            kv("DB 설정 이름", "%s   (DB_DEFAULT_NAME, database/prop 파일 이름)" % c["db_name"])
            kv("서비스", svc)
            kv("사용자(스키마)", dbu)
            kv("사용자 비밀번호", deploygen.db_password(c) if template else "(배포 쉘 참고)")
            if template:
                kv("Oracle 관리자", "SYS / SYSTEM / %s" % (c.get("pg_admin_pw") or "(비어 있음)"))
                kv("메모리", "Oracle 무료판 한도 2GB (자동)")
            kv("데이터", "Docker 볼륨 %s_data" % pgc)
            kv("서버 안에서 접속", "docker exec -it %s sqlplus %s@//localhost:1521/%s" % (pgc, dbu, svc))
            kv("톰캣에서 JDBC", "jdbc:oracle:thin:@%s:1521/%s" % (pgc, svc))
            kv("PC에서 접속", "%s:1521 / 서비스 %s  (AWS 보안 그룹에서 1521 을 열어야 함)" % (c.get("host"), svc))
    else:
        kv("컨테이너", "%s  (내부 IP %s, 외부 포트 5432)" % (pgc, deploygen.IP["postgres"]))
    if ora is False and c.get("db_name"):
        dbu = c.get("db_user") or c.get("db_name")
        kv("DB 이름", c["db_name"])
        kv("DB 사용자", dbu)
        kv("DB 사용자 비밀번호", deploygen.db_password(c) if template else "(배포 쉘의 createuser.sql 참고)")
        if template:
            kv("postgres 관리자", "postgres / %s" % (c.get("pg_admin_pw") or "(비어 있음)"))
            kv("메모리 기준", deploygen.DB_MEM_LABELS.get(c.get("db_mem"), c.get("db_mem")))
        kv("데이터 폴더", "/home/%s/disk/data/pgdata" % wu)
        kv("서버 안에서 접속", "docker exec -it %s psql -U %s -d %s" % (pgc, dbu, c["db_name"]))
        kv("톰캣에서 JDBC", "jdbc:postgresql://%s:5432/%s" % (deploygen.IP["postgres"], c["db_name"]))
        kv("PC에서 접속", "%s:5432  (AWS 보안 그룹에서 5432 를 열어야 함)" % c.get("host"))
    if st.get("restore"):
        kv("복원한 백업", "%s   (%s)" % (st["restore"]["value"], st["restore"]["at"]))

    sec("실행 결과")
    add("  (이 서버에서 지금까지 AutoSetup 으로 실행한 결과. 날짜는 마지막 실행 시각)")
    for i, (key, title) in enumerate(step_titles, 1):
        info = steps.get(key)
        status = "%s (%s)" % (info["status"], info["at"]) if info else "실행한 적 없음"
        add("  %2d. %s %s" % (i, _pad(title, 48), status))

    if facts:
        sec("셋팅 직후 서버 상태")
        for line in facts.splitlines():
            add("  " + line)

    sec("기타")
    kv("셋팅 로그", log_path)
    add("")
    return "\r\n".join(L) + "\r\n"


def write(c, results, step_titles, facts, log_path, mode_name, run_keys=None):
    st = update_state(c, results, run_keys if run_keys is not None else list(results))
    folder = properties_dir()
    path = os.path.join(folder, "%s 환경정보.txt" % _safe(c.get("project1") or c.get("host") or "서버"))
    if os.path.exists(path):  # 이전 파일은 날짜를 붙여 보관
        stamp = datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y%m%d_%H%M%S")
        base, ext = os.path.splitext(path)
        try:
            os.replace(path, "%s_%s%s" % (base, stamp, ext))
        except OSError:
            pass
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(render(c, st, step_titles, facts, log_path, mode_name))
    return path
