"""① AWS 인스턴스 생성 화면 (합친 프로그램의 한 쪽). 로직은 awsstage.py."""
import datetime
import json
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

import app
import awsstage as aws

PROFILE_SECRETS = ["access_key", "secret_key"]
STATUS_COLOR = {"진행중": "#d18b00", "완료": "green", "실패": "red", "건너뜀": "#888", "확인필요": "#d18b00"}


class AwsPage:
    # 환경 설정 화면과 같은 입력 영역(스크롤 한 장) 코드를 그대로 씀
    var = app.App.var
    scroll_form = app.App.scroll_form

    def __init__(self, root, parent, on_handoff=None):
        self.root, self.parent, self.on_handoff = root, parent, on_handoff
        self.q = queue.Queue()
        self.worker = None
        self.stop_flag = False
        self.logfile = None
        self.result = None
        self._cur = aws.STEPS[0][0]
        self.vars = {}
        self.secret_entries = []
        self.build_ui()
        self.reset_values()
        self.on_ami_source()
        root.after(100, self.poll_queue)

    # ------------------------------------------------------------ 값
    def reset_values(self):
        defaults = dict(aws.DEFAULTS)   # 입력값은 자동 저장하지 않으므로 항상 '기본 인스턴스' 값 + 빈칸으로 시작
        for k, v in self.vars.items():
            v.set(defaults.get(k, False if isinstance(v, tk.BooleanVar) else ""))

    def collect(self):
        c = {k: v.get() for k, v in self.vars.items()}
        for k in c:
            if isinstance(c[k], str):
                c[k] = c[k].strip()
        return c

    # ------------------------------------------------------------ 화면
    def build_ui(self):
        app.configure_styles()
        top = ttk.Frame(self.parent, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="AWS 인스턴스 생성", style="Head.TLabel").pack(side="left")
        ttk.Button(top, text="💾 입력값 저장", command=self.save_profile).pack(side="left", padx=(14, 2))
        ttk.Button(top, text="📂 불러오기", command=self.load_profile).pack(side="left", padx=2)
        ttk.Label(top, text="  깡통 서버만 만듭니다: 인스턴스 생성 → 탄력적 IP 할당·연결", foreground="#777").pack(side="left")
        self.show_pw = tk.BooleanVar()
        ttk.Checkbutton(top, text="키 표시", variable=self.show_pw, command=self.toggle_pw).pack(side="right", padx=10)

        body = ttk.PanedWindow(self.parent, orient="vertical")
        body.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        upper = ttk.Frame(body)
        body.add(upper, weight=3)

        outer, f = self.scroll_form(upper)
        outer.pack(side="left", fill="both", expand=True)
        f.r = 0

        f.section("① AWS 접속", "AWS 계정에 접속하는 액세스 키입니다. 이 키로 인스턴스와 탄력적 IP 를 만듭니다. (키는 파일에 자동 저장되지 않습니다)")
        f.field("액세스 키 ID", "access_key", "IAM 사용자의 액세스 키 ID.  보통 AKIA 로 시작합니다.", secret=True, width=34)
        f.field("비밀 액세스 키", "secret_key", "액세스 키 ID 와 짝인 비밀 키 (처음 만들 때 한 번만 보이는 긴 문자열).", secret=True, width=34)
        f.field("리전", "region", "서버를 만들 지역. 서울 = ap-northeast-2.  키 페어·AMI 는 리전마다 따로 있습니다.", width=22)
        f.widget(None, ttk.Button(f.t, text="AWS 접속 테스트", command=self.test_conn), sticky="w",
                 hint="키가 맞는지, 어느 AWS 계정인지, 아래 키 페어가 이 리전에 있는지 확인합니다. 아무것도 만들지 않습니다.")

        f.section("② 서버 이름", "이 이름이 인스턴스의 Name 이 됩니다.")
        f.field("서버 이름", "name",
                "(필수) 예) WEBSTYLE_TEST.  탄력적 IP 의 이름, 보안 그룹 이름('이름-sg'), 정보 파일 이름에도 같이 쓰입니다.\n"
                "같은 이름의 인스턴스가 이미 있으면 새로 만들지 않고 알려 줍니다.", width=34)

        f.section("③ 인스턴스 (Ubuntu)", "만들 서버의 사양입니다. 기본값은 콘솔에서 만들던 기본 인스턴스와 같습니다.")
        src = ttk.Frame(f.t)
        sv = self.var("ami_source")
        ttk.Radiobutton(src, text="지금 쓰던 이미지 (AMI ID 로 지정)", value="current", variable=sv).pack(side="left")
        ttk.Radiobutton(src, text="신규: 최신 Ubuntu 자동 선택", value="latest", variable=sv).pack(side="left", padx=16)
        f.widget("OS 이미지 선택", src, sticky="w",
                 hint="신규를 고르면 Canonical(Ubuntu 제작사)이 올린 가장 새 LTS 이미지를 자동으로 찾습니다.\n"
                      "※ 신규 버전은 검증되지 않았을 수 있습니다. 확인창·점검 결과·정보 파일에 '검증 여부'를 표시합니다. (막지는 않음)")
        ami_widgets = f.field("AMI ID", "ami_id", "'지금 쓰던 이미지'를 고른 경우에만 쓰입니다. 리전마다 다릅니다.  → 아래 [AMI 확인]", width=30)
        self.ami_entry = ami_widgets[1]
        sv.trace_add("write", lambda *_: self.on_ami_source())
        f.widget(None, ttk.Button(f.t, text="AMI 확인", command=self.check_ami), sticky="w",
                 hint="고른 방식으로 실제 어떤 이미지(이름·Ubuntu 버전·날짜)가 쓰이는지, 검증된 버전인지 보여 줍니다. 아무것도 만들지 않습니다.")
        f.field("인스턴스 타입", "instance_type", "서버 사양. 예) t2.large = CPU 2개, 메모리 8GB.", width=20)
        f.field("디스크 크기 (GB)", "disk_gb", "서버 디스크 용량. 100 = 100GB (gp3). 나중에 늘릴 수는 있지만 줄일 수는 없습니다.", width=10)
        f.field("키 페어 이름", "key_name",
                "서버에 SSH 로 접속할 때 쓰는 키의 AWS 쪽 이름. 이미 AWS 에 있는 키 페어 이름을 넣으세요 (키 파일은 가지고 계신 것).\n"
                "새로 만들지 않습니다. 이 리전에 없으면 만들기 전에 알려 줍니다.", width=26)

        f.section("④ 보안 그룹 (방화벽)", "서버로 들어올 수 있는 접속을 정합니다. 이름·포트가 같은 보안 그룹이 이미 있으면 그것을 씁니다.")
        f.field("SSH 허용 IP", "ssh_cidr",
                "SSH(22번 포트)로 접속할 수 있는 IP. 끝의 /32 는 'IP 한 개'라는 뜻.  예) 203.0.113.10/32 (사무실)\n"
                "전체 공개(0.0.0.0/0)는 보안상 막아 두었습니다.", width=24)
        f.field("DB 허용 IP", "pg_cidr",
                "DB(PostgreSQL 5432 · Oracle 1521)로 접속할 수 있는 IP. DB 접속 프로그램(DBeaver 등)에서 접속해 볼 때 필요합니다.  예) 203.0.113.10/32\n"
                "비우면 DB 포트는 열지 않습니다. 전체 공개(0.0.0.0/0)는 막아 두었습니다.", width=24)
        f.field("열 포트", "ports", "누구나 접속할 수 있게 열 포트. 쉼표로 구분.  80,443 = 웹(HTTP) / HTTPS.  도메인을 쓰므로 81 은 필요 없습니다.", width=24)
        f.field("VPC ID", "vpc_id", "(선택) 비우면 기본 VPC 에 만듭니다. 다른 VPC 에 만들 때만 입력.  예) vpc-0123abcd", width=24)

        f.section("⑤ 탄력적 IP", "서버가 다시 시작돼도 바뀌지 않는 고정 IP 를 만들어 연결합니다.")
        f.field("사용할 기존 IP (할당 ID)", "eip_alloc_id",
                "(선택) 비우면 새 IP 를 만들어 이름을 붙이고 연결합니다.  이미 만들어 둔 '연결 안 된 IP' 를 쓰려면 아래 버튼으로 고르세요.\n"
                "다른 서버에 연결된 IP 는 가져오지 않고, 어떤 IP 도 삭제(해제)하지 않습니다.", width=30)
        f.widget(None, ttk.Button(f.t, text="연결 안 된 IP 보기", command=self.show_free), sticky="w",
                 hint="이 리전에서 어디에도 연결되지 않은 탄력적 IP 목록입니다. 한도(개수 제한)에 걸렸을 때 여기서 고르면 됩니다.")
        f.check("같은 이름 인스턴스가 있으면 이어서 진행 (IP 만 붙이기)", "resume",
                "이전에 인스턴스는 만들어졌는데 IP 연결에서 멈췄을 때만 체크하세요. 인스턴스를 새로 만들지 않고 IP 만 붙입니다.")

        f.section("⑥ 환경 설정으로 넘기기", "만들기가 끝나면 '② 서버 환경 설정' 화면의 서버 접속 칸을 자동으로 채워 줍니다.")
        f.field("키 파일 (.pem / .ppk)", "key_path",
                "(선택) 위 키 페어의 키 파일 경로. 넣어 두면 ② 화면의 '키 파일' 칸까지 채워집니다.\n"
                "이 PC 에서만 쓰고 AWS 로 올리지 않습니다.", browse=self.browse_key)
        f.widget(None, ttk.Frame(f.t, height=8))

        # 오른쪽: 진행
        side = ttk.LabelFrame(upper, text=" 진행 ", padding=8)
        side.pack(side="left", fill="y", padx=(10, 2))
        self.status = {}
        for i, (key, title) in enumerate(aws.STEPS):
            ttk.Label(side, text="%d. %s" % (i + 1, title)).grid(row=i, column=0, sticky="w")
            lb = ttk.Label(side, text="", width=8)
            lb.grid(row=i, column=1, sticky="w")
            self.status[key] = lb
        n = len(aws.STEPS)
        self.start_btn = ttk.Button(side, text="▶  인스턴스 만들기", command=lambda: self.start(False))
        self.start_btn.grid(row=n, column=0, columnspan=2, sticky="we", pady=(14, 4), ipady=6)
        self.check_btn = ttk.Button(side, text="점검만 하기", command=lambda: self.start(True))
        self.check_btn.grid(row=n + 1, column=0, columnspan=2, sticky="we", pady=2)
        self.stop_btn = ttk.Button(side, text="■  중지", command=self.stop, state="disabled")
        self.stop_btn.grid(row=n + 2, column=0, columnspan=2, sticky="we", pady=2)
        ttk.Separator(side).grid(row=n + 3, column=0, columnspan=2, sticky="we", pady=10)
        self.result_lbl = ttk.Label(side, text="", justify="left", wraplength=230, foreground="#1f4e79")
        self.result_lbl.grid(row=n + 4, column=0, columnspan=2, sticky="w")
        self.next_btn = ttk.Button(side, text="② 환경 설정으로 이동 →", command=self.go_env, state="disabled")
        self.next_btn.grid(row=n + 5, column=0, columnspan=2, sticky="we", pady=(8, 0), ipady=4)

        lf = ttk.LabelFrame(body, text=" 진행 로그 ", padding=4)
        body.add(lf, weight=2)
        done = []

        def set_sash(_e=None):
            if not done and body.winfo_height() > 200:
                done.append(1)
                self.root.after(60, lambda: body.sashpos(0, int(body.winfo_height() * 0.66)))
        body.bind("<Map>", set_sash)
        body.bind("<Configure>", set_sash)
        self.logbox = scrolledtext.ScrolledText(lf, font=("Consolas", 9), bg="#1e1e1e", fg="#d4d4d4",
                                                insertbackground="white", state="disabled", wrap="char")
        self.logbox.pack(fill="both", expand=True)
        for tag, color in (("head", "#4fc1ff"), ("ok", "#6a9955"), ("err", "#f48771"), ("warn", "#dcdcaa")):
            self.logbox.tag_config(tag, foreground=color)
        self.logbox.tag_config("head", font=("Consolas", 10, "bold"))

    def on_ami_source(self):
        self.ami_entry.config(state="normal" if self.vars["ami_source"].get() == "current" else "disabled")

    def toggle_pw(self):
        for e in self.secret_entries:
            e.config(show="" if self.show_pw.get() else "●")

    def browse_key(self):
        p = filedialog.askopenfilename(title="키 파일 선택", filetypes=[("키 파일", "*.pem *.ppk *.key"), ("모든 파일", "*.*")])
        if p:
            self.vars["key_path"].set(p)

    # ------------------------------------------------------------ 로그 / 큐
    def log(self, msg, tag=None):
        self.q.put(("log", msg, tag))

    def set_step(self, key, text):
        if text == "진행중":
            self._cur = key
        self.q.put(("status", key, text))

    def poll_queue(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "log":
                    _, msg, tag = item
                    if tag is None:
                        tag = "err" if "✗" in msg else ("warn" if msg.startswith("⚠") else ("ok" if msg.startswith("✔") else None))
                    self.logbox.config(state="normal")
                    self.logbox.insert("end", msg + "\n", tag or ())
                    self.logbox.see("end")
                    self.logbox.config(state="disabled")
                    if self.logfile:
                        self.logfile.write(msg + "\n")
                        self.logfile.flush()
                elif kind == "status":
                    _, key, text = item
                    if key in self.status:
                        self.status[key].config(text=text, foreground=STATUS_COLOR.get(text, "black"))
                elif kind == "ask":            # 작업 스레드가 확인을 요청 (대화상자는 화면 스레드에서만)
                    _, lines, holder = item
                    holder["answer"] = messagebox.askyesno(
                        "만들까요?", "아래 내용으로 AWS 에 만듭니다. 비용이 발생합니다.\n\n" + "\n".join(lines) + "\n\n진행할까요?")
                    holder["event"].set()
                elif kind == "info":
                    messagebox.showinfo(item[1], item[2])
                elif kind == "warn":
                    messagebox.showwarning(item[1], item[2])
                elif kind == "free":
                    self.free_dialog(item[1])
                elif kind == "done":
                    _, ok, err, result = item
                    self.set_busy(False)
                    if self.logfile:
                        self.logfile.close()
                        self.logfile = None
                    if result and result.get("instance_id"):
                        self.result = result
                        self.result_lbl.config(text="서버: %s\n탄력적 IP: %s\n인스턴스: %s" % (
                            result["name"], result.get("eip", "-"), result["instance_id"]))
                        self.next_btn.config(state="normal")
                    if ok:
                        messagebox.showinfo("완료", ok)
                    if err:
                        messagebox.showerror("오류", err)
        except queue.Empty:
            pass
        self.root.after(80, self.poll_queue)

    def set_busy(self, busy):
        st = "disabled" if busy else "normal"
        self.start_btn.config(state=st)
        self.check_btn.config(state=st)
        self.stop_btn.config(state="normal" if busy else "disabled")

    def run_bg(self, fn):
        if self.busy():
            messagebox.showinfo("실행 중", "이미 작업이 실행 중입니다.")
            return False
        self.stop_flag = False
        self.set_busy(True)
        self.worker = threading.Thread(target=fn, daemon=True)
        self.worker.start()
        return True

    def busy(self):
        return bool(self.worker and self.worker.is_alive())

    def stop(self):
        self.stop_flag = True
        self.log("중지 요청...", "warn")

    def on_close(self):
        self.stop_flag = True

    # ------------------------------------------------------------ 작은 작업 (만들지 않음)
    def _need_keys(self, c):
        if not (c["access_key"] and c["secret_key"] and c["region"]):
            messagebox.showwarning("AWS 접속", "① 액세스 키 ID, 비밀 액세스 키, 리전을 입력하세요.")
            return False
        return True

    def test_conn(self):
        c = self.collect()
        if not self._need_keys(c):
            return

        def job():
            err = None
            try:
                ident = aws.identity(c)
                self.log("✔ AWS 접속 성공: 계정 %s" % ident["Account"], "ok")
                msg = "접속 성공\n\nAWS 계정: %s\n사용자: %s\n리전: %s" % (ident["Account"], ident["Arn"], c["region"])
                if c["key_name"]:
                    ec2 = aws.ec2_client(c)
                    try:
                        ec2.describe_key_pairs(KeyNames=[c["key_name"]])
                        msg += "\n\n키 페어 '%s': 이 리전에 있음" % c["key_name"]
                    except Exception as e:
                        msg += "\n\n⚠ 키 페어 '%s' 를 확인하지 못했습니다:\n%s" % (c["key_name"], aws.explain(e).split("\n")[0])
                self.q.put(("info", "AWS 접속 테스트", msg))
            except Exception as e:
                err = aws.explain(e)
                self.log("✗ " + err.replace("\n", " "), "err")
            finally:
                self.q.put(("done", None, err, None))
        self.run_bg(job)

    def check_ami(self):
        c = self.collect()
        if not self._need_keys(c):
            return

        def job():
            err = None
            try:
                a = aws.resolve_ami(aws.ec2_client(c), c)
                notes = "\n".join(("✔ " if lv == "ok" else "⚠ ") + t for lv, t in aws.ami_notice(a))
                self.q.put(("info", "AMI 확인", "%s\n\nAMI: %s\n이름: %s\n설명: %s\nUbuntu 버전: %s\n구조: %s\n루트 디스크: %s\n만든 날: %s\n소유자: %s\n상태: %s" % (
                    notes, a["id"], a["name"], a["desc"] or "-", a["version"] or "알 수 없음", a["arch"], a["root"],
                    a["created"][:10], a["owner"], a["state"])))
            except Exception as e:
                err = aws.explain(e)
            finally:
                self.q.put(("done", None, err, None))
        self.run_bg(job)

    def show_free(self):
        c = self.collect()
        if not self._need_keys(c):
            return

        def job():
            err = None
            try:
                items = aws.free_addresses(aws.ec2_client(c))
                if items:
                    self.q.put(("free", items))
                else:
                    self.q.put(("info", "연결 안 된 IP", "이 리전에는 연결되지 않은 탄력적 IP 가 없습니다."))
            except Exception as e:
                err = aws.explain(e)
            finally:
                self.q.put(("done", None, err, None))
        self.run_bg(job)

    def free_dialog(self, items):
        win = tk.Toplevel(self.root)
        win.title("연결 안 된 탄력적 IP")
        win.transient(self.root.winfo_toplevel())
        ttk.Label(win, text="어디에도 연결되지 않은 IP 입니다. 남이 쓸 예정으로 잡아 둔 것일 수 있으니 관리자에게 확인하고 고르세요.",
                  wraplength=560, justify="left").pack(padx=12, pady=(12, 6), anchor="w")
        lb = tk.Listbox(win, width=78, height=min(14, max(4, len(items))), font=("Consolas", 10), exportselection=False)
        for it in items:
            lb.insert("end", "%-24s %-16s %s" % (it["name"] or "(이름 없음)", it["ip"], it["alloc_id"]))
        lb.pack(padx=12, pady=4)

        def pick(_e=None):
            sel = lb.curselection()
            if sel:
                self.vars["eip_alloc_id"].set(items[sel[0]]["alloc_id"])
                win.destroy()
        lb.bind("<Double-Button-1>", pick)
        bf = ttk.Frame(win)
        bf.pack(pady=(4, 12))
        ttk.Button(bf, text="이 IP 사용", command=pick).pack(side="left", padx=4)
        ttk.Button(bf, text="닫기", command=win.destroy).pack(side="left", padx=4)

    # ------------------------------------------------------------ 만들기 / 점검
    def start(self, dry):
        c = self.collect()
        try:
            aws.validate(c)
        except aws.AwsError as e:
            messagebox.showwarning("입력 확인", str(e))
            return
        if self.busy():
            messagebox.showinfo("실행 중", "이미 작업이 실행 중입니다.")
            return
        for key, _ in aws.STEPS:
            self.status[key].config(text="")
        self.result = None
        self.result_lbl.config(text="")
        self.next_btn.config(state="disabled")
        os.makedirs(app.LOG_DIR, exist_ok=True)
        lp = os.path.join(app.LOG_DIR, "aws_%s_%s.log" % (
            "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in c["name"]),
            datetime.datetime.now().strftime("%Y%m%d_%H%M%S")))
        self.logfile = open(lp, "w", encoding="utf-8")
        self.log("━━━━━ %s ━━━━━" % ("점검만 하기 (아무것도 만들지 않음)" if dry else "AWS 인스턴스 만들기"), "head")

        def confirm(lines):
            holder = {"event": threading.Event(), "answer": False}
            self.q.put(("ask", lines, holder))
            while not holder["event"].wait(0.3):
                if self.stop_flag:
                    return False
            return holder["answer"]

        def job():
            ok = err = result = None
            try:
                result = aws.run(c, self.log, self.set_step, stop=lambda: self.stop_flag, dry=dry, confirm=confirm)
                if dry:
                    ok = "점검이 끝났습니다. 문제가 없고, 아무것도 만들지 않았습니다."
                else:
                    ok = self.finish(c, result)
            except aws.StopRequested:
                self.log("■ 중지/취소했습니다.", "warn")
                self.q.put(("status", self._cur, ""))
            except Exception as e:
                err = aws.explain(e)
                self.log("✗ " + err.replace("\n", " | "), "err")
                self.q.put(("status", self._cur, "실패"))
            finally:
                self.q.put(("done", ok, err, result))
        self.run_bg(job)

    def finish(self, c, result):
        """성공 후: 정보 파일 + 환경 설정으로 넘길 접속 정보 파일을 저장. 안내 문구를 돌려줌."""
        from summary import properties_dir
        info_path = aws.write_info(c, result, properties_dir())
        self.log("📄 AWS 정보 파일: %s" % info_path, "ok")
        values = self.handoff_values(c, result)
        prof = os.path.join(app.PROFILE_DIR, "%s 접속정보.json" % aws._safe(result["name"]))
        try:
            os.makedirs(app.PROFILE_DIR, exist_ok=True)
            with open(prof, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "mode": "ubuntu", "includes_secrets": False,
                           "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "values": values}, f, ensure_ascii=False, indent=2)
            self.log("📄 환경 설정용 접속 정보: %s  (② 화면의 📂 불러오기로 쓸 수 있음)" % prof, "ok")
        except OSError as e:
            self.log("⚠ 접속 정보 파일을 저장하지 못했습니다: %s" % e, "warn")
        msg = ("서버를 만들었습니다.\n\n  이름: %s\n  탄력적 IP: %s\n  인스턴스: %s\n  접속 계정: ubuntu\n\n"
               "AWS 정보 파일: %s\n\n다음은 오른쪽 아래 [② 환경 설정으로 이동 →] 을 누르세요." % (
                   result["name"], result.get("eip", "-"), result["instance_id"], info_path))
        if result.get("ssh_open") is False:
            msg += "\n\n※ 22번 포트가 아직 응답하지 않습니다. 1~2분 뒤 다시 확인하거나, 이 PC 의 IP 가 SSH 허용 IP 인지 확인하세요."
        return msg

    def handoff_values(self, c, result):
        v = {"host": result.get("eip", ""), "port": "22", "user": "ubuntu", "auth": "key"}
        if c.get("key_path"):
            v["key_path"] = c["key_path"]
        return v

    def go_env(self):
        if not self.result:
            return
        if self.on_handoff:
            self.on_handoff(self.handoff_values(self.collect(), self.result))

    # ------------------------------------------------------------ 입력값 저장 / 불러오기
    def save_profile(self):
        c = self.collect()
        os.makedirs(app.PROFILE_DIR, exist_ok=True)
        path = filedialog.asksaveasfilename(
            title="입력값을 저장할 파일", initialdir=app.PROFILE_DIR, initialfile="%s_AWS.json" % (c["name"] or "입력값"),
            defaultextension=".json", filetypes=[("AutoSetup 입력값", "*.json"), ("모든 파일", "*.*")])
        if not path:
            return
        ans = messagebox.askyesnocancel(
            "액세스 키도 저장할까요?",
            "액세스 키 ID 와 비밀 액세스 키까지 파일에 저장할까요?\n\n"
            "예: 불러오면 키까지 한 번에 채워집니다. (파일에 글자 그대로 적히니 보관에 매우 주의하세요)\n"
            "아니오: 키는 빼고 저장합니다. (불러온 뒤 키만 다시 입력)")
        if ans is None:
            return
        values = dict(c)
        if not ans:
            for k in PROFILE_SECRETS:
                values.pop(k, None)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "kind": "aws", "includes_secrets": bool(ans),
                           "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "values": values}, f, ensure_ascii=False, indent=2)
        except OSError as e:
            messagebox.showerror("저장 실패", str(e))
            return
        self.log("입력값 %d개를 저장했습니다%s: %s" % (len(values), " (키 포함)" if ans else " (키 제외)", path), "ok")

    def load_profile(self):
        os.makedirs(app.PROFILE_DIR, exist_ok=True)
        path = filedialog.askopenfilename(title="불러올 입력값 파일", initialdir=app.PROFILE_DIR,
                                          filetypes=[("AutoSetup 입력값", "*.json"), ("모든 파일", "*.*")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("kind") != "aws" or not isinstance(data.get("values"), dict):
                raise ValueError("'AWS 인스턴스 생성' 입력값 파일이 아닙니다. (서버 환경 설정 값은 ② 화면에서 불러오세요.)")
            n = 0
            for k, v in data["values"].items():
                if k in self.vars:
                    try:
                        self.vars[k].set(v)
                        n += 1
                    except tk.TclError:
                        pass
        except Exception as e:
            messagebox.showerror("불러오기 실패", "파일을 읽지 못했습니다.\n\n%s" % e)
            return
        self.log("입력값 %d개를 불러왔습니다 (%s 저장, %s): %s" % (
            n, data.get("saved_at", "저장 시각 없음"), "키 포함" if data.get("includes_secrets") else "키 없음 - 액세스 키는 다시 입력하세요", path), "ok")
