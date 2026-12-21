"""1차: AWS 에서 Ubuntu 기본 인스턴스(깡통) 만들기 + 탄력적 IP 확보·연결.

순서 (실패하기 쉬운 것을 먼저 해서, 실패해도 만들어진 것이 남지 않게 함)
  1) AWS 접속 확인  2) 사전 점검(키 페어·AMI·VPC·같은 이름)  3) 탄력적 IP 확보(새로 할당 / 연결 안 된 IP 사용)
  4) 보안 그룹  5) 인스턴스 생성  6) 탄력적 IP 연결  7) 22번 포트 확인

원칙: 남의 리소스는 건드리지 않는다 (탄력적 IP 해제·삭제·다른 서버에 붙은 IP 가져오기 없음).
"""
import datetime
import ipaddress
import os
import re
import socket
import time

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

# 콘솔(console-to-code)로 기록한 '기본 인스턴스' 값. 화면의 기본값으로만 쓰이고, 입력값은 자동 저장되지 않음.
DEFAULTS = {
    "region": "ap-northeast-2",
    "ami_source": "current",
    "ami_id": "ami-0bc151a94289adb52",
    "instance_type": "t2.large",
    "disk_gb": "100",
    "key_name": "my-key",
    "ssh_cidr": "203.0.113.10/32",
    "pg_cidr": "203.0.113.10/32",
    "ports": "80,443",
}

CANONICAL_OWNER = "099720109477"   # Ubuntu 를 만드는 Canonical 의 AWS 계정 (이 계정의 이미지만 '최신 Ubuntu' 로 인정)
TESTED_UBUNTU = ("24.04",)         # ② 서버 환경 설정을 실제로 시험해 본 Ubuntu 버전
_UBUNTU_NAME_RE = re.compile(r"^ubuntu/images/hvm-ssd(?:-gp3)?/ubuntu-([a-z]+)-(\d{2})\.(\d{2})-amd64-server-(\d{8}(?:\.\d+)?)$")

STEPS = [
    ("cred", "AWS 접속 확인"),
    ("check", "사전 점검 (키 페어·AMI·VPC·이름)"),
    ("eip", "탄력적 IP 확보"),
    ("sg", "보안 그룹"),
    ("ec2", "인스턴스 생성"),
    ("assoc", "탄력적 IP 연결"),
    ("ssh", "22번 포트 확인"),
]
LIVE_STATES = ["pending", "running", "stopping", "stopped"]


class AwsError(Exception):
    pass


class StopRequested(Exception):
    pass


# ------------------------------------------------------------------ 공통
DB_PORTS = (5432, 1521)   # DB 허용 IP 로 여는 포트: PostgreSQL, Oracle (안 쓰는 DB 포트는 열어도 받는 곳이 없음)

def _cfg():
    return Config(retries={"max_attempts": 5, "mode": "standard"}, connect_timeout=10, read_timeout=40)


def make_session(c):
    return boto3.session.Session(aws_access_key_id=c["access_key"].strip(),
                                 aws_secret_access_key=c["secret_key"].strip(),
                                 region_name=c["region"].strip())


def ec2_client(c):
    return make_session(c).client("ec2", config=_cfg())


def sts_client(c):
    return make_session(c).client("sts", config=_cfg())


_CODE_HELP = {
    "InvalidClientTokenId": "액세스 키 ID 가 맞지 않습니다. 키를 다시 확인하세요.",
    "UnrecognizedClientException": "액세스 키 ID 가 맞지 않습니다. 키를 다시 확인하세요.",
    "AuthFailure": "액세스 키 또는 비밀 액세스 키가 맞지 않습니다. 키를 다시 확인하세요.",
    "SignatureDoesNotMatch": "비밀 액세스 키가 맞지 않습니다. 복사할 때 앞뒤 공백이나 빠진 글자가 없는지 확인하세요.",
    "ExpiredToken": "키의 유효 기간이 지났습니다. 새 키를 받으세요.",
    "InvalidKeyPair.NotFound": "키 페어를 찾을 수 없습니다.",
    "InvalidAMIID.NotFound": "AMI 를 찾을 수 없습니다. AMI ID 가 이 리전의 것인지 확인하세요 (AMI 는 리전마다 다릅니다).",
    "InvalidAMIID.Malformed": "AMI ID 형식이 잘못됐습니다. 예) ami-0123456789abcdef0",
    "InstanceLimitExceeded": "이 리전의 인스턴스 개수 한도를 넘었습니다. 한도 증가를 요청하거나 안 쓰는 인스턴스를 정리하세요.",
    "VcpuLimitExceeded": "이 리전의 vCPU 한도를 넘었습니다. Service Quotas 에서 한도 증가를 요청하세요.",
    "InsufficientInstanceCapacity": "지금 이 가용 영역에 해당 인스턴스 타입의 여유가 없습니다. 잠시 뒤 다시 시도하세요.",
    "Unsupported": "이 인스턴스 타입은 선택된 가용 영역/리전에서 지원되지 않습니다.",
    "UnauthorizedOperation": "이 액세스 키에는 해당 작업 권한이 없습니다. AWS 관리자에게 EC2 권한(인스턴스 생성, 탄력적 IP, 보안 그룹)을 요청하세요.",
    "AccessDenied": "이 액세스 키에는 해당 작업 권한이 없습니다.",
    "InvalidParameterValue": "입력값이 AWS 에서 받아들여지지 않았습니다.",
    "RequestLimitExceeded": "AWS 요청이 너무 많습니다. 잠시 뒤 다시 시도하세요.",
}


