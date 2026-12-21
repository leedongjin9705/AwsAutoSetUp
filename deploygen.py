"""배포 파일 생성기.

templates/ 폴더(기존 deploy 폴더에서 가져온 공통 설정)에 화면에서 입력한 변수를 채워
서버에 올릴 파일 묶음(쉘 + apache/tomcat/postgres 설정)을 만든다.

  프로젝트 1~2개, 프로젝트마다 톰캣 1~4대 → tomcat9{약칭}{번호}  예) tomcat9usr1, tomcat9usr2, tomcat9adm1
  고정 IP (기존 쉘과 동일): postgres .50 / apache .100 / 톰캣 .101 부터 차례로
"""
import os
import re
import shlex
import sys

from sshrunner import SetupError

BASE_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")
AUTO = "_auto"   # deploy 폴더에는 파일을 '추가'만 하고, 모든 이름 끝(확장자 앞) 또는 폴더 이름 끝에 _auto 를 붙임


def is_rocky_mode(c):
    """화면 맨 위 모드가 로키 리눅스인지. 로키 리눅스 모드에서만 리소스 폴더 = SiteEnv 기준 파일 폴더로 씀 (Ubuntu 는 기존 그대로)."""
    m = (c.get("mode") or "").lower()
    return "로키" in m or "rocky" in m


def remote_deploy_dir(c):
    """서버에서 배포 파일이 놓이는 곳: 프로젝트 1 의 deploy 폴더 (홈 기준 상대 경로). 기존 파일은 건드리지 않음."""
    return "workspace/%s/deploy" % (c.get("project1") or "").strip()


def is_auto_path(rel):
    """배포 묶음의 경로가 기존 deploy 파일과 겹치지 않는 '_auto' 이름인지."""
    parts = rel.split("/")
    stem = os.path.splitext(parts[-1])[0]
    return stem.endswith(AUTO) or any(x.endswith(AUTO) for x in parts[:-1])
NET, SUBNET, GATEWAY = "udfn", "192.168.25.0/24", "192.168.25.1"
IP = {"postgres": "192.168.25.50", "oracle": "192.168.25.51", "apache": "192.168.25.100"}

# DB 종류: 화면의 'DB 종류'. 모드마다 따로 저장되므로 Ubuntu / Rocky 어느 모드에서도 고를 수 있음
DB_TYPES = {"postgres": "PostgreSQL", "oracle": "Oracle"}
DB_PORT = {"postgres": 5432, "oracle": 1521}
DB_CONTAINER_DEFAULT = {"postgres": "postgres18", "oracle": "oracle"}
# Oracle 은 무료판 Docker 이미지(gvenzl). 서비스명(PDB)이 이미지마다 다름. 11g 는 프레임워크의 ojdbc8(23.x)이 접속하지 못해 뺌
ORA_IMAGES = {"gvenzl/oracle-free:23-slim": "FREEPDB1",
              "gvenzl/oracle-xe:21-slim": "XEPDB1",
              "gvenzl/oracle-xe:18-slim": "XEPDB1"}
ORA_IMAGE_DEFAULT = "gvenzl/oracle-free:23-slim"
ORA_DATA = "/opt/oracle/oradata"
# Oracle 계정/비밀번호: 따옴표 없이 쓸 수 있는 형태만 (sqlplus, impdp, JDBC prop 어디서나 그대로 안전)
ORA_NAME_RE = r"[A-Za-z][A-Za-z0-9_]{0,29}"
ORA_PW_RE = r"[A-Za-z][A-Za-z0-9_#$]{7,29}"
TOMCAT_IP_START = 101

# 기존 postgresql.conf 3종의 값 그대로 (로키=2GB, QA=4GB, 운영=8GB)
DB_MEM = {
    "2GB": dict(MAX_CONNECTIONS="64", SHARED_BUFFERS="512MB", EFFECTIVE_CACHE_SIZE="1536MB",
                MAINTENANCE_WORK_MEM="128MB", WORK_MEM="4MB", MIN_WAL_SIZE="512MB", MAX_WAL_SIZE="2GB"),
    "4GB": dict(MAX_CONNECTIONS="100", SHARED_BUFFERS="1GB", EFFECTIVE_CACHE_SIZE="3GB",
                MAINTENANCE_WORK_MEM="256MB", WORK_MEM="4MB", MIN_WAL_SIZE="1GB", MAX_WAL_SIZE="2GB"),
    "8GB": dict(MAX_CONNECTIONS="128", SHARED_BUFFERS="2GB", EFFECTIVE_CACHE_SIZE="6GB",
                MAINTENANCE_WORK_MEM="512MB", WORK_MEM="8MB", MIN_WAL_SIZE="1GB", MAX_WAL_SIZE="4GB"),
}
DB_MEM_LABELS = {"2GB": "2GB (로키 기준)", "4GB": "4GB (QA 기준)", "8GB": "8GB (운영 기준)"}

q = shlex.quote


def _tpl(rel):
    path = os.path.join(TEMPLATE_DIR, rel)
    if not os.path.isfile(path):
        raise SetupError("템플릿 파일이 없습니다: %s\n(AutoSetup 옆의 templates 폴더를 확인하세요)" % path)
    with open(path, encoding="utf-8") as f:
        text = f.read().replace("\r\n", "\n")
    bad = sorted({hex(ord(ch)) for ch in text if ord(ch) < 32 and ch not in "\n\t"})
    if bad:  # 깨진 템플릿이 서버로 올라가 서비스가 안 뜨는 일을 막음
        raise SetupError("템플릿 파일에 이상한 제어문자(%s)가 있습니다: %s" % (", ".join(bad), path))
    return text


def _fill(text, values):
    for k, v in values.items():
        text = text.replace("{{%s}}" % k, str(v))
    left = re.findall(r"\{\{\w+\}\}", text)
    if left:
        raise SetupError("템플릿 변수가 채워지지 않았습니다: %s" % ", ".join(sorted(set(left))))
    return text


def _mem_mb(s):
    m = re.fullmatch(r"\s*(\d+)\s*([mMgG])\s*", s or "")
    if not m:
        raise SetupError("톰캣 메모리 형식이 잘못됐습니다: '%s'  (예: 1g, 2g, 1536m)" % s)
    n = int(m.group(1))
    return n * 1024 if m.group(2).lower() == "g" else n


