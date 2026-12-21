"""서버 셋팅 단계 정의. 각 단계는 (키, 제목, 함수(remote, cfg, log))."""
import io
import os
import re
import shlex
import tarfile
import tempfile
import time

import deploygen
from sshrunner import SetupError

q = shlex.quote
APT = "apt-get -y -o DPkg::Lock::Timeout=600 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold"
DNF = "dnf -y"

# 서버 OS 감지: Ubuntu/Debian → OS=deb, Rocky/RHEL/Alma/CentOS → OS=rhel
DETECT = """
. /etc/os-release
case " $ID $ID_LIKE " in
  *" debian "*|*" ubuntu "*) OS=deb ;;
  *" rhel "*|*" fedora "*|*" centos "*|*" rocky "*) OS=rhel ;;
  *) echo "✗ 지원하지 않는 OS: $PRETTY_NAME (Ubuntu / Rocky Linux 지원)"; exit 1 ;;
esac
echo "서버 OS: $PRETTY_NAME"
"""


def _projects(c):
    return [p.strip() for p in (c["project1"], c["project2"]) if p.strip()]


def _list(s):
    return [x.strip() for x in s.replace("\n", ",").split(",") if x.strip()]


def _os_script(body, **kw):
    kw.setdefault("apt", APT)
    kw.setdefault("dnf", DNF)
    return DETECT + body % kw


# 1 ------------------------------------------------------------------
def step_root_pw(r, c, log):
    if not c["root_pw"]:
        log("root 비밀번호가 비어 있어 건너뜁니다.")
        return
    r.run_script("echo %s | chpasswd && echo 'root 비밀번호 설정 완료'" % q("root:" + c["root_pw"]),
                 as_root=True, title="root 비밀번호 설정")


# 2 ------------------------------------------------------------------
def step_user(r, c, log):
    body = """
U=%(u)s
# Ubuntu는 sudo 그룹, Rocky는 wheel 그룹이 sudo 권한
if [ "$OS" = rhel ]; then SUDO_GROUP=wheel; else SUDO_GROUP=sudo; fi
if id "$U" >/dev/null 2>&1; then
  echo "계정 $U 이미 있음"
else
  useradd -m -s /bin/bash "$U"
  echo "계정 $U 생성"
fi
if [ -n %(pw)s ]; then echo "$U:"%(pw)s | chpasswd; echo "$U 비밀번호 설정"; fi
usermod -a -G "$SUDO_GROUP" "$U"
"""
    if c["nopasswd"]:
        body += """
echo "$U ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-autosetup-$U
chmod 440 /etc/sudoers.d/90-autosetup-$U
visudo -cf /etc/sudoers.d/90-autosetup-$U || { rm -f /etc/sudoers.d/90-autosetup-$U; exit 1; }
echo "$U sudo 비밀번호 생략 설정"
"""
    r.run_script(_os_script(body, u=q(c["work_user"]), pw=q(c["work_pw"])), as_root=True, title="작업 계정 설정")


# 3 ------------------------------------------------------------------
def step_apt(r, c, log):
    r.run_script(_os_script("""
if [ "$OS" = deb ]; then
  %(apt)s update
  %(apt)s install zip unzip git curl sshpass
  %(apt)s upgrade
  [ -f /var/run/reboot-required ] && echo "※ 커널 등이 업데이트되어 재부팅이 권장됩니다 (셋팅 완료 후 sudo reboot)"
else
  # sshpass 는 EPEL 저장소에 있음
  %(dnf)s install epel-release dnf-plugins-core
  # Rocky 기본 curl-minimal 과 curl 패키지가 충돌하므로 curl 명령이 없을 때만 설치
  %(dnf)s install zip unzip git sshpass tar which
  command -v curl >/dev/null || %(dnf)s install curl-minimal
  %(dnf)s upgrade
  %(dnf)s install dnf-utils >/dev/null 2>&1 || true
  needs-restarting -r >/dev/null 2>&1 || echo "※ 커널 등이 업데이트되어 재부팅이 권장됩니다 (셋팅 완료 후 sudo reboot)"
fi
true
"""), as_root=True, title="리눅스 업데이트")