def explain(e):
    """예외를 사용자가 읽을 수 있는 한국어 문장으로."""
    if isinstance(e, AwsError):
        return str(e)
    if isinstance(e, ClientError):
        err = e.response.get("Error", {})
        code, msg = err.get("Code", ""), err.get("Message", "")
        base = _CODE_HELP.get(code)
        if base:
            return "%s\n(AWS 응답: %s - %s)" % (base, code, msg)
        return "AWS 오류: %s - %s" % (code, msg)
    if isinstance(e, BotoCoreError):
        return ("AWS 에 연결하지 못했습니다. 인터넷 연결과 리전 이름을 확인하세요.\n(%s)" % e)
    return str(e)


def _tag(obj, key="Name"):
    for t in obj.get("Tags", []) or []:
        if t.get("Key") == key:
            return t.get("Value", "")
    return ""


def _retry(fn, codes, tries=8, delay=2.0, stop=None):
    """방금 만든 리소스가 AWS 안에서 아직 보이지 않아 NotFound 가 나올 때(실제 AWS 에서 흔함) 잠시 기다렸다 다시 시도."""
    for i in range(tries):
        try:
            return fn()
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") not in codes or i == tries - 1:
                raise
            _check_stop(stop)
            time.sleep(delay)


def _check_stop(stop):
    if stop and stop():
        raise StopRequested()


# ------------------------------------------------------------------ 입력 검사
_AMI_RE = re.compile(r"^ami-[0-9a-f]{8,17}$")
_TYPE_RE = re.compile(r"^[a-z][a-z0-9-]*\d[a-z0-9-]*\.[a-z0-9]+$")


def parse_ports(text):
    ports = []
    for part in re.split(r"[,\s]+", (text or "").strip()):
        if not part:
            continue
        if not part.isdigit() or not 1 <= int(part) <= 65535:
            raise AwsError("열 포트에 올바르지 않은 값이 있습니다: '%s'  (예: 80,443)" % part)
        if int(part) not in ports:
            ports.append(int(part))
    return ports


def sg_name(name):
    s = re.sub(r"[^A-Za-z0-9._\-:/()#,@\[\]+=&;{}!$*]", "-", name.strip()) + "-sg"
    return "x" + s if s.lower().startswith("sg-") else s


def validate(c, need_keys=True):
    """필수/형식 검사. 문제를 모두 모아서 한 번에 알려 줌."""
    bad = []
    if need_keys:
        if not c.get("access_key", "").strip():
            bad.append("① 액세스 키 ID")
        if not c.get("secret_key", "").strip():
            bad.append("① 비밀 액세스 키")
    if not c.get("region", "").strip():
        bad.append("① 리전")
    if not c.get("name", "").strip():
        bad.append("② 서버 이름")
    if c.get("ami_source", "current") not in ("current", "latest"):
        bad.append("③ OS 이미지 선택 (지금 쓰던 이미지 / 최신 Ubuntu)")
    elif c.get("ami_source", "current") == "current" and not _AMI_RE.match(c.get("ami_id", "").strip()):
        bad.append("③ AMI ID (예: ami-0123456789abcdef0)")
    if not _TYPE_RE.match(c.get("instance_type", "").strip()):
        bad.append("③ 인스턴스 타입 (예: t2.large)")
    try:
        gb = int(str(c.get("disk_gb", "")).strip())
        if not 8 <= gb <= 16384:
            raise ValueError
    except ValueError:
        bad.append("③ 디스크 크기 (8~16384 숫자, 예: 100)")
    if not c.get("key_name", "").strip():
        bad.append("③ 키 페어 이름")
    try:
        net = ipaddress.ip_network(c.get("ssh_cidr", "").strip(), strict=False)
        if net.prefixlen == 0:
            bad.append("④ SSH 허용 IP 가 전체(0.0.0.0/0)입니다. 특정 IP 만 허용하세요 (예: 203.0.113.10/32)")
    except ValueError:
        bad.append("④ SSH 허용 IP (예: 203.0.113.10/32)")
    pg = (c.get("pg_cidr") or "").strip()
    if pg:
        try:
            if ipaddress.ip_network(pg, strict=False).prefixlen == 0:
                bad.append("④ DB(5432·1521) 허용 IP 가 전체(0.0.0.0/0)입니다. 특정 IP 만 허용하세요 (예: 203.0.113.10/32)")
        except ValueError:
            bad.append("④ DB(5432·1521) 허용 IP (예: 203.0.113.10/32, 비우면 DB 포트는 열지 않음)")
    try:
        parse_ports(c.get("ports", ""))
    except AwsError as e:
        bad.append("④ " + str(e))
    vpc = c.get("vpc_id", "").strip()
    if vpc and not re.match(r"^vpc-[0-9a-f]{8,17}$", vpc):
        bad.append("④ VPC ID (예: vpc-0123abcd, 비우면 기본 VPC)")
    eip = c.get("eip_alloc_id", "").strip()
    if eip and not re.match(r"^eipalloc-[0-9a-f]{8,17}$", eip):
        bad.append("⑤ 탄력적 IP 할당 ID (예: eipalloc-0123abcd, 비우면 새로 할당)")
    if bad:
        raise AwsError("아래 칸을 확인하세요.\n\n  • " + "\n  • ".join(bad))