def _mem_str(mb):
    return "%dg" % (mb // 1024) if mb % 1024 == 0 else "%dm" % mb


PG_VERSION_DEFAULT = "18.4"


def pg_version(c):
    """PostgreSQL 이미지 태그 (postgres:<버전>). 비우면 기본값."""
    v = (c.get("pg_version") or "").strip() or PG_VERSION_DEFAULT
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,40}", v):
        raise SetupError("PostgreSQL 버전은 영문, 숫자, ., -, _ 만 쓸 수 있습니다 (예: 18.4, 17.6). 지금 값: '%s'" % v)
    return v


def db_type(c):
    v = (c.get("db_type") or "postgres").strip()
    if v not in DB_TYPES:
        raise SetupError("DB 종류는 PostgreSQL 또는 Oracle 이어야 합니다. 지금 값: '%s'" % v)
    return v


def db_container(c):
    return (c.get("db_container") or "").strip() or DB_CONTAINER_DEFAULT[db_type(c)]


def db_external(c):
    """True = 이미 있는 DB 에 연결만 (컨테이너·사용자 생성, 복원 안 함). False = 이 서버에 DB 컨테이너를 만듦."""
    return (c.get("db_where") or "container") == "external"


def ora_conn(c):
    """Oracle 접속 방식: sid (@host:port:SID) / service (@host:port/서비스). 컨테이너는 항상 service."""
    if not db_external(c):
        return "service"
    v = (c.get("ora_conn") or "sid").strip()
    return v if v in ("sid", "service") else "sid"


def db_endpoint(c):
    """(호스트, 포트, prop 의 database 값) - 톰캣이 접속할 곳."""
    kind = db_type(c)
    if db_external(c):
        host = (c.get("db_host") or "").strip()
        port = int(str(c.get("db_port") or DB_PORT[kind]).strip())
        name = (c.get("ora_ext_name") or "").strip() if kind == "oracle" else c["db_name"].strip()
        return host, port, name
    return db_container(c), DB_PORT[kind], ora_service(c) if kind == "oracle" else c["db_name"].strip()


