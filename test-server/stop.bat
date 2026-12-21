@echo off
chcp 65001 >nul
echo 테스트 서버 컨테이너와 내부 docker 데이터를 삭제합니다.
docker rm -f autosetup-test
docker volume rm autosetup-test-docker autosetup-test-containerd
pause