# 4 ------------------------------------------------------------------
def step_locale(r, c, log):
    body = """
LOC=%(loc)s
if [ "$OS" = deb ]; then
  %(apt)s install locales
  %(apt)s install language-pack-${LOC%%%%_*} || true
"""
    if c["remove_en"]:
        body += "  sed -i -E 's/^(en_[A-Z]{2}[^ ]* )/# \1/' /etc/locale.gen\n"
    body += """  sed -i -E "s/^# *(${LOC} )/\1/" /etc/locale.gen
  grep -q "^${LOC} " /etc/locale.gen || echo "${LOC} ${LOC#*.}" >> /etc/locale.gen
  locale-gen
  update-locale LANG="$LOC"
  echo '--- /etc/default/locale'; cat /etc/default/locale
else
  %(dnf)s install glibc-langpack-${LOC%%%%_*}
  localectl set-locale LANG="$LOC" || echo "LANG=$LOC" > /etc/locale.conf
  echo '--- /etc/locale.conf'; cat /etc/locale.conf
fi
"""
    if c["timezone"]:
        body += "timedatectl set-timezone %(tz)s || ln -sf /usr/share/zoneinfo/%(tz)s /etc/localtime\n"
    body += "date\n"
    r.run_script(_os_script(body, loc=q(c["locale"] or "ko_KR.UTF-8"), tz=q(c["timezone"])),
                 as_root=True, title="로케일 설정")


# 5 ------------------------------------------------------------------
def step_java(r, c, log):
    r.run_script(_os_script("""
if [ "$OS" = deb ]; then
  %(apt)s install openjdk-11-jdk-headless
  %(apt)s install ant maven
  ALT=update-alternatives
else
  # Rocky 9 최신 버전은 java-11-openjdk 가 빠졌을 수 있어 없으면 Adoptium(Temurin) 11 사용
  if ! %(dnf)s install java-11-openjdk-devel; then
    echo "java-11-openjdk 없음 → Temurin 11 저장소 추가"
    cat > /etc/yum.repos.d/adoptium.repo <<'REPO'
[Adoptium]
name=Adoptium
baseurl=https://packages.adoptium.net/artifactory/rpm/rhel/$releasever/$basearch
enabled=1
gpgcheck=1
gpgkey=https://packages.adoptium.net/artifactory/api/gpg/key/public
REPO
    %(dnf)s install temurin-11-jdk
  fi
  %(dnf)s install ant || %(dnf)s --enablerepo=crb install ant
  %(dnf)s install maven || %(dnf)s --enablerepo=crb install maven
  ALT=alternatives
fi
# maven 설치 시 Java 17 등이 같이 깔려 기본값이 바뀌므로 11로 고정
JH=""
for d in /usr/lib/jvm/java-11-openjdk* /usr/lib/jvm/temurin-11-jdk*; do
  if [ -x "$d/bin/javac" ]; then JH=$(readlink -f "$d"); break; fi
done
[ -n "$JH" ] || { echo "✗ Java 11 경로를 찾지 못함"; ls /usr/lib/jvm; exit 1; }
$ALT --set java  "$JH/bin/java"
$ALT --set javac "$JH/bin/javac"
sed -i '/^JAVA_HOME=/d' /etc/environment
echo "JAVA_HOME=$JH" >> /etc/environment
echo "JAVA_HOME=$JH" > /etc/mavenrc
JV=$(java -version 2>&1)
echo "$JV"
[[ "$JV" == *'version "11'* ]] || { echo "✗ 기본 Java가 11이 아닙니다"; exit 1; }
JAVA_HOME="$JH" mvn -v
ant -version
"""), as_root=True, title="Java/Ant/Maven 설치")


