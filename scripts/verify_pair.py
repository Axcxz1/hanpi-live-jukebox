"""Two real portable processes, deterministic local doubles at the Bilibili network boundary."""
import argparse
import ast
import httpx
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import tempfile
import time
import zipfile

BOOT=r"""
import app, asyncio, os, uvicorn, json, pathlib, secrets
from adapters import bilibili,bilibili_web
tag=os.environ["APP_TAG"]
def log(event):
    with open("events.txt","a",encoding="utf8") as out:
        out.write(event+"\n")
async def api(self,client,path,payload,**kw):
    if path=="/v2/app/start":
        gid=tag+"-"+secrets.token_hex(3)
        log("start "+gid)
        return dict(game_info={"game_id":gid},anchor_info={"room_id":1234},websocket_info={})
    if path=="/v2/app/end":
        log("end "+payload["game_id"])
        return {}
    assert path=="/v2/app/heartbeat"
async def receive(self,*args):
    mode = "web" if isinstance(self, bilibili_web.BilibiliWebAdapter) else "open"
    inbox = pathlib.Path(mode+".json")
    ready = asyncio.Event()
    class Frames:
        previous = None
        async def recv(self):
            if not ready.is_set():
                return bilibili.packet(8,b'{"code":0}')
            # _read calls recv again only after handing every event to its real sink.
            if self.previous:
                log("processed "+self.previous)
            else:
                log("ready "+tag+" "+mode)
            while not inbox.is_file():
                await asyncio.sleep(.04)
            self.previous, batch = json.loads(inbox.read_text("utf8"))
            inbox.unlink()
            return b"".join(bilibili.packet(5,json.dumps(m).encode()) for m in batch)
    await self._read(Frames(),ready)
async def qr_generate():
    return "fixture","", "data:image/svg+xml;base64,"
async def qr_poll(key):
    return dict(status="confirmed",sessdata="offline-fixture-"+tag,buvid3="buvid-"+tag,uid=237)
bilibili.BilibiliOpenLiveAdapter._api=api
bilibili.BilibiliOpenLiveAdapter._websocket_loop=receive
bilibili_web.BilibiliWebAdapter.run=receive
bilibili_web.qr_generate=qr_generate
bilibili_web.qr_poll=qr_poll
cfg=app.load_config()
cfg.update(port=int(os.environ["PAIR_PORT"]),admin_token=os.environ["PAIR_TOKEN"],_generated_admin_token=False)
if tag=="jukebox": cfg["player"]="mock"
app.app.state.bootstrap_config=cfg
server=uvicorn.Server(uvicorn.Config(app.app,host="127.0.0.1",port=cfg["port"],access_log=False))
app.app.state.shutdown_callback=lambda:setattr(server,"should_exit",True)
server.run()
"""

def until(fn):
    for _ in range(100):
        try:
            if fn():
                return
        except (httpx.ConnectError,FileNotFoundError,PermissionError):
            pass
        time.sleep(.12)
    raise AssertionError("condition did not become true")

