@echo off
chcp 65001 >nul
cd /d %~dp0
echo [0/2] 키 파일 준비 (keys 폴더)
python ..\make_keys.py || goto :err
echo [1/2] 테스트 서버 이미지 빌드
docker build -t autosetup-test-rocky . || goto :err
echo [2/2] 컨테이너 실행 (기존 테스트 서버는 지우고 새로 만듭니다)
docker rm -f autosetup-test-rocky >nul 2>&1
docker volume rm autosetup-rocky-docker autosetup-rocky-containerd >nul 2>&1
docker run -d --name autosetup-test-rocky --hostname autosetup-test-rocky --privileged --cgroupns=host ^
  -v /sys/fs/cgroup:/sys/fs/cgroup:rw -v autosetup-rocky-docker:/var/lib/docker -v autosetup-rocky-containerd:/var/lib/containerd ^
  -p 2224:22 -p 8180:80 -p 8181:81 -p 8543:443 -p 15433:5432 -p 15212:1521 autosetup-test-rocky || goto :err
echo.
echo ================================================================
echo  준비 완료. AutoSetup [서버 접속] 탭에 아래처럼 입력하세요.
echo ================================================================
echo  서버 IP   : 127.0.0.1
echo  포트      : 2224
echo  접속 계정 : rocky
echo.
echo  [비밀번호 방식]  비밀번호 = test1234!
echo  [키 파일 방식]   키 파일  = %~dp0..\keys\aws-test.ppk  (또는 .pem)
echo  셋팅 후 PC에서 확인: 웹 http://localhost:8180 (프로젝트1) / http://localhost:8181 (프로젝트2) /  https://localhost:8543  /  DB localhost:15433 (PostgreSQL) / localhost:15212 (Oracle)
echo ================================================================
pause
exit /b 0
:err
echo 실패
pause
exit /b 1
