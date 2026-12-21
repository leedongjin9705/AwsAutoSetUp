@echo off
chcp 65001 >nul
cd /d %~dp0
echo [0/2] 키 파일 준비 (keys 폴더)
python make_keys.py || goto :err
echo [1/2] 테스트 서버 이미지 빌드
docker build -t autosetup-test-ubuntu . || goto :err
echo [2/2] 컨테이너 실행 (기존 테스트 서버는 지우고 새로 만듭니다)
docker rm -f autosetup-test >nul 2>&1
docker volume rm autosetup-test-docker autosetup-test-containerd >nul 2>&1
docker run -d --name autosetup-test --hostname autosetup-test --privileged --cgroupns=host ^
  -v /sys/fs/cgroup:/sys/fs/cgroup:rw -v autosetup-test-docker:/var/lib/docker -v autosetup-test-containerd:/var/lib/containerd ^
  -p 2222:22 -p 8080:80 -p 8081:81 -p 8443:443 -p 15432:5432 autosetup-test-ubuntu || goto :err
echo.
echo ================================================================
echo  준비 완료. AutoSetup [서버 접속] 탭에 아래처럼 입력하세요.
echo ================================================================
echo  서버 IP   : 127.0.0.1
echo  포트      : 2222
echo  접속 계정 : ubuntu
echo.
echo  [비밀번호 방식]  비밀번호 = test1234!
echo  [키 파일 방식]   키 파일  = %~dp0keys\aws-test.ppk  (또는 .pem)
echo  셋팅 후 PC에서 확인: 웹 http://localhost:8080 (프로젝트1) / http://localhost:8081 (프로젝트2) /  https://localhost:8443  /  DB localhost:15432
echo ================================================================
pause
exit /b 0
:err
echo 실패
pause
exit /b 1