# ------------------------------------------------------------------ 조회 도우미
def identity(c):
    return sts_client(c).get_caller_identity()


def find_ami(ec2, ami_id):
    try:
        imgs = ec2.describe_images(ImageIds=[ami_id])["Images"]
    except ClientError as e:
        if e.response["Error"]["Code"].startswith("InvalidAMIID"):
            raise AwsError(explain(e))
        raise
    if not imgs:
        raise AwsError("AMI 를 찾을 수 없습니다: %s (이 리전에 있는 AMI 인지 확인하세요)" % ami_id)
    return _ami_info(imgs[0])


def _ami_info(im):
    """AMI 한 개의 정보. 이름에서 Ubuntu 버전을 읽어 '시험한 버전인지'도 함께 계산."""
    name = im.get("Name", "")
    m = _UBUNTU_NAME_RE.match(name)
    ver = "%s.%s" % (m.group(2), m.group(3)) if m else ""
    return {"id": im["ImageId"], "name": name, "desc": im.get("Description", ""),
            "arch": im.get("Architecture", ""), "root": im.get("RootDeviceName", "/dev/sda1"),
            "state": im.get("State", ""), "owner": im.get("OwnerId", ""),
            "created": im.get("CreationDate", ""), "version": ver,
            "lts": bool(m) and int(m.group(2)) % 2 == 0 and m.group(3) == "04",
            "tested": ver in TESTED_UBUNTU, "canonical": im.get("OwnerId", "") == CANONICAL_OWNER}


def resolve_latest_ubuntu(ec2):
    """Canonical 이 올린 Ubuntu 서버 이미지 중 가장 새 LTS 버전의 가장 최근 빌드를 찾음. 읽기만 함."""
    imgs = ec2.describe_images(Owners=[CANONICAL_OWNER], Filters=[
        {"Name": "name", "Values": ["ubuntu/images/hvm-ssd-gp3/ubuntu-*-??.04-amd64-server-*",
                                    "ubuntu/images/hvm-ssd/ubuntu-*-??.04-amd64-server-*"]},
        {"Name": "state", "Values": ["available"]}, {"Name": "architecture", "Values": ["x86_64"]},
        {"Name": "root-device-type", "Values": ["ebs"]}, {"Name": "virtualization-type", "Values": ["hvm"]},
    ]).get("Images", [])
    cands = []
    for im in imgs:
        a = _ami_info(im)
        # 이름 모양이 맞고, LTS 이고, 제작사 계정 소유인 것만 (이름을 흉내 낸 남의 이미지는 제외)
        if a["version"] and a["lts"] and a["canonical"] and a["state"] in ("", "available"):
            cands.append(a)
    if not cands:
        raise AwsError("최신 Ubuntu 이미지를 찾지 못했습니다 (Canonical 계정의 Ubuntu LTS 서버 이미지가 이 리전에 없음).\n"
                       "'지금 쓰던 이미지'를 고르고 AMI ID 를 직접 넣으세요.")
    top = max({a["version"] for a in cands}, key=lambda v: (int(v[:2]), int(v[3:])))
    return max((a for a in cands if a["version"] == top), key=lambda a: a["created"])


def resolve_ami(ec2, c):
    """'지금 쓰던 이미지'면 AMI ID 로, '최신 Ubuntu'면 자동으로 찾아서 돌려줌."""
    if c.get("ami_source", "current") == "latest":
        return resolve_latest_ubuntu(ec2)
    return find_ami(ec2, c["ami_id"].strip())


def ami_notice(a):
    """이 이미지를 쓸 때 사용자에게 보여 줄 검증 상태 문구 목록 [(수준, 문구)]. 막지는 않고 보여 주기만 함."""
    out = []
    if a.get("version"):
        label = "Ubuntu %s%s" % (a["version"], " LTS" if a.get("lts") else " (LTS 아님: 지원 기간이 짧음)")
        if a.get("tested"):
            out.append(("ok", "%s: ② 서버 환경 설정을 시험해 본 버전입니다." % label))
        else:
            out.append(("warn", "%s: 검증되지 않은 버전입니다. ② 서버 환경 설정은 Ubuntu %s 에서만 시험했습니다. "
                                "진행은 되지만 셋팅 중 실패할 수 있습니다." % (label, ", ".join(TESTED_UBUNTU))))
    else:
        out.append(("warn", "Ubuntu 버전을 이름에서 알 수 없는 이미지입니다: 검증되지 않았습니다."))
    if a.get("owner") and not a.get("canonical"):
        out.append(("warn", "Canonical(Ubuntu 제작사)이 아닌 계정(%s)의 이미지입니다." % a["owner"]))
    return out


