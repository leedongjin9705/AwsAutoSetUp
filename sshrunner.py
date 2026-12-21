"""SSH 접속/명령 실행 모듈 (비밀번호, .pem/OpenSSH 키, PuTTY .ppk 지원)."""
import base64
import codecs
import hashlib
import io
import posixpath
import shlex
import socket
import struct
import time
import uuid

import paramiko
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes


class SetupError(Exception):
    pass


class StopRequested(Exception):
    pass


# ---------------------------------------------------------------- PPK 파서
class _Reader:
    def __init__(self, data):
        self.data, self.pos = data, 0

    def string(self):
        (n,) = struct.unpack(">I", self.data[self.pos:self.pos + 4])
        self.pos += 4
        if self.pos + n > len(self.data):
            raise ValueError("blob too short")
        v = self.data[self.pos:self.pos + n]
        self.pos += n
        return v

    def mpint(self):
        return int.from_bytes(self.string(), "big", signed=True)


def _ppk_decrypt(fields, priv, passphrase, version):
    if not passphrase:
        raise SetupError("암호화된 .ppk 파일입니다. '키 암호'를 입력하세요.")
    pw = passphrase.encode("utf-8")
    if version == 2:
        key = (hashlib.sha1(b"\0\0\0\0" + pw).digest() + hashlib.sha1(b"\0\0\0\1" + pw).digest())[:32]
        iv = b"\0" * 16
    else:
        try:
            from argon2.low_level import Type, hash_secret_raw
        except ImportError:
            raise SetupError("암호화된 PPK v3 파일은 argon2-cffi 패키지가 필요합니다.\n"
                             "PuTTYgen에서 암호 없이 저장하거나 OpenSSH 키(.pem)로 내보내세요.")
        kdf = {"Argon2id": Type.ID, "Argon2i": Type.I, "Argon2d": Type.D}[fields["Key-Derivation"]]
        out = hash_secret_raw(pw, bytes.fromhex(fields["Argon2-Salt"]),
                              time_cost=int(fields["Argon2-Passes"]),
                              memory_cost=int(fields["Argon2-Memory"]),
                              parallelism=int(fields["Argon2-Parallelism"]),
                              hash_len=80, type=kdf)
        key, iv = out[:32], out[32:48]
    dec = Cipher(algorithms.AES(key), modes.CBC(iv), backend=default_backend()).decryptor()
    return dec.update(priv) + dec.finalize()


def load_ppk(path, passphrase=None):
    with open(path, "r", encoding="utf-8-sig") as f:
        lines = [l.strip() for l in f.read().splitlines() if l.strip()]
    fields, i = {}, 0
    pub_b64 = priv_b64 = ""
    while i < len(lines):
        if ":" not in lines[i]:
            i += 1
            continue
        k, v = lines[i].split(":", 1)
        v = v.strip()
        i += 1
        if k in ("Public-Lines", "Private-Lines"):
            body = "".join(lines[i:i + int(v)])
            i += int(v)
            if k == "Public-Lines":
                pub_b64 = body
            else:
                priv_b64 = body
        else:
            fields[k] = v
    header = next((k for k in fields if k.startswith("PuTTY-User-Key-File-")), None)
    if not header:
        raise SetupError("올바른 PuTTY .ppk 파일이 아닙니다.")
    version = int(header.rsplit("-", 1)[1])
    algo = fields[header]
    pub = base64.b64decode(pub_b64)
    priv = base64.b64decode(priv_b64)
    if fields.get("Encryption", "none") != "none":
        priv = _ppk_decrypt(fields, priv, passphrase, version)

    try:
        pr, vr = _Reader(pub), _Reader(priv)
        if pr.string().decode() != algo:
            raise ValueError("algo mismatch")
        if algo == "ssh-rsa":
            e, n = pr.mpint(), pr.mpint()
            d, p, q, iqmp = vr.mpint(), vr.mpint(), vr.mpint(), vr.mpint()
            key = rsa.RSAPrivateNumbers(p, q, d, d % (p - 1), d % (q - 1), iqmp,
                                        rsa.RSAPublicNumbers(e, n)).private_key(default_backend())
            if pow(pow(2, e, n), d, n) != 2:
                raise ValueError("bad rsa key")
            return paramiko.RSAKey(key=key)
        if algo == "ssh-ed25519":
            seed = vr.string()
            key = ed25519.Ed25519PrivateKey.from_private_bytes(seed[:32])
            raw_pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
            if raw_pub != pr.string():
                raise ValueError("bad ed25519 key")
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                    serialization.NoEncryption()).decode()
            return paramiko.Ed25519Key(file_obj=io.StringIO(pem))
        if algo.startswith("ecdsa-sha2-"):
            curve = {"nistp256": ec.SECP256R1(), "nistp384": ec.SECP384R1(),
                     "nistp521": ec.SECP521R1()}[pr.string().decode()]
            key = ec.derive_private_key(vr.mpint(), curve, default_backend())
            pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                    serialization.NoEncryption()).decode()
            return paramiko.ECDSAKey(file_obj=io.StringIO(pem))
    except SetupError:
        raise
    except Exception:
        raise SetupError("PPK 키를 읽지 못했습니다. 키 암호가 틀렸거나 파일이 손상되었습니다.")
    raise SetupError("지원하지 않는 키 형식입니다: %s" % algo)


