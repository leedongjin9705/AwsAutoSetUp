"""AWS 키 페어처럼 테스트 서버용 키를 만든다: keys/aws-test.pem, keys/aws-test.ppk, aws-test.pub
이미 있으면 그대로 둔다. (start.bat 이 자동으로 실행)"""
import base64
import hashlib
import hmac
import os
import shutil
import struct

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

HERE = os.path.dirname(os.path.abspath(__file__))
KEYS = os.path.join(HERE, "keys")
PEM, PPK, PUB = (os.path.join(KEYS, "aws-test" + e) for e in (".pem", ".ppk", ".pub"))
COMMENT = "aws-test"


def s(b):
    return struct.pack(">I", len(b)) + b


def mpint(i):
    return s(i.to_bytes((i.bit_length() + 8) // 8, "big"))


def lines64(b):
    t = base64.b64encode(b).decode()
    return [t[i:i + 64] for i in range(0, len(t), 64)]


def write_ppk(key):
    """PuTTY-User-Key-File-2 (암호 없음) - PuTTY 0.52 이상에서 읽힘"""
    n = key.private_numbers()
    pub = s(b"ssh-rsa") + mpint(n.public_numbers.e) + mpint(n.public_numbers.n)
    priv = mpint(n.d) + mpint(n.p) + mpint(n.q) + mpint(n.iqmp)
    mac_key = hashlib.sha1(b"putty-private-key-file-mac-key").digest()
    mac_data = s(b"ssh-rsa") + s(b"none") + s(COMMENT.encode()) + s(pub) + s(priv)
    mac = hmac.new(mac_key, mac_data, hashlib.sha1).hexdigest()
    pl, vl = lines64(pub), lines64(priv)
    out = (["PuTTY-User-Key-File-2: ssh-rsa", "Encryption: none", "Comment: " + COMMENT,
            "Public-Lines: %d" % len(pl)] + pl + ["Private-Lines: %d" % len(vl)] + vl + ["Private-MAC: " + mac])
    with open(PPK, "w", newline="") as f:
        f.write("\r\n".join(out) + "\r\n")


def main():
    os.makedirs(KEYS, exist_ok=True)
    if not (os.path.exists(PEM) and os.path.exists(PPK) and os.path.exists(PUB)):
        key = rsa.generate_private_key(65537, 2048)
        with open(PEM, "wb") as f:  # AWS 가 주는 것과 같은 형식 (BEGIN RSA PRIVATE KEY)
            f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                      serialization.NoEncryption()))
        write_ppk(key)
        with open(PUB, "wb") as f:
            f.write(key.public_key().public_bytes(serialization.Encoding.OpenSSH,
                                                  serialization.PublicFormat.OpenSSH) + b" " + COMMENT.encode() + b"\n")
        print("키 생성:", KEYS)
    # 두 Dockerfile 빌드 폴더에 공개키 복사
    for d in (HERE, os.path.join(HERE, "rocky")):
        shutil.copy(PUB, os.path.join(d, "aws-test.pub"))
    print("키 준비 완료:", PEM, PPK)


if __name__ == "__main__":
    main()
