"""Opt-in real desktop test. Two short tracks, gift reorder, CDP list + OBS + browser checks."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
import httpx
import uvicorn
import websockets

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import app
from player.netease_cdp import NetEase
from adapters.base import ws_connect_kwargs

async def run(tmp):
    os.environ["HANPI_SHARED_AUTH_PATH"]=str(tmp/"auth.json")
    os.environ["LIVE_JUKEBOX_CONFIG"]=str(tmp/"config.json")
    cfg=app.load_config()
    cfg["_needs_setup"]=False
    cfg["player"]="netease"
    p=NetEase()
    original=await p.get_state()
    first,second=2730151238,2685795810
    assert original.current and original.mode=="playCycle" and len(original.playlist)>2
    assert not {first,second}.intersection(original.playlist)
    expected=original.playlist[(original.playlist.index(original.current)+1)%len(original.playlist)]
    print("BEFORE",len(original.playlist),original.current,original.playing,original.progress,"resume",expected,flush=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        cfg["port"]=sock.getsockname()[1]
    app.app.state.bootstrap_config=cfg
    server=uvicorn.Server(uvicorn.Config(app.app,host="127.0.0.1",port=cfg["port"],access_log=False,log_level="warning"))
    task=asyncio.create_task(server.serve())
    base=f"http://127.0.0.1:{cfg['port']}"
    proc=None
    browser=None
    try:
        for _ in range(100):
            if server.started: break
            await asyncio.sleep(.1)
        assert server.started
        async with httpx.AsyncClient(base_url=base,headers={"Authorization":"Bearer "+cfg["admin_token"]},trust_env=False,timeout=15) as client:
            async def api(action,data):
                if action == "simulate":
                    data = data | {"target_player":"netease"}
                r=await client.post("/api/admin/"+action,json=data)
                assert r.status_code==200 and r.json()["ok"],(r.status_code,r.json().get("message"))
            async def observe(fn):
                for _ in range(160):
                    s=await p.get_state()
                    if fn(s): return s
                    await asyncio.sleep(.15)
                raise AssertionError((s.current,len(s.playlist),s.progress,app.app.state.svc.problem))
            chrome=Path(os.environ.get("ProgramFiles",r"C:\Program Files"))/"Google/Chrome/Application/chrome.exe"
            if not chrome.exists():
                chrome=Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
            profile=tmp/"browser"
            proc=subprocess.Popen([str(chrome),"--headless=new","--no-first-run","--disable-background-networking",
                "--no-default-browser-check","--disable-extensions","--disable-gpu","--in-process-gpu","--disable-software-rasterizer","--disable-gpu-compositing","--remote-debugging-port=0",
                "--user-data-dir="+str(profile),"--window-size=1320,900","about:blank"],
                creationflags=0x08000000,stdout=subprocess.DEVNULL,stderr=(tmp/"browser.log").open("wb"))
            active=profile/"DevToolsActivePort"
            for _ in range(80):
                if active.is_file(): break
                await asyncio.sleep(.1)
            await asyncio.sleep(1.3)
            port=active.read_text().splitlines()[0]
            async with httpx.AsyncClient(trust_env=False) as h:
                pages=(await h.get(f"http://127.0.0.1:{port}/json")).json()
            url=next(x["webSocketDebuggerUrl"] for x in pages if x["type"]=="page")
            assert url.startswith(f"ws://127.0.0.1:{port}/")
            browser=await websockets.connect(url,**ws_connect_kwargs(websockets.connect,url))
            errors=[]
            async def command(method,**params):
                await browser.send(json.dumps(dict(id=1,method=method,params=params)))
                while True:
                    res=json.loads(await asyncio.wait_for(browser.recv(),10))
                    if res.get("method")=="Runtime.exceptionThrown":
                        errors.append(res["params"]["exceptionDetails"]["text"])
                    if res.get("method")=="Runtime.consoleAPICalled" and res["params"]["type"]=="error":
                        errors.append(str([a.get("description",a.get("value","")) for a in res["params"]["args"]])[:140])
                    if res.get("id")==1:
                        return res.get("result",{})
            async def content():
                res=await command("Runtime.evaluate",expression="document.body.innerText",returnByValue=True)
                return res["result"]["value"]
            await command("Runtime.enable")
            await command("Page.navigate",url=base+"/admin#token="+cfg["admin_token"])
            await asyncio.sleep(1.7)
            text=await content()
            assert "插播队列" in text and original.track.name in text,(text[:110],errors)
            print("ADMIN_DOM_OK",flush=True)
            await command("Page.navigate",url=base+"/overlay#token="+cfg["overlay_token"])
            await asyncio.sleep(.9)
            assert original.track.name in await content()
            assert not errors,errors
            if original.playing:
                await p.toggle_play_pause()
                await observe(lambda s:not s.playing)
            await api("simulate",dict(uid="a",nickname="听众甲",text="点歌 "+str(first)))
            await observe(lambda s:first in s.playlist)
            await api("simulate",dict(uid="b",nickname="听众乙",text="点歌 "+str(second)))
            await api("simulate",dict(uid="b",nickname="听众乙",kind="gift",amount="12"))
            s=await observe(lambda s:second in s.playlist and first not in s.playlist)
            assert s.playlist[s.playlist.index(original.current)+1]==second
            print("GIFT_REORDER_OK",flush=True)
            snap=(await client.get("/api/snapshot")).json()
            assert snap["track"]["id"]==original.current
            target=original.track.duration-4000
            await api("seek",dict(seek_id=snap["seek_id"],position_ms=target))
            await observe(lambda x:x.current==original.current and abs(x.progress-target)<1500)
            await asyncio.sleep(.7)
            if not (await p.get_state()).playing:
                await p.toggle_play_pause()
            for sid,name in [(second,"听众乙"),(first,"听众甲"),(expected,"背景歌单")]:
                s=await observe(lambda x:x.current==sid and x.playing)
                await asyncio.sleep(1.5)
                s=await p.get_state()
                text=await content()
                assert name in text and s.track.name in text,(name,text[:100],errors)
                if sid!=second: assert second not in s.playlist
                if sid==expected: assert s.playlist==original.playlist
                print("NATURAL",s.current,"list",len(s.playlist),"OBS",name,flush=True)
            final=(await client.get("/api/snapshot")).json()
            assert not final["queue"] and not final["active"] and [x["song_id"] for x in final["history"]]==[first,second]
            assert not errors,errors
            print("LIVE_PASS, original list equal, OBS no exceptions",flush=True)
    finally:
        if browser:
            with app.suppress(Exception):
                await browser.send(json.dumps(dict(id=99,method="Browser.close")))
                await browser.close()
        if proc:
            try: proc.wait(5)
            except subprocess.TimeoutExpired: proc.terminate()
        await asyncio.sleep(.8)
        server.should_exit=True
        stopped=await asyncio.gather(task,return_exceptions=True)
        await p.close()
        s=await p.get_state()
        if s.current in (first,second,original.current,expected) and [i for i in s.playlist if i not in (first,second)]==original.playlist:
            if s.current!=original.current:
                await p.play_song(original.current)
                await asyncio.sleep(1.4)
            for sid in (first,second):
                s=await p.get_state()
                if sid in s.playlist:
                    token=s.entries[s.playlist.index(sid)]
                    if token: await p.remove_from_playlist(sid,token,s)
            assert await p.seek(original.current,min(original.progress,original.track.duration-1))
            await asyncio.sleep(.4)
            if (await p.get_state()).playing!=original.playing:
                await p.toggle_play_pause()
            await asyncio.sleep(.6)
            end=await p.get_state()
            print("RESTORED",end.current,end.progress,end.playing,end.playlist==original.playlist,flush=True)
            assert end.playlist==original.playlist and end.current==original.current and end.playing==original.playing
        await p.close()
        if isinstance(stopped[0],BaseException):
            raise stopped[0]

if __name__=="__main__":
    if "--real" not in sys.argv:
        sys.exit("Requires --real. Temporarily changes playback and seeks near the end of the current song.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        asyncio.run(run(Path(d)))
