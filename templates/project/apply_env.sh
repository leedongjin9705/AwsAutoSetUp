#!/bin/bash
# =====================================================================
# AutoSetup 이 배포하면서 실행하는 환경 적용 스크립트        프로젝트: @@PROJECT@@
#  - 프로젝트의 ./redeploy.sh (기존 형식) 는 git pull / 컴파일 / 설정 복사 / 재시작만 합니다.
#    이 스크립트는 그 전에 필요한 파일을 AutoSetup 이 만들고 확인하는 부분입니다. (AutoSetup 이 실행, 직접 고치지 마세요)
#  - 하는 일
#      1) SiteEnv_@@KIND@@.properties 만들기   (기준 SiteEnv 를 복사하고 DB_DEFAULT_NAME 줄만 바꿈. 기준 파일은 화면에서 고르거나 자동으로 찾음)
#      2) database/prop/<DB이름>.properties 만들기   (DB 접속 정보: 호스트·포트·DB·사용자·비밀번호. PostgreSQL / Oracle)
#      3) 만든 SiteEnv 를 webapp/WEB-INF/classes/SiteEnv.properties 로 적용
#      4) 톰캣 컨테이너를 한 대씩 재시작하며 기동 확인, 마지막에 DB 설정/연결 확인
#      5) --push 를 붙이면 redeploy.sh, SiteEnv_*.properties, DB 접속 prop 파일, deploy 폴더의 *_auto 파일을
#         git 에 커밋하고 push (db_auto.env 는 제외)
#  - DB 정보는 AutoSetup 이 만든 @@DBENV@@ 에서 읽습니다.
# =====================================================================
PROJECT=@@PROJECT@@
SELF="$(cd "$(dirname "$0")" && pwd)"
cd "$HOME/workspace/$PROJECT" || exit 1
KIND=@@KIND@@
CONTAINERS=(@@CONTAINERS@@)
DBENV="$HOME/@@DBENV@@"
PUSH=0
for a in "$@"; do case "$a" in --push) PUSH=1 ;; esac; done
FAIL=0
ok()   { echo "  ✔ $*"; }
bad()  { echo "  ✗ $*"; FAIL=1; }
warn() { echo "  ⚠ $*"; }

echo "=== $PROJECT 환경 적용 ==="

# ---------------------------------------------------------------- DB 정보 읽기
envget() { [ -f "$DBENV" ] && grep -m1 "^$1=" "$DBENV" | cut -d= -f2- | tr -d '\r'; }
DB_NAME=$(envget DB_NAME); DB_USER=$(envget DB_USER); DB_PASSWORD=$(envget DB_PASSWORD)
DB_HOST=$(envget DB_HOST); DB_PORT=$(envget DB_PORT)
DB_TYPE=$(envget DB_TYPE); DB_SERVICE=$(envget DB_SERVICE)
DB_ORA_CONN=$(envget DB_ORA_CONN); DB_EXTERNAL=$(envget DB_EXTERNAL)
: "${DB_TYPE:=postgres}"; : "${DB_ORA_CONN:=service}"
if [ ! -f "$DBENV" ]; then
  warn "DB 정보 파일($DBENV)이 없어 DB 설정은 바꾸지 않습니다."
  DB_NAME=""