# 6 ------------------------------------------------------------------
def step_docker(r, c, log):
    # Ubuntu: deploy/docker_install.sh 와 같은 docker.io 패키지
    # Rocky: docker 공식 저장소의 docker-ce (기본 podman 과 충돌하는 패키지는 교체)
    r.run_script(_os_script("""
U=%(u)s
DV=$(docker --version 2>&1 || true)
if ! command -v docker >/dev/null || [[ "${DV,,}" == *podman* ]]; then
  if [ "$OS" = deb ]; then
    %(apt)s install docker.io
  else
    %(dnf)s install dnf-plugins-core
    dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
    %(dnf)s install --allowerasing docker-ce docker-ce-cli containerd.io docker-compose-plugin
  fi
fi
if [ "$OS" = deb ]; then
  %(apt)s install docker-compose-v2 || %(apt)s install docker-compose || true
fi
systemctl enable --now docker
setcap 'cap_net_bind_service=+ep' "$(command -v docker)" || true
usermod -aG docker "$U"
chmod 666 /var/run/docker.sock
docker --version
""", u=q(c["work_user"])), as_root=True, title="Docker 설치")


# 7 ------------------------------------------------------------------
def _git_target(c):
    return "%s@%s" % (c["git_user"], c["git_host"])


def step_sshkey(r, c, log):
    r.run_script("""
T=%(t)s
export SSHPASS=%(pw)s
SSHOPT="-o StrictHostKeyChecking=accept-new -o ConnectTimeout=15"
mkdir -p ~/.ssh && chmod 700 ~/.ssh
KEY=~/.ssh/id_ed25519
if [ ! -f "$KEY" ] && [ -f ~/.ssh/id_rsa ]; then KEY=~/.ssh/id_rsa; fi
if [ ! -f "$KEY" ]; then
  ssh-keygen -t ed25519 -N '' -f "$KEY" -q
  echo "SSH 키 생성: $KEY"
fi
if ssh $SSHOPT -o BatchMode=yes -i "$KEY" "$T" true </dev/null 2>/dev/null; then
  echo "이미 $T 에 키가 등록되어 있음"
else
  if [ -z "$SSHPASS" ]; then echo "Git 서버 비밀번호가 비어 있습니다"; exit 1; fi
  sshpass -e ssh-copy-id $SSHOPT -i "$KEY.pub" "$T" </dev/null
  ssh $SSHOPT -o BatchMode=yes -i "$KEY" "$T" true </dev/null
  echo "$T 키 접속 확인 완료"
fi
""" % {"t": q(_git_target(c)), "pw": q(c["git_pw"])}, title="SSH 키 등록")


# 8 ------------------------------------------------------------------
def step_clone(r, c, log):
    base = "%s:%s" % (_git_target(c), c["git_base"].rstrip("/"))
    repos = [c["fw_repo"]] + _list(c["extra_repos"]) + _projects(c)
    body = """
BASE=%(base)s
export GIT_SSH_COMMAND="ssh -o StrictHostKeyChecking=accept-new"
clone() {
  if [ -d "$2/.git" ]; then echo "이미 있음(건너뜀): $2"; return 0; fi
  if [ -e "$2" ] && [ -n "$(ls -A "$2" 2>/dev/null)" ]; then echo "폴더가 이미 있고 git 저장소가 아님: $2"; return 1; fi
  echo "▶ git clone $BASE/$1"
  git clone "$BASE/$1" "$2" </dev/null
}
clone workspace "$HOME/workspace"
""" % {"base": q(base)}
    for repo in repos:
        if repo:
            body += 'clone %s "$HOME/workspace/"%s\n' % (q(repo), q(repo))
    body += "ls -la ~/workspace\n"
    r.run_script(body, title="Git clone")


# 9 ------------------------------------------------------------------
def step_build(r, c, log):
    # 매뉴얼 순서: sapjco3 설치 → workspace install -N → 프레임워크 install → 프로젝트 compile
    # sapjco3.jar 는 프레임워크 저장소의 libs/sapjco3 폴더에 들어 있음 (clone 하면 생김, 경로 고정)
    body = """
MVN="mvn -B -ntp"
SAP=~/workspace/%(fw)s/libs/sapjco3
if [ -f "$SAP/sapjco3.jar" ]; then
  echo "▶ sapjco3 설치: $SAP"
  cd "$SAP"
  $MVN install:install-file -Dfile=sapjco3.jar -DgroupId=com.sap -DartifactId=sapjco -Dversion=3 -Dpackaging=jar -DgeneratePom=true
else
  echo "⚠ $SAP/sapjco3.jar 가 없어 sapjco3 설치를 건너뜁니다. 프레임워크 빌드가 sapjco를 쓰면 아래에서 실패합니다."
fi
echo "▶ workspace: mvn clean install -N"
cd ~/workspace
$MVN clean install -N
echo "▶ %(fw)s: mvn clean install"
cd ~/workspace/%(fw)s
$MVN clean install
""" % {"fw": q(c["fw_repo"])}
    for p in _projects(c):
        body += 'echo "▶ %(p)s: mvn clean compile"\ncd ~/workspace/%(p)s\n$MVN clean compile\n' % {"p": q(p)}
    r.run_script(body, title="Maven 빌드")


