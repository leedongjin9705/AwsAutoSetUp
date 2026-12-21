# AWS EC2 Ubuntu 24.04 를 처음 만든 직후와 비슷한 테스트 서버
#  - ubuntu 계정: 비밀번호(test1234!) 또는 키 파일(keys\aws-test.ppk / .pem) 둘 다로 접속 가능
#  - ubuntu 계정 sudo 비밀번호 없음 (AWS 와 동일)
#  - root: 잠김, 비밀번호 없음 (AWS 와 동일 → AutoSetup 1단계에서 설정)
#  - systemd + sshd, 내부에서 docker 사용 가능
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y systemd systemd-sysv openssh-server sudo ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && systemctl enable ssh \
 && systemctl mask systemd-logind getty.target console-getty.service
ARG PASSWORD=test1234!
COPY aws-test.pub /tmp/aws-test.pub
RUN echo "ubuntu:${PASSWORD}" | chpasswd \
 && install -d -m 700 -o ubuntu -g ubuntu /home/ubuntu/.ssh \
 && install -m 600 -o ubuntu -g ubuntu /tmp/aws-test.pub /home/ubuntu/.ssh/authorized_keys \
 && rm /tmp/aws-test.pub \
 && passwd -l root \
 && echo "ubuntu ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-cloud-init-users \
 && echo "PasswordAuthentication yes" > /etc/ssh/sshd_config.d/00-password.conf
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
