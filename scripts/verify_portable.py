"""End-to-end verification of a built Windows portable ZIP using only its embedded Python."""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_portable_server(app_dir: pathlib.Path, py: pathlib.Path, env: dict[str, str], port: int, log_path: pathlib.Path):
    boot = (
        "import app, uvicorn; "
        "cfg = app.load_config(); cfg['player']='mock'; "
        f"cfg['port'] = {port}; "
        "app.app.state.bootstrap_config = cfg; "
        "server = uvicorn.Server(uvicorn.Config(app.app, host='127.0.0.1', port=cfg['port'], access_log=False)); "
        "app.app.state.shutdown_callback = lambda: setattr(server, 'should_exit', True); "
        "server.run()"
    )
    lf = log_path.open("w", encoding="utf-8")
    flags = 0x08000000 if os.name == "nt" else 0
    proc = subprocess.Popen(
        [str(py), "-c", boot],
        cwd=str(app_dir),
        env=env,
        stdout=lf,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )
    return proc, lf


def wait_ready(opener, port: int, proc: subprocess.Popen, log_path: pathlib.Path) -> None:
    for _ in range(25):
        if proc.poll() is not None:
            break
        try:
            with opener.open(f"http://127.0.0.1:{port}/health", timeout=1) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    log_text = log_path.read_text("utf-8", errors="ignore") if log_path.is_file() else ""
    raise AssertionError(f"Portable server failed to start:\n{log_text}")


