#!/bin/sh

# 새로 만드는 파일(로그 등)을 다른 사용자도 읽을 수 있게 한다. (컨테이너의 root 가 만든 로그를 호스트의 ubuntu 계정으로 볼 수 있음)
umask 0022
#  <------------------------- Heap memory -------------------------><----------- Non-Heap memory ------------>
#  <------------------------------ -Xmx --------------------------->
#  <-------------------------- -Xms ---------------------->
#  <--- -XX:MaxNewSize  -Xmn --->                                  <-- -XX:MaxMetaspaceSize ---->
#  <---- -XX:newSize ---->                                         <- -XX:MetaspaceSize ->
# ┎------------┲----┲----┲-------┲-------------------------┲-------┲---------------------┲-------┲------------┒
# ┃    eden    ┃ s1 ┃ s2 ┃virtual┃       Old/Tenured       ┃virtual┃      Metaspace      ┃virtual┃ code cache ┃
# ┖------------┸----┸----┸-------┸-------------------------┸-------┸---------------------┸-------┸------------┚
#  <----- Young Generation -----><---- Old/Tenured Generation ----><--- Permanent Generation --->
# 서버의 경우 request 받아서 처리하고 응답을 주고 빠져서 소멸되는 객체들이 대부분이기 때문에, New 영역이 커야 한다.
# 개발환경 > D 개발, T 테스트, R 리얼
# export DEP_ENV=D
# menory option 기본값을 서버로 최대와 최소 메모리를 같게 설정하는게 속도면에서는 좋다
export JAVA_OPTS="$JAVA_OPTS -server"
export JAVA_OPTS="$JAVA_OPTS -Xms{{HEAP}}"
export JAVA_OPTS="$JAVA_OPTS -Xmx{{HEAP}}"
# 아래를 설정해주는편이 좋다
# Permanent Generation 영역을 의미한다. 과거 -XX:MaxPermSize 용어로 쓰이다가 Java 8에 와서 명칭이 바뀌었다.
# 값을 지정하지 않으면 기본 값으로 64MB가 사용되는데 일반적인 엔터프라이즈 용도라는 낮은 수치이다. 오라클에서는 256MB로 설정할 것을 권장한다.
export JAVA_OPTS="$JAVA_OPTS -XX:MetaspaceSize=256m"
export JAVA_OPTS="$JAVA_OPTS -XX:MaxMetaspaceSize=512m"
# java.nio 패키지의 최대 Direct Buffer 할당 크기 네트워크 데이터 전송 및 오브젝트 직렬화에서 사용 EX> ByteBuffer.allocateDirect(25000000)
# 생략할 경우 일반적으로 —Xmx 옵션에 할당된 크기와 동일한 값이 설정된다.
# 이 크기가 부족할 경우 런타임에서 OutOfMemoryError: Direct buffer memory 오류가 발생한다
# 또한 이는 메모리 모니터링에서 걸러 지기 않기 때문에 설정하는편이 좋다
# 설정을 안하면 Xmx 와 같게설정 되나 반정도 설정 하면 좋다 code cache 영역
export JAVA_OPTS="$JAVA_OPTS -XX:MaxDirectMemorySize={{DIRECT}}"
# Java 기본인코딩인 uft-8
export JAVA_OPTS="$JAVA_OPTS -Dfile.encoding=UTF-8"
# JDK 8 G1 GC 에서는 class 영역이 클 경우 class unloading 하는 gc 시간이 매우 길어질 수 있다.
# Hot Deploy(Hot Swapping)를 많이 할 경우 Java 7의 G1 GC 에서는 Perm Generation 문제발생 가능
# 이 문제는 JDK 8u40 버전에서 Perm Generation 없애고 Metaspace 방식으로 바꾼 후에 해결되었다.
export JAVA_OPTS="$JAVA_OPTS -XX:+UseLargePagesInMetaspace"
# 서버와 JVM 건강한지 메모리상 문제는 없는지 GC 상황은 어떻게 디는지를 추적하려면
# GC 로그는 되도록 자세하게 추출할 필요가 있다.
# GC 로그를 상세하게 걸어도 성능 저하는 거의 없다.
export JAVA_OPTS="$JAVA_OPTS -XX:-PrintGC"
export JAVA_OPTS="$JAVA_OPTS -XX:-PrintGCDetails"
# 아래부터는 java11에서는 필요 없는 옵션
# export JAVA_OPTS="$JAVA_OPTS -XX:-PrintGCTimeStamps"
# export JAVA_OPTS="$JAVA_OPTS -XX:-TraceClassUnloading"
# export JAVA_OPTS="$JAVA_OPTS -XX:-TraceClassLoading"
# 대규모 array hashmap 을 reference 하고 있으면,
# GC가 되지 않고 계속 메모리를 점유해서 결과적으로 Out Of Memory 에러를 만들어낸다.
# Out Of Memory 에러를 추적하기 위해서는 그 순간의 메모리 레이아웃인 Heap Dump 필요한데, 이 옵션을 적용해놓으면,
# Out Of Memory 나올때, 순간적으로 Heap Dump 떠서 파일로 저장해놓기 때문에, 장애 발생시 추적이 용이하다.
export JAVA_OPTS="$JAVA_OPTS -XX:-HeapDumpOnOutOfMemoryError -XX:HeapDumpPath=./java_pid.hprof"
# OutOfMemory 발생시조치쉘
# export JAVA_OPTS="$JAVA_OPTS -XX:OnOutOfMemoryError=$CATALINA_HOME/bin/restart.sh"
# 서버가 굉장히 느리게 구동될때 아래와 같은 옵션을 주면 됨
export JAVA_OPTS="$JAVA_OPTS -Djava.security.egd=file:/dev/./urandom"
# IPv4 를 우선적으로 사용
export JAVA_OPTS="$JAVA_OPTS -Djava.net.preferIPv4Stack=true"
# JAVA_HOME 수동지정할 때
# export JAVA_HOME=/home/user/wsframe/openjdk-1.8.0.201/
# 모니터링툴 scounter 사용
# export SCOUTER_AGENT_DIR="/home/noru/DevLnx/server/scouter/agent.java"
# export JAVA_OPTS="$JAVA_OPTS -Dobj_name=ME_TA_UTL"
# export JAVA_OPTS="$JAVA_OPTS -javaagent:${SCOUTER_AGENT_DIR}/scouter.agent.jar"
# export JAVA_OPTS="$JAVA_OPTS -Dscouter.config=${SCOUTER_AGENT_DIR}/conf/scouter.conf"
# echo "$JAVA_OPTS"