def free_addresses(ec2):
    """어디에도 연결되지 않은 탄력적 IP 목록."""
    out = []
    for a in ec2.describe_addresses().get("Addresses", []):
        if not (a.get("AssociationId") or a.get("InstanceId") or a.get("NetworkInterfaceId")):
            out.append({"name": _tag(a), "ip": a.get("PublicIp", ""), "alloc_id": a.get("AllocationId", "")})
    return sorted(out, key=lambda x: (x["name"] == "", x["name"]))


def _default_vpc(ec2):
    vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}]).get("Vpcs", [])
    if not vpcs:
        raise AwsError("이 리전에 기본 VPC 가 없습니다. ④ 에 VPC ID 를 입력하세요.")
    return vpcs[0]["VpcId"]


def _existing_instances(ec2, name):
    res = ec2.describe_instances(Filters=[
        {"Name": "tag:Name", "Values": [name]}, {"Name": "instance-state-name", "Values": LIVE_STATES}])
    return [i for r in res.get("Reservations", []) for i in r.get("Instances", [])]


def _addr_of_instance(ec2, instance_id):
    for a in ec2.describe_addresses().get("Addresses", []):
        if a.get("InstanceId") == instance_id:
            return a
    return None


# ------------------------------------------------------------------ 사전 점검
def preflight(ec2, c, log):
    """키 페어·AMI·VPC·같은 이름 인스턴스를 확인하고 정보를 돌려줌. 아무것도 만들지 않음."""
    info = {}
    key = c["key_name"].strip()
    try:
        ec2.describe_key_pairs(KeyNames=[key])
        log("✔ 키 페어 '%s' 있음" % key)
    except ClientError as e:
        if e.response["Error"]["Code"] == "InvalidKeyPair.NotFound":
            names = [k["KeyName"] for k in ec2.describe_key_pairs().get("KeyPairs", [])]
            raise AwsError("키 페어 '%s' 가 %s 리전에 없습니다.\n이 리전에 있는 키 페어: %s\n"
                           "(키 페어는 리전마다 따로 있습니다. 이름이나 리전을 확인하세요.)"
                           % (key, c["region"], ", ".join(names) or "(없음)"))
        raise
    ami = resolve_ami(ec2, c)
    info["ami"] = ami
    log("✔ AMI%s: %s (%s)" % (" (최신 Ubuntu 자동 선택)" if c.get("ami_source") == "latest" else "", ami["name"] or ami["id"], ami["id"]))
    for level, text in ami_notice(ami):
        log(("✔ " if level == "ok" else "⚠ ") + text)
    if ami["state"] and ami["state"] != "available":
        raise AwsError("AMI 상태가 '%s' 입니다. 사용할 수 있는 AMI 가 아닙니다." % ami["state"])
    if "ubuntu" not in ("%s %s" % (ami["name"], ami["desc"])).lower():
        log("⚠ 이 AMI 는 Ubuntu 이미지가 아닌 것 같습니다. 접속 계정이 ubuntu 가 아닐 수 있습니다.")
    try:
        t = c["instance_type"].strip()
        archs = ec2.describe_instance_types(InstanceTypes=[t])["InstanceTypes"][0]["ProcessorInfo"]["SupportedArchitectures"]
        if ami["arch"] and ami["arch"] not in archs:
            raise AwsError("AMI 는 %s 용인데 인스턴스 타입 %s 는 %s 만 지원합니다. 맞는 쪽으로 바꾸세요."
                           % (ami["arch"], t, "/".join(archs)))
    except AwsError:
        raise
    except Exception:
        pass  # 이 점검은 참고용: 조회가 안 되면 건너뜀
    vpc = c.get("vpc_id", "").strip()
    if vpc:
        try:
            found_vpc = ec2.describe_vpcs(VpcIds=[vpc]).get("Vpcs")
        except ClientError as e:
            if e.response["Error"]["Code"].startswith("InvalidVpcID"):
                found_vpc = []
            else:
                raise
        if not found_vpc:
            raise AwsError("VPC 를 찾을 수 없습니다: %s  (VPC ID 와 리전을 확인하세요)" % vpc)
        info["vpc_id"], info["vpc_default"] = vpc, False
        log("✔ VPC: %s (직접 지정)" % vpc)
    else:
        info["vpc_id"], info["vpc_default"] = _default_vpc(ec2), True
        log("✔ VPC: %s (기본 VPC)" % info["vpc_id"])
    sgs = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [sg_name(c["name"])]},
                                                {"Name": "vpc-id", "Values": [info["vpc_id"]]}]).get("SecurityGroups", [])
    info["sg_existing"] = sgs[0]["GroupId"] if sgs else ""
    if sgs:
        log("⚠ 같은 이름의 보안 그룹이 이미 있습니다: %s (%s) → 새로 만들지 않고 빠진 규칙만 추가합니다" % (sg_name(c["name"]), sgs[0]["GroupId"]))
    found = _existing_instances(ec2, c["name"].strip())
    info["existing"] = found
    if found:
        i = found[0]
        log("⚠ 같은 이름(%s)의 인스턴스가 이미 있습니다: %s (%s)" % (c["name"].strip(), i["InstanceId"], i["State"]["Name"]))
    else:
        log("✔ 같은 이름의 인스턴스 없음")
    return info


