"""Exercise the packaged Windows launcher when every original candidate is busy."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from version import APP_VERSION


def wait_for(fn, timeout=18):
    end=time.monotonic()+timeout
    while time.monotonic()<end:
        try:
            value=fn()
            if value:
                return value
        except (OSError, json.JSONDecodeError):
            pass
        time.sleep(.15)
    raise TimeoutError("Portable VBS launch or shutdown timed out")


def run(bundle):
    assert os.name=="nt"
    with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
        temp=Path(d)
        with zipfile.ZipFile(bundle) as z:
            z.extractall(temp)
        folder=temp/"直播点歌机"
        config=folder/"config.json"
        rehearsal=folder/"rehearsal"
        log=folder/"live-jukebox.log"
        assert not config.exists()
        defaults=folder/"config.example.json"
        defaults.write_text(json.dumps(json.loads(defaults.read_text("utf8"))|{"player":"mock"}),encoding="utf8")
        env=dict(os.environ, LIVE_JUKEBOX_CONFIG=str(config), HANPI_SHARED_AUTH_PATH=str(temp/"auth.json"),
                 LIVE_JUKEBOX_NO_BROWSER="1", PYTHONUTF8="1")
        cscript=Path(env["SYSTEMROOT"])/"System32/cscript.exe"
        owned=[]

        def hold(port):
            s=stack.enter_context(socket.socket())
            s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            s.bind(("127.0.0.1",port))
            s.listen(3)
            s.setblocking(False)
            owned.append(s)
        for port in range(8010,8021):
            try:
                hold(port)
            except OSError as exc:
                if exc.winerror not in (10013,10048):
                    raise
        print("Old range 8010-8020 occupied. Extra test reservations:", [s.getsockname()[1] for s in owned])
        def invoke(action,profile=folder):
            name = "离线彩排" if profile==rehearsal else "直播点歌机"
            subprocess.run([cscript,"//nologo",folder/(action+name+".vbs")],env=env,cwd=folder,
                           check=True,timeout=10,creationflags=0x08000000)
        def probe(profile=folder):
            pid=profile/"live-jukebox.pid"
            if not pid.is_file():
                return False
            cfg=json.loads((profile/"config.json").read_text("utf8"))
            assert cfg["port"] not in range(8010,8021)
            origin="http://127.0.0.1:"+str(cfg["port"])
            opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(origin+"/health",timeout=2) as response:
                assert json.load(response)=={"app":"live-jukebox","version":APP_VERSION}
            request=urllib.request.Request(origin+"/api/snapshot",headers={"Authorization":"Bearer "+cfg["admin_token"]})
            with opener.open(request,timeout=2) as response:
                snapshot=json.load(response)
                assert snapshot["rehearsal"] is (profile==rehearsal)
                assert snapshot["adapter"]==snapshot["player"]=="mock"
            return pid.read_text("utf8"),cfg,snapshot["instance_id"]
        def stop(profile=folder):
            invoke("停止",profile)
            wait_for(lambda:not (profile/"live-jukebox.pid").exists())
            time.sleep(.55)

        try:
            invoke("启动")
            invoke("启动")
            ident,cfg,instance=wait_for(probe)
            print("Fresh launch under contention passed, selected port",cfg["port"])
            time.sleep(2)
            invoke("启动")
            time.sleep(2)
            assert probe()==(ident,cfg,instance)
            print("Double launch: same PID, instance, port and tokens")
            invoke("启动",rehearsal)
            r_id,r_cfg,r_inst=wait_for(lambda:probe(rehearsal))
            assert r_id!=ident and r_inst!=instance
            assert all(cfg[k]!=r_cfg[k] for k in ("port","admin_token","overlay_token"))
            assert (rehearsal/"jukebox.mock.db").exists() and (folder/"jukebox.mock.db").exists()
            invoke("启动",rehearsal)
            time.sleep(2)
            assert probe(rehearsal)==(r_id,r_cfg,r_inst)
            stop()
            assert probe(rehearsal)==(r_id,r_cfg,r_inst)
            hold(cfg["port"])
            invoke("启动")
            new_id,new_cfg,new_inst=wait_for(probe)
            assert new_inst!=instance and new_cfg["port"]!=cfg["port"]
            assert all(cfg[k]==new_cfg[k] for k in ("admin_token","overlay_token","database_path"))
            print("Saved port now occupied, new port",new_cfg["port"],"tokens and DB unchanged")
            stop(rehearsal)
            assert probe()==(new_id,new_cfg,new_inst)
            assert "失败" not in (rehearsal/"live-jukebox.log").read_text("utf8")
            print("Offline rehearsal: separate ports, tokens, files, double start and independent stops PASS")
            stop()
            invoke("停止")
            time.sleep(1.2)
            for s in owned:
                try:
                    conn,_=s.accept()
                except BlockingIOError:
                    continue
                conn.close()
                raise AssertionError("Launcher contacted a foreign service")
            assert "失败" not in log.read_text("utf8")
            print("PASS graceful shutdown, no requests to test listeners")
        finally:
            for profile in (rehearsal,folder):
                if (profile/"live-jukebox.pid").exists():
                    stop(profile)
            time.sleep(.5)


if __name__=="__main__":
    run(Path(sys.argv[1]).resolve())
