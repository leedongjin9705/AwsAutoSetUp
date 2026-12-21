# AWS EC2 Rocky Linux 9 를 처음 만든 직후와 비슷한 테스트 서버
#  - rocky 계정: 비밀번호(test1234!) 또는 키 파일(keys\aws-test.ppk / .pem) 둘 다로 접속 가능
#  - rocky 계정 sudo 비밀번호 없음, root 잠김 (AWS 와 동일)
FROM rockylinux/rockylinux:9
RUN dnf -y install systemd openssh-server sudo passwd procps-ng \
 && dnf clean all \
 && systemctl enable sshd \
 && systemctl mask systemd-logind getty.target console-getty.service
ARG PASSWORD=test1234!
COPY aws-test.pub /tmp/aws-test.pub
RUN useradd -m -s /bin/bash rocky \
 && echo "rocky:${PASSWORD}" | chpasswd \
 && install -d -m 700 -o rocky -g rocky /home/rocky/.ssh \
 && install -m 600 -o rocky -g rocky /tmp/aws-test.pub /home/rocky/.ssh/authorized_keys \
 && rm /tmp/aws-test.pub \
 && passwd -l root \
 && echo "rocky ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/90-cloud-init-users \
 && echo "PasswordAuthentication yes" > /etc/ssh/sshd_config.d/00-password.conf
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