def api_json(opener, url: str, headers: dict[str, str], payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req_headers = dict(headers)
    if payload is not None:
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        url, data=data, headers=req_headers, method="POST" if payload is not None else "GET",
    )
    with opener.open(req, timeout=3) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def verify_zip(zip_path: pathlib.Path, port: int = 0) -> None:
    assert zip_path.is_file(), f"Archive not found: {zip_path}"
    target_port = port or free_port()

    with tempfile.TemporaryDirectory(prefix="hanpi-e2e-") as tmp:
        tmp_dir = pathlib.Path(tmp)
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(tmp_dir)

        app_dir = tmp_dir / "憨批点歌机"
        assert {p.name for p in app_dir.glob("*.vbs")} == {
            "启动憨批点歌机.vbs", "停止憨批点歌机.vbs", "启动离线彩排.vbs", "停止离线彩排.vbs",
            "排查网易云连接.vbs",
        }
        assert (app_dir / "jukebox_diagnose.py").is_file()
        assert not list(app_dir.glob("点歌机连接诊断-*.txt"))
        py = app_dir / "runtime" / "python.exe"
        assert py.is_file(), "runtime/python.exe missing"
        assert (app_dir / "使用说明.txt").is_file(), "使用说明.txt missing"
        assert (app_dir / "static" / "overlay-boot.html").is_file(), "overlay-boot.html missing"
        assert not (app_dir / "config.json").exists(), "config.json must not exist in portable zip"
        assert not (app_dir / "tests").exists(), "tests/ must not be packaged in portable zip"

        env = {
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
            "PATH": r"C:\Windows\System32",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "LIVE_JUKEBOX_DISABLE_UPDATE_CHECK": "1",
            "HANPI_SHARED_AUTH_PATH": str(tmp_dir/"test-profile.json"),
        }
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        # Phase 1: first launch -> setup persistence -> persistent overlay link -> simulate danmaku -> shutdown
        log1 = app_dir / "e2e_run1.log"
        proc1, lf1 = start_portable_server(app_dir, py, env, target_port, log1)
        try:
            wait_ready(opener, target_port, proc1, log1)
            cfg=json.loads((app_dir/"config.json").read_text("utf-8"))
            admin_headers={"Authorization":"Bearer "+cfg["admin_token"]}
            ov_token=cfg["overlay_token"]
            assert ov_token != cfg["admin_token"]
            for path in ("/admin","/overlay","/static/common.js","/static/vue.global.prod.js","/static/overlay-boot.html","/static/author-avatar.jpg"):
                with opener.open(f"http://127.0.0.1:{target_port}"+path,timeout=3) as r:
                    body = r.read()
                    assert r.status==200 and body
                    if path in ("/admin","/overlay","/static/overlay-boot.html"):
                        assert "<title>憨批点歌机 · " in body.decode("utf-8"), path
            _, result=api_json(opener,f"http://127.0.0.1:{target_port}/api/admin/simulate",admin_headers,
                            dict(uid="10086",nickname="便携测试观众",text="点歌 888"))
            assert result["ok"]
            base=f"http://127.0.0.1:{target_port}/api/"
            _, before=api_json(opener,base+"snapshot",admin_headers)
            assert before["player"]=="mock" and before["seek_id"]
            _, result=api_json(opener,base+"admin/seek",admin_headers,
                               dict(seek_id=before["seek_id"],position_ms=90000))
            assert result["ok"]
            for _ in range(30):
                _, after=api_json(opener,base+"snapshot",{"Authorization":"Bearer "+ov_token})
                if 90000<=after["progress"]<95000:
                    break
                time.sleep(.1)
            assert 90000<=after["progress"]<95000 and after["track"]==before["track"]
            assert "seek_id" not in after and after["queue"][0]["song"]["id"]==888
            print("Phase 1: fresh runtime, static files, queue, seek and read-only progress passed")
            sd_req = urllib.request.Request(f"http://127.0.0.1:{target_port}/api/admin/shutdown", method="POST", headers=admin_headers)
            with opener.open(sd_req, timeout=2) as sd_resp:
                assert sd_resp.status == 200
            rc1 = proc1.wait(timeout=15)
            assert rc1 == 0, f"proc1 rc={rc1}"
        finally:
            if proc1.poll() is None:
                proc1.terminate()
                proc1.wait(timeout=5)
            lf1.close()

        # Phase 2: restart with persisted config.json -> overlay auth & retained queue verification
        log2 = app_dir / "e2e_run2.log"
        proc2, lf2 = start_portable_server(app_dir, py, env, target_port, log2)
        try:
            wait_ready(opener, target_port, proc2, log2)
            persisted=json.loads((app_dir/"config.json").read_text("utf-8"))
            assert persisted["overlay_token"]==ov_token
            st,snap=api_json(opener,f"http://127.0.0.1:{target_port}/api/snapshot",{"Authorization":"Bearer "+ov_token})
            assert st==200 and "rules" not in snap and snap["queue"][0]["song"]["id"]==888
            assert "uid" not in snap["queue"][0]
            print("Phase 2: persistent credentials, read-only snapshot and queue passed")
            sd_req2 = urllib.request.Request(f"http://127.0.0.1:{target_port}/api/admin/shutdown", method="POST", headers=admin_headers)
            with opener.open(sd_req2, timeout=2) as sd_resp2:
                assert sd_resp2.status == 200
            rc2 = proc2.wait(timeout=15)
            assert rc2 == 0, f"proc2 rc={rc2}"
        finally:
            if proc2.poll() is None:
                proc2.terminate()
                proc2.wait(timeout=5)
            lf2.close()

        # Phase 3: zero-arg native VBS start (x2 idempotency) & graceful stop verification
        vbs_ok = "skipped(non-win)"
        if os.name == "nt":
            def pid_running(pid_val: int) -> bool:
                # tasklist is unavailable in some restricted Windows sessions.
                import ctypes
                from ctypes import wintypes
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.OpenProcess.restype = wintypes.HANDLE
                handle = kernel.OpenProcess(0x100000, False, pid_val)
                if not handle:
                    if ctypes.get_last_error() == 87:
                        return False
                    raise ctypes.WinError(ctypes.get_last_error())
                try:
                    return kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) == 258
                finally:
                    kernel.CloseHandle(wintypes.HANDLE(handle))

            # Confirm no old server is still listening before running VBS
            pre_open = False
            try:
                with opener.open(f"http://127.0.0.1:{target_port}/health", timeout=0.5):
                    pre_open = True
            except Exception:
                pass
            assert not pre_open, f"Port {target_port} is still bound before VBS test"

            cscript = pathlib.Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "cscript.exe"
            vbs_env = {
                "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
                "PATH": str(cscript.parent),
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
                "LIVE_JUKEBOX_DISABLE_UPDATE_CHECK": "1",
                "HANPI_SHARED_AUTH_PATH": str(tmp_dir/"test-profile.json"),
                "LIVE_JUKEBOX_NO_BROWSER": "1",
                "LIVE_JUKEBOX_HEADLESS": "1",
            }
            cfg_data = json.loads((app_dir / "config.json").read_text(encoding="utf-8"))
            cfg_data["port"] = target_port
            (app_dir / "config.json").write_text(
                json.dumps(cfg_data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            pid_file = app_dir / "live-jukebox.pid"
            pid_file.unlink(missing_ok=True)
            log_vbs = app_dir / "live-jukebox.log"
            try:
                start_res = subprocess.run(
                    [str(cscript), "//nologo", str(app_dir / "启动憨批点歌机.vbs")],
                    cwd=str(app_dir), env=vbs_env, capture_output=True, text=True,
                    timeout=15, creationflags=0x08000000,
                )
                assert start_res.returncode == 0, f"0-arg start VBS failed:\n{start_res.stdout}\n{start_res.stderr}"
                for _ in range(25):
                    try:
                        with opener.open(f"http://127.0.0.1:{target_port}/health", timeout=.5) as hr:
                            if hr.status == 200:
                                break
                    except Exception:
                        time.sleep(0.25)
                else:
                    vbs_log_txt = log_vbs.read_text("utf-8", errors="ignore") if log_vbs.is_file() else ""
                    raise AssertionError(f"0-arg VBS did not start server:\n{vbs_log_txt}")

                time.sleep(.3)
                assert pid_file.is_file(), "live-jukebox.pid missing after VBS launch"
                pid_1 = int(pid_file.read_text("utf-8").strip())
                assert pid_running(pid_1), f"Launched PID {pid_1} is not running"
                _, snap_vbs_1 = api_json(
                    opener, f"http://127.0.0.1:{target_port}/api/snapshot", admin_headers
                )
                inst_1 = snap_vbs_1["instance_id"]

                # Second 0-arg double-click must reuse the exact same PID & instance_id (no duplicate spawn)
                start_res_2 = subprocess.run(
                    [str(cscript), "//nologo", str(app_dir / "启动憨批点歌机.vbs")],
                    cwd=str(app_dir), env=vbs_env, capture_output=True, text=True,
                    timeout=15, creationflags=0x08000000,
                )
                assert start_res_2.returncode == 0, f"2nd 0-arg VBS failed:\n{start_res_2.stdout}\n{start_res_2.stderr}"
                time.sleep(1.5)
                assert int(pid_file.read_text("utf-8").strip()) == pid_1
                _, snap_vbs_2 = api_json(
                    opener, f"http://127.0.0.1:{target_port}/api/snapshot", admin_headers
                )
                assert snap_vbs_2["instance_id"] == inst_1

                log_offset = log_vbs.stat().st_size if log_vbs.is_file() else 0
                stop_res = subprocess.run(
                    [str(cscript), "//nologo", str(app_dir / "停止憨批点歌机.vbs")],
                    cwd=str(app_dir), env=vbs_env, capture_output=True, text=True,
                    timeout=15, creationflags=0x08000000,
                )
                assert stop_res.returncode == 0, f"0-arg stop VBS failed:\n{stop_res.stdout}\n{stop_res.stderr}"
                tail_log = ""
                for _ in range(25):
                    still_up = False
                    try:
                        with opener.open(f"http://127.0.0.1:{target_port}/health", timeout=0.5):
                            still_up = True
                    except Exception:
                        pass
                    tail_log = log_vbs.read_bytes()[log_offset:].decode("utf-8", errors="ignore") if log_vbs.is_file() else ""
                    if (
                        not still_up
                        and not pid_file.exists()
                        and not pid_running(pid_1)
                    ):
                        break
                    time.sleep(0.25)
                else:
                    raise AssertionError(
                        f"0-arg stop VBS did not complete graceful shutdown cleanly:\n{tail_log}"
                    )
                time.sleep(0.5)
                vbs_ok = True
            finally:
                if pid_file.is_file():
                    pid_txt = pid_file.read_text("utf-8", errors="ignore").strip()
                    if pid_txt.isdigit():
                        subprocess.run(["taskkill", "/PID", pid_txt, "/T", "/F"], capture_output=True, timeout=5)
                        time.sleep(0.3)
        print(
            f"PORTABLE_E2E_PASS: setup_persisted=True, overlay_auth_after_restart=200, "
            f"danmaku_enqueued=True, vbs_zero_arg={vbs_ok}, clean_exit_rc={rc2}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run end-to-end verification on a built portable archive.")
    parser.add_argument("zip_path", type=pathlib.Path)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()
    verify_zip(args.zip_path.resolve(), port=args.port)


if __name__ == "__main__":
    main()