class Tool:
    def __init__(self,path,tmp,tag):
        with zipfile.ZipFile(path) as z:
            self.root=tmp/z.namelist()[0].split('/')[0]
            z.extractall(tmp)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            self.port=sock.getsockname()[1]
        self.tag=tag
        self.token=secrets.token_urlsafe(24)
        self.env=dict(os.environ,APP_TAG=tag,PAIR_TOKEN=self.token,PAIR_PORT=str(self.port),
            LIVE_QUEUE_DISABLE_UPDATE_CHECK="1",HANPI_SHARED_AUTH_PATH=str(tmp/"pair.json"),
            LIVE_QUEUE_CONFIG=str(self.root/"config.json"),LIVE_JUKEBOX_CONFIG=str(self.root/"config.json"))
        self.c=httpx.Client(base_url=f"http://127.0.0.1:{self.port}",headers={"Authorization":"Bearer "+self.token},trust_env=False,timeout=6)
        self.proc=None

    def start(self):
        self.proc=subprocess.Popen([self.root/"runtime/python.exe","-c",BOOT],cwd=self.root,env=self.env,
                creationflags=0x08000000,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        until(lambda:self.c.get("/health").status_code==200)

    def call(self,endpoint,payload=None):
        path="/api/admin/"+endpoint
        r=self.c.get(path) if payload is None else self.c.post(path,json=payload)
        assert r.status_code==200,(self.tag,endpoint,r.status_code)
        assert "offline-fixture" not in r.text and "private-fixture" not in r.text
        return r.json()

    def config(self):
        return json.loads((self.root/"config.json").read_text("utf8"))

    def snapshot(self):
        return self.c.get("/api/snapshot").raise_for_status().json()

    def events(self):
        return (self.root/"events.txt").read_text("utf8").splitlines()

    def stop(self):
        if self.proc and self.proc.poll() is None:
            try:
                self.call("shutdown",{})
                assert self.proc.wait(10)==0
            finally:
                if self.proc.poll() is None:
                    self.proc.terminate()
                    self.proc.wait(5)

def deliver(tools,mode,messages):
    batch = secrets.token_hex(4)
    for tool in tools:
        pending = tool.root/"batch.tmp"
        pending.write_text(json.dumps([batch,messages]),encoding="utf8")
        pending.replace(tool.root/(mode+".json"))
    for tool in tools:
        until(lambda:"processed "+batch in tool.events())

def dm(uid,text):
    return dict(cmd="LIVE_OPEN_PLATFORM_DM",data=dict(room_id=1234,open_id=uid,uname=uid,
                msg_id=secrets.token_hex(8),msg=text))

def verify_open_events(q,j):
    gift = dict(cmd="LIVE_OPEN_PLATFORM_SEND_GIFT",data=dict(room_id=1234,open_id="second",
                uname="second",msg_id="gift-1",paid=True,r_price=12000,gift_num=1,gift_name="fixture"))
    deliver((q,j),"open",[dm("first","排队"),dm("first","点歌 721"),
                         dm("second","排队"),dm("second","点歌 722"),gift,gift])
    assert {row["uid"]:row["raw_amount_milli"] for row in q.snapshot()["main"]}=={"first":0,"second":12000}
    assert [(x["uid"],x["song_id"],x["priority"]) for x in j.snapshot()["queue"]]==[
        ("second",722,1),("first",721,0)]
    print("Shared OpenLive frames: independent commands, gift reorder and replay deduplication PASS")

def verify_web_events(q,j):
    messages = [dict(cmd="DANMU_MSG",info=[[],text,[456,"web"]]) for text in ("排队","点歌 724")]
    gift = dict(cmd="SEND_GIFT",data=dict(uid=456,uname="web",coin_type="gold",total_coin=13000,
                num=1,giftName="fixture",tid="web-1"))
    deliver((q,j),"web",messages+[gift,gift])
    assert [x["raw_amount_milli"] for x in q.snapshot()["main"] if x["uid"]=="456"]==[13000]
    assert [(x["song_id"],x["priority"]) for x in j.snapshot()["queue"] if x["uid"]=="456"]==[(724,1)]
    print("Shared web frames: independent queues and gift replay deduplication PASS")

def shared_contract(root):
    # Compare the v1 format and synchronization logic, including validation and locking.
    # Windows ACL and atomic-replace implementations may ship on different schedules.
    module=ast.parse((root/"shared_auth.py").read_text(encoding="utf-8-sig"))
    storage={"sid","restrict","atomic"}
    signatures=set()
    contract=[]
    for node in module.body:
        if isinstance(node,ast.Import):
            node.names=[item for item in node.names if item.name not in {"secrets","stat","tempfile"}]
            if not node.names:
                continue
        if isinstance(node,ast.FunctionDef):
            if node.name in {"_windows_permissions","create_private","atomic_bytes"}:
                continue
            if node.name in storage:
                signatures.add(node.name)
                node.body=[ast.Pass()]
            elif node.name=="_read":
                # Newer readers also secure files created by an older installation.
                node.body=[s for s in node.body if ast.unparse(s)!="restrict(path)"]
        contract.append(ast.dump(node))
    assert signatures==storage
    return contract

def verify_profile(tmp,writer):
    path=tmp/"pair.json"
    data=json.loads(path.read_text("utf8"))
    assert set(data)=={"schema_version","updated_at_ms","updated_by","preferred_adapter","bilibili","bilibili_web"}
    assert data["schema_version"]==1 and data["updated_by"]==writer
    assert set(data["bilibili"])=={"app_id","access_key_id","access_key_secret","identity_code"}
    assert set(data["bilibili_web"])=={"room_id","sessdata","buvid3","uid"}
    if writer=="live-jukebox" and os.name=="nt":
        acl=subprocess.check_output(["icacls",str(path)])
        assert acl.count(b":(")==acl.count(b":(F)")==1 and b"(I)" not in acl

def run(qzip,jzip):
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d)
        q,j=Tool(qzip,tmp,"queue"),Tool(jzip,tmp,"jukebox")
        assert shared_contract(q.root)==shared_contract(j.root), "Shared authentication protocols differ"
        op=dict(adapter="bilibili",app_id="777",access_key_id="local",access_key_secret="private-fixture",identity_code="fixture-room")
        try:
            q.start()
            j.start()
            q.call("setup",op)
            until(lambda:j.call("setup")["adapter"]=="bilibili" and "ready jukebox open" in j.events())
            assert j.config()["bilibili"]==q.config()["bilibili"]
            for t in (q,j):
                assert t.config()["port"]==t.port and t.config()["admin_token"]==t.token
            assert q.config()["database_path"]!=j.config()["database_path"]
            assert q.config()["overlay_token"]!=j.config()["overlay_token"]
            assert j.c.get("/api/admin/setup",headers={"Authorization":"Bearer "+q.token}).status_code==401
            verify_profile(tmp,"live-queue")
            print("QUEUE -> JUKEBOX: OpenLive credentials, port/database/token isolation PASS")
            verify_open_events(q,j)
            q.stop()
            assert q.events()[0].replace("start ","end ") in q.events()
            assert not any(e.startswith("end ") for e in j.events()) and j.c.get("/health").status_code==200
            deliver((j,),"open",[dm("third","点歌 723")])
            assert j.snapshot()["queue"][-1]["song_id"]==723
            q.start()
            until(lambda:q.events().count("ready queue open")==2)
            print("Independent game_id and restart PASS")
            for sender,target in ((j,q),(q,j)):
                if sender is j:
                    key=sender.call("qr?room_id=1234",{})["id"]
                    assert sender.call("qr?id="+key)["status"]=="confirmed"
                else:
                    key=sender.call("bilibili-web/qr-start?room_id=1234",{})["qr_id"]
                    assert sender.call("bilibili-web/qr-poll?qr_id="+key)["status"]=="confirmed"
                until(lambda:target.config()["bilibili_web"].get("sessdata")=="offline-fixture-"+sender.tag)
                print("Confirmed QR propagated before Save",flush=True)
                sender.call("setup",dict(adapter="bilibili_web",room_id="1234",qr_id=key))
                assert target.config()["bilibili_web"]==sender.config()["bilibili_web"]
                verify_profile(tmp,"live-"+sender.tag)
                print(sender.tag,"->",target.tag,"QR credential rotation PASS")
            verify_web_events(q,j)
            j.call("setup",op|{"identity_code":"changed"})
            until(lambda:q.config()["bilibili"]["identity_code"]=="changed")
            verify_profile(tmp,"live-jukebox")
            assert q.call("shared-auth/sync",{})["adapter"]=="bilibili"
            j.call("sync",{})
            time.sleep(.8)
            previous=q.events()
            j.stop()
            assert q.c.get("/health").status_code==200 and q.events()==previous
            deliver((q,),"open",[dm("fourth","排队")])
            assert any(row["uid"]=="fourth" for row in q.snapshot()["main"])
            q.stop()
            for t in (q,j):
                events=t.events()
                starts=[e.split()[1] for e in events if e.startswith("start ")]
                ends=[e.split()[1] for e in events if e.startswith("end ")]
                assert starts==ends and all(gid.startswith(t.tag+"-") for gid in ends)
            print("JUKEBOX -> QUEUE: identity change, reverse stop, no cross-close PASS")
        finally:
            for t in (q,j):
                t.stop()
                t.c.close()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("queue",type=Path)
    parser.add_argument("jukebox",type=Path)
    args=parser.parse_args()
    run(args.queue,args.jukebox)