# 10 -----------------------------------------------------------------
def _deploy_template(r, c, log):
    """화면의 변수로 배포 파일을 만들어 서버의 프로젝트 1 deploy 폴더에 '_auto' 이름으로 추가하고 run_all_auto.sh 실행."""
    files = deploygen.generate(c)
    p, lines = deploygen.summary_lines(c)
    log("배포 구성 (변수로 생성):")
    for line in lines:
        log("  " + line)
    log("  톰캣 메모리 %s, DB 메모리 %s, HTTPS %s" % (
        p["heap"], "Oracle 무료판 한도(2GB)" if deploygen.db_type(c) == "oracle" else c.get("db_mem"), "사용" if p["ssl"] else "안 함"))
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel, data in sorted(files.items()):
            raw = data if isinstance(data, bytes) else data.encode("utf-8")
            info = tarfile.TarInfo(rel)
            info.size, info.mtime = len(raw), int(time.time())
            if not deploygen.is_auto_path(rel):   # 기존 deploy 파일을 덮어쓰는 일이 없도록 이중 확인
                raise SetupError("배포 묶음에 _auto 이름이 아닌 파일이 있습니다: %s" % rel)
            secret = rel == "db_auto.env" or rel.endswith("createuser_auto.sql") or rel.endswith("_auto/createuser.sql")
            info.mode = 0o755 if rel.endswith(".sh") else (0o600 if secret else 0o644)
            tar.addfile(info, io.BytesIO(raw))
    tmp = os.path.join(tempfile.gettempdir(), "autosetup-deploy.tgz")
    with open(tmp, "wb") as f:
        f.write(buf.getvalue())
    try:
        r.upload(tmp, "autosetup-deploy.tgz")
    finally:
        os.remove(tmp)
    ddir = deploygen.remote_deploy_dir(c)
    log("배포 파일 %d개를 서버 ~/%s 에 추가합니다 (이름 끝에 _auto, 기존 파일은 그대로)." % (len(files), ddir))
    # 기존 deploy 폴더의 파일은 그대로 두고, _auto 이름의 파일만 추가/덮어씀 (아파치가 conf_auto 폴더를 마운트하고 있어서 폴더를 지우지 않음)
    r.run_script("""
D=~/%(d)s
mkdir -p "$D"
tar -xzf ~/autosetup-deploy.tgz -C "$D"
rm -f ~/autosetup-deploy.tgz
echo "추가된 파일 (%(d)s):"
cd "$D" && find . -name '*_auto*' -type f | sort | sed 's/^/  /'
bash "$D/run_all_auto.sh" </dev/null
""" % {"d": ddir}, title="배포")