fi
if ! [[ "$DB_NAME" =~ ^[A-Za-z0-9_]*$ && "${DB_USER:-x}" =~ ^[A-Za-z0-9_]+$ && "${DB_PORT:-5432}" =~ ^[0-9]+$ \
        && "$DB_TYPE" =~ ^(postgres|oracle)$ && "$DB_SERVICE" =~ ^[A-Za-z0-9_.\$#]*$ && "$DB_ORA_CONN" =~ ^(sid|service)$ \
        && "$DB_HOST" =~ ^[A-Za-z0-9.-]*$ ]]; then
  bad "DB 정보 형식이 올바르지 않습니다 ($DBENV)"; exit 1
fi
if [ "$DB_TYPE" = oracle ] && [ -n "$DB_NAME" ] && [ -z "$DB_SERVICE" ]; then
  bad "Oracle 서비스 이름(DB_SERVICE)이 없습니다 ($DBENV)"; exit 1
fi
[ -n "$DB_NAME" ] && { : "${DB_USER:=$DB_NAME}"; [ "$DB_TYPE" = oracle ] && : "${DB_PORT:=1521}"; : "${DB_PORT:=5432}"; }

# ---------------------------------------------------------------- [1/3] SiteEnv 파일
OUT=""
RES=src/main/resources            # DB 접속 prop, log4j2.xml 을 만드는 소스 쪽 폴더
RES_FROM_BASE=@@RES_FROM_BASE@@   # 1 = 로키 리눅스 모드 (기준 파일이 있는 폴더를 리소스 폴더로 씀)
if [ -z "$KIND" ]; then
  echo "[1/3] SiteEnv: 건너뜀"
  warn "프로젝트 이름이 _WEB 또는 _ADM 으로 끝나지 않아 SiteEnv 파일은 만들지 않습니다."
else
  OUT="SiteEnv_${KIND}.properties"
  echo "[1/3] $OUT 만들기"
  # 프로젝트의 SiteEnv.properties 를 그대로 복사하고, DB_DEFAULT_NAME 줄만 우리가 만든 DB 이름으로 바꿈 (다른 줄·줄바꿈은 그대로)
  # 기준 파일 위치는 프로젝트마다 다름 → 셋팅 화면 ⑧ 'SiteEnv 기준' 에서 고른 파일, 비어 있으면 자동으로 찾음
  BASE_PICK="@@BASEFILE@@"
  siteenv_list() {   # 프로젝트 안의 SiteEnv*.properties (빌드 결과·테스트·우리가 만드는 파일 제외)
    find . -type f -name 'SiteEnv*.properties' -not -path './.git/*' -not -path '*/target/*' -not -path '*/build/*' \
      -not -path '*/WEB-INF/classes/*' -not -path '*/test/*' -not -name 'SiteEnv_user.properties' \
      -not -name 'SiteEnv_adm.properties' 2>/dev/null | sed 's|^\./||' | sort
  }
  BASE=""
  if [ -n "$BASE_PICK" ]; then
    if [ -f "$BASE_PICK" ]; then BASE="$BASE_PICK"
    else
      bad "셋팅 화면에서 고른 SiteEnv 기준 파일이 없습니다 ($PROJECT/$BASE_PICK). 이 프로젝트에 있는 파일:"
      siteenv_list | sed 's/^/      /'; exit 1
    fi
  else
    for f in src/main/resources/SiteEnv.properties src/SiteEnv.properties resources/SiteEnv.properties \
             conf/SiteEnv.properties config/SiteEnv.properties; do
      [ -f "$f" ] && { BASE="$f"; break; }
    done
    if [ -z "$BASE" ]; then
      mapfile -t CANDS < <(siteenv_list | grep -E '(^|/)SiteEnv\.properties$')
      if [ ${#CANDS[@]} -eq 1 ]; then BASE="${CANDS[0]}"
      elif [ ${#CANDS[@]} -gt 1 ]; then
        bad "SiteEnv.properties 가 여러 개라 자동으로 고를 수 없습니다. 셋팅 화면 ⑧ 'SiteEnv 기준' 에서 하나를 고르세요:"
        printf '      %s\n' "${CANDS[@]}"; exit 1
      elif [ -f "$OUT" ]; then BASE="$OUT"
      else
        bad "기준이 될 SiteEnv.properties 를 찾지 못했습니다. 셋팅 화면 ⑧ 'SiteEnv 기준' 에 파일 경로를 넣으세요."
        others=$(siteenv_list)
        [ -n "$others" ] && { echo "    이 프로젝트에 있는 비슷한 파일:"; echo "$others" | sed 's/^/      /'; }
        exit 1
      fi
    fi
  fi
  echo "  · 기준 파일: $BASE"
  # 로키 리눅스 모드: 리소스 폴더 = 기준 파일이 있는 폴더 (예: src). 빌드가 그 폴더를 WEB-INF/classes 로 복사하는 프로젝트용
  if [ "$RES_FROM_BASE" = 1 ] && [ "$BASE" != "$OUT" ] && [ "$(dirname "$BASE")" != "." ]; then
    RES=$(dirname "$BASE"); echo "  · 리소스 폴더: $RES  (DB 접속 prop, log4j2.xml 을 여기에 만듦)"
  fi
  if [ -n "$DB_NAME" ]; then
    awk -v n="$DB_NAME" '
      { cr = ($0 ~ /\r$/) ? "\r" : "" }
      /^[[:space:]]*DB_DEFAULT_NAME[[:space:]]*=/ { if (!d) { print "DB_DEFAULT_NAME = " n cr; d = 1 } ; next }
      { print }
      END { if (!d) print "DB_DEFAULT_NAME = " n cr }' "$BASE" > "$OUT.tmp" && mv -f "$OUT.tmp" "$OUT" || { bad "$OUT 를 만들지 못했습니다"; exit 1; }
    ok "$OUT  (SiteEnv.properties 복사 후 DB_DEFAULT_NAME = $DB_NAME 만 변경)"
  else
    [ "$BASE" = "$OUT" ] || cp -f "$BASE" "$OUT"
    warn "DB 정보가 없어 DB_DEFAULT_NAME 은 바꾸지 않았습니다."
  fi
fi

# ---------------------------------------------------------------- DB 접속 prop 파일
PROPDIR=""
if [ -n "$OUT" ] && [ -n "$DB_NAME" ]; then
  echo "[2/3] DB 접속 정보 파일 만들기"
  getkey() { sed 's/\r$//' "$OUT" | grep -E "^[[:space:]]*$1[[:space:]]*=" | head -1 | sed -E 's/^[^=]*=[[:space:]]*//; s/[[:space:]]+$//'; }
  LOC=$(getkey DB_CONN_PROP_LOC); JP=$(getkey JAVA_SRC_PATH)
  if [ -n "$LOC" ]; then PROPDIR=$(echo "$LOC" | tr . /)
  elif [ -n "$JP" ]; then PROPDIR="$(echo "$JP" | tr . /)/database/prop"
  else bad "$OUT 에서 JAVA_SRC_PATH / DB_CONN_PROP_LOC 를 찾지 못해 prop 위치를 알 수 없습니다"; exit 1; fi
  PROPDIR=${PROPDIR%/}
  # PostgreSQL: database = DB 이름, 기존 파일의 driverName/url 은 그대로 둠
  # Oracle    : database = 서비스 이름(PDB) 또는 SID, driverName/url 도 접속 방식에 맞게 항상 바꿈
  #             컨테이너(PDB) = 서비스 방식 @host:port/서비스,  기존 DB 를 SID 로 지정 = @host:port:SID
  if [ "$DB_TYPE" = oracle ]; then
    PKEYS="driverName url serverName portNumber database user password useyn"
    P_driverName="oracle.jdbc.driver.OracleDriver"; P_db="$DB_SERVICE"
    if [ "$DB_ORA_CONN" = sid ]; then P_url='jdbc:oracle:thin:@${serverName}:${portNumber}:${database}'
    else P_url='jdbc:oracle:thin:@${serverName}:${portNumber}/${database}'; fi
  else
    PKEYS="serverName portNumber database user password useyn"
    P_driverName="org.postgresql.Driver"; P_url='jdbc:postgresql://${serverName}:${portNumber}/${database}'; P_db="$DB_NAME"
  fi
  mkprop() {   # $1 = 만들 파일 (이미 있으면 다른 항목은 두고 접속 값만 바꿔 덮어씀)
    mkdir -p "$(dirname "$1")"
    if [ -f "$1" ]; then sed 's/\r$//' "$1" > "$1.base"
    else printf '%s\n' "driverName = $P_driverName" "url        = $P_url" > "$1.base"; fi
    PKEYS="$PKEYS" P_driverName="$P_driverName" P_url="$P_url" \
    P_serverName="$DB_HOST" P_portNumber="$DB_PORT" P_database="$P_db" P_user="$DB_USER" P_password="$DB_PASSWORD" P_useyn="y" \
    awk 'BEGIN { n = split(ENVIRON["PKEYS"], K, " ") }
         { for (i = 1; i <= n; i++) { k = K[i]; if ($0 ~ ("^[[:space:]]*" k "[[:space:]]*=")) { print k " = " ENVIRON["P_" k]; seen[k] = 1; next } } print }
         END { for (i = 1; i <= n; i++) { k = K[i]; if (!seen[k]) print k " = " ENVIRON["P_" k] } }' "$1.base" > "$1" && rm -f "$1.base"
  }
  if [ "$DB_TYPE" = oracle ]; then [ "$DB_ORA_CONN" = sid ] && WHAT="Oracle SID $DB_SERVICE" || WHAT="Oracle 서비스 $DB_SERVICE"
  else WHAT="PostgreSQL DB $DB_NAME"; fi
  [ -n "$DB_EXTERNAL" ] && WHAT="$WHAT, 기존 DB"
  for base in "$RES" webapp/WEB-INF/classes; do
    mkprop "$base/$PROPDIR/$DB_NAME.properties" && ok "$base/$PROPDIR/$DB_NAME.properties  (호스트 $DB_HOST:$DB_PORT, $WHAT, 사용자 $DB_USER)" || bad "$base 에 prop 파일을 만들지 못했습니다"
  done
else
  echo "[2/3] DB 접속 정보 파일: 건너뜀"
fi

# ---------------------------------------------------------------- log4j2.xml (프로젝트 이름으로 로그 파일명, 날짜별 파일 / 크기 분할 없음)
LOGSRC=$(sed 's/\r$//' "${OUT:-src/main/resources/SiteEnv.properties}" 2>/dev/null | grep -E "^[[:space:]]*JAVA_SRC_PATH[[:space:]]*=" | head -1 | sed -E 's/^[^=]*=[[:space:]]*//; s/[[:space:]]+$//')
LOG4J=""
if [ -f "$SELF/log4j2_$PROJECT.xml" ] && [ -n "$LOGSRC" ]; then
  mkdir -p "$RES" webapp/WEB-INF/classes
  sed "s#__JAVA_SRC__#$LOGSRC#" "$SELF/log4j2_$PROJECT.xml" > "$RES/log4j2.xml" \
    && cp -f "$RES/log4j2.xml" webapp/WEB-INF/classes/log4j2.xml \
    && { LOG4J="$RES/log4j2.xml"; ok "log4j2.xml  (로그 파일 $PROJECT.err / $PROJECT.log, 로거 $LOGSRC)"; } || bad "log4j2.xml 을 만들지 못했습니다"
else
  warn "log4j2.xml 은 만들지 않았습니다 (JAVA_SRC_PATH 를 찾지 못함)"
fi

# ---------------------------------------------------------------- docs/serverinfo_auto.txt (서버 정보)
SINFO=""
if [ -f "$SELF/serverinfo_$PROJECT.txt" ]; then
  mkdir -p docs && cp -f "$SELF/serverinfo_$PROJECT.txt" docs/serverinfo_auto.txt && chmod 600 docs/serverinfo_auto.txt \
    && { SINFO=docs/serverinfo_auto.txt; ok "docs/serverinfo_auto.txt  (서버 정보: 도메인, 접속, DB 계정, PuTTY 키)"; } || bad "docs/serverinfo_auto.txt 를 만들지 못했습니다"
fi

# ---------------------------------------------------------------- 환경 설정 적용
if [ -n "$OUT" ]; then
  mkdir -p webapp/WEB-INF/classes
  cp -f "$OUT" webapp/WEB-INF/classes/SiteEnv.properties && ok "webapp/WEB-INF/classes/SiteEnv.properties ← $OUT" || bad "SiteEnv.properties 적용 실패"
fi
[ "$FAIL" -ne 0 ] && { echo "✗ 파일 준비 단계에서 문제가 있어 컨테이너를 재시작하지 않았습니다."; exit 1; }

# ---------------------------------------------------------------- [3/3] 한 대씩 재시작 + 확인
echo "[3/3] 컨테이너 재시작 (한 대씩 기동을 확인하며 진행)"
CLS=/usr/local/tomcat/webapps/ROOT/WEB-INF/classes
for C in "${CONTAINERS[@]}"; do
  echo "--- $C"
  if ! docker ps -a --format '{{.Names}}' | grep -qx "$C"; then bad "$C 컨테이너가 없습니다 (AutoSetup 으로 먼저 배포하세요)"; continue; fi
  ts=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  docker restart "$C" >/dev/null || { bad "$C 재시작 실패"; continue; }
  up=0
  for i in $(seq 1 60); do
    if docker logs --since "$ts" "$C" 2>&1 | grep -q "Server startup in"; then up=1; break; fi
    sleep 2
  done
  [ "$up" = 1 ] && ok "$C 기동 완료" || { bad "$C 가 2분 안에 기동되지 않았습니다 (docker logs $C)"; continue; }
  if [ -n "$OUT" ] && [ -n "$DB_NAME" ]; then
    cur=$(docker exec "$C" sh -c "grep -E '^[[:space:]]*DB_DEFAULT_NAME' $CLS/SiteEnv.properties | head -1" 2>/dev/null | sed -E 's/^[^=]*=[[:space:]]*//; s/[[:space:]]+$//' | tr -d '\r')
    [ "$cur" = "$DB_NAME" ] && ok "컨테이너 안 DB_DEFAULT_NAME = $cur" || bad "컨테이너 안 DB_DEFAULT_NAME 이 '$cur' 입니다 (기대: $DB_NAME)"
    docker exec "$C" sh -c "test -f $CLS/$PROPDIR/$DB_NAME.properties" 2>/dev/null && ok "컨테이너 안 DB 접속 파일 있음" || bad "컨테이너 안에 $PROPDIR/$DB_NAME.properties 가 없습니다"
    if docker exec "$C" bash -c "timeout 5 bash -c '</dev/tcp/$DB_HOST/$DB_PORT'" 2>/dev/null; then ok "$DB_HOST:$DB_PORT 에 연결됨"
    else bad "$C 에서 $DB_HOST:$DB_PORT 에 연결할 수 없습니다 (DB 컨테이너 이름/네트워크 확인)"; fi
  fi
done

# DB 계정/DB 로 실제 로그인되는지 (DB 컨테이너가 같은 서버에 있을 때. 기존 외부 DB 는 위의 포트 연결까지만 확인)
[ -n "$DB_EXTERNAL" ] && [ -n "$DB_NAME" ] && warn "기존 DB($DB_HOST:$DB_PORT)는 포트 연결까지만 확인했습니다. 로그인은 앱 로그(톰캣)에서 확인하세요."
if [ -n "$DB_NAME" ] && [ -z "$DB_EXTERNAL" ] && docker ps --format '{{.Names}}' | grep -qx "$DB_HOST"; then
  if [ "$DB_TYPE" = oracle ]; then
    # prop 파일과 같은 계정·비밀번호·서비스로 sqlplus 로그인 (비밀번호는 명령줄이 아니라 표준입력으로 전달)
    r=$(printf 'SET HEADING OFF FEEDBACK OFF PAGESIZE 0\nCONNECT %s/%s@//localhost:1521/%s\nSELECT 1 FROM dual;\nEXIT\n' \
          "$DB_USER" "$DB_PASSWORD" "$DB_SERVICE" | docker exec -i "$DB_HOST" sqlplus -s -L /nolog 2>&1 | tr -d ' \t\r' | grep -x 1 || true)
    if [ "$r" = "1" ]; then ok "DB 로그인 확인: Oracle 사용자 $DB_USER, 서비스 $DB_SERVICE"
    else bad "DB 로그인 실패: Oracle 사용자 $DB_USER, 서비스 $DB_SERVICE (사용자가 만들어졌는지, 비밀번호가 맞는지 확인)"; fi
  elif [ "$(docker exec "$DB_HOST" psql -U "$DB_USER" -h localhost -d "$DB_NAME" -tAc 'select 1' 2>/dev/null)" = "1" ]; then
    ok "DB 로그인 확인: 사용자 $DB_USER, DB $DB_NAME"
  else bad "DB 로그인 실패: 사용자 $DB_USER, DB $DB_NAME (DB 가 만들어졌는지 확인)"; fi
fi

# ---------------------------------------------------------------- git 커밋 / push (--push)
if [ "$FAIL" -eq 0 ] && [ "$PUSH" = 1 ]; then
  echo "[git] 만든 파일 커밋 / push"
  FILES=(redeploy.sh)
  [ -n "$OUT" ] && FILES+=("$OUT")
  [ -n "$LOG4J" ] && FILES+=("$LOG4J")
  [ -n "$SINFO" ] && FILES+=("$SINFO")
  [ -n "$OUT" ] && [ -n "$DB_NAME" ] && FILES+=("$RES/$PROPDIR/$DB_NAME.properties")
  if [ -d deploy ]; then
    while IFS= read -r f; do FILES+=("$f"); done < <(find deploy -type f \( -path '*_auto/*' -o -name '*_auto.*' \) ! -name db_auto.env ! -path 'deploy/apply_env_auto/*' | sort)
  fi
  for f in "${FILES[@]}"; do git add -- "$f" 2>/dev/null || warn "git add 못함 (git 이 무시하는 파일일 수 있음): $f"; done
  if git diff --cached --quiet; then ok "커밋할 변경 없음 (이미 최신)"
  else
    GN=$(git config user.name || echo AutoSetup); GE=$(git config user.email || echo autosetup@localhost)
    if git -c user.name="$GN" -c user.email="$GE" commit -q -m "AutoSetup: 서버 환경 파일 (redeploy.sh, SiteEnv, DB prop, deploy *_auto)"; then
      if git push -q 2>&1 || { git pull --rebase -q 2>&1 && git push -q 2>&1; }; then ok "git push 완료 ($(git rev-parse --abbrev-ref HEAD) @ $(git rev-parse --short HEAD))"
      else bad "git push 실패. 위 메시지를 확인하세요 (권한/충돌). 커밋은 서버에 남아 있습니다."; fi
    else bad "git commit 실패"; fi
  fi
fi

echo
if [ "$FAIL" -eq 0 ]; then echo "✔ $PROJECT 환경 적용 완료"; exit 0
else echo "✗ $PROJECT: 확인이 필요한 항목이 있습니다 (위 ✗ 표시)"; exit 1; fi