# ------------------------------------------------------------------ 계획 / 확인 문구
def plan_text(c, info, ident):
    ports = parse_ports(c["ports"])
    sg_note = ("   ← 이미 있는 보안 그룹(%s) 재사용: 없는 규칙만 추가, 기존 규칙은 삭제하지 않음" % info["sg_existing"]) if info.get("sg_existing") else "   ← 새로 만듦"
    lines = ["AWS 계정: %s  (%s)" % (ident.get("Account", "?"), ident.get("Arn", "?")),
             "리전: %s" % c["region"].strip(), "",
             "이름: %s" % c["name"].strip(),
             "OS 이미지: %s  (%s)" % (info["ami"]["name"] or info["ami"]["id"], info["ami"]["id"]),
             "인스턴스: %s,  디스크 %s GB (gp3)" % (c["instance_type"].strip(), c["disk_gb"]),
             "키 페어: %s" % c["key_name"].strip(),
             "보안 그룹: %s  (SSH 22 ← %s,  열린 포트 %s ← 전체%s)" % (sg_name(c["name"]), c["ssh_cidr"].strip(),
                                                                  ", ".join(str(p) for p in ports) or "없음",
                                                                  (",  DB(PostgreSQL 5432 · Oracle 1521) ← %s" % c["pg_cidr"].strip()) if (c.get("pg_cidr") or "").strip() else "") + sg_note]
    lines[5:5] = [("   ✔ " if level == "ok" else "   ⚠ ") + text for level, text in ami_notice(info["ami"])]
    if info.get("existing") and c.get("resume"):
        i = info["existing"][0]
        lines.append("이어서 진행: 기존 인스턴스 %s (%s)에 탄력적 IP 만 연결 (인스턴스는 새로 만들지 않음)" % (i["InstanceId"], i["State"]["Name"]))
    if c.get("eip_alloc_id", "").strip():
        lines.append("탄력적 IP: 기존 %s 사용" % c["eip_alloc_id"].strip())
    else:
        lines.append("탄력적 IP: 새로 할당 (같은 이름으로 만들다 남은 IP 가 있으면 그것을 사용)")
    return lines