def load_key(path, passphrase=None):
    with open(path, "rb") as f:
        head = f.read(64)
    if head.startswith(b"PuTTY-User-Key-File-"):
        return load_ppk(path, passphrase)
    last = None
    for cls in (paramiko.RSAKey, paramiko.Ed25519Key, paramiko.ECDSAKey):
        try:
            return cls.from_private_key_file(path, password=passphrase or None)
        except paramiko.PasswordRequiredException:
            raise SetupError("암호화된 키 파일입니다. '키 암호'를 입력하세요.")
        except Exception as e:  # 다음 형식 시도
            last = e
    raise SetupError("키 파일을 읽지 못했습니다: %s" % last)


# ---------------------------------------------------------------- SSH 실행기
class Remote:
    """접속 계정(conn_user)으로 접속해서 root / 작업계정(work_user) 권한으로 스크립트를 실행한다."""

    def __init__(self, host, port, user, password=None, key_path=None, key_pass=None, log=print):
        self.host, self.port, self.user = host, int(port or 22), user
        self.password, self.key_path, self.key_pass = password, key_path, key_pass
        self.log = log
        self.client = None
        self.stop_flag = False
        self.sudo_needs_pw = False
        self.work_user = user

    # -- 연결
    def connect(self):
        pkey = load_key(self.key_path, self.key_pass) if self.key_path else None
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            c.connect(self.host, port=self.port, username=self.user, password=self.password or None,
                      pkey=pkey, look_for_keys=False, allow_agent=False, timeout=15,
                      banner_timeout=30, auth_timeout=30)
        except paramiko.AuthenticationException:
            raise SetupError("인증 실패: 계정/비밀번호/키를 확인하세요. (AWS Ubuntu 기본 계정은 ubuntu, 키 인증)")
        except (socket.error, paramiko.SSHException) as e:
            raise SetupError("접속 실패 (%s:%s): %s" % (self.host, self.port, e))
        c.get_transport().set_keepalive(30)
        self.client = c
        if self.user != "root":
            code, _ = self.run_raw("sudo -n true")
            self.sudo_needs_pw = code != 0
            if self.sudo_needs_pw and not self.password:
                raise SetupError("이 계정은 sudo 비밀번호가 필요한데 비밀번호가 입력되지 않았습니다.")

    def reconnect(self):
        """그룹(docker 등) 변경을 반영하기 위해 다시 접속."""
        self.close()
        self.connect()

    def close(self):
        if self.client:
            self.client.close()
            self.client = None

    # -- 저수준 실행
    def run_raw(self, cmd, stdin_data=None, stream=False):
        chan = self.client.get_transport().open_session()
        chan.set_combine_stderr(True)
        chan.settimeout(0.5)
        chan.exec_command(cmd)
        if stdin_data:
            chan.sendall(stdin_data.encode("utf-8"))
        chan.shutdown_write()
        dec = codecs.getincrementaldecoder("utf-8")("replace")
        buf, out = "", []
        while True:
            if self.stop_flag:
                chan.close()
                raise StopRequested()
            try:
                data = chan.recv(32768)
            except socket.timeout:
                continue
            if not data:
                break
            buf += dec.decode(data).replace("\r\n", "\n").replace("\r", "\n")
            *lines, buf = buf.split("\n")
            for line in lines:
                out.append(line)
                if stream:
                    self.log(line)
        if buf:
            out.append(buf)
            if stream:
                self.log(buf)
        return chan.recv_exit_status(), "\n".join(out)

    def _sudo(self, cmd):
        """root 권한 명령 접두어와 stdin(비밀번호) 반환."""
        if self.user == "root":
            return cmd, None
        if self.sudo_needs_pw:
            return "sudo -S -p '' " + cmd, self.password + "\n"
        return "sudo -n " + cmd, None

    def root_cmd(self, cmd):
        full, pw = self._sudo("bash -c " + shlex.quote(cmd))
        return self.run_raw(full, pw)

    # -- 스크립트 실행
    def run_script(self, body, as_root=False, title=None):
        """body(bash)를 원격에 임시파일로 올려 실행. 실패 시 SetupError."""
        header = ("export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a LANG=C.UTF-8\n"
                  "set -eo pipefail\n")
        path = "/tmp/autosetup_%s.sh" % uuid.uuid4().hex[:12]
        sftp = self.client.open_sftp()
        try:
            with sftp.file(path, "w") as f:
                f.write((header + body + "\n").replace("\r\n", "\n"))
            sftp.chmod(path, 0o600)
        finally:
            sftp.close()
        try:
            if as_root:
                cmd, pw = self._sudo("bash " + path)
            elif self.work_user == self.user:
                cmd, pw = "bash " + path, None
            else:
                code, out = self.root_cmd("chown %s %s" % (shlex.quote(self.work_user), path))
                if code:
                    raise SetupError("임시 스크립트 권한 변경 실패: " + out)
                as_work = "-iu %s bash %s" % (shlex.quote(self.work_user), path)
                if self.user == "root":
                    cmd, pw = "sudo " + as_work, None
                else:
                    cmd, pw = self._sudo(as_work)
            code, _ = self.run_raw(cmd, pw, stream=True)
        finally:
            try:
                self.root_cmd("rm -f " + path)
            except Exception:
                pass
        if code != 0:
            raise SetupError("%s 실패 (종료코드 %s)" % (title or "명령", code))

    def work_home(self):
        code, out = self.run_raw("getent passwd %s | cut -d: -f6" % shlex.quote(self.work_user))
        home = out.strip()
        if code or not home:
            raise SetupError("작업 계정(%s)을 찾을 수 없습니다." % self.work_user)
        return home

    def upload(self, local, remote_name, progress=None):
        """작업계정 홈으로 파일 업로드. 반환: 원격 전체 경로"""
        home = self.work_home()
        dest = posixpath.join(home, remote_name)
        direct = self.work_user == self.user
        target = dest if direct else "/tmp/" + remote_name
        sftp = self.client.open_sftp()
        try:
            last = [0.0]

            def cb(done, total):
                if progress and time.time() - last[0] > 1:
                    last[0] = time.time()
                    progress(done, total)
            sftp.put(local, target, callback=cb)
        finally:
            sftp.close()
        if not direct:
            u = shlex.quote(self.work_user)
            code, out = self.root_cmd("mv %s %s && chown %s: %s" % (
                shlex.quote(target), shlex.quote(dest), u, shlex.quote(dest)))
            if code:
                raise SetupError("업로드 파일 이동 실패: " + out)
        return dest
