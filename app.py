"""AWS Ubuntu 서버 자동 환경 셋팅 (GUI)."""
import datetime
import json
import os
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

import deploygen
import summary
from sshrunner import Remote, SetupError, StopRequested
from steps import RECONNECT_AFTER, STEPS, check_os

BASE_DIR = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
LOG_DIR = os.path.join(BASE_DIR, "logs")
PROFILE_DIR = os.path.join(BASE_DIR, "profiles")   # 입력값 저장 파일 기본 위치
# 입력값 파일에 '비밀번호 포함' 으로 저장할 때만 들어가는 칸들
PROFILE_SECRETS = ["password", "key_pass", "root_pw", "work_pw", "git_pw", "db_pw", "pg_admin_pw"]

MODE_FIELDS = ["project1", "project2", "deploy_dir", "scripts", "db_container", "db_user", "db_name",
               "site1_name", "site1_count", "site1_domain", "site2_name", "site2_count", "site2_domain",
               "deploy_mode", "tomcat_mem", "tomcat_image", "apache_name", "ssl", "ssl_cert", "ssl_key",
               "db_pw", "pg_admin_pw", "db_mem", "pg_version", "git_push", "db_type", "ora_image", "ora_src_schema",
               "db_where", "db_host", "db_port", "ora_conn", "ora_ext_name", "site1_siteenv", "site2_siteenv"]
SECRET_FIELDS = ["password", "key_pass", "root_pw", "work_pw", "backup"]  # 저장하지 않음
DEFAULTS = {
    "host": "", "port": "22", "user": "ubuntu", "auth": "key", "password": "", "key_path": "", "key_pass": "",
    "root_pw": "", "work_user": "ubuntu", "work_pw": "", "nopasswd": True,
    "locale": "ko_KR.UTF-8", "timezone": "Asia/Seoul", "remove_en": True,
    "git_host": "git.example.com", "git_user": "git", "git_pw": "", "git_base": "~/repository", "fw_repo": "MY_FRAMEWORK",
    "extra_repos": "", "project1": "", "project2": "", "deploy_dir": "", "scripts": [], "fix_crlf": True,
    "db_container": "postgres18", "db_user": "", "db_name": "", "backup": "",
    "site1_name": "usr", "site1_count": "1", "site1_domain": "", "site2_name": "adm", "site2_count": "1",
    "site2_domain": "", "deploy_mode": "template", "tomcat_mem": "1g", "tomcat_image": "tomcat:9.0.105-jdk11",
    "apache_name": "apache2", "ssl": False, "ssl_cert": "", "ssl_key": "", "db_pw": "", "pg_admin_pw": "",
    "db_mem": "4GB", "pg_version": "", "git_push": True,
    "db_type": "postgres", "ora_image": deploygen.ORA_IMAGE_DEFAULT, "ora_src_schema": "",
    "db_where": "container", "db_host": "", "db_port": "", "ora_conn": "sid", "ora_ext_name": "",
    "site1_siteenv": "", "site2_siteenv": "",
}
SITEENV_HINT = ("앱 환경 파일(SiteEnv_user/adm)을 만들 때 복사할 기준 파일. 프로젝트 폴더 안 경로.  예) src/SiteEnv.properties\n"
                "비우면 서버에서 자동으로 찾습니다 (src/main/resources → src → resources → 프로젝트 전체). "
                "여러 개 있거나 이름이 다르면 '찾아보기'로 고르세요.")
SITEENV_SKIP_DIRS = {".git", ".svn", "target", "build", "classes", "test", "node_modules", "bin"}


def find_siteenv(project_dir):
    """PC 에 있는 프로젝트 폴더에서 SiteEnv 후보 (프로젝트 기준 상대 경로, / 구분)."""
    out = []
    for dp, dns, fns in os.walk(project_dir):
        dns[:] = [d for d in dns if d not in SITEENV_SKIP_DIRS]
        for fn in fns:
            low = fn.lower()
            if low.startswith("siteenv") and low.endswith(".properties") \
                    and low not in ("siteenv_user.properties", "siteenv_adm.properties"):
                out.append(os.path.relpath(os.path.join(dp, fn), project_dir).replace("\\", "/"))
    # 이름이 정확히 SiteEnv.properties 인 것, 얕은 경로 순
    return sorted(out, key=lambda p: (not p.lower().endswith("/siteenv.properties") and p.lower() != "siteenv.properties",
                                      p.count("/"), p.lower()))


def configure_styles():
    style = ttk.Style()
    try:
        style.theme_use("vista")
    except tk.TclError:
        pass
    style.configure("Head.TLabel", font=("맑은 고딕", 10, "bold"))
    style.configure("Section.TLabel", font=("맑은 고딕", 11, "bold"), foreground="#1f4e79")
    style.configure("Intro.TLabel", font=("맑은 고딕", 9), foreground="#1f4e79")
    style.configure("Hint.TLabel", font=("맑은 고딕", 8), foreground="#6b6b6b")
    style.configure("Guide.TLabel", font=("맑은 고딕", 9), background="#eaf3fb", foreground="#123")
    style.configure("Pick.Toolbutton", font=("맑은 고딕", 11, "bold"), padding=(18, 8))


class _Form:
    """탭 안에 [라벨 | 입력칸 | 버튼] + 그 아래 설명 줄을 차례로 배치."""

    def __init__(self, app, t):
        self.app, self.t, self.r = app, t, 1

    def _hint(self, hint, widgets):
        if hint:
            h = ttk.Label(self.t, text=hint, style="Hint.TLabel", justify="left")
            h.grid(row=self.r, column=1, columnspan=2, sticky="w", pady=(0, 6))
            widgets.append(h)
            self.r += 1

    def field(self, label, key, hint=None, secret=False, width=40, browse=None):
        lb = ttk.Label(self.t, text=label)
        lb.grid(row=self.r, column=0, sticky="w", padx=(0, 10), pady=(2, 0))
        e = ttk.Entry(self.t, textvariable=self.app.var(key), width=width, show="●" if secret else "")
        e.grid(row=self.r, column=1, sticky="we" if width >= 30 else "w", pady=(2, 0))
        widgets = [lb, e]
        if secret:
            self.app.secret_entries.append(e)
        if browse:
            b = ttk.Button(self.t, text="찾아보기", command=browse)
            b.grid(row=self.r, column=2, padx=6, pady=(2, 0))
            widgets.append(b)
        self.r += 1
        self._hint(hint, widgets)
        return widgets

    def widget(self, label, w, hint=None, sticky="we"):
        widgets = [w]
        if label:
            lb = ttk.Label(self.t, text=label)
            lb.grid(row=self.r, column=0, sticky="nw", padx=(0, 10), pady=(2, 0))
            widgets.append(lb)
        w.grid(row=self.r, column=1, columnspan=2, sticky=sticky, pady=(2, 4))
        self.r += 1
        self._hint(hint, widgets)
        return widgets

    def check(self, text, key, hint=None, command=None):
        c = ttk.Checkbutton(self.t, text=text, variable=self.app.var(key, tk.BooleanVar), command=command)
        c.grid(row=self.r, column=1, columnspan=2, sticky="w", pady=(2, 0))
        self.r += 1
        widgets = [c]
        self._hint(hint, widgets)
        return widgets

    def inline(self, label, parts, hint=None):
        """한 줄에 [작은 라벨 + 칸] 여러 개. parts: (라벨, 키, 너비, 선택지 또는 None)"""
        fr = ttk.Frame(self.t)
        for i, (sub, key, width, values) in enumerate(parts):
            ttk.Label(fr, text=sub).pack(side="left", padx=(0 if i == 0 else 14, 4))
            v = self.app.var(key)
            if values:
                ttk.Combobox(fr, textvariable=v, values=values, width=width, state="readonly").pack(side="left")
            else:
                ttk.Entry(fr, textvariable=v, width=width).pack(side="left")
        return self.widget(label, fr, hint=hint, sticky="w")

    def section(self, title, intro=None):
        if self.r > 0:
            ttk.Separator(self.t).grid(row=self.r, column=0, columnspan=3, sticky="we", pady=(14, 6))
            self.r += 1
        ttk.Label(self.t, text=title, style="Section.TLabel").grid(row=self.r, column=0, columnspan=3, sticky="w")
        self.r += 1
        if intro:
            ttk.Label(self.t, text=intro, style="Intro.TLabel", wraplength=740, justify="left").grid(
                row=self.r, column=0, columnspan=3, sticky="w", pady=(0, 6))
            self.r += 1

    def sep(self, title=None):
        ttk.Separator(self.t).grid(row=self.r, column=0, columnspan=3, sticky="we", pady=(6, 4))
        self.r += 1
        if title:
            ttk.Label(self.t, text=title, style="Head.TLabel").grid(row=self.r, column=0, columnspan=3, sticky="w")
            self.r += 1