# ------------------------------------------------------------------ 실행
def run(c, log, step, stop=None, dry=False, check_ssh=True, confirm=None):
    """반환: 결과 dict.  dry=True 면 점검까지만 하고 아무것도 만들지 않음.
    confirm(lines) 이 주어지면 만들기 직전에 계획을 보여 주고, False 를 돌려주면 아무것도 만들지 않고 취소."""
    validate(c)
    c = dict(c)
    name = c["name"].strip()
    result = {"name": name, "region": c["region"].strip(), "dry": dry}

    step("cred", "진행중")
    ident = identity(c)
    result["account"], result["arn"] = ident.get("Account", ""), ident.get("Arn", "")
    log("✔ AWS 접속 확인: 계정 %s" % result["account"])
    step("cred", "완료")
    _check_stop(stop)

    ec2 = ec2_client(c)
    step("check", "진행중")
    info = preflight(ec2, c, log)
    result["ami"] = info["ami"]
    step("check", "완료")
    _check_stop(stop)

    existing = info["existing"]
    resume = bool(c.get("resume"))
    if existing and not resume:
        i = existing[0]
        raise AwsError("같은 이름 '%s' 의 인스턴스가 이미 있어서 새로 만들지 않았습니다.\n"
                       "  인스턴스 ID: %s  /  상태: %s  /  IP: %s\n\n"
                       "다른 이름으로 하거나, 그 인스턴스에 탄력적 IP 만 붙이려면 ⑤ 의 '이어서 진행'을 체크하세요."
                       % (name, i["InstanceId"], i["State"]["Name"], i.get("PublicIpAddress", "-")))
    if dry:
        free = free_addresses(ec2)
        log("연결 안 된 탄력적 IP: %d개%s" % (len(free), "  (" + ", ".join(
            "%s %s" % (f["name"] or "(이름없음)", f["ip"]) for f in free[:6]) + (" …" if len(free) > 6 else "") + ")" if free else ""))
        log("점검만 했습니다. 아무것도 만들지 않았습니다.", )
        return result

    if confirm is not None:
        lines = plan_text(c, info, ident)
        if not confirm(lines):
            log("취소했습니다. 아무것도 만들지 않았습니다.")
            raise StopRequested()

    # ---- 탄력적 IP 확보
    instance = existing[0] if existing else None
    if instance:
        have = _addr_of_instance(ec2, instance["InstanceId"])
        if have:
            step("eip", "완료"); step("sg", "건너뜀"); step("ec2", "건너뜀"); step("assoc", "완료")
            log("이 인스턴스에는 이미 탄력적 IP(%s)가 연결돼 있습니다. 할 일이 없습니다." % have["PublicIp"])
            result.update(instance_id=instance["InstanceId"], eip=have["PublicIp"], alloc_id=have["AllocationId"],
                          state=instance["State"]["Name"], reused=True)
            return _finish(ec2, c, result, log, step, stop, check_ssh)
    step("eip", "진행중")
    alloc = _get_eip(ec2, c, name, log)
    result["eip"], result["alloc_id"] = alloc["PublicIp"], alloc["AllocationId"]
    step("eip", "완료")
    _check_stop(stop)

    if instance:  # 이어서 진행: 보안 그룹·인스턴스는 이미 있음
        step("sg", "건너뜀"); step("ec2", "건너뜀")
        result["instance_id"] = instance["InstanceId"]
        result["sg_id"] = (instance.get("SecurityGroups") or [{}])[0].get("GroupId", "")
    else:
        step("sg", "진행중")
        result["sg_id"] = _ensure_sg(ec2, c, info, log)
        step("sg", "완료")
        _check_stop(stop)
        step("ec2", "진행중")
        result["instance_id"] = _create_instance(ec2, c, info, result["sg_id"], log)
        step("ec2", "완료")

    # ---- 실행 상태가 될 때까지 기다린 뒤 IP 연결
    _wait_running(ec2, result["instance_id"], log, stop)
    _check_stop(stop)
    step("assoc", "진행중")
    try:
        ec2.associate_address(AllocationId=result["alloc_id"], InstanceId=result["instance_id"], AllowReassociation=False)
    except ClientError as e:
        raise AwsError("인스턴스는 만들어졌지만 탄력적 IP 연결에 실패했습니다.\n  인스턴스 ID: %s\n  탄력적 IP: %s (%s)\n%s\n\n"
                       "원인을 해결한 뒤 같은 이름으로 다시 실행하고 ⑤ '이어서 진행'을 체크하면 IP 만 다시 붙입니다."
                       % (result["instance_id"], result["eip"], result["alloc_id"], explain(e)))
    got = _addr_of_instance(ec2, result["instance_id"])
    if not got or got["AllocationId"] != result["alloc_id"]:
        raise AwsError("탄력적 IP 를 연결했지만 확인되지 않았습니다. EC2 콘솔에서 인스턴스 %s 의 IP 를 확인하세요." % result["instance_id"])
    log("✔ 탄력적 IP %s 를 인스턴스 %s 에 연결했습니다." % (result["eip"], result["instance_id"]))
    step("assoc", "완료")
    d = _retry(lambda: ec2.describe_instances(InstanceIds=[result["instance_id"]]), ("InvalidInstanceID.NotFound",))["Reservations"][0]["Instances"][0]
    result["state"] = d["State"]["Name"]
    result["private_ip"] = d.get("PrivateIpAddress", "")
    result["az"] = d.get("Placement", {}).get("AvailabilityZone", "")
    return _finish(ec2, c, result, log, step, stop, check_ssh)


def _finish(ec2, c, result, log, step, stop, check_ssh):
    if check_ssh:
        step("ssh", "진행중")
        ok = wait_port(result["eip"], 22, 120, stop)
        result["ssh_open"] = ok
        if ok:
            log("✔ %s:22 응답 있음 (SSH 접속 가능)" % result["eip"])
            step("ssh", "완료")
        else:
            log("⚠ %s:22 에 아직 응답이 없습니다. 방금 만든 서버는 1~2분 걸릴 수 있고, 이 PC 의 IP 가 보안 그룹 허용 IP(%s)와 "
                "다르면 계속 막혀 있는 것이 정상입니다." % (result["eip"], c["ssh_cidr"].strip()))
            step("ssh", "확인필요")
    else:
        step("ssh", "건너뜀")
    return result