def step_deploy(r, c, log):
    if c.get("deploy_mode", "template") == "template":
        return _deploy_template(r, c, log)
    scripts = [s.replace(" ", "") for s in c["scripts"] if s.strip()]
    if not scripts:
        log("실행할 배포 쉘이 없어 건너뜁니다.")
        return
    ddir = c["deploy_dir"].strip() or (_projects(c)[0] + "/deploy" if _projects(c) else "")
    body = """
DDIR=%(ddir)s
case "$DDIR" in /*) ;; "~/"*) DDIR="$HOME/${DDIR#\\~/}" ;; *) DDIR="$HOME/workspace/$DDIR" ;; esac
resolve() {
  local n="$1" p
  case "$n" in
    /*) p="$n" ;;
    "~/"*) p="$HOME/${n#\\~/}" ;;
    *) if [ -f "$DDIR/$n" ]; then p="$DDIR/$n"
       elif [ -f "$HOME/workspace/$n" ]; then p="$HOME/workspace/$n"
       else
         mapfile -t found < <(find "$HOME/workspace" -type f -name "$(basename "$n")" -not -path '*/.git/*' 2>/dev/null)
         if [ ${#found[@]} -eq 1 ]; then p="${found[0]}"
         elif [ ${#found[@]} -gt 1 ]; then
           echo "✗ $n 이(가) 여러 곳에 있습니다. 배포 폴더나 전체 경로를 지정하세요:" >&2
           printf '   %%s\\n' "${found[@]}" >&2; return 1
         else echo "✗ $n 을(를) 찾을 수 없습니다 (배포 폴더: $DDIR)" >&2; return 1
         fi
       fi ;;
  esac
  [ -f "$p" ] || { echo "✗ 파일 없음: $p" >&2; return 1; }
  echo "$p"
}
""" % {"ddir": q(ddir)}
    body += "PATHS=()\n"
    for s in scripts:
        body += "P=$(resolve %s) || exit 1; PATHS+=(\"$P\")\n" % q(s)
    body += """
for P in "${PATHS[@]}"; do
  D=$(dirname "$P")
"""
    if c["fix_crlf"]:
        body += """  for f in "$D"/*.sh "$D"/conf/*/*.sh; do
    [ -f "$f" ] && grep -q $'\\r' "$f" && sed -i 's/\\r$//' "$f" && echo "CRLF→LF 변환: $f"
  done
"""
    body += """  chmod +x "$D"/*.sh
  # 쉘이 참조하는 ~/workspace/폴더 존재 확인
  for w in $(grep -v '^[[:space:]]*#' "$P" | grep -o '~/workspace/[A-Za-z0-9_.-]*' | sort -u); do
    [ -e "$HOME/${w#\\~/}" ] || echo "⚠ 경고: $(basename "$P") 가 참조하는 $w 폴더가 없습니다"
  done
done
for P in "${PATHS[@]}"; do
  echo ""
  echo "==================== ▶ $P"
  bash "$P" </dev/null || { echo "✗ $P 실패"; exit 1; }
done
docker ps
"""
    r.run_script(body, title="배포 쉘 실행")


