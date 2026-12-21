#!/bin/bash

# 에러 발생 시 스크립트 즉시 중단
set -e

# 공통 변수 선언
TARGET_PATH="/usr/local/tomcat/webapps/ROOT/WEB-INF/classes/SiteEnv.properties"
CONTAINERS=(
@@CONTAINERS@@
)

echo "[INFO] 1. 소스 코드 갱신 및 빌드를 시작합니다."
# workspace 의 git_pull.sh (workspace 와 하위 프로젝트 전체 최신화)
if [ -f ../git_pull.sh ]; then
    bash ../git_pull.sh
else
    echo "[WARN] ../git_pull.sh 가 없어 이 프로젝트만 pull 합니다."
    git pull --ff-only
fi
ant compile
echo "------------------------------------------------------------"

echo "[INFO] 2. 환경 설정 배포 및 컨테이너 재기동을 시작합니다."

# 컨테이너별 파일 복사 및 리스타트 루프
for container in "${CONTAINERS[@]}"
do
    # 컨테이너 가동 상태 확인
    if ! docker ps --format '{{.Names}}' | grep -q "^${container}$"; then
        echo "[WARN] ${container} 컨테이너가 가동 중이 아닙니다. 건너뜁니다."
        echo "------------------------------------------------------------"
        continue
    fi

    # 컨테이너 유형에 따라 소스 프로퍼티 파일 지정
    srcFile="@@SRCFILE@@"

    echo "[진행중] 대상 컨테이너: ${container}"

    # 프로퍼티 파일이 존재할 경우에만 복사 (파일이 없더라도 빌드된 소스 적용을 위해 재기동은 수행)
    if [ -f "$srcFile" ]; then
        docker cp "$srcFile" "${container}:${TARGET_PATH}"
        echo "  -> 설정 파일(${srcFile}) 복사 완료"
    else
        echo "  -> 설정 파일(${srcFile})이 없어 파일 복사는 패스합니다."
    fi

    # 톰캣 컨테이너 리스타트 (소스 업데이트 및 프로퍼티 변경사항 동시 적용)
    docker restart "$container" > /dev/null
    echo "  -> 도커 재기동 완료"

    echo "[성공] ${container} 반영 완료."
    echo "------------------------------------------------------------"
done

echo "[INFO] 모든 배포 프로세스가 완료되었습니다."