class App:
    def __init__(self, root, parent=None):
        self.root = root
        self.parent = parent if parent is not None else root
        self.embedded = parent is not None
        if not self.embedded:
            root.title("서버 자동 환경 셋팅")
            h = min(980, root.winfo_screenheight() - 90)  # 작업표시줄에 가리지 않게
            root.geometry("1280x%d+20+10" % h)
            root.minsize(980, 680)
        self.q = queue.Queue()
        self.worker = None
        self.remote = None
        self.logfile = None
        self.cfg = self.load_config()
        self.vars = {}
        self.secret_entries = []
        self.build_ui()
        self.apply_config()
        if not self.embedded:
            root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self.poll_queue)

    # ------------------------------------------------------------ 설정
    def load_config(self):
        cfg = dict(DEFAULTS, modes={})
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg.update(json.load(f))
        except FileNotFoundError:
            pass
        except Exception as e:
            messagebox.showwarning("설정", "config.json을 읽지 못했습니다: %s" % e)
        if not cfg["modes"]:
            cfg["modes"] = {"기본": {k: cfg.get(k, DEFAULTS[k]) for k in MODE_FIELDS}}
        if cfg.get("mode") not in cfg["modes"]:
            cfg["mode"] = next(iter(cfg["modes"]))
        return cfg

    def apply_config(self):
        for k, v in self.vars.items():
            if k in MODE_FIELDS:
                continue
            v.set(self.cfg.get(k, DEFAULTS.get(k, "")))
        self.mode_var.set(self.cfg["mode"])
        self.mode_combo["values"] = list(self.cfg["modes"])
        self.load_mode(self.cfg["mode"])
        self.on_auth_change()

    def store_mode(self, name):
        if name in self.cfg["modes"]:
            vals = self.collect()
            self.cfg["modes"][name] = {k: vals[k] for k in MODE_FIELDS}

    def load_mode(self, name):
        m = self.cfg["modes"].get(name, {})
        for k in MODE_FIELDS:
            if k == "scripts":
                self.scripts_text.delete("1.0", "end")
                self.scripts_text.insert("1.0", "\n".join(m.get("scripts", [])))
            else:
                self.vars[k].set(m.get(k, DEFAULTS.get(k, "")))
        self.current_mode = name
        self.on_deploy_change()

    def on_mode_change(self, _=None):
        self.store_mode(self.current_mode)
        self.load_mode(self.mode_var.get())
        self.log("모드 변경: %s" % self.mode_var.get())

    # ------------------------------------------------------------ 입력값 저장 / 불러오기
    def save_profile_to(self, path, include_secrets):
        self.store_mode(self.current_mode)
        values = self.collect()
        if not include_secrets:
            for k in PROFILE_SECRETS:
                values.pop(k, None)
        data = {"version": 1, "mode": self.mode_var.get(), "includes_secrets": bool(include_secrets),
                "saved_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), "values": values}
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return len(values)

    def load_profile_from(self, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("kind") == "aws":
            raise ValueError("'AWS 인스턴스 생성' 입력값 파일입니다. ① AWS 인스턴스 생성 화면에서 불러오세요.")
        values = data.get("values")
        if not isinstance(values, dict):
            raise ValueError("AutoSetup 입력값 파일이 아닙니다.")
        self.store_mode(self.current_mode)
        mode = data.get("mode")
        if mode in self.cfg["modes"]:
            self.mode_var.set(mode)
            self.load_mode(mode)          # 그 모드의 값으로 먼저 채우고
        applied = 0
        for k, v in values.items():       # 파일에 있는 값으로 덮어씀 (파일에 없는 칸은 지금 값 유지)
            if k == "scripts" and isinstance(v, list):
                self.scripts_text.delete("1.0", "end")
                self.scripts_text.insert("1.0", "\n".join(str(x) for x in v))
                applied += 1
            elif k in self.vars:
                try:
                    self.vars[k].set(v)
                    applied += 1
                except tk.TclError:
                    pass
        self.on_auth_change()
        self.on_deploy_change()
        self.store_mode(self.current_mode)
        return applied, bool(data.get("includes_secrets")), data.get("saved_at", "")

    def save_profile(self):
        c = self.collect()
        name = (c.get("project1") or c.get("host") or "입력값").strip()
        os.makedirs(PROFILE_DIR, exist_ok=True)
        path = filedialog.asksaveasfilename(
            title="입력값을 저장할 파일", initialdir=PROFILE_DIR, initialfile="%s.json" % name,
            defaultextension=".json", filetypes=[("AutoSetup 입력값", "*.json"), ("모든 파일", "*.*")])
        if not path:
            return
        ans = messagebox.askyesnocancel(
            "비밀번호도 저장할까요?",
            "서버 로그인·root·작업 계정·Git·DB 비밀번호까지 파일에 저장할까요?\n\n"
            "예: 불러오면 비밀번호까지 한 번에 채워집니다. (파일에 글자 그대로 적히니 보관에 주의하세요)\n"
            "아니오: 비밀번호는 빼고 저장합니다. (불러온 뒤 비밀번호만 다시 입력)")
        if ans is None:
            return
        try:
            n = self.save_profile_to(path, ans)
        except Exception as e:
            messagebox.showerror("저장 실패", str(e))
            return
        self.log("입력값 %d개를 저장했습니다%s: %s" % (n, " (비밀번호 포함)" if ans else " (비밀번호 제외)", path), "ok")

    def load_profile(self):
        os.makedirs(PROFILE_DIR, exist_ok=True)
        path = filedialog.askopenfilename(
            title="불러올 입력값 파일", initialdir=PROFILE_DIR,
            filetypes=[("AutoSetup 입력값", "*.json"), ("모든 파일", "*.*")])
        if not path:
            return
        try:
            n, secrets, saved = self.load_profile_from(path)
        except Exception as e:
            messagebox.showerror("불러오기 실패", "파일을 읽지 못했습니다.\n\n%s" % e)
            return
        self.log("입력값 %d개를 불러왔습니다 (%s 저장, %s): %s" % (
            n, saved or "저장 시각 없음", "비밀번호 포함" if secrets else "비밀번호 없음 - 비밀번호는 다시 입력하세요", path), "ok")

    def collect(self):
        d = {k: v.get() for k, v in self.vars.items()}
        d["scripts"] = [l.strip() for l in self.scripts_text.get("1.0", "end").splitlines() if l.strip()]
        d["mode"] = self.mode_var.get()   # 배포 파일 생성에서 로키 리눅스 모드만의 동작을 고를 때 씀
        for k in ("host", "user", "work_user", "git_host", "git_user"):
            d[k] = d[k].strip()
        return d

    # ------------------------------------------------------------ UI
    def var(self, key, kind=tk.StringVar):
        v = kind()
        self.vars[key] = v
        return v

    def scroll_form(self, parent):
        """세로 스크롤 되는 입력 영역 하나를 만들어 _Form 으로 반환."""
        outer = ttk.Frame(parent)
        canvas = tk.Canvas(outer, highlightthickness=0, bg=ttk.Style().lookup("TFrame", "background"))
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas, padding=(12, 6, 16, 12))
        win = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        def wheel(e):
            # 입력 영역 위에 마우스가 있을 때만 스크롤 (로그창 스크롤과 분리)
            w = self.root.winfo_containing(e.x_root, e.y_root)
            while w is not None and w is not outer:
                w = w.master
            if w is outer and not isinstance(self.root.winfo_containing(e.x_root, e.y_root), tk.Text):
                canvas.yview_scroll(int(-e.delta / 120), "units")
        self.root.bind_all("<MouseWheel>", wheel, add="+")
        inner.columnconfigure(0, minsize=130)  # 인증 방식을 바꿔도 칸 위치가 흔들리지 않게
        inner.columnconfigure(1, weight=1)
        self.form_canvas = canvas
        return outer, _Form(self, inner)

    def build_ui(self):
        configure_styles()

        # 상단: 모드
        top = ttk.Frame(self.parent, padding=(10, 8))
        top.pack(fill="x")
        ttk.Label(top, text="모드", style="Head.TLabel").pack(side="left")
        self.mode_var = tk.StringVar()
        self.mode_combo = ttk.Combobox(top, textvariable=self.mode_var, state="readonly", width=28)
        self.mode_combo.pack(side="left", padx=6)
        self.mode_combo.bind("<<ComboboxSelected>>", self.on_mode_change)
        ttk.Button(top, text="💾 입력값 저장", command=self.save_profile).pack(side="left", padx=(14, 2))
        ttk.Button(top, text="📂 불러오기", command=self.load_profile).pack(side="left", padx=2)
        ttk.Label(top, text="  지금 입력한 값을 파일로 저장해 두고, 나중에 불러와서 바로 씁니다",
                  foreground="#777").pack(side="left")
        self.show_pw = tk.BooleanVar()
        ttk.Checkbutton(top, text="비밀번호 표시", variable=self.show_pw,
                        command=self.toggle_pw).pack(side="right", padx=10)

        body = ttk.PanedWindow(self.parent, orient="vertical")
        body.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        upper = ttk.Frame(body)
        body.add(upper, weight=3)

        outer, f = self.scroll_form(upper)
        outer.pack(side="left", fill="both", expand=True)
        f.r = 0

        f.section("① 서버 접속", "셋팅할 서버에 접속하는 정보입니다. 인증 방식을 고르면 그 방식에 필요한 칸만 보입니다.")
        f.field("서버 IP", "host", "AWS 콘솔에서 확인한 탄력적 IP.  예) 3.35.123.45      (Docker 테스트 서버: 127.0.0.1)")
        f.field("포트", "port", "SSH 포트. AWS는 보통 22      (Docker 테스트 서버: Ubuntu 2222 / Rocky 2224)", width=8)
        f.field("접속 계정", "user", "서버에 로그인할 계정.  AWS 기본값: Ubuntu → ubuntu,  Rocky → rocky")
        af = ttk.Frame(f.t)
        a = self.var("auth")
        ttk.Radiobutton(af, text="키 파일 방식 (.pem / .ppk)", value="key", variable=a,
                        command=self.on_auth_change).pack(side="left")
        ttk.Radiobutton(af, text="비밀번호 방식", value="password", variable=a,
                        command=self.on_auth_change).pack(side="left", padx=16)
        f.widget("인증 방식", af, sticky="w")
        self.auth_guide = ttk.Label(f.t, style="Guide.TLabel", wraplength=720, justify="left", padding=8)
        f.widget(None, self.auth_guide)
        self.auth_rows = {
            "key": [f.field("키 파일", "key_path",
                            "(필수) AWS에서 인스턴스를 만들 때 내려받은 키 페어 파일. .pem / .ppk 둘 다 됩니다.\n"
                            "(Docker 테스트 서버: AutoSetup\\test-server\\keys\\aws-test.ppk)",
                            browse=self.browse_key),
                    f.field("키 암호", "key_pass",
                            "(보통 비워둠) 키 파일 자체에 암호를 걸어둔 경우에만 입력. AWS에서 받은 키는 암호가 없습니다.",
                            secret=True)],
            "password": [f.field("로그인 비밀번호", "password",
                                 "(필수) 위 '접속 계정'의 로그인 비밀번호. 서버에 이미 있는 비밀번호를 입력하는 칸입니다.\n"
                                 "(Docker 테스트 서버: test1234!)", secret=True)],
        }
        f.widget(None, ttk.Button(f.t, text="접속 테스트", command=self.test_conn), sticky="w")

        f.section("② root 비밀번호   [1단계]", "여기 입력한 값이 서버에 새로 설정됩니다.")
        f.field("root 비밀번호", "root_pw",
                "→ 입력한 값이 서버의 root 비밀번호가 됩니다 (sudo passwd root 와 같음).\n"
                "처음 만든 서버는 root 비밀번호가 없습니다. 비우면 설정하지 않습니다.  ※ 저장되지 않으니 따로 기록해 두세요.",
                secret=True)

        f.section("③ 작업 계정   [2단계]", "workspace를 만들고 docker·빌드를 실행할 계정입니다. 보통 그대로 두면 됩니다.")
        f.field("작업 계정", "work_user",
                "보통 접속 계정과 같게 둡니다(ubuntu). 없는 계정이면 새로 만듭니다.")
        f.field("작업 계정 비밀번호", "work_pw",
                "(보통 비워둠) → 입력한 값이 작업 계정의 비밀번호가 됩니다. 새 계정을 만들거나 바꾸고 싶을 때만 입력.\n"
                "비우면 지금 비밀번호를 그대로 둡니다.", secret=True)
        f.check("관리자 명령(sudo)을 쓸 때 비밀번호 묻지 않기  (권장)", "nopasswd",
                "켜두세요. 자동 셋팅 중에 sudo가 비밀번호를 물으면 아무도 입력할 수 없어서 거기서 멈춥니다.\n"
                "AWS에서 처음 만든 서버의 ubuntu 계정은 원래 이렇게 되어 있습니다 (NOPASSWD 설정).")

        f.section("④ 리눅스 업데이트   [3단계]", "입력할 것 없음. apt / dnf 로 업데이트하고 zip, unzip, git 등을 설치합니다.")

        f.section("⑤ 언어 / 시간   [4단계]", "보통 그대로 두면 됩니다.")
        f.field("로케일(언어)", "locale", "서버 언어. 기본 ko_KR.UTF-8 (한국어)", width=20)
        f.check("기 등록된 en 로케일 체크 해제", "remove_en", "Ubuntu에서 영어 로케일을 끕니다 (Rocky는 해당 없음).")
        f.field("시간대", "timezone", "기본 Asia/Seoul (한국 시간)", width=20)

        f.section("⑥ Java 11 · Ant · Maven · Docker   [5·6단계]", "입력할 것 없음. 자동으로 설치하고 Java는 11로 고정합니다.")

        f.section("⑦ Git 서버   [7·8단계]",
                  "Git 서버에 이 서버의 SSH 키를 등록하고, 저장소를 서버의 ~/workspace 안에 받습니다.")
        f.field("Git 서버 주소", "git_host", "Git 저장소가 있는 서버. 예) git.example.com")
        f.field("Git 서버 계정", "git_user", "Git 서버의 계정. 예) git")
        f.field("Git 서버 비밀번호", "git_pw",
                "Git 서버 계정의 '이미 있는' 비밀번호. 이 서버의 SSH 키를 Git 서버에 처음 등록할 때(최초 1회)만 쓰입니다.\n"
                "이 값으로 무언가가 새로 설정되지는 않습니다.", secret=True)
        f.field("저장소 경로", "git_base", "Git 서버 안에서 저장소들이 있는 폴더. 예) ~/repository")
        f.field("프레임워크 저장소", "fw_repo",
                "공통 라이브러리 저장소. clone 후 libs/sapjco3 의 sapjco3.jar 를 설치하고 mvn clean install 합니다. 예) MY_FRAMEWORK")
        f.field("기타 저장소", "extra_repos", "(선택) clone만 할 저장소. 쉼표로 구분. 예) 01_CF_DOC")

        f.section("⑧ 프로젝트   [8·9단계]",
                  "이번에 셋팅할 프로젝트입니다 (1개 또는 2개). clone 후 Maven으로 빌드하고, 프로젝트마다 톰캣을 띄웁니다. (모드별로 따로 저장)")
        f.field("프로젝트 1", "project1", "(필수) clone 후 mvn clean compile 합니다. 예) MY_APP_WEB")
        f.inline("  └ 톰캣", [("약칭", "site1_name", 6, None), ("대수", "site1_count", 3, ["1", "2", "3", "4"]),
                            ("도메인", "site1_domain", 30, None)],
                 hint="톰캣 이름 = tomcat9 + 약칭 + 번호.  예) 약칭 usr, 2대 → tomcat9usr1, tomcat9usr2.   (프로젝트 이름이 _WEB 으로 끝나면 SiteEnv_user, _ADM 이면 SiteEnv_adm 적용)\n"
                      "도메인: 이 프로젝트에 접속할 주소. 예) user.example.com   HTTPS를 안 쓰면 비워도 됩니다.\n"
                      "도메인이 없으면 포트로 구분 → 프로젝트 1 = http://서버IP/ ,  프로젝트 2 = http://서버IP:81/  (AWS 보안 그룹 81 열기)")
        f.field("  └ SiteEnv 기준", "site1_siteenv", SITEENV_HINT, browse=lambda: self.pick_siteenv(1))
        f.field("프로젝트 2", "project2", "(선택) 두 번째 프로젝트. 비우면 프로젝트 1개만 셋팅합니다. 예) MY_APP_ADM")
        f.inline("  └ 톰캣", [("약칭", "site2_name", 6, None), ("대수", "site2_count", 3, ["1", "2", "3", "4"]),
                            ("도메인", "site2_domain", 30, None)],
                 hint="프로젝트 2를 쓸 때만 입력. 예) 약칭 adm, 1대 → tomcat9adm1,  도메인 admin.example.com (없으면 81 포트)")
        f.field("  └ SiteEnv 기준", "site2_siteenv", "프로젝트 2를 쓸 때만. 비우면 자동으로 찾습니다.",
                browse=lambda: self.pick_siteenv(2))

        f.section("⑨ 배포   [10단계]", "Docker로 아파치·톰캣·DB 컨테이너를 띄웁니다. (모드별로 따로 저장)")
        df = ttk.Frame(f.t)
        dm = self.var("deploy_mode")
        ttk.Radiobutton(df, text="변수로 자동 생성 (권장)", value="template", variable=dm,
                        command=self.on_deploy_change).pack(side="left")
        ttk.Radiobutton(df, text="프로젝트 안의 배포 쉘 그대로 실행", value="shell", variable=dm,
                        command=self.on_deploy_change).pack(side="left", padx=16)
        f.widget("배포 방식", df, sticky="w")
        self.deploy_guide = ttk.Label(f.t, style="Guide.TLabel", wraplength=720, justify="left", padding=8)
        f.widget(None, self.deploy_guide)
        tpl = [
            f.field("톰캣 메모리", "tomcat_mem",
                    "톰캣 1대가 쓰는 메모리 (-Xms/-Xmx). 예) 1g, 2g.  DirectMemory 는 자동으로 절반.", width=10),
            f.field("톰캣 이미지", "tomcat_image", "Docker 톰캣 이미지. 보통 그대로 둠. 예) tomcat:9.0.105-jdk11", width=28),
            f.field("아파치 이름", "apache_name", "아파치 로드밸런서 컨테이너 이름. 예) apache2tv", width=20),
            f.check("HTTPS 사용", "ssl", "켜면 http 로 들어오면 https 로 넘기고, 아래 인증서로 443 포트를 엽니다. 도메인이 필요합니다.",
                    command=self.on_deploy_change),
            f.check("만든 파일을 git 에 push", "git_push",
                    "켜면 배포 후 각 프로젝트의 redeploy.sh, SiteEnv_user/adm.properties, DB 접속 prop 파일, deploy 의 _auto 파일을 "
                    "git 서버에 커밋·push 합니다 (비밀번호가 든 파일 포함, db_auto.env 는 제외). 끄면 서버에만 만들어 둡니다."),
        ]
        self.ssl_rows = [
            f.field("인증서 (fullchain)", "ssl_cert", "HTTPS 인증서 파일. 예) fullchain.pem  (PC에서 선택하면 서버로 올림)",
                    browse=lambda: self.browse_file("ssl_cert", "인증서 선택")),
            f.field("개인키 (privkey)", "ssl_key", "인증서 개인키 파일. 예) privkey.pem",
                    browse=lambda: self.browse_file("ssl_key", "개인키 선택")),
        ]
        bf = ttk.Frame(f.t)
        ttk.Button(bf, text="생성될 파일 미리보기 (PC 폴더로)", command=self.preview_deploy).pack(side="left")
        tpl.append(f.widget(None, bf, sticky="w", hint="서버에 올릴 쉘·설정 파일을 PC 폴더에 만들어 보여줍니다. 서버에는 아무것도 하지 않습니다."))
        shell = [f.field("배포 폴더", "deploy_dir", "(선택) 배포 쉘이 있는 폴더. 비우면 '프로젝트1/deploy' 를 씁니다.")]
        self.scripts_text = tk.Text(f.t, height=4, width=40, font=("Consolas", 10))
        shell.append(f.widget("배포 쉘", self.scripts_text,
                              hint="실행할 순서대로 한 줄에 하나.  파일명만 쓰면 배포 폴더 → workspace 전체 순으로 찾습니다."))
        bf = ttk.Frame(f.t)
        ttk.Button(bf, text="서버의 deploy 쉘 목록 보기", command=self.list_scripts).pack(side="left")
        shell.append(f.widget(None, bf, sticky="w"))
        shell.append(f.check("쉘 파일의 윈도우 줄바꿈(CRLF)을 LF로 변환 후 실행", "fix_crlf",
                             "켜두세요. 윈도우에서 커밋한 쉘이 리눅스에서 안 도는 문제를 막습니다."))

        f.section("⑩ DB   [10·11단계]", "DB 컨테이너(PostgreSQL 또는 Oracle)와 DB 정보, 백업 복원입니다. (모드별로 따로 저장)")
        tf = ttk.Frame(f.t)
        for val, text in (("postgres", "PostgreSQL"), ("oracle", "Oracle")):
            ttk.Radiobutton(tf, text=text, value=val, variable=self.var("db_type"),
                            command=self.on_db_type_change).pack(side="left", padx=(0, 16))
        f.widget("DB 종류", tf, sticky="w",
                 hint="프로젝트가 쓰는 DB.  Oracle 이면 Oracle 무료판 컨테이너를 만들고 DB 접속 prop 파일을 Oracle 형식으로 씁니다.")
        wf = ttk.Frame(f.t)
        for val, text in (("container", "이 서버에 새로 만들기 (Docker)"), ("external", "기존 DB 에 연결")):
            ttk.Radiobutton(wf, text=text, value=val, variable=self.var("db_where"),
                            command=self.on_deploy_change).pack(side="left", padx=(0, 16))
        f.widget("DB 위치", wf, sticky="w",
                 hint="기존 DB 에 연결: DB 컨테이너를 만들지 않고, 앱의 DB 접속 prop 파일만 그 DB 를 가리키게 합니다.\n"
                      "※ 기존 DB 에는 사용자 생성·복원을 하지 않습니다 (접속만). 서버에서 그 DB 주소로 접속이 되어야 합니다.")
        self.ext_rows = [
            f.inline("DB 주소", [("", "db_host", 22, None), ("포트", "db_port", 7, None)],
                     hint="기존 DB 의 IP(또는 호스트 이름)와 포트.  예) 192.168.0.250 / 1521.  포트를 비우면 PostgreSQL 5432, Oracle 1521"),
        ]
        self.ext_ora_rows = [
            f.inline("Oracle 접속", [("", "ora_conn", 8, ["sid", "service"]), ("SID·서비스 이름", "ora_ext_name", 16, None)],
                     hint="기존 Oracle 의 SID 또는 서비스 이름 = prop 파일의 database 값.  sid = @주소:포트:SID,  service = @주소:포트/서비스.  예) sid / orcl\n"
                          "※ 사용자(APPUSER 등)는 아래 'DB 사용자' 칸에, prop 파일 이름(MY_T_APP_ORA 등)은 'DB 이름' 칸에 넣습니다."),
        ]
        self.container_rows = [
            f.field("DB 컨테이너", "db_container", "DB 컨테이너 이름. 보통 PostgreSQL = postgres18,  Oracle = oracle", width=20)]
        f.field("DB 이름", "db_name",
                "(필수) 앱의 DB 설정 이름(DB_DEFAULT_NAME)이자 database/prop 의 파일 이름. 영문·숫자·_ 만.\n"
                "PostgreSQL: 이 이름으로 DB 를 만들고 복원합니다.  예) MY_D_APP_PGS\n"
                "Oracle: DB 는 컨테이너의 서비스(예: FREEPDB1) 하나이고, 아래 'DB 사용자'가 스키마가 됩니다.  예) MY_T_APP_ORA\n"
                "(프로젝트의 database/prop 에 같은 이름이 있으면 이 서버의 DB 를 가리키도록 덮어씁니다)", width=24)
        f.field("DB 사용자", "db_user", "(선택) 비우면 DB 이름과 같게 씁니다.  Oracle 은 이 사용자가 스키마(대문자로 만듦). 예) WHANIN", width=24)
        tpl_db = [
            f.field("DB 사용자 비밀번호", "db_pw",
                    "→ DB 사용자를 새로 만들 때 이 값이 비밀번호가 됩니다. 비우면 'DB이름_###' (기존 규칙).\n"
                    "기존 DB 에 연결할 때는 그 사용자의 실제 비밀번호를 넣으세요.  Oracle 새로 만들기는 영문으로 시작, 영문·숫자·_ # $ 만, 8~30자.",
                    secret=True, width=28),
        ]
        self.admin_rows = [
            f.field("DB 관리자 비밀번호", "pg_admin_pw",
                    "(필수) → DB 컨테이너를 처음 만들 때 관리자 비밀번호가 됩니다 (PostgreSQL = postgres 계정, Oracle = SYS·SYSTEM).\n"
                    "컨테이너가 이미 있으면 바뀌지 않습니다. Oracle 은 영문으로 시작, 영문·숫자·_ # $ 만, 8~30자.", secret=True, width=28),
        ]
        pg_rows = [
            f.field("PostgreSQL 버전", "pg_version",
                    "Docker postgres 이미지 태그. 비우면 %s.  예) 18.4, 17.6\n"
                    "※ 새 서버에 처음 만들 때만 적용됩니다. DB 컨테이너가 이미 있으면 버전은 바뀌지 않습니다. 메이저 버전(18 → 17 등)을 바꾸려면 덤프/복원이 필요합니다.\n"
                    "※ 설정 파일(postgresql.conf)은 18 기준입니다. 다른 메이저 버전은 시작되지 않는 항목이 있을 수 있습니다." % deploygen.PG_VERSION_DEFAULT,
                    width=14),
            f.inline("DB 메모리", [("", "db_mem", 22, list(deploygen.DB_MEM))],
                     hint="DB에 줄 메모리 기준 (기존 postgresql.conf 3종).  2GB = 로키 / 4GB = QA / 8GB = 운영"),
        ]
        ora_rows = [
            f.inline("Oracle 이미지", [("", "ora_image", 30, list(deploygen.ORA_IMAGES))],
                     hint="Oracle 무료판 Docker 이미지 (서비스 이름: 23 Free = FREEPDB1,  21·18 XE = XEPDB1).  보통 23 Free.\n"
                          "※ 무료판 한도: 메모리 2GB, 사용자 데이터 12GB (Oracle 이 스스로 맞추므로 메모리 선택 없음). 문자셋 AL32UTF8.\n"
                          "※ 새 서버에 처음 만들 때만 적용됩니다. 컨테이너가 이미 있으면 그대로 씁니다."),
        ]
        self.backup_rows = [f.field("백업 파일", "backup",
                "(선택) PC의 백업 파일을 고르면 서버로 올린 뒤 복원합니다. 서버 홈에 이미 있으면 파일명만 입력. 비우면 복원 안 함.\n"
                "PostgreSQL = pg_dump 의 .backup / .dump,  Oracle = expdp(Data Pump)로 만든 .dmp",
                browse=self.browse_backup)]
        self.ora_restore_rows = [
            f.field("원본 스키마 (Oracle)", "ora_src_schema",
                    "(Oracle 복원) 덤프를 만든 서버의 스키마 이름. 이 스키마를 위 'DB 사용자'로 바꿔 넣습니다 (remap). 비우면 DB 사용자와 같다고 봅니다.  예) WHANIN",
                    width=24),
        ]
        self.pg_rows, self.ora_rows = pg_rows, ora_rows
        self.deploy_rows = {"template": tpl + tpl_db, "shell": shell}

        # 오른쪽: 단계
        side = ttk.LabelFrame(upper, text=" 실행 단계 ", padding=8)
        side.pack(side="left", fill="y", padx=(10, 2))
        self.step_vars, self.step_status = {}, {}
        for i, (key, title, _) in enumerate(STEPS):
            v = tk.BooleanVar(value=True)
            self.step_vars[key] = v
            ttk.Checkbutton(side, text="%2d. %s" % (i + 1, title), variable=v).grid(row=i, column=0, sticky="w")
            lb = ttk.Label(side, text="", width=6)
            lb.grid(row=i, column=1, sticky="w")
            self.step_status[key] = lb
        sf = ttk.Frame(side)
        sf.grid(row=len(STEPS), column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Button(sf, text="전체 선택", command=lambda: self.set_all(True)).pack(side="left")
        ttk.Button(sf, text="전체 해제", command=lambda: self.set_all(False)).pack(side="left", padx=4)
        self.start_btn = ttk.Button(side, text="▶  셋팅 시작", command=self.start)
        self.start_btn.grid(row=len(STEPS) + 1, column=0, columnspan=2, sticky="we", pady=(12, 4), ipady=6)
        self.stop_btn = ttk.Button(side, text="■  중지", command=self.stop, state="disabled")
        self.stop_btn.grid(row=len(STEPS) + 2, column=0, columnspan=2, sticky="we")

        # 아래: 로그
        lf = ttk.LabelFrame(body, text=" 진행 로그 ", padding=4)
        body.add(lf, weight=2)
        # 처음 열 때 입력 영역 약 2/3, 로그 1/3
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

    def toggle_pw(self):
        for e in self.secret_entries:
            e.config(show="" if self.show_pw.get() else "●")

    def on_auth_change(self):
        mode = self.vars["auth"].get() or "key"
        for m, rows in self.auth_rows.items():
            for widgets in rows:
                for w in widgets:
                    if m == mode:
                        w.grid()
                    else:
                        w.grid_remove()
        if mode == "key":
            self.auth_guide.config(text=(
                "🔑 키 파일 방식 — AWS에서 인스턴스를 만들 때 내려받은 키 페어 파일로 접속합니다. 비밀번호는 필요 없습니다.\n"
                "처음 만든 AWS 서버는 이 방식만 됩니다 (비밀번호 로그인이 막혀 있음).\n"
                "▶ 입력할 것: 키 파일"))
        else:
            self.auth_guide.config(text=(
                "🔒 비밀번호 방식 — 접속 계정의 로그인 비밀번호로 접속합니다. 서버에 비밀번호 로그인이 켜져 있어야 합니다.\n"
                "처음 만든 AWS 서버는 비밀번호가 없으니 키 파일 방식을 쓰세요.\n"
                "▶ 입력할 것: 로그인 비밀번호"))

    def _show(self, rows, on):
        for widgets in rows:
            for w in widgets:
                w.grid() if on else w.grid_remove()

    def on_deploy_change(self):
        if not hasattr(self, "deploy_rows"):
            return
        mode = self.vars["deploy_mode"].get() or "template"
        for m, rows in self.deploy_rows.items():
            self._show(rows, m == mode)
        self._show(self.ssl_rows, mode == "template" and self.vars["ssl"].get())
        ora = self.vars["db_type"].get() == "oracle"
        ext = self.vars["db_where"].get() == "external"
        new = not ext
        self._show(self.ext_rows, ext)
        self._show(self.ext_ora_rows, ext and ora)
        self._show(self.container_rows, new)
        self._show(self.admin_rows, mode == "template" and new)
        self._show(self.pg_rows, mode == "template" and new and not ora)
        self._show(self.ora_rows, mode == "template" and new and ora)
        self._show(self.backup_rows, new)                 # 기존 DB 에는 복원하지 않음
        self._show(self.ora_restore_rows, new and ora)
        if mode == "template":
            self.deploy_guide.config(text=(
                "기존 deploy 폴더의 쉘·설정을 템플릿으로 갖고 있고, 위의 프로젝트·톰캣 대수와 아래 값으로 파일을 만들어 실행합니다.\n"
                "순서: DB → 아파치+톰캣 → 앱 환경 적용(SiteEnv_*.properties).  파일은 서버의 프로젝트1/deploy 폴더에 이름 끝에 _auto 를 붙여 '추가'됩니다 (기존 파일은 그대로).\n"
                "프로젝트 이름이 _WEB 으로 끝나면 SiteEnv_user.properties, _ADM 이면 SiteEnv_adm.properties 와 redeploy.sh 를 프로젝트 폴더에 만들어 적용합니다 (이미 있으면 덮어씀)."))
        else:
            self.deploy_guide.config(text=(
                "프로젝트 저장소 안에 있는 배포 쉘(예: deploy/docker_postgres_qa.sh)을 적은 순서대로 그대로 실행합니다.\n"
                "톰캣 대수·메모리 등은 그 쉘과 설정 파일에 적힌 값을 따릅니다."))

    def on_db_type_change(self):
        kind = self.vars["db_type"].get() or "postgres"
        if kind not in deploygen.DB_TYPES:
            kind = "postgres"
            self.vars["db_type"].set(kind)
        # 컨테이너 이름이 비었거나 다른 DB 의 기본 이름이면 이 DB 의 기본 이름으로 바꿔 줌 (직접 입력한 이름은 그대로)
        cur = self.vars["db_container"].get().strip()
        if not cur or cur in deploygen.DB_CONTAINER_DEFAULT.values():
            self.vars["db_container"].set(deploygen.DB_CONTAINER_DEFAULT[kind])
        if kind == "oracle" and not self.vars["ora_image"].get().strip():
            self.vars["ora_image"].set(deploygen.ORA_IMAGE_DEFAULT)
        self.on_deploy_change()

    def browse_file(self, key, title):
        p = filedialog.askopenfilename(title=title, filetypes=[("인증서/키/jar", "*.pem *.crt *.key *.jar"), ("모든 파일", "*.*")])
        if p:
            self.vars[key].set(p)

    def _local_project_dir(self, proj):
        roots = [os.path.dirname(BASE_DIR), os.path.join(os.path.expanduser("~"), "workspace"),
                 r"C:\DevEnvNew\workspace", r"C:\DevEnv\workspace"]
        for r in roots:
            d = os.path.join(r, proj)
            if os.path.isdir(d):
                return d
        return None

    def pick_siteenv(self, i):
        """SiteEnv 기준 파일 고르기: PC 의 프로젝트 폴더에서 후보를 찾아 보여 주고, 없으면 파일 선택 창."""
        proj = self.vars["project%d" % i].get().strip()
        key = "site%d_siteenv" % i
        if not proj:
            messagebox.showinfo("SiteEnv 기준", "프로젝트 %d 이름을 먼저 입력하세요." % i)
            return
        pdir = self._local_project_dir(proj)
        cands = find_siteenv(pdir) if pdir else []

        def pick_file():
            p = filedialog.askopenfilename(title="%s 의 SiteEnv 기준 파일" % proj, initialdir=pdir or BASE_DIR,
                                           filetypes=[("properties", "*.properties"), ("모든 파일", "*.*")])
            if not p:
                return False
            norm = p.replace("\\", "/")
            base = (pdir or "").replace("\\", "/").rstrip("/") + "/"
            if pdir and norm.lower().startswith(base.lower()):
                rel = norm[len(base):]
            elif "/%s/" % proj.lower() in norm.lower():
                rel = norm[norm.lower().index("/%s/" % proj.lower()) + len(proj) + 2:]
            else:
                messagebox.showwarning("SiteEnv 기준", "%s 프로젝트 폴더 안의 파일을 고르세요.\n고른 파일: %s" % (proj, p))
                return False
            self.vars[key].set(rel)
            return True

        if not cands:
            if pdir:
                messagebox.showinfo("SiteEnv 기준", "%s 에서 SiteEnv*.properties 를 찾지 못했습니다.\n파일을 직접 고르세요." % pdir)
            pick_file()
            return

        win = tk.Toplevel(self.root)
        win.title("SiteEnv 기준 파일 - %s" % proj)
        win.transient(self.root)
        win.grab_set()
        ttk.Label(win, text="%s 에서 찾은 파일입니다. 서버의 같은 경로 파일을 기준으로 씁니다." % pdir,
                  wraplength=520, justify="left").pack(anchor="w", padx=12, pady=(12, 6))
        lb = tk.Listbox(win, height=min(max(len(cands), 3), 12), width=70, font=("Consolas", 10), activestyle="dotbox")
        for c in cands:
            lb.insert("end", c)
        cur = self.vars[key].get().strip().replace("\\", "/")
        lb.selection_set(cands.index(cur) if cur in cands else 0)
        lb.pack(fill="both", expand=True, padx=12)
        bf = ttk.Frame(win)
        bf.pack(fill="x", padx=12, pady=12)

        def choose(_e=None):
            sel = lb.curselection()
            if sel:
                self.vars[key].set(cands[sel[0]])
                win.destroy()

        def auto():
            self.vars[key].set("")
            win.destroy()

        def other():
            win.grab_release()
            if pick_file():
                win.destroy()
            else:
                win.grab_set()

        lb.bind("<Double-Button-1>", choose)
        ttk.Button(bf, text="선택", command=choose).pack(side="right")
        ttk.Button(bf, text="다른 파일…", command=other).pack(side="right", padx=6)
        ttk.Button(bf, text="비우기 (서버에서 자동 찾기)", command=auto).pack(side="left")

    def preview_deploy(self):
        c = self.collect()
        out = os.path.join(BASE_DIR, "generated", self.mode_var.get() or "기본")
        try:
            import shutil
            shutil.rmtree(out, ignore_errors=True)
            files = deploygen.write_preview(c, out)
            _, lines = deploygen.summary_lines(c)
        except SetupError as e:
            messagebox.showwarning("미리보기", str(e))
            return
        self.log("생성될 배포 파일 %d개: %s" % (len(files), out), "ok")
        for line in lines:
            self.log("  " + line)
        try:
            os.startfile(out)
        except Exception:
            pass

    def set_all(self, val):
        for v in self.step_vars.values():
            v.set(val)

    def browse_key(self):
        p = filedialog.askopenfilename(title="키 파일 선택",
                                       filetypes=[("키 파일", "*.ppk *.pem *.key"), ("모든 파일", "*.*")])
        if p:
            self.vars["key_path"].set(p)
            self.vars["auth"].set("key")
            self.on_auth_change()

    def browse_backup(self):
        if self.vars["db_type"].get() == "oracle":
            title, types = "Oracle 덤프 파일 선택 (expdp)", [("Oracle 덤프", "*.dmp *.DMP"), ("모든 파일", "*.*")]
        else:
            title, types = "PostgreSQL 백업 파일 선택", [("백업", "*.backup *.dump"), ("모든 파일", "*.*")]
        p = filedialog.askopenfilename(title=title, filetypes=types)
        if p:
            self.vars["backup"].set(p)

    # ------------------------------------------------------------ 로그
    def log(self, msg, tag=None):
        self.q.put(("log", msg, tag))

    def poll_queue(self):
        try:
            while True:
                item = self.q.get_nowait()
                if item[0] == "log":
                    _, msg, tag = item
                    if tag is None:
                        if "✗" in msg or "ERROR" in msg or "error:" in msg.lower()[:20]:
                            tag = "err"
                        elif "⚠" in msg or msg.startswith("※"):
                            tag = "warn"
                    self.logbox.config(state="normal")
                    self.logbox.insert("end", msg + "\n", tag or ())
                    if int(self.logbox.index("end-1c").split(".")[0]) > 20000:
                        self.logbox.delete("1.0", "2000.0")
                    self.logbox.see("end")
                    self.logbox.config(state="disabled")
                    if self.logfile:
                        self.logfile.write(msg + "\n")
                        self.logfile.flush()
                elif item[0] == "status":
                    _, key, text, color = item
                    self.step_status[key].config(text=text, foreground=color)
                elif item[0] == "done":
                    self.start_btn.config(state="normal")
                    self.stop_btn.config(state="disabled")
                    if self.logfile:
                        self.logfile.close()
                        self.logfile = None
                    if item[1]:
                        messagebox.showinfo("완료", item[1])
                    if item[2]:
                        messagebox.showerror("오류", item[2])
        except queue.Empty:
            pass
        self.root.after(80, self.poll_queue)

    # ------------------------------------------------------------ 실행
    def make_remote(self, c):
        key = c["key_path"] if c["auth"] == "key" else None
        if not c["host"]:
            raise SetupError("서버 IP를 입력하세요.")
        if key and not os.path.isfile(key):
            raise SetupError("키 파일이 없습니다: %s" % key)
        if c["auth"] == "key" and not key:
            raise SetupError("키 파일을 선택하세요. ([1. 서버 접속] 탭 → 키 파일 → 찾아보기)")
        if not key and not c["password"]:
            raise SetupError("로그인 비밀번호를 입력하세요. ([1. 서버 접속] 탭)")
        r = Remote(c["host"], c["port"], c["user"], password=None if key else c["password"],
                   key_path=key, key_pass=c["key_pass"], log=self.log)
        r.work_user = c["work_user"] or c["user"]
        return r

    def run_bg(self, fn):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("실행 중", "이미 작업이 실행 중입니다.")
            return
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.worker = threading.Thread(target=fn, daemon=True)
        self.worker.start()

    def test_conn(self):
        c = self.collect()

        def job():
            ok = err = None
            try:
                self.remote = r = self.make_remote(c)
                self.log("접속 중: %s@%s:%s" % (c["user"], c["host"], c["port"]), "head")
                r.connect()
                _, out = r.run_raw("echo \"OS: $(. /etc/os-release; echo $PRETTY_NAME)\"; "
                                   "echo \"계정: $(id)\"; echo \"홈: $HOME\"; uname -m")
                self.log(out)
                self.log("sudo: %s" % ("비밀번호 필요" if r.sudo_needs_pw else "OK"), "ok")
                ok = "접속 성공"
            except Exception as e:
                self.log("✗ %s" % e, "err")
                err = str(e)
            finally:
                if self.remote:
                    self.remote.close()
                self.q.put(("done", ok, err))
        self.run_bg(job)

    def list_scripts(self):
        c = self.collect()

        def job():
            err = None
            try:
                self.remote = r = self.make_remote(c)
                r.connect()
                self.log("서버의 deploy 쉘 목록 (~%s/workspace):" % r.work_user, "head")
                r.run_script("find ~/workspace -maxdepth 4 -type f -name '*.sh' -path '*deploy*' "
                             "-not -path '*/.git/*' 2>/dev/null | sort || true", title="목록 조회")
            except Exception as e:
                self.log("✗ %s" % e, "err")
                err = str(e)
            finally:
                if self.remote:
                    self.remote.close()
                self.q.put(("done", None, err))
        self.run_bg(job)

    def start(self):
        c = self.collect()
        selected = [s for s in STEPS if self.step_vars[s[0]].get()]
        if not selected:
            messagebox.showinfo("셋팅", "실행할 단계를 선택하세요.")
            return
        keys = {s[0] for s in selected}
        missing = []
        if not c["host"]:
            missing.append("① 서버 IP")
        if keys & {"sshkey", "clone"}:
            for k, label in (("git_host", "⑦ Git 서버 주소"), ("git_user", "⑦ Git 서버 계정"), ("git_base", "⑦ 저장소 경로")):
                if not c[k].strip():
                    missing.append(label)
        if keys & {"clone", "build"}:
            if not c["fw_repo"].strip():
                missing.append("⑦ 프레임워크 저장소")
            if not c["project1"].strip():
                missing.append("⑧ 프로젝트 1")
        if missing:
            messagebox.showwarning("셋팅", "아래 칸이 비어 있습니다. 입력하거나 [📂 불러오기]로 저장해 둔 값을 불러오세요.\n\n  • "
                                   + "\n  • ".join(dict.fromkeys(missing)))
            return
        problems = []
        if "sshkey" in keys and not c["git_pw"]:
            problems.append("Git 서버 비밀번호가 비어 있습니다 (키가 이미 등록된 경우는 괜찮음).")
        if "clone" in keys and not c["project1"]:
            problems.append("프로젝트 1이 비어 있습니다.")
        if "restore" in keys and not c["backup"]:
            problems.append("백업 파일이 비어 있어 DB 복원은 건너뜁니다.")
        if "restore" in keys and c["backup"] and not c["db_name"]:
            messagebox.showwarning("셋팅", "DB 복원을 하려면 '배포 / DB' 탭의 DB 이름을 입력하세요.")
            return
        if "restore" in keys and c["backup"].strip() and c.get("db_where") == "external":
            messagebox.showwarning("셋팅", "DB 위치가 '기존 DB 에 연결'이라 복원은 하지 않습니다 (기존 DB 의 데이터를 지우지 않도록).\n\n"
                                   "백업 파일 칸을 비우거나 실행 단계에서 'DB 백업 복원'을 끄세요.")
            return
        if "restore" in keys and c["backup"].strip():
            is_dmp = c["backup"].strip().lower().endswith(".dmp")
            ora = c.get("db_type") == "oracle"
            if is_dmp != ora:
                messagebox.showwarning("셋팅", "백업 파일과 DB 종류가 맞지 않습니다.\n\n"
                                       "Oracle 은 expdp 로 만든 .dmp,  PostgreSQL 은 pg_dump 의 .backup / .dump 파일이어야 합니다.\n"
                                       "지금: DB 종류 %s, 백업 파일 %s" % ("Oracle" if ora else "PostgreSQL", os.path.basename(c["backup"].strip())))
                return
        deploy_lines = []
        if "deploy" in keys and c.get("deploy_mode") == "template":
            try:
                _, deploy_lines = deploygen.summary_lines(c)
            except SetupError as e:
                messagebox.showwarning("셋팅", "배포 설정을 확인하세요.\n\n%s" % e)
                return
        if "deploy" in keys and c.get("deploy_mode") == "shell" and c["scripts"] and not (c["deploy_dir"] or c["project1"]):
            problems.append("배포 폴더와 프로젝트 1이 비어 있어 workspace 전체에서 쉘을 찾습니다.")
        msg = "모드: %s\n서버: %s@%s\n\n실행 단계:\n%s" % (
            self.mode_var.get(), c["user"], c["host"], "\n".join("  • " + s[1] for s in selected))
        if deploy_lines:
            msg += "\n\n배포 구성:\n" + "\n".join("  " + x for x in deploy_lines)
        if problems:
            msg += "\n\n확인:\n" + "\n".join("  ⚠ " + p for p in problems)
        if not messagebox.askyesno("셋팅 시작", msg + "\n\n진행할까요?"):
            return
        os.makedirs(LOG_DIR, exist_ok=True)
        lp = os.path.join(LOG_DIR, "setup_%s_%s.log" % (
            c["host"].replace(":", "_"), datetime.datetime.now().strftime("%Y%m%d_%H%M%S")))
        self.logfile = open(lp, "w", encoding="utf-8")
        for s in STEPS:
            self.q.put(("status", s[0], "", "black"))

        mode = self.mode_var.get()  # 작업 스레드에서는 Tk 위젯/변수를 건드리지 않음

        results = {}
        self.run_keys = [s[0] for s in selected]

        def job():
            ok = err = None
            cur = None
            try:
                self.remote = r = self.make_remote(c)
                self.log("접속 중: %s@%s  (모드: %s)" % (c["user"], c["host"], mode), "head")
                r.connect()
                self.log("접속 성공", "ok")
                check_os(r, self.log)
                for i, (key, title, fn) in enumerate(selected):
                    cur = key
                    self.q.put(("status", key, "진행중", "#d18b00"))
                    self.log("")
                    self.log("━━━━━ [%d/%d] %s ━━━━━" % (i + 1, len(selected), title), "head")
                    t0 = datetime.datetime.now()
                    fn(r, c, self.log)
                    sec = (datetime.datetime.now() - t0).seconds
                    self.log("✔ %s 완료 (%d분 %d초)" % (title, sec // 60, sec % 60), "ok")
                    self.q.put(("status", key, "완료", "green"))
                    results[key] = "완료"
                    if key in RECONNECT_AFTER:
                        self.log("변경 사항 반영을 위해 재접속합니다...")
                        r.reconnect()
                cur = None
                self.log("")
                self.log("모든 단계가 완료되었습니다. 로그: %s" % lp, "ok")
                ok = "셋팅이 완료되었습니다."
            except StopRequested:
                self.log("■ 사용자가 중지했습니다. (서버에서 실행 중이던 명령은 계속될 수 있음)", "warn")
            except Exception as e:
                self.log("✗ %s" % e, "err")
                err = "%s\n\n로그를 확인한 뒤, 실패한 단계부터 다시 선택해서 실행하세요." % e
            finally:
                if cur:
                    self.q.put(("status", cur, "실패", "red"))
                    results[cur] = "실패"
                info = self.write_env_info(c, results, lp, mode)
                if info and ok:
                    ok += "\n\n환경정보 파일을 저장했습니다:\n%s" % info
                if self.remote:
                    self.remote.close()
                self.q.put(("done", ok, err))
        self.run_bg(job)

    def write_env_info(self, c, results, log_path, mode):
        """properties 폴더에 '{프로젝트1} 환경정보.txt' 저장 (실패해도 셋팅 결과에는 영향 없음)."""
        facts = ""
        try:
            r = self.remote
            if r and r.client and not r.stop_flag:
                _, facts = r.run_raw(
                    ". /etc/os-release; echo \"OS       : $PRETTY_NAME\"; echo \"호스트명 : $(hostname)\"; "
                    "echo \"Java     : $(java -version 2>&1 | head -1)\"; echo; "
                    "(docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}' 2>/dev/null || "
                    "sudo -n docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Ports}}' 2>/dev/null || "
                    "echo '(docker 없음)')")
        except Exception:
            facts = ""
        try:
            run_keys = [k for k in self.run_keys]
            for k in run_keys:
                results.setdefault(k, "실행 안 됨 (앞 단계 실패/중지)")
            path = summary.write(c, results, [(k, t) for k, t, _ in STEPS], facts, log_path, mode, run_keys)
            self.log("📄 환경정보 파일: %s" % path, "ok")
            return path
        except Exception as e:
            self.log("⚠ 환경정보 파일을 만들지 못했습니다: %s" % e, "warn")
            return None

    def stop(self):
        if self.remote:
            self.remote.stop_flag = True
            self.log("중지 요청...", "warn")

    def apply_values(self, values):
        """다른 화면(AWS 인스턴스 생성)에서 넘겨받은 값을 칸에 채움."""
        for k, v in values.items():
            if k in self.vars:
                self.vars[k].set(v)
        self.on_auth_change()
        self.on_deploy_change()

    def busy(self):
        return bool(self.worker and self.worker.is_alive())

    def on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("종료", "작업이 실행 중입니다. 종료할까요?"):
                return
            self.stop()
        self.root.destroy()


if __name__ == "__main__":
    tk_root = tk.Tk()
    App(tk_root)
    tk_root.mainloop()