# 11 -----------------------------------------------------------------
def step_restore(r, c, log):
    bk = c["backup"].strip()
    if not bk:
        log("백업 파일이 지정되지 않아 건너뜁니다.")
        return
    if deploygen.db_external(c):   # 기존(외부) DB 의 데이터를 지우는 일이 없도록 복원하지 않음
        log("⚠ DB 위치가 '기존 DB 에 연결'이라 복원은 하지 않습니다.")
        return
    if os.path.isfile(bk):  # PC의 파일 → 서버 홈으로 업로드
        name = os.path.basename(bk)
        log("백업 파일 업로드: %s (%.1f MB)" % (bk, os.path.getsize(bk) / 1048576))
        r.upload(bk, name, progress=lambda d, t: log("  업로드 %d%% (%.1f/%.1f MB)" % (
            d * 100 // max(t, 1), d / 1048576, t / 1048576)))
        log("업로드 완료")
        bk = name
    if deploygen.db_type(c) == "oracle":
        return _restore_oracle(r, c, log, bk)
    r.run_script("""
cd ~
F=%(f)s
case "$F" in "~/"*) F="$HOME/${F#\\~/}" ;; esac
[ -f "$F" ] || { echo "✗ 백업 파일 없음: $F (홈 경로에 두거나 전체 경로 입력)"; exit 1; }
[ -s "$F" ] || { echo "✗ 백업 파일이 비어 있습니다: $F"; exit 1; }
C=%(c)s
[ "$(docker inspect -f '{{.State.Running}}' "$C" 2>/dev/null)" = true ] || { echo "✗ 실행 중인 컨테이너 $C 없음"; exit 1; }
for i in $(seq 1 60); do docker exec "$C" pg_isready -q && break; sleep 2; done
echo "▶ pg_restore $F → $C / %(db)s"
OUT=$(mktemp)
RC=0
docker exec -i "$C" pg_restore --username %(u)s --dbname %(db)s --no-owner --no-privileges --clean --if-exists --verbose < "$F" 2>&1 | tee "$OUT" || RC=$?
# 확장(pgcrypto, pg_trgm 등)은 postgres 계정 소유라 '소유주' 오류가 나는데 데이터 복원과 무관하므로 제외
REAL=$(grep -E 'pg_restore: (오류|error):' "$OUT" | grep -vE '확장 모듈의 소유주|must be owner of extension' || true)
rm -f "$OUT"
if [ $RC -ne 0 ] && [ -n "$REAL" ]; then
  echo "✗ pg_restore 실패 - 아래 오류 확인:"; echo "$REAL"; exit 1
fi
[ $RC -ne 0 ] && echo "⚠ 확장 모듈 소유주 오류만 있어 무시했습니다 (데이터 복원과 무관)"
echo "DB 복원 완료"
""" % {"f": q(bk), "c": q(deploygen.db_container(c)), "u": q(deploygen.db_user(c)), "db": q(c["db_name"])},
        title="DB 복원")


def _restore_oracle(r, c, log, bk):
    """Oracle Data Pump 덤프(.dmp, expdp 로 만든 것)를 우리 사용자(스키마)에 impdp 로 복원."""
    dest = deploygen.db_user(c).upper()
    src = (c.get("ora_src_schema") or "").strip().upper() or dest
    if not re.fullmatch(deploygen.ORA_NAME_RE, src):
        raise SetupError("원본 스키마 이름은 영문으로 시작하고 영문·숫자·_ 만 쓸 수 있습니다. 지금 값: '%s'" % src)
    pw = c.get("pg_admin_pw") or ""
    if not re.fullmatch(deploygen.ORA_PW_RE, pw):
        raise SetupError("Oracle 복원에는 'DB 관리자 비밀번호'(SYSTEM)가 필요합니다 (영문으로 시작, 영문·숫자·_ # $, 8~30자).")
    svc = deploygen.ora_service(c)
    log("Oracle 복원: 원본 스키마 %s → %s (서비스 %s)" % (src, dest, svc))
    r.run_script("""
cd ~
F=%(f)s
case "$F" in "~/"*) F="$HOME/${F#\\~/}" ;; esac
[ -f "$F" ] || { echo "✗ 백업 파일 없음: $F (홈 경로에 두거나 전체 경로 입력)"; exit 1; }
[ -s "$F" ] || { echo "✗ 백업 파일이 비어 있습니다: $F"; exit 1; }
C=%(c)s
[ "$(docker inspect -f '{{.State.Running}}' "$C" 2>/dev/null)" = true ] || { echo "✗ 실행 중인 컨테이너 $C 없음"; exit 1; }
for i in $(seq 1 150); do docker exec "$C" healthcheck.sh >/dev/null 2>&1 && break; sleep 2; done
D=%(data)s/autosetup_dp
docker exec -u oracle "$C" mkdir -p "$D"
echo "▶ 덤프 파일을 컨테이너로 복사: $F"
docker cp "$F" "$C:$D/autosetup_restore.dmp"
docker exec -u root "$C" chmod 644 "$D/autosetup_restore.dmp"
docker exec -i -u oracle "$C" sqlplus -s -L / as sysdba <<EOF
WHENEVER SQLERROR EXIT SQL.SQLCODE
ALTER SESSION SET CONTAINER = %(svc)s;
CREATE OR REPLACE DIRECTORY AUTOSETUP_DP AS '$D';
EXIT
EOF
echo "▶ impdp %(src)s → %(dest)s"
ORA_PW=%(pw)s
OUT=$(mktemp)
set +e
# 테이블스페이스는 우리 사용자의 기본(USERS)으로 (원본 서버의 테이블스페이스가 없어도 되게), 이미 있는 테이블은 바꿔 넣음
docker exec -u oracle "$C" impdp "system/$ORA_PW@//localhost:1521/%(svc)s" directory=AUTOSETUP_DP \\
  dumpfile=autosetup_restore.dmp logfile=autosetup_restore.log schemas=%(src)s %(remap)s \\
  transform=segment_attributes:n table_exists_action=replace 2>&1 | tee "$OUT"
RC=${PIPESTATUS[0]}
set -e
docker exec -u root "$C" rm -f "$D/autosetup_restore.dmp"
# ORA-31684: 이미 있는 객체(사용자 등) / ORA-39082: 컴파일 경고 → 데이터 복원과 무관
REAL=$(grep -E '^ORA-[0-9]+' "$OUT" | grep -vE '^ORA-(31684|39082)' | sort | uniq -c | sort -rn | head -20 || true)
rm -f "$OUT"
if [ "$RC" -ne 0 ] && [ "$RC" -ne 5 ]; then
  echo "✗ impdp 실패 (종료 코드 $RC)"; [ -n "$REAL" ] && echo "$REAL"
  echo "  덤프가 expdp(Data Pump)로 만든 것인지, 원본 스키마 이름이 맞는지 확인하세요 (exp 로 만든 옛 덤프는 imp 가 필요)"
  exit 1
fi
if [ -n "$REAL" ]; then
  echo "⚠ 복원은 끝났지만 오류가 있었습니다 (권한·없는 사용자 참조 등은 보통 무시해도 됨). 개수 / 오류:"
  echo "$REAL"
fi
echo "DB 복원 완료 (Oracle %(dest)s)"
""" % {"f": q(bk), "c": q(deploygen.db_container(c)), "data": deploygen.ORA_DATA, "svc": svc, "src": src, "dest": dest,
       "pw": q(pw), "remap": "remap_schema=%s:%s" % (src, dest) if src != dest else ""},
        title="DB 복원 (Oracle)")


STEPS = [
    ("root_pw", "root 비밀번호 설정", step_root_pw),
    ("user", "작업 계정 / sudo 설정", step_user),
    ("apt", "리눅스 업데이트 (update, zip, unzip, upgrade)", step_apt),
    ("locale", "로케일 / 시간대", step_locale),
    ("java", "Java 11·Ant·Maven", step_java),
    ("docker", "Docker 설치", step_docker),
    ("sshkey", "SSH 키 생성 → Git 서버 등록", step_sshkey),
    ("clone", "저장소 clone (workspace 등)", step_clone),
    ("build", "Maven 빌드 (sapjco3 → install -N → install → compile)", step_build),
    ("deploy", "배포 쉘 실행 (Docker 컨테이너)", step_deploy),
    ("restore", "DB 백업 복원 (PostgreSQL · Oracle)", step_restore),
]

# 이 단계 다음에는 재접속 (새 계정/그룹, JAVA_HOME 반영)
RECONNECT_AFTER = {"user", "java", "docker"}

TESTED_OS = {"ubuntu": ("24.04",), "rocky": ("9",)}   # 이 프로그램으로 실제 셋팅을 시험해 본 OS 버전


def check_os(r, log):
    """접속한 서버의 OS 버전을 로그에 보여 줌. 시험하지 않은 버전이면 경고만 하고 막지는 않음."""
    try:
        _, out = r.run_raw(". /etc/os-release; echo \"$ID|$VERSION_ID|$PRETTY_NAME\"")
        os_id, ver, pretty = (out.strip().splitlines()[-1].split("|") + ["", "", ""])[:3]
    except Exception:
        return
    tested = TESTED_OS.get(os_id)
    if tested is None:
        log("⚠ 서버 OS: %s — 이 프로그램이 지원하지 않는 OS 일 수 있습니다 (Ubuntu / Rocky Linux 지원)." % pretty)
    elif ver.split(".")[0] in tested or ver in tested:
        log("✔ 서버 OS: %s — 시험해 본 버전입니다." % pretty, "ok")
    else:
        log("⚠ 서버 OS: %s — 검증되지 않은 버전입니다. 셋팅은 진행되지만 %s %s 에서만 시험했으니 단계가 실패할 수 있습니다." % (
            pretty, os_id, ", ".join(tested)))
