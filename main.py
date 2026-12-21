"""서버 자동 셋팅: ① AWS 인스턴스 생성  /  ② 서버 환경 설정 을 한 프로그램에서 골라서 사용."""
import os
import sys
import tkinter as tk
import traceback
from tkinter import messagebox, ttk

import app
import aws_page


class Shell:
    def __init__(self, root, start="aws"):
        self.root = root
        root.title("서버 자동 셋팅")
        h = min(1000, root.winfo_screenheight() - 90)  # 작업표시줄에 가리지 않게
        root.geometry("1280x%d+20+10" % h)
        root.minsize(980, 680)
        app.configure_styles()

        bar = ttk.Frame(root, padding=(10, 10, 10, 0))
        bar.pack(fill="x")
        ttk.Label(bar, text="작업 선택", style="Head.TLabel").pack(side="left")
        self.sel = tk.StringVar(value=start)
        ttk.Radiobutton(bar, text="① AWS 인스턴스 생성", style="Pick.Toolbutton", value="aws",
                        variable=self.sel, command=self.show).pack(side="left", padx=(12, 4))
        ttk.Radiobutton(bar, text="② 서버 환경 설정", style="Pick.Toolbutton", value="env",
                        variable=self.sel, command=self.show).pack(side="left", padx=4)
        ttk.Label(bar, text="   ① 서버를 만들고 → ② 로 셋팅합니다.  이미 서버가 있으면 ② 만 쓰면 됩니다.",
                  foreground="#777").pack(side="left")
        ttk.Separator(root).pack(fill="x", pady=(10, 0))

        holder = ttk.Frame(root)
        holder.pack(fill="both", expand=True)
        self.frames = {"aws": ttk.Frame(holder), "env": ttk.Frame(holder)}
        self.aws = aws_page.AwsPage(root, self.frames["aws"], on_handoff=self.handoff)
        self.env = app.App(root, parent=self.frames["env"])
        self.show()
        root.protocol("WM_DELETE_WINDOW", self.on_close)

    def show(self):
        for f in self.frames.values():
            f.pack_forget()
        self.frames[self.sel.get()].pack(fill="both", expand=True)

    def handoff(self, values):
        """① 에서 만든 서버의 접속 정보를 ② 의 서버 접속 칸에 채우고 ② 화면으로 이동."""
        self.env.apply_values(values)
        self.sel.set("env")
        self.show()
        self.env.log("① AWS 인스턴스 생성 결과로 서버 접속 칸을 채웠습니다: %s 포트 %s, 계정 %s%s" % (
            values.get("host"), values.get("port"), values.get("user"),
            "" if values.get("key_path") else "  (키 파일은 직접 선택하세요)"), "ok")

    def on_close(self):
        if self.aws.busy() or self.env.busy():
            if not messagebox.askyesno("종료", "작업이 실행 중입니다. 종료할까요?"):
                return
            self.aws.on_close()
            self.env.stop()
        self.root.destroy()


def selftest(out_path):
    """설치/빌드가 제대로 됐는지 화면 없이 확인 (exe 에서도 동작). 결과를 파일에 씀."""
    lines = []
    try:
        import boto3
        import paramiko  # noqa: F401
        import awsstage
        cl = boto3.session.Session(aws_access_key_id="x", aws_secret_access_key="y", region_name="ap-northeast-2").client("ec2")
        lines.append("boto3 %s, EC2 작업 %d개 로드" % (boto3.__version__, len(cl.meta.service_model.operation_names)))
        awsstage.validate(dict(access_key="a", secret_key="b", region="ap-northeast-2", name="t", ami_id="ami-0123456789abcdef0",
                               instance_type="t2.large", disk_gb="100", key_name="k", ssh_cidr="1.2.3.4/32", ports="80,443"))
        lines.append("입력 검사 OK")
        root = tk.Tk()
        root.withdraw()
        Shell(root)
        root.update()
        root.destroy()
        lines.append("화면 생성 OK")
        lines.append("SELFTEST OK")
    except Exception:
        lines.append("SELFTEST FAIL\n" + traceback.format_exc())
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest(sys.argv[sys.argv.index("--selftest") + 1] if len(sys.argv) > sys.argv.index("--selftest") + 1
                 else os.path.join(app.BASE_DIR, "selftest.txt"))
    else:
        tk_root = tk.Tk()
        Shell(tk_root)
        tk_root.mainloop()
