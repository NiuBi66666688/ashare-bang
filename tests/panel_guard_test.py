"""面板服务的两条自保规则。

1. **端口被占用时必须报错退出**，不能"看起来绑成功了"。
   Python 的 `HTTPServer.allow_reuse_address = 1` 在 Windows 上会让
   第二个进程也绑成功（SO_REUSEADDR 的语义和 Linux 不一样），
   而连接实际被先绑的那个接走 —— 于是新代码跑起来了、日志一切正常，
   浏览器却连到旧服务上，表现为"改了没生效"。这个坑真踩过。

2. **宿主进程没了要自己退出**。插件用 spawn 拉起面板服务，正常退出时
   cordis 的 effect 清理会 kill 子进程；但应用被强杀时那段清理跑不到，
   python 进程会活下来占着端口，坑下一次启动。

用法：python tests/panel_guard_test.py
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
ENGINE = PROJ / "engine" / "panel_server.py"
PY = sys.executable

passed = 0
failed = 0


def check(ok: bool, name: str, detail: str = "") -> None:
    global passed, failed
    if ok:
        passed += 1
        print(f"  OK   {name}")
    else:
        failed += 1
        print(f"  FAIL {name} — {detail}")


def wait_http(port: int, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.3)
    return False


def env_for(data_dir: Path, **extra: str) -> dict:
    env = dict(os.environ)
    env["ASHARE_DATA_DIR"] = str(data_dir)
    env["PYTHONUTF8"] = "1"
    env.update(extra)
    return env


def main() -> int:
    import tempfile

    data_dir = Path(tempfile.mkdtemp(prefix="ashare_guard_"))
    port = 8796

    print("[1] 端口被占用时第二个实例要退出，不能假装绑成功")
    first = subprocess.Popen([PY, str(ENGINE), "--port", str(port)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace",
                             env=env_for(data_dir),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        up = wait_http(port)
        check(up, "第一个实例起来了", f"端口 {port}")
        if not up:
            return 1

        second = subprocess.run([PY, str(ENGINE), "--port", str(port)],
                                capture_output=True, text=True, encoding="utf-8",
                                errors="replace", env=env_for(data_dir), timeout=90)
        out = (second.stdout or "") + (second.stderr or "")
        check(second.returncode != 0, "第二个实例以非零码退出", f"code={second.returncode}")
        check("已被占用" in out, "报错说清了是端口被占用", out.strip().splitlines()[-1][:120] if out.strip() else "无输出")

        # 关键：第一个实例必须还在正常服务，没被第二个搞坏
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=10) as r:
            h = json.loads(r.read().decode())
        check(h.get("ok") is True, "第一个实例仍在正常服务", str(h)[:120])
        check(isinstance(h.get("pid"), int) and h.get("pid") != os.getpid(),
              "health 带 pid（能识别连的是哪个进程）", str(h.get("pid")))
        check(bool(h.get("started_at")), "health 带启动时间", str(h.get("started_at")))
    finally:
        first.terminate()
        try:
            first.wait(timeout=10)
        except subprocess.TimeoutExpired:
            first.kill()

    print("\n[2] 宿主进程退出后，面板服务要自己结束")
    port2 = 8797
    # 用一个马上就会退出的进程当"宿主"
    host = subprocess.Popen([PY, "-c", "import time; time.sleep(3)"],
                            env=env_for(data_dir),
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    child = subprocess.Popen([PY, str(ENGINE), "--port", str(port2)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace",
                             env=env_for(data_dir, ASHARE_PARENT_PID=str(host.pid)),
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        check(wait_http(port2), "带 ASHARE_PARENT_PID 时能正常启动", f"端口 {port2}")
        host.wait(timeout=30)
        # 看门狗 5 秒一轮，留足余量
        deadline = time.time() + 25
        gone = False
        while time.time() < deadline:
            if child.poll() is not None:
                gone = True
                break
            time.sleep(0.5)
        check(gone, "宿主退出后面板服务跟着退出",
              f"25 秒后仍在运行 code={child.poll()}")
        if gone:
            check(child.returncode == 0, "是正常收尾退出（不是被杀）", f"code={child.returncode}")
    finally:
        for p in (child, host):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    p.kill()

    print("\n" + "=" * 50)
    print(f"{passed}/{passed + failed} 通过")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