def _get_eip(ec2, c, name, log):
    wanted = c.get("eip_alloc_id", "").strip()
    addrs = ec2.describe_addresses().get("Addresses", [])
    if wanted:
        a = next((x for x in addrs if x.get("AllocationId") == wanted), None)
        if not a:
            raise AwsError("탄력적 IP %s 를 이 리전에서 찾을 수 없습니다." % wanted)
        if a.get("AssociationId") or a.get("InstanceId") or a.get("NetworkInterfaceId"):
            raise AwsError("탄력적 IP %s(%s)는 이미 다른 곳에 연결돼 있어서 쓸 수 없습니다.\n"
                           "(다른 서버가 쓰는 IP 를 빼앗지 않도록 막았습니다. ⑤ 의 '연결 안 된 IP 보기'에서 고르세요.)"
                           % (a.get("PublicIp"), wanted))
        log("✔ 기존 탄력적 IP 사용: %s (%s)" % (a["PublicIp"], _tag(a) or "이름 없음"))
        if not _tag(a):
            ec2.create_tags(Resources=[wanted], Tags=[{"Key": "Name", "Value": name}])
        return a
    # 같은 이름으로 만들다 남은 연결 안 된 IP 가 있으면 재사용 (실패 후 다시 실행해도 IP 가 늘어나지 않게)
    for a in addrs:
        if _tag(a) == name and not (a.get("AssociationId") or a.get("InstanceId") or a.get("NetworkInterfaceId")):
            log("✔ 이전에 만들다 남은 같은 이름의 탄력적 IP 를 재사용: %s" % a["PublicIp"])
            return a
    try:
        a = ec2.allocate_address(Domain="vpc", TagSpecifications=[
            {"ResourceType": "elastic-ip", "Tags": [{"Key": "Name", "Value": name}]}])
    except ClientError as e:
        if e.response["Error"]["Code"] == "AddressLimitExceeded":
            free = free_addresses(ec2)
            msg = ["탄력적 IP 를 새로 만들 수 없습니다: 이 리전의 한도(%d개 사용 중)에 도달했습니다." % len(addrs),
                   "아무것도 만들지 않았고, 다른 IP 를 해제하지도 않았습니다.", ""]
            if free:
                msg.append("지금 어디에도 연결되지 않은 IP (⑤ 에 할당 ID 를 넣으면 이것을 씁니다):")
                msg += ["  • %-22s %-16s %s" % (f["name"] or "(이름 없음)", f["ip"], f["alloc_id"]) for f in free]
            msg += ["", "남의 IP 일 수 있으니 관리자에게 확인하고 고르거나, Service Quotas 에서 한도 증가를 요청하세요."]
            raise AwsError("\n".join(msg))
        raise
    log("✔ 탄력적 IP 새로 할당: %s (이름 %s)" % (a["PublicIp"], name))
    return a


def _ensure_sg(ec2, c, info, log):
    gname, vpc = sg_name(c["name"]), info["vpc_id"]
    found = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [gname]},
                                                  {"Name": "vpc-id", "Values": [vpc]}]).get("SecurityGroups", [])
    if found:
        sg_id = found[0]["GroupId"]
        log("✔ 보안 그룹 '%s' 이미 있음 → 재사용 (%s), 빠진 규칙만 추가" % (gname, sg_id))
    else:
        sg_id = ec2.create_security_group(GroupName=gname, VpcId=vpc, Description="Created by AutoSetup %s" %
                                          datetime.date.today().isoformat())["GroupId"]
        log("✔ 보안 그룹 생성: %s (%s)" % (gname, sg_id))
    rules = [{"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": c["ssh_cidr"].strip()}]}]
    for p in parse_ports(c["ports"]):
        rules.append({"IpProtocol": "tcp", "FromPort": p, "ToPort": p, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]})
    if (c.get("pg_cidr") or "").strip():   # DB 접속 확인용: PostgreSQL 5432 / Oracle 1521 은 지정한 IP 에서만
        for port in DB_PORTS:
            rules.append({"IpProtocol": "tcp", "FromPort": port, "ToPort": port, "IpRanges": [{"CidrIp": c["pg_cidr"].strip()}]})
    for r in rules:
        try:
            _retry(lambda r=r: ec2.authorize_security_group_ingress(GroupId=sg_id, IpPermissions=[r]), ("InvalidGroup.NotFound",))
            log("   규칙 추가: %s ← %s" % (r["FromPort"], r["IpRanges"][0]["CidrIp"]))
        except ClientError as e:
            if e.response["Error"]["Code"] != "InvalidPermission.Duplicate":
                raise
    return sg_id


def _create_instance(ec2, c, info, sg_id, log):
    t = c["instance_type"].strip()
    nic = {"AssociatePublicIpAddress": True, "DeviceIndex": 0, "Groups": [sg_id]}
    if not info["vpc_default"]:  # 기본 VPC 가 아니면 서브넷을 직접 지정해야 함
        subs = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [info["vpc_id"]]}]).get("Subnets", [])
        if not subs:
            raise AwsError("VPC %s 에 서브넷이 없습니다." % info["vpc_id"])
        subs.sort(key=lambda s: (not s.get("MapPublicIpOnLaunch"), s["SubnetId"]))
        nic["SubnetId"] = subs[0]["SubnetId"]
    kw = dict(
        MaxCount=1, MinCount=1, ImageId=info["ami"]["id"], InstanceType=t, KeyName=c["key_name"].strip(),
        EbsOptimized=False,
        BlockDeviceMappings=[{"DeviceName": info["ami"]["root"], "Ebs": {
            "Encrypted": False, "DeleteOnTermination": True, "Iops": 3000, "VolumeSize": int(str(c["disk_gb"]).strip()),
            "VolumeType": "gp3", "Throughput": 125}}],
        NetworkInterfaces=[nic],
        TagSpecifications=[{"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": c["name"].strip()}]}],
        MetadataOptions={"HttpEndpoint": "enabled", "HttpPutResponseHopLimit": 2, "HttpTokens": "required"},
        PrivateDnsNameOptions={"HostnameType": "ip-name", "EnableResourceNameDnsARecord": True,
                               "EnableResourceNameDnsAAAARecord": False},
    )
    if re.match(r"^t\d", t):  # 크레딧 옵션은 t 계열(버스트)에만 있음
        kw["CreditSpecification"] = {"CpuCredits": "standard"}
    iid = _retry(lambda: ec2.run_instances(**kw), ("InvalidGroup.NotFound",), tries=6)["Instances"][0]["InstanceId"]
    log("✔ 인스턴스 생성 요청: %s (%s)" % (iid, t))
    return iid