def _check_external(c):
    kind = db_type(c)
    host = (c.get("db_host") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", host):
        raise SetupError("'DB 주소'를 입력하세요 (기존 DB 의 IP 또는 호스트 이름).  예) 192.168.0.250")
    try:
        port = int(str(c.get("db_port") or DB_PORT[kind]).strip())
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise SetupError("'DB 포트'는 1~65535 숫자여야 합니다.  예) PostgreSQL 5432, Oracle 1521")
    if kind == "oracle" and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.$#]{0,63}", (c.get("ora_ext_name") or "").strip()):
        raise SetupError("기존 Oracle 의 SID 또는 서비스 이름을 입력하세요.  예) orcl")
    if kind == "oracle" and not re.fullmatch(ORA_NAME_RE, db_user(c)):
        raise SetupError("Oracle 의 DB 사용자는 영문으로 시작하고 영문·숫자·_ 만, 30자 이하여야 합니다. 지금 값: '%s'" % db_user(c))


def db_user(c):
    return ((c.get("db_user") or "").strip() or (c.get("db_name") or "").strip())


def ora_image(c):
    v = (c.get("ora_image") or "").strip() or ORA_IMAGE_DEFAULT
    if v not in ORA_IMAGES:
        raise SetupError("Oracle 이미지는 아래 중 하나를 고르세요 (DB 생성 방식과 서비스 이름이 이미지마다 정해져 있음):\n  "
                         + "\n  ".join(ORA_IMAGES) + "\n지금 값: '%s'" % v)
    return v


def ora_service(c):
    """Oracle 접속 서비스 이름 (PDB). JDBC url 과 접속 확인에 씀."""
    return ORA_IMAGES[ora_image(c)]


def _check_oracle(c):
    db, u = c["db_name"].strip(), db_user(c)
    for label, v in (("DB 이름", db), ("DB 사용자(Oracle 스키마)", u)):
        if not re.fullmatch(ORA_NAME_RE, v):
            raise SetupError("Oracle 의 %s 는 영문으로 시작하고 영문·숫자·_ 만, 30자 이하여야 합니다. 지금 값: '%s'" % (label, v))
    if u.upper() in ("SYS", "SYSTEM", "PDBADMIN", "XDB", "OUTLN", "DBSNMP"):
        raise SetupError("DB 사용자 '%s' 는 Oracle 기본 계정이라 쓸 수 없습니다. 다른 이름을 입력하세요." % u)
    for label, v in (("DB 사용자 비밀번호", db_password(c)), ("DB 관리자 비밀번호", c.get("pg_admin_pw") or "")):
        if not re.fullmatch(ORA_PW_RE, v):
            raise SetupError("Oracle 의 '%s'는 영문으로 시작하고 영문·숫자·_ # $ 만, 8~30자여야 합니다.\n"
                             "(따옴표 없이 sqlplus·impdp·JDBC 에 그대로 쓰기 위한 규칙입니다)" % label)
    ora_image(c)
    if db_container(c) == DB_CONTAINER_DEFAULT["postgres"]:
        raise SetupError("DB 종류가 Oracle 인데 DB 컨테이너 이름이 '%s' 입니다. Oracle 컨테이너 이름을 입력하세요 (예: oracle)."
                         % db_container(c))


def plan(c):
    """입력값 → 사이트/톰캣 배치 계획. 잘못된 입력은 SetupError(한국어 설명)."""
    sites = []
    for i in (1, 2):
        proj = (c.get("project%d" % i) or "").strip()
        if not proj:
            continue
        name = (c.get("site%d_name" % i) or "").strip()
        if not re.fullmatch(r"[a-z][a-z0-9]{0,9}", name):
            raise SetupError("프로젝트 %d의 톰캣 약칭은 영문 소문자로 시작하는 짧은 이름이어야 합니다 (예: usr, adm). 지금 값: '%s'"
                             % (i, name))
        try:
            count = int(str(c.get("site%d_count" % i) or "1").strip())
        except ValueError:
            count = 0
        if not 1 <= count <= 4:
            raise SetupError("프로젝트 %d의 톰캣 대수는 1~4 사이여야 합니다." % i)
        up = proj.upper()
        kind = "user" if up.endswith("_WEB") else ("adm" if up.endswith("_ADM") else "")   # SiteEnv_user / SiteEnv_adm
        # SiteEnv 기준 파일: 프로젝트마다 위치가 달라 화면에서 고를 수 있게 함. 비우면 서버에서 자동으로 찾음
        siteenv = re.sub(r"^(\./)+", "", (c.get("site%d_siteenv" % i) or "").strip().replace("\\", "/"))
        if siteenv.lower().startswith(proj.lower() + "/"):
            siteenv = siteenv[len(proj) + 1:]
        if siteenv and (not re.fullmatch(r"[A-Za-z0-9_.\-][A-Za-z0-9_.\-/]*\.properties", siteenv)
                        or ".." in siteenv.split("/")):
            raise SetupError("프로젝트 %d의 SiteEnv 기준 파일은 프로젝트 폴더 안의 .properties 경로여야 합니다 "
                             "(예: src/SiteEnv.properties). 지금 값: '%s'" % (i, siteenv))
        sites.append(dict(no=i, project=proj, name=name, count=count, kind=kind, siteenv=siteenv,
                          domain=(c.get("site%d_domain" % i) or "").strip()))
    if not sites:
        raise SetupError("프로젝트 1을 입력하세요.")
    if len(sites) == 2 and sites[0]["name"] == sites[1]["name"]:
        raise SetupError("프로젝트 1과 2의 톰캣 약칭이 같습니다. 서로 다르게 입력하세요 (예: usr, adm).")
    ssl = bool(c.get("ssl"))
    if ssl:
        for s in sites:
            if not s["domain"]:
                raise SetupError("HTTPS를 쓰려면 프로젝트 %d(%s)의 도메인을 입력해야 합니다 (인증서가 도메인 기준)."
                                 % (s["no"], s["project"]))
    # 도메인이 다 있으면 80 포트 하나로 도메인 구분, 아니면 프로젝트 1 = 80, 프로젝트 2 = 81 포트로 구분
    by_port = len(sites) == 2 and not all(s["domain"] for s in sites)
    for k, s in enumerate(sites):
        s["port"] = 80 + k if by_port else 80
    if ssl:
        for k, label in (("ssl_cert", "인증서 파일(fullchain.pem)"), ("ssl_key", "개인키 파일(privkey.pem)")):
            if not os.path.isfile(c.get(k) or ""):
                raise SetupError("HTTPS를 쓰려면 %s을 선택하세요. 지금 값: '%s'" % (label, c.get(k) or ""))
    if not (c.get("db_name") or "").strip():
        raise SetupError("DB 이름을 입력하세요 (배포할 때 이 이름으로 DB를 만듭니다).")
    if not re.fullmatch(r"[A-Za-z0-9_]+", c["db_name"].strip()):
        raise SetupError("DB 이름은 영문, 숫자, _ 만 쓸 수 있습니다 (프로젝트의 redeploy.sh 가 같은 규칙으로 검사합니다). 지금 값: '%s'"
                         % c["db_name"].strip())
    if not re.fullmatch(r"[A-Za-z0-9_]+", (c.get("db_user") or c["db_name"]).strip()):
        raise SetupError("DB 사용자는 영문, 숫자, _ 만 쓸 수 있습니다. 지금 값: '%s'" % (c.get("db_user") or "").strip())
    pw = c.get("db_pw") or ""
    if pw and (not re.fullmatch(r"[\x21-\x7e]+", pw) or "\\" in pw):
        raise SetupError("'DB 사용자 비밀번호'에는 영문·숫자·기호만 쓸 수 있습니다 (한글, 공백, 줄바꿈, 역슬래시(\\)는 안 됩니다).\n"
                         "DB 접속 파일(.properties)에 안전하게 쓸 수 없는 문자들입니다.")
    if db_external(c):
        _check_external(c)
    elif not (c.get("pg_admin_pw") or "").strip():
        raise SetupError("'DB 관리자 비밀번호'를 입력하세요 (⑩ DB).\n"
                         "DB 컨테이너를 처음 만들 때 꼭 필요하고, 비어 있으면 DB 가 시작되지 않습니다.")
    if db_external(c):
        pass   # 기존 DB: 사용자·비밀번호는 그 DB 에 이미 있는 값 (위의 일반 규칙만 적용)
    elif db_type(c) == "oracle":
        _check_oracle(c)
    else:
        pg_version(c)
        if c.get("db_mem") not in DB_MEM:
            raise SetupError("DB 메모리를 선택하세요 (2GB / 4GB / 8GB).")
    heap = _mem_mb(c.get("tomcat_mem"))
    tomcats, n = [], TOMCAT_IP_START
    for s in sites:
        for k in range(1, s["count"] + 1):
            tomcats.append(dict(site=s, name="tomcat9%s%d" % (s["name"], k), route="%s%d" % (s["name"], k),
                                ip="192.168.25.%d" % n))
            n += 1
    return dict(sites=sites, tomcats=tomcats, ssl=ssl, by_port=by_port, heap=_mem_str(heap), direct=_mem_str(max(heap // 2, 256)))


def _balancer(site, tomcats):
    members = "\n".join(
        '        BalancerMember "http://%s:8080" hcmethod=TCP hcinterval=5 hcpasses=2 hcfails=3 loadfactor=1 route=%s'
        % (t["ip"], t["route"]) for t in tomcats if t["site"] is site)
    cl = "%s-cluster" % site["name"]
    return ('    Header add Set-Cookie "ROUTEID=route.%%{BALANCER_WORKER_ROUTE}e; path=/;" env=BALANCER_ROUTE_CHANGED\n'
            '    <Proxy "balancer://%s">\n%s\n        ProxySet stickysession=ROUTEID\n    </Proxy>\n'
            '    ProxyPass        / balancer://%s/\n'
            '    ProxyPassReverse / balancer://%s/\n') % (cl, members, cl, cl)


def _vhosts(p):
    out = ["# AutoSetup 이 생성한 파일입니다. 직접 고치지 말고 AutoSetup 에서 값을 바꿔 다시 배포하세요.\n"]
    if p["by_port"]:
        out.append("# 도메인이 없어 포트로 사이트를 구분: 프로젝트 1 = 80, 프로젝트 2 = 81\nListen 81\n")
    for s in p["sites"]:
        sn = "    ServerName %s\n" % s["domain"] if s["domain"] else ""
        if p["ssl"]:
            out.append("<VirtualHost *:80>\n%s    RewriteEngine On\n"
                       "    RewriteRule ^(.*)$ https://%%{HTTP_HOST}$1 [R=301,L]\n</VirtualHost>\n" % sn)
        else:
            out.append("<VirtualHost *:%d>\n%s    DocumentRoot \"/usr/local/apache2/htdocs/%s\"\n"
                       "    ErrorLog \"logs/%s_error.log\"\n    CustomLog \"logs/%s_access.log\" common\n%s</VirtualHost>\n"
                       % (s["port"], sn, s["project"], s["name"], s["name"], _balancer(s, p["tomcats"])))
    return "\n".join(out)


def _ssl(p):
    out = [_tpl("apache/extra/httpd-ssl-common.conf")]
    for s in p["sites"]:
        out.append(
            "<VirtualHost *:443>\n    DocumentRoot \"/usr/local/apache2/htdocs/%s\"\n    ServerName %s\n"
            "    SSLEngine on\n    SSLCertificateFile    \"/usr/local/apache2/conf/fullchain.pem\"\n"
            "    SSLCertificateKeyFile \"/usr/local/apache2/conf/privkey.pem\"\n"
            "    ErrorLog  \"logs/%s_ssl_error.log\"\n"
            "    CustomLog \"logs/%s_ssl_access.log\" \"%%t %%h %%{SSL_PROTOCOL}x %%{SSL_CIPHER}x \\\"%%r\\\" %%b\"\n"
            "%s</VirtualHost>\n" % (s["project"], s["domain"], s["name"], s["name"], _balancer(s, p["tomcats"])))
    return "\n".join(out)


def _sql_str(s):
    return "'" + s.replace("'", "''") + "'"


def _arr(items):
    return "(" + " ".join(q(x) for x in items) + ")"


def db_password(c):
    return c.get("db_pw") or "%s_###" % c["db_name"].strip()   # 기존 createuser.sql 과 같은 규칙


def generate(c):
    """{상대경로: 내용(str|bytes)} 반환."""
    p = plan(c)
    db, dbu = c["db_name"].strip(), db_user(c)
    kind = db_type(c)
    pgc = db_container(c)
    files = {}

    # ---- apache
    files["conf/apache_auto/httpd.conf"] = _fill(_tpl("apache/httpd.conf"), {
        "SSL_INCLUDE": "<IfModule ssl_module>\n    Include conf/extra/httpd-ssl.conf\n</IfModule>" if p["ssl"] else ""})
    files["conf/apache_auto/mime.types"] = _tpl("apache/mime.types")
    for f in ("httpd-default.conf", "httpd-multilang-errordoc.conf"):
        files["conf/apache_auto/extra/" + f] = _tpl("apache/extra/" + f)
    files["conf/apache_auto/extra/httpd-vhosts.conf"] = _vhosts(p)
    if p["ssl"]:
        files["conf/apache_auto/extra/httpd-ssl.conf"] = _ssl(p)
        with open(c["ssl_cert"], "rb") as f:
            files["conf/apache_auto/fullchain.pem"] = f.read()
        with open(c["ssl_key"], "rb") as f:
            files["conf/apache_auto/privkey.pem"] = f.read()

    # ---- tomcat
    files["conf/tomcat_auto/setenv.sh"] = _fill(_tpl("tomcat/setenv.sh"), {"HEAP": p["heap"], "DIRECT": p["direct"]})
    for f in ("server.xml", "context.xml", "logging.properties"):
        files["conf/tomcat_auto/" + f] = _tpl("tomcat/" + f)

    # ---- db_auto.env : 환경 적용 스크립트(apply_env_auto)가 읽는 DB 정보 (KEY=VALUE, 첫 '=' 뒤가 값, 따옴표 없음, 권한 600)
    #      이 값으로 database/prop/<DB_NAME>.properties 를 만들고 DB_DEFAULT_NAME 을 바꿔 배포한다.
    #      Oracle 은 DB_SERVICE(PDB 이름)가 prop 의 database 값이 된다.
    host, port, dbval = db_endpoint(c)
    files["db_auto.env"] = ("DB_TYPE=%s\nDB_NAME=%s\nDB_USER=%s\nDB_PASSWORD=%s\nDB_HOST=%s\nDB_PORT=%d\nDB_SERVICE=%s\nDB_ORA_CONN=%s\nDB_EXTERNAL=%s\n"
                            % (kind, db, dbu, db_password(c), host, port, dbval if kind == "oracle" else "", ora_conn(c),
                               "1" if db_external(c) else ""))

    head = head_script()
    if db_external(c):   # 기존 DB 에 연결만: DB 컨테이너 쉘 없음
        db_script = None
    elif kind == "oracle":
        files.update(_oracle_files(c, head, db, dbu, pgc))
        db_script = "docker_oracle_auto.sh"
    else:
        files.update(_postgres_files(c, head, db, dbu, pgc))
        db_script = "docker_postgres_auto.sh"
    _apache_and_projects(c, p, files, head)
    order = [s for s in (db_script, "docker_loadbalancer_apache_auto.sh") if s]
    files["run_all_auto.sh"] = ("#!/bin/bash\n# 순서: DB → 아파치+톰캣%s\nset -eo pipefail\ncd \"$(dirname \"$0\")\"\n"
                                % ("  (DB 는 기존 %s:%d 에 연결만 함)" % (host, port) if db_external(c) else "") +
                           "".join('echo; echo "==================== ▶ %s"\nbash %s\n' % (s, s) for s in order) +
                           "echo; docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}'\n")
    return files


def head_script():
    return ("#!/bin/bash\n# AutoSetup 이 생성한 배포 쉘 (기존 deploy 쉘과 같은 방식)\n"
            "set -eo pipefail\ncd \"$(dirname \"$0\")\" || exit 1\nDIR=$(pwd)\n"
            "exists() { [ -n \"$(docker ps -a -q --filter \"name=^/$1$\")\" ]; }\n"
            "# Docker Hub 일시 오류(TLS handshake timeout 등)에 대비해 이미지를 미리 받고, 실패하면 4번까지 재시도\n"
            "pull() {\n"
            "  [ -n \"$(docker images -q \"$1\" 2>/dev/null)\" ] && return 0\n"
            "  for i in 1 2 3 4; do docker pull -q \"$1\" && return 0; echo \"⚠ $1 받기 실패 ($i/4) → 10초 후 재시도\"; sleep 10; done\n"
            "  echo \"✗ 이미지를 받지 못했습니다: $1 (인터넷/Docker Hub 상태 확인)\"; return 1\n"
            "}\n"
            "if [ -z \"$(docker network ls -q --filter name=^%s$)\" ]; then\n"
            "  docker network create --gateway %s --subnet %s %s\nfi\n" % (NET, GATEWAY, SUBNET, NET))


def ora_createuser_sql(c, db_user_name, password):
    """Oracle 사용자(스키마) 생성 SQL. sysdba 로 실행. 사용자가 없을 때만 만들고, 권한은 매번 다시 줌."""
    u = db_user_name.upper()
    return ("-- AutoSetup 생성: Oracle 사용자(스키마)가 없을 때만 만듦 (sqlplus / as sysdba)\n"
            "WHENEVER SQLERROR EXIT SQL.SQLCODE\nSET DEFINE OFF\n"
            "ALTER SESSION SET CONTAINER = %(svc)s;\nSET SERVEROUTPUT ON\n"
            "DECLARE n NUMBER;\nBEGIN\n"
            "  SELECT COUNT(*) INTO n FROM dba_users WHERE username = '%(u)s';\n"
            "  IF n = 0 THEN\n"
            "    EXECUTE IMMEDIATE 'CREATE USER %(u)s IDENTIFIED BY \"%(pw)s\" DEFAULT TABLESPACE USERS QUOTA UNLIMITED ON USERS';\n"
            "    DBMS_OUTPUT.PUT_LINE('사용자 %(u)s 생성');\n"
            "  ELSE\n"
            "    DBMS_OUTPUT.PUT_LINE('사용자 %(u)s 이미 있음 (비밀번호는 그대로)');\n"
            "  END IF;\nEND;\n/\n"
            "GRANT CREATE SESSION, CREATE TABLE, CREATE VIEW, CREATE SEQUENCE, CREATE PROCEDURE, CREATE TRIGGER,\n"
            "      CREATE SYNONYM, CREATE TYPE, CREATE MATERIALIZED VIEW, CREATE JOB TO %(u)s;\n"
            "EXIT\n" % dict(svc=ora_service(c), u=u, pw=password))


def _oracle_files(c, head, db, dbu, orc):
    files = {"conf/oracle_auto/createuser.sql": ora_createuser_sql(c, dbu, db_password(c))}
    # ---- docker_oracle_auto.sh  (Oracle 무료판 컨테이너. 메모리는 무료판 한도(2GB)로 Oracle 이 스스로 정함)
    files["docker_oracle_auto.sh"] = head + r'''
C=%(c)s
IMG=%(img)s
SVC=%(svc)s
pull "$IMG"
wait_db() {  # DB 가 열릴 때까지 대기 (처음 만들 때는 몇 분 걸림)
  for i in $(seq 1 300); do
    docker exec "$C" healthcheck.sh >/dev/null 2>&1 && return 0; sleep 2
  done
  echo "✗ Oracle 이 시작되지 않았습니다"; docker logs --tail 40 "$C"; return 1
}
if exists "$C"; then
  # 이미 있으면 그대로 사용 (이미지·관리자 비밀번호는 바뀌지 않음, 데이터는 볼륨 $C_data 에 있음)
  echo "$C 컨테이너가 이미 있음 → 켜져 있는지만 확인"
  docker start "$C" >/dev/null
  wait_db
else
  echo "▶ Oracle 컨테이너 생성: $C ($IMG) - 처음 시작은 몇 분 걸릴 수 있습니다"
  docker run -d --name "$C" -p %(port)d:1521 --net %(net)s --ip %(ip)s --restart always --shm-size=2g \
    -e ORACLE_PASSWORD=%(syspw)s -e TZ=Asia/Seoul \
    -v "${C}_data":%(data)s "$IMG"
  wait_db
fi
echo "▶ 사용자(스키마) 확인/생성: %(u)s @ $SVC"
docker exec -i -u oracle "$C" sqlplus -s -L / as sysdba < conf/oracle_auto/createuser.sql
echo "--- 적용된 설정"
docker exec -i -u oracle "$C" sqlplus -s -L / as sysdba <<'EOF'
SET LINESIZE 200 PAGESIZE 50 FEEDBACK OFF
COLUMN banner FORMAT A80
COLUMN username FORMAT A30
ALTER SESSION SET CONTAINER = %(svc)s;
SELECT banner FROM v$version WHERE ROWNUM = 1;
SELECT username, account_status, default_tablespace FROM dba_users WHERE username = '%(u)s';
SELECT value AS charset FROM nls_database_parameters WHERE parameter = 'NLS_CHARACTERSET';
EXIT
EOF
''' % dict(c=q(orc), img=q(ora_image(c)), svc=ora_service(c), port=DB_PORT["oracle"], net=NET, ip=IP["oracle"],
           syspw=q(c.get("pg_admin_pw") or ""), data=ORA_DATA, u=dbu.upper())
    return files


def _postgres_files(c, head, db, dbu, pgc):
    files = {}
    files["conf/postgres_auto/postgresql.conf"] = _fill(_tpl("postgres/postgresql.conf"), DB_MEM[c["db_mem"]])
    files["conf/postgres_auto/pg_hba.conf"] = _tpl("postgres/pg_hba.conf")
    files["conf/postgres_auto/extension.sql"] = _tpl("postgres/extension.sql")
    files["conf/postgres_auto/sequence.sql"] = _tpl("postgres/sequence.sql")
    files["conf/postgres_auto/createuser.sql"] = (
        "-- AutoSetup 생성: 사용자/DB 가 없을 때만 만듦\n"
        "SELECT 'CREATE USER \"%(u)s\" WITH PASSWORD ' || quote_literal(%(pw)s)\n"
        "WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %(us)s)\\gexec\n"
        "SELECT 'CREATE DATABASE \"%(d)s\" OWNER \"%(u)s\" CONNECTION LIMIT -1'\n"
        "WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = %(ds)s)\\gexec\n"
        % dict(u=dbu.replace('"', '""'), d=db.replace('"', '""'), pw=_sql_str(db_password(c)),
               us=_sql_str(dbu), ds=_sql_str(db)))

    # ---- docker_postgres_auto.sh  (docker_postgres_qa.sh 기반)
    files["docker_postgres_auto.sh"] = head + r'''
C=%(c)s
IMG=postgres-kr:%(pgv)s
# 한글 정렬 + uid/gid 를 현재 사용자와 맞춘 이미지 (없을 때만 빌드)
if [ -z "$(docker images -q $IMG 2>/dev/null)" ]; then
  cat > postgres_auto.Dockerfile <<EOF
FROM postgres:%(pgv)s
RUN ln -sf /usr/share/zoneinfo/Asia/Seoul /etc/localtime && \
  sed -i 's/# ko_KR.UTF-8 UTF-8/ko_KR.UTF-8 UTF-8/' /etc/locale.gen && locale-gen
RUN usermod  -u $(id -u) postgres
RUN groupmod -g $(id -g) postgres
ENV LANG=ko_KR.utf8 LC_COLLATE=C POSTGRES_INITDB_ARGS=--data-checksums
EOF
  pull postgres:%(pgv)s
  docker build -t $IMG -f postgres_auto.Dockerfile .
fi
wait_db() {  # 초기화가 끝나 TCP 로 접속될 때까지 대기
  for i in $(seq 1 90); do
    docker exec "$C" psql -U postgres -h localhost -tAc 'select 1' >/dev/null 2>&1 && return 0; sleep 2
  done
  echo "✗ PostgreSQL 이 시작되지 않았습니다"; docker logs --tail 30 "$C"; return 1
}
# postgres 18 부터 데이터 폴더가 /var/lib/postgresql/18/docker 로 바뀜 → 이미지에 적힌 실제 PGDATA 에 복사
put_conf() {
  PGDATA=$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$C" | sed -n 's/^PGDATA=//p')
  [ -n "$PGDATA" ] || PGDATA=/var/lib/postgresql/data
  docker cp conf/postgres_auto/postgresql.conf "$C:$PGDATA/postgresql.conf"
  docker cp conf/postgres_auto/pg_hba.conf     "$C:$PGDATA/pg_hba.conf"
}
if exists "$C"; then
  # 이미 있으면 설정만 다시 넣고 재시작 (설정이 잘못돼 DB가 멈춰 있어도 다시 배포하면 복구됨)
  echo "$C 컨테이너가 이미 있음 → 설정만 다시 적용"
  put_conf
  docker restart "$C" >/dev/null
  wait_db
else
  mkdir -p ~/disk/data
  docker run -d --name "$C" -p 5432:5432 --net %(net)s --ip %(ip)s --restart always --shm-size=8g \
    -e POSTGRES_PASSWORD=%(pgpw)s -e TZ=Asia/Seoul \
    -v ~/disk/data/pgdata:/var/lib/postgresql $IMG
  wait_db
  put_conf
  docker restart "$C" >/dev/null
  wait_db
fi
for f in createuser extension sequence; do docker cp conf/postgres_auto/$f.sql "$C:/tmp/$f.sql"; done
docker exec "$C" psql -U postgres -h localhost -v ON_ERROR_STOP=1 -f /tmp/createuser.sql
docker exec "$C" psql -U postgres -h localhost -d %(db)s -v ON_ERROR_STOP=1 -f /tmp/extension.sql
docker exec "$C" psql -U %(dbu)s -h localhost -d %(db)s -v ON_ERROR_STOP=1 -f /tmp/sequence.sql
docker exec "$C" psql -U postgres -h localhost -tAc \
  "SELECT pg_create_physical_replication_slot('standby') WHERE NOT EXISTS (SELECT 1 FROM pg_replication_slots WHERE slot_name='standby')" >/dev/null
echo "--- 적용된 설정"
docker exec "$C" psql -U postgres -h localhost -c "SELECT name, setting, unit FROM pg_settings WHERE name IN ('max_connections','shared_buffers','effective_cache_size','work_mem','max_wal_size')"
''' % dict(pgv=pg_version(c), c=q(pgc), net=NET, ip=IP["postgres"], pgpw=q(c.get("pg_admin_pw") or ""), db=q(db), dbu=q(dbu))
    return files


def _apache_and_projects(c, p, files, head):
    # ---- docker_loadbalancer_apache_auto.sh  (docker_loadbalancer_apache_qa.sh 기반)
    projects = [s["project"] for s in p["sites"]]
    apache = (c.get("apache_name") or "apache2").strip()
    mounts = " ".join("-v ~/workspace/%s/webapp:/usr/local/apache2/htdocs/%s" % (q(x), q(x)) for x in projects)
    keep = " ".join("%s:%d" % (s["name"], s["count"]) for s in p["sites"])
    for i in (1, 2):  # 프로젝트를 뺐으면(예: 2개 → 1개) 그 약칭의 톰캣은 모두 정리
        nm = (c.get("site%d_name" % i) or "").strip()
        if re.fullmatch(r"[a-z][a-z0-9]{0,9}", nm) and nm not in [s["name"] for s in p["sites"]]:
            keep += " %s:0" % nm
    files["docker_loadbalancer_apache_auto.sh"] = head + r'''
PROJECTS=%(projects)s
WAS_NM=%(nm)s
WAS_IP=%(ip)s
WAS_DR=%(dr)s
APACHE=%(apache)s
IMAGE=%(image)s

echo "▶ 최신 소스 받기 + ant 빌드"
cd ~/workspace
if [ -x ./git_pull.sh ]; then ./git_pull.sh; else echo "git_pull.sh 없음 - 건너뜀"; fi
for P in "${PROJECTS[@]}"; do (cd ~/workspace/$P && ant copy_frame); done
# 톰캣 lib 폴더로 복사할 jar 는 프로젝트 1에서 만듦
(cd ~/workspace/${PROJECTS[0]} && ant dependency_jar)
cd "$DIR"
mkdir -p ~/sharedir/logs/http

pull httpd
pull "$IMAGE"
echo "▶ 아파치 로드밸런서: $APACHE"
# 아파치는 설정·로그가 모두 바깥 폴더에 있어서 매번 새로 만들어도 잃는 것이 없음
# (포트 추가, 프로젝트 추가 같은 변경이 바로 반영되도록)
docker rm -f "$APACHE" >/dev/null 2>&1 || true
docker run -itd --restart always -p 80:80 %(p81)s-p 443:443 --net %(net)s --ip %(apip)s --name "$APACHE" --shm-size=2g \
  %(mounts)s \
  -v "$DIR"/conf/apache_auto:/usr/local/apache2/conf \
  -v ~/sharedir/logs/http:/usr/local/apache2/logs \
  -e TZ=Asia/Seoul httpd

for (( i=0; i<${#WAS_NM[@]}; i++ )); do
  N=${WAS_NM[i]}
  echo "▶ 톰캣: $N (${WAS_IP[i]}) ← ${WAS_DR[i]}"
  mkdir -p ~/sharedir/logs/"$N"
  if ! exists "$N"; then
    docker run -itd --restart always --net %(net)s --ip "${WAS_IP[i]}" --name "$N" --shm-size=2g \
      -v ~/workspace/"${WAS_DR[i]}"/webapp:/usr/local/tomcat/webapps/ROOT \
      -v ~/sharedir:/root/sharedir \
      -v ~/sharedir/logs/"$N":/usr/local/tomcat/logs \
      -e TZ=Asia/Seoul "$IMAGE"
    sleep 2
  fi
  # 설정은 매번 다시 복사 → 메모리 등 바꾸고 재배포하면 바로 반영
  docker cp conf/tomcat_auto/setenv.sh "$N":/usr/local/tomcat/bin/setenv.sh
  docker exec "$N" chmod 755 /usr/local/tomcat/bin/setenv.sh
  for f in server.xml context.xml logging.properties; do docker cp conf/tomcat_auto/$f "$N":/usr/local/tomcat/conf/$f; done
  for jar in ~/workspace/${PROJECTS[0]}/libs/*.jar; do [ -f "$jar" ] && docker cp "$jar" "$N":/usr/local/tomcat/lib; done
  docker restart "$N" >/dev/null
done

# 톰캣 대수를 줄였으면 남는 컨테이너 정리 (예: 2대 → 1대면 tomcat9usr2 삭제)
for kv in %(keep)s; do
  S=${kv%%%%:*}; K=${kv##*:}
  for N in $(docker ps -a --format '{{.Names}}'); do
    if [[ "$N" =~ ^tomcat9${S}([0-9]+)$ ]] && [ "${BASH_REMATCH[1]}" -gt "$K" ]; then
      echo "▶ 남는 톰캣 삭제: $N"; docker rm -f "$N" >/dev/null
    fi
  done
done

docker restart "$APACHE" >/dev/null
sleep 2
echo "--- 아파치 설정 검사"
docker exec "$APACHE" httpd -t
sudo chown -R "$(id -u):$(id -g)" ~/sharedir
rm -rf ~/workspace/${PROJECTS[0]}/libs

echo
echo "▶ 프로젝트별 redeploy.sh 설치 (프로젝트 폴더에 이미 있는 redeploy.sh 는 덮어씀)"
for P in "${PROJECTS[@]}"; do
  if [ -d ~/workspace/$P ]; then
    install -m 755 "$DIR"/redeploy_auto/$P.sh ~/workspace/$P/redeploy.sh && echo "  ✔ ~/workspace/$P/redeploy.sh"
  else
    echo "  ⚠ ~/workspace/$P 폴더가 없어 건너뜀"
  fi
done

echo
echo "▶ 환경 설정 적용 (SiteEnv_*.properties + DB 접속 파일) 과 확인"
RC=0
for P in "${PROJECTS[@]}"; do
  [ -d ~/workspace/$P ] && { bash "$DIR"/apply_env_auto/$P.sh %(push)s </dev/null || RC=1; }
done
rm -rf "$DIR"/apply_env_auto   # 한 번 쓰고 나면 필요 없는 파일
exit $RC
''' % dict(push="--push" if c.get("git_push") else "", projects=_arr(projects), nm=_arr(t["name"] for t in p["tomcats"]), ip=_arr(t["ip"] for t in p["tomcats"]),
           dr=_arr(t["site"]["project"] for t in p["tomcats"]), apache=q(apache),
           image=q(c.get("tomcat_image") or "tomcat:9.0.105-jdk11"), net=NET, apip=IP["apache"], mounts=mounts,
           p81="-p 81:81 " if p["by_port"] else "",
           keep=keep)

    # ---- 프로젝트별 redeploy.sh  (서버에서 각 프로젝트 폴더로 설치됨. 이 묶음 안에는 눈으로 볼 수 있게 한 벌 더 둠)
    #      redeploy.sh 는 기존 형식 그대로(git pull → ant compile → 설정 복사 → 재시작). 파일 만들기/확인/push 는 apply_env_auto/<프로젝트>.sh 가 하고 AutoSetup 이 실행한다.
    for st in p["sites"]:
        names = [t["name"] for t in p["tomcats"] if t["site"] is st]
        for tpl, out in (("project/redeploy.sh", "redeploy_auto/%s.sh"), ("project/apply_env.sh", "apply_env_auto/%s.sh")):
            text = _tpl(tpl)
            for k, v in (("PROJECT", st["project"]), ("KIND", st["kind"]),
                         ("SRCFILE", ("SiteEnv_%s.properties" % st["kind"]) if st["kind"] else ""),
                         ("BASEFILE", st.get("siteenv", "")),
                         ("RES_FROM_BASE", "1" if is_rocky_mode(c) else ""),
                         ("CONTAINERS", "\n".join('    "%s"' % n for n in names) if tpl.endswith("/redeploy.sh") else " ".join(names)),
                         ("DBENV", remote_deploy_dir(c) + "/db_auto.env")):
                text = text.replace("@@%s@@" % k, v)
            left = re.findall(r"@@[A-Z_]+@@", text)
            if left:
                raise SetupError("프로젝트 템플릿 변수가 채워지지 않았습니다: %s" % ", ".join(sorted(set(left))))
            files[out % st["project"]] = text
        # log4j2.xml: 로그 파일 이름에 프로젝트 이름. 로거 이름(@@JAVA_SRC@@)은 서버에서 SiteEnv 의 JAVA_SRC_PATH 로 채움
        files["apply_env_auto/serverinfo_%s.txt" % st["project"]] = serverinfo_text(c, st["project"])
        files["apply_env_auto/log4j2_%s.xml" % st["project"]] = _tpl("project/log4j2.xml").replace("@@PROJECT@@", st["project"])


def serverinfo_text(c, project=None):
    """서버 정보 파일(serverinfo_auto.txt) 내용. 서버의 각 프로젝트 docs 폴더에 만들어 git 에 push 한다."""
    host = (c.get("host") or "").strip()
    key_auth = c.get("auth") == "key"
    plan = None
    try:
        plan = plan(c) if (c.get("db_name") or "").strip() else None
    except Exception:
        plan = None
    L = []
    add = L.append

    def head(t):
        add("")
        add("/*" + "-" * 78)
        add(" * " + t)
        add(" *" + "-" * 76 + "*/")

    # 1. 도메인
    head("1. 도메인 주소")
    scheme = "https" if c.get("ssl") else "http"
    sites = plan["sites"] if plan else [dict(no=i, project=c.get("project%d" % i), domain=(c.get("site%d_domain" % i) or "").strip(), port=80 + i - 1)
                                        for i in (1, 2) if (c.get("project%d" % i) or "").strip()]
    for s, label in zip(sites, ("사용자", "관리자")):
        if s.get("domain"):
            url = "%s://%s" % (scheme, s["domain"])
        else:
            url = "http://%s%s" % (host, "" if s.get("port", 80) == 80 else ":%s" % s["port"])
        add("%s : %s" % (label, url))

    # 2. 서버 인프라
    head("2. 서버 인프라")
    add("[%s]" % ((project or c.get("project1") or host).strip()))
    add("    Host Public IP   : %s" % host)
    if (c.get("port") or "22") != "22":
        add("    SSH Port         : %s" % c.get("port"))
    add("    SSH User         : %s" % (c.get("user") or ""))
    if not key_auth and c.get("password"):
        add("    SSH Password     : %s" % c.get("password"))
    add("")
    add("[root 계정]")
    add("root")
    add(c.get("root_pw") or "(이번에 설정하지 않음)")
    wu = (c.get("work_user") or "").strip()
    if wu and c.get("work_pw"):
        add("")
        add("[작업 계정]")
        add(wu)
        add(c.get("work_pw"))

    # 3. 데이터베이스
    head("3. 데이터베이스 계정")
    add("계정")
    db = (c.get("db_name") or "").strip()
    ora = (c.get("db_type") or "postgres") == "oracle"
    ext = db_external(c)
    if db:
        add("")
        add("[%s]%s" % (db, ("  (Oracle%s)" if ora else "  (PostgreSQL%s)") % (", 기존 DB" if ext else "")))
        dhost = (c.get("db_host") or "").strip() if ext else host
        dport = str(c.get("db_port") or DB_PORT["oracle" if ora else "postgres"]).strip() if ext else str(DB_PORT["oracle" if ora else "postgres"])
        add("    Host : %s" % dhost)
        if ora:
            try:
                svc = (c.get("ora_ext_name") or "").strip() if ext else ora_service(c)
            except SetupError:
                svc = "?"
            sid = ext and ora_conn(c) == "sid"
            add("    %s : %s   (JDBC: jdbc:oracle:thin:@%s:%s%s%s)" % ("SID" if sid else "서비스", svc, dhost, dport, ":" if sid else "/", svc))
        else:
            add("    DB   : %s" % db)
        add("    ID   : %s" % db_user(c))
        add("    PW   : %s" % db_password(c))
        add("    PORT : %s" % dport)
        if c.get("pg_admin_pw") and not ext:
            add("")
            add("[Oracle 관리자]" if ora else "[postgres 관리자]")
            add("    ID   : %s" % ("SYS / SYSTEM" if ora else "postgres"))
            add("    PW   : %s" % c.get("pg_admin_pw"))
    else:
        add("(DB 정보를 입력하지 않아 비어 있습니다)")

    # 4. PuTTY
    head("4. Putty 접속 방법")
    if key_auth:
        add("    Key Pair File      : %s" % (os.path.basename(c.get("key_path") or "") or "(키 파일 없음)"))
    else:
        add("    비밀번호 접속 (키 파일 없음)")
    add("")
    return "\r\n".join(L) + "\r\n"


def siteenv_label(s):
    return s.get("siteenv") or "서버에서 자동 찾기"


def summary_lines(c):
    """환경정보 파일/확인창에 쓸 배치 요약."""
    p = plan(c)
    lines = []
    for s in p["sites"]:
        names = ", ".join("%s(%s)" % (t["name"], t["ip"]) for t in p["tomcats"] if t["site"] is s)
        lines.append("프로젝트 %d  %s  %s  톰캣 %d대: %s" % (
            s["no"], s["project"], ("도메인 " + s["domain"]) if s["domain"] and not p["by_port"] else "포트 %d" % s["port"],
            s["count"], names))
        lines.append("    └ 앱 환경 파일: %s,  DB 설정 이름(DB_DEFAULT_NAME): %s" % (
            ("SiteEnv_%s.properties (기준: %s)" % (s["kind"], siteenv_label(s))) if s["kind"]
            else "없음 (이름이 _WEB/_ADM 으로 끝나지 않음)", c["db_name"].strip()))
    if db_external(c):
        host, port, dbval = db_endpoint(c)
        lines.append("DB: 기존 %s 에 연결만  %s:%d  %s %s, 사용자 %s  (DB 컨테이너·사용자 생성, 복원은 하지 않음)" % (
            DB_TYPES[db_type(c)], host, port,
            ("SID" if ora_conn(c) == "sid" else "서비스") if db_type(c) == "oracle" else "DB", dbval, db_user(c)))
    elif db_type(c) == "oracle":
        lines.append("DB: Oracle  %s  컨테이너 %s, 서비스 %s, 사용자(스키마) %s" % (
            ora_image(c), db_container(c), ora_service(c), db_user(c).upper()))
    else:
        lines.append("DB: PostgreSQL %s  컨테이너 %s, DB %s, 사용자 %s" % (pg_version(c), db_container(c), c["db_name"].strip(), db_user(c)))
    lines.append("배포 파일은 서버의 ~/%s 에 '_auto' 이름으로 추가됩니다 (기존 파일은 그대로)." % remote_deploy_dir(c))
    return p, lines


def write_preview(c, out_dir):
    files = generate(c)
    for rel, data in files.items():
        path = os.path.join(out_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(data, bytes) else "w"
        with open(path, mode, **({} if mode == "wb" else {"encoding": "utf-8", "newline": "\n"})) as f:
            f.write(data)
    return files