def _wait_running(ec2, iid, log, stop, timeout=300):
    t0 = time.time()
    last = ""
    while time.time() - t0 < timeout:
        _check_stop(stop)
        try:
            st = ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]["State"]["Name"]
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") == "InvalidInstanceID.NotFound":  # 방금 만든 인스턴스가 아직 안 보임
                time.sleep(2)
                continue
            raise
        if st != last:
            log("   인스턴스 상태: %s" % st)
            last = st
        if st == "running":
            return
        if st in ("terminated", "shutting-down"):
            raise AwsError("인스턴스가 시작되지 못하고 %s 상태가 됐습니다. EC2 콘솔에서 사유를 확인하세요." % st)
        time.sleep(4)
    raise AwsError("인스턴스가 %d초 안에 running 이 되지 않았습니다. EC2 콘솔에서 확인하세요 (ID: %s)." % (timeout, iid))


def wait_port(host, port, timeout, stop=None):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _check_stop(stop)
        try:
            with socket.create_connection((host, port), timeout=5):
                return True
        except OSError:
            time.sleep(4)
    return False


# ------------------------------------------------------------------ 결과 파일
def _safe(s):
    return re.sub(r'[\\/:*?"<>|]', "_", s).strip() or "서버"


def render_info(c, r):
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    L = ["=" * 64, "  %s AWS 정보" % r["name"], "  생성: %s   (AutoSetup)" % now, "=" * 64, ""]
    add = lambda k, v: L.append("  %-16s: %s" % (k, v))
    L.append("[서버]")
    add("서버 이름", r["name"])
    add("탄력적 IP", r.get("eip", "-"))
    add("접속 계정", "ubuntu")
    add("키 페어", c["key_name"].strip() + "   (키 파일은 AWS 에서 다시 받을 수 없으니 보관하세요)")
    add("PuTTY 접속", "Host %s, Port 22, Connection > SSH > Auth > Credentials 에 키 파일(.ppk) 지정" % r.get("eip", "-"))
    L += ["", "[AWS]"]
    add("계정 / 리전", "%s / %s" % (r.get("account", ""), r.get("region", "")))
    add("인스턴스 ID", r.get("instance_id", "-"))
    add("상태", r.get("state", "-"))
    add("가용 영역", r.get("az", "-"))
    add("프라이빗 IP", r.get("private_ip", "-"))
    a = r.get("ami", {})
    add("OS 이미지", "%s  (%s)" % (a.get("name", ""), a.get("id", "")))
    add("Ubuntu 버전", "%s%s   [%s]" % (a.get("version") or "알 수 없음", " LTS" if a.get("lts") else "",
                                      "최신 Ubuntu 자동 선택" if c.get("ami_source") == "latest" else "지금 쓰던 이미지"))
    for level, text in ami_notice(a):
        if level == "warn":
            add("※ 주의", text)
    add("인스턴스 타입", c["instance_type"].strip())
    add("디스크", "%s GB (gp3)" % c["disk_gb"])
    add("탄력적 IP 할당 ID", r.get("alloc_id", "-"))
    add("보안 그룹", "%s (%s)" % (sg_name(c["name"]), r.get("sg_id", "-")))
    add("열린 포트", "SSH 22 ← %s ;  %s ← 전체%s" % (c["ssh_cidr"].strip(), ", ".join(str(p) for p in parse_ports(c["ports"])) or "-",
                                                  (" ;  DB(PostgreSQL 5432 · Oracle 1521) ← %s" % c["pg_cidr"].strip()) if (c.get("pg_cidr") or "").strip() else ""))
    add("콘솔 주소", "https://%s.console.aws.amazon.com/ec2/home?region=%s#InstanceDetails:instanceId=%s" % (
        r["region"], r["region"], r.get("instance_id", "")))
    L += ["", "[다음 단계]", "  AutoSetup 의 '② 서버 환경 설정'에서 ① 서버 접속에 아래처럼 입력하세요.",
          "    서버 IP: %s   포트: 22   접속 계정: ubuntu   인증 방식: 키 파일 (%s 의 .pem/.ppk)" % (r.get("eip", "-"), c["key_name"].strip()),
          "  (이 파일에는 액세스 키가 들어 있지 않습니다.)", ""]
    return "\r\n".join(L)


def write_info(c, r, folder):
    path = os.path.join(folder, "%s AWS 정보.txt" % _safe(r["name"]))
    if os.path.exists(path):
        stamp = datetime.datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y%m%d_%H%M%S")
        base, ext = os.path.splitext(path)
        try:
            os.replace(path, "%s_%s%s" % (base, stamp, ext))
        except OSError:
            pass
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        f.write(render_info(c, r))
    return path
