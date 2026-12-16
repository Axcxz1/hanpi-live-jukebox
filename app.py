from __future__ import annotations
import asyncio
import errno
import hmac
import traceback
import json
import os
import secrets
import time
import webbrowser
import sys
import socket
import subprocess
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import asdict
from pathlib import Path
from typing import Literal
from urllib.parse import urlencode

import httpx
import uvicorn
from fastapi import FastAPI, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

import shared_auth as auth
from adapters.base import Event
from adapters.mock import MockAdapter
from adapters.bilibili import BilibiliOpenLiveAdapter
from adapters.bilibili_web import BilibiliWebAdapter, parse_room_id
from adapters.commands import song_key
from jukebox_core import Core
from player.mock_player import MockPlayer
from player.netease_cdp import NetEase, STATE_ISSUES
from player.launcher import launch
from scheduler import PlaybackScheduler
from version import APP_VERSION

ROOT=Path(__file__).resolve().parent
REHEARSAL_FIELDS = ("port", "admin_token", "overlay_token")

def config_path():
    path = Path(os.environ.get("LIVE_JUKEBOX_CONFIG", ROOT / "config.json")).absolute()
    if "--rehearsal" in sys.argv:
        folder = path.parent.resolve() / "rehearsal"
        path = folder / "config.json"
        if path.resolve() != path:
            raise PermissionError("彩排目录不能重定向")
        return path
    return path.resolve()

def log_problem(stage,exc=None):
    # Never include a URL, path, token, input value or exception message.
    code=getattr(exc,"winerror",None) or getattr(exc,"errno",None)
    with suppress(OSError):
        print(time.strftime("%Y-%m-%d %H:%M:%S"),stage,
              f"（系统错误 {code}）" if isinstance(code,int) else "",file=sys.stderr,flush=True)

def persist(config):
    data = {k:v for k,v in config.items() if not k.startswith("_")}
    if config["_rehearsal"]:
        data = {k:config[k] for k in REHEARSAL_FIELDS}
    auth.atomic(config["_config_path"], data)

def load_config():
    path=config_path()
    rehearsal = "--rehearsal" in sys.argv
    cfg=json.loads((ROOT/"config.example.json").read_text("utf8"))
    if path.exists():
        saved = json.loads(path.read_text("utf-8-sig"))
        if not isinstance(saved, dict):
            raise ValueError("配置格式错误")
        if rehearsal:
            saved = {k:saved[k] for k in REHEARSAL_FIELDS if k in saved}
        cfg.update(saved)
    if rehearsal:
        cfg.update(player="mock", adapter="mock", database_path="jukebox.db", cloudmusic="",
                   bilibili={}, bilibili_web={})
    cfg.update(_config_path=str(path),_needs_setup=not path.is_file(),_rehearsal=rehearsal)
    if cfg["host"]!="127.0.0.1" or cfg["player"] not in ("mock","netease") or cfg["adapter"] not in (*auth.GROUPS,"mock"):
        raise ValueError("请检查本机地址和连接模式")
    if any(type(cfg[k])!=int or not 1<=cfg[k]<=65535 for k in ("port","cdp_port")):
        raise ValueError("端口范围错误")
    for k in ("admin_token","overlay_token"):
        if cfg[k] in ("","CHANGE_ME","CHANGE_ME_TOO",None):
            cfg[k]=secrets.token_urlsafe(32)
        if not isinstance(cfg[k],str) or len(cfg[k])<16 or not cfg[k].isascii():
            raise ValueError("令牌至少 16 个 ASCII 字符")
    if cfg["admin_token"]==cfg["overlay_token"]:
        raise ValueError("令牌必须不同")
    return cfg

def role(conn,token=None):
    raw=conn.headers.get("authorization","")
    value=token or (raw[7:] if raw.startswith("Bearer ") else "")
    if not isinstance(value,str) or not value.isascii() or not value:
        return None
    for k in ("admin","overlay"):
        if secrets.compare_digest(value,conn.app.state.svc.cfg[k+"_token"]):
            return k

def admin(request:Request):
    if role(request)!="admin":
        raise HTTPException(401,"需要管理令牌")

class Service:
    def __init__(self,cfg):
        self.cfg=cfg
        path=Path(cfg["_config_path"]).parent/cfg["database_path"]
        self.path=path
        self.instance=secrets.token_hex(8)
        self.lock=asyncio.Lock()
        self.setup_lock=asyncio.Lock()
        self.adapter_task=None
        self.status={}
        self.notice=""
        self.auth_error=""
        self.qr={}
        self.sockets=set()
        self.stopping=False
        self.use_player(cfg,self.prepare_player(cfg))

    def prepare_player(self,cfg):
        live=cfg["player"]=="netease"
        player=NetEase(cfg["cdp_port"]) if live else MockPlayer()
        path=self.path if live else self.path.with_name(self.path.stem+".mock.db")
        core=Core(path)
        try:
            return player,core,PlaybackScheduler(core,player,cfg["player"])
        except Exception:
            core.db.close()
            raise

    def use_player(self,cfg,prepared):
        self.cfg=cfg
        self.player,self.core,self.scheduler=prepared
        self.state=None
        self.seek_id=None
        self.notice=""
        self.problem="正在连接"

    async def switch_player(self,mode):
        # Serialize with both profile sync and queue mutations. Never expose a closed
        # database to snapshot readers while a config write is in progress.
        async with self.setup_lock, self.lock:
            if mode not in ("mock","netease"):
                raise ValueError("播放器无效")
            if mode == self.cfg["player"]:
                return
            if self.core.active:
                raise ValueError("请在插播结束后切换播放器")
            cfg = self.cfg | {"player":mode}
            prepared = self.prepare_player(cfg)
            try:
                await self.scheduler.unstage()
                if self.scheduler.stage:
                    raise ValueError("已开始插播，请在插播结束后切换播放器")
                await asyncio.to_thread(persist,cfg)
            except BaseException:
                prepared[1].db.close()
                raise
            old_player,old_core = self.player,self.core
            self.use_player(cfg,prepared)
            old_core.db.close()
            if isinstance(old_player,NetEase):
                await old_player.close()

    async def status_changed(self,value):
        self.status=value

    def adapter(self,cfg):
        name=cfg["adapter"]
        if name=="mock":
            return MockAdapter(self.event,self.status_changed)
        cls=BilibiliOpenLiveAdapter if name=="bilibili" else BilibiliWebAdapter
        return cls(self.event,cfg[name],on_status=self.status_changed)

    async def start_adapter(self,cfg,save=True):
        adapter=self.adapter(cfg)
        if save:
            await asyncio.to_thread(persist,cfg)
        if self.adapter_task:
            self.adapter_task.cancel()
            await asyncio.gather(self.adapter_task,return_exceptions=True)
        self.cfg=cfg
        self.status={"state":"connecting","label":"连接中"}
        self.adapter_task=asyncio.create_task(adapter.run())

    async def event(self,event,manual=False,*,target_player=None):
        async with self.lock:
            # Check inside the same lock as dispatch. A second tab can change players.
            if target_player is not None and self.cfg["player"] != target_player:
                raise HTTPException(409, "播放器与目标不一致，请确认当前播放器后重试")
            try:
                msg=await self.core.dispatch(event,self.player,manual)
                self.notice=msg
                return {"ok":True,"message":msg}
            except Exception as exc:
                self.notice=str(exc) if isinstance(exc,ValueError) else "客户端暂不可用"
                if manual:
                    raise ValueError(self.notice) from None
                return {"ok":False,"message":self.notice}

    async def tick(self):
        async with self.lock:
            try:
                state=await self.scheduler.tick()
                # Pin a drag to one playback, including across reconnects and player switches.
                if not self.state or state.current!=self.state.current:
                    self.seek_id=secrets.token_hex(8) if state.current else None
                self.state=state
                self.problem=""
            except Exception as exc:
                message=str(exc) if type(exc)==ValueError else "未连接网易云，请检查调试端口"
                if message!=self.problem and message in STATE_ISSUES.values():
                    log_problem(message)
                self.problem=message
                self.state=None

    def snapshot(self,private=False):
        s=self.state
        def project(item):
            if not item or private:
                return item
            return {k:item[k] for k in ("nickname","song","priority")}
        r=self.core.rules.model_dump()
        data=dict(instance_id=self.instance,rehearsal=self.cfg["_rehearsal"],
                  track=asdict(s.track) if s and s.track else None,
                  playing=bool(s and s.playing),progress=s.progress if s else 0,
                  active=project(self.core.active),queue=[project(x) for x in self.core.rows()],
                  style={k:r[k] for k in ("theme","font","rows","radius")})
        if private:
            data.update(version=APP_VERSION,rules=r,history=self.core.rows("history"),blocked=self.core.blocks(),
                        seek_id=self.seek_id if s and s.track and s.track.duration>0 else None,
                        adapter_status=self.status,adapter=self.cfg["adapter"],player=self.cfg["player"],
                        problem=self.problem,notice=self.notice,auth_error=self.auth_error,
                        staged=(self.scheduler.stage or {}).get("rid"),fallback=getattr(self.player,"fallback",False))
        return data

    async def sync(self,force=False,legacy=None):
        async with self.setup_lock:
            d=await asyncio.to_thread(auth.migrate,legacy) if legacy else await asyncio.to_thread(auth.read)
            if not d and force:
                raise ValueError("没有可用的共享认证")
            cfg=self.cfg.copy()
            if auth.apply(cfg,d,force):
                if cfg["adapter"]==self.cfg["adapter"] and cfg.get(cfg["adapter"])==self.cfg.get(cfg["adapter"]):
                    await asyncio.to_thread(persist,cfg)
                    self.cfg=cfg
                else:
                    await self.start_adapter(cfg)
            self.auth_error=""

    async def watch(self):
        while True:
            await asyncio.sleep(2)
            try:
                await self.sync()
            except Exception:
                self.auth_error="共享认证暂不可用，保留现有连接"

    async def schedule(self):
        while True:
            await self.tick()
            await asyncio.sleep(.35 if not self.problem else 1.5)

    async def close_player(self):
        with suppress(Exception):
            await self.scheduler.unstage()
        if isinstance(self.player,NetEase):
            await self.player.close()
        self.core.db.close()

@asynccontextmanager
async def lifespan(app):
    cfg=getattr(app.state,"bootstrap_config",None) or load_config()
    warning=""
    if not cfg["_rehearsal"]:
        # An isolated test or alternate profile must never import the adjacent live installation.
        legacy = None
        if Path(cfg["_config_path"]) == ROOT / "config.json" and not os.getenv("HANPI_SHARED_AUTH_PATH"):
            legacy = ROOT.parent / "live-queue/config.json"
        try:
            await asyncio.to_thread(auth.startup,cfg,"live-jukebox",legacy)
        except Exception:
            warning="无法导入共享认证，请检查档案权限"
    await asyncio.to_thread(persist,cfg)
    svc=app.state.svc=Service(cfg)
    svc.auth_error=warning
    await svc.start_adapter(cfg,False)
    tasks=[asyncio.create_task(svc.schedule())]
    if not cfg["_rehearsal"]:
        tasks.append(asyncio.create_task(svc.watch()))
    try:
        yield
    finally:
        for t in tasks+[svc.adapter_task]:
            t.cancel()
        await asyncio.gather(*tasks,svc.adapter_task,return_exceptions=True)
        await svc.close_player()

app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost"])
app.mount("/static",StaticFiles(directory=ROOT/"static"),name="static")
ADMIN=[Depends(admin)]

def require_connections(request: Request):
    if request.app.state.svc.cfg["_rehearsal"]:
        raise HTTPException(403, "离线彩排不连接直播间或网易云，请使用正式入口")

CONNECTIONS = [*ADMIN, Depends(require_connections)]

@app.middleware("http")
async def guard(request,call_next):
    if request.method=="POST":
        origin=request.headers.get("origin")
        if origin and origin!="http://"+request.headers.get("host",""):
            return Response(status_code=403)
        if int(request.headers.get("content-length","0"))>65536 or "transfer-encoding" in request.headers:
            return Response(status_code=413)
    r=await call_next(request)
    r.headers.update({"Referrer-Policy":"no-referrer","Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
        "Content-Security-Policy":"default-src 'self'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://*.music.126.net; connect-src 'self' ws://127.0.0.1:* ws://localhost:*; frame-ancestors "+("'self'" if request.url.path=="/overlay" else "'none'")})
    return r

@app.exception_handler(ValueError)
@app.exception_handler(RequestValidationError)
async def invalid(request,exc):
    return JSONResponse({"detail":str(exc) if type(exc)==ValueError else "输入格式不正确"},422)

@app.get("/health")
async def health(request: Request):
    info = {"app": "live-jukebox", "version": APP_VERSION}
    nonce = request.headers.get("X-Jukebox-Nonce", "")
    if len(nonce) == 32 and all(c in "0123456789abcdef" for c in nonce):
        info["proof"] = _instance_proof(request.app.state.svc.cfg, nonce)
    return info

@app.get("/ready.svg")
async def ready():
    return Response('<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"/>',media_type="image/svg+xml")

@app.get("/admin")
@app.get("/overlay")
async def page(request:Request):
    return FileResponse(ROOT/"static"/(request.url.path[1:]+".html"))

@app.get("/api/snapshot")
async def snapshot(request:Request):
    r=role(request)
    if not r:
        raise HTTPException(401)
    return request.app.state.svc.snapshot(r=="admin")

@app.websocket("/ws")
async def stream(ws:WebSocket):
    if ws.headers.get("origin") not in (None,"http://"+ws.headers.get("host","")):
        await ws.close(code=1008)
        return
    await ws.accept()
    svc=ws.app.state.svc
    try:
        r=role(ws,await asyncio.wait_for(ws.receive_text(),4))
        if not r:
            await ws.close(code=1008)
            return
        if svc.stopping:
            await ws.close(code=1001,reason="jukebox-shutdown")
            return
        svc.sockets.add(ws)
        last=None
        while True:
            data=svc.snapshot(r=="admin")
            if data!=last:
                await asyncio.wait_for(ws.send_json(data),3)
                last=data
            try:
                event=await asyncio.wait_for(ws.receive(),.3)
                if event["type"]=="websocket.disconnect":
                    break
            except asyncio.TimeoutError:
                pass
    except (WebSocketDisconnect,RuntimeError,TimeoutError,OSError):
        pass
    finally:
        svc.sockets.discard(ws)

class Body(BaseModel):
    model_config=ConfigDict(strict=True,extra="forbid",allow_inf_nan=False)

class Simulation(Body):
    target_player:Literal["mock","netease"]="mock"
    request_id:str=Field(default_factory=lambda:secrets.token_hex(12),max_length=128)
    kind:Literal["danmaku","gift","guard","super_chat"]="danmaku"
    uid:str=Field(min_length=1,max_length=128)
    nickname:str=Field(max_length=128)
    text:str=Field("",max_length=512)
    guard_level:int=Field(0,ge=0,le=3)
    fans_medal_level:int=Field(0,ge=0,le=200)
    paid:bool=True
    amount:str=Field("0",max_length=24)
    gift_name:str=Field("",max_length=128)
    blind_gift_name:str=Field("",max_length=128)
    blind_output_amount:str=Field("",max_length=24)
    is_moderator:bool=False

@app.post("/api/admin/simulate",dependencies=ADMIN)
async def simulate(body:Simulation,request:Request):
    async def deliver(event):
        return await request.app.state.svc.event(event, target_player=body.target_player)
    return await MockAdapter(deliver).emit(**body.model_dump(exclude={"target_player"}))

class Seek(Body):
    seek_id:str=Field(min_length=16,max_length=16)
    position_ms:int=Field(ge=0)

@app.post("/api/admin/seek",dependencies=ADMIN)
async def seek(body:Seek,request:Request):
    svc=request.app.state.svc
    async with svc.lock:
        state=svc.state
        if body.seek_id!=svc.seek_id or not state or not state.track:
            raise HTTPException(409,"播放已变化，请重新拖动进度条")
        if body.position_ms>=state.track.duration:
            raise HTTPException(422,"跳转位置超出歌曲时长")
        try:
            accepted=await svc.player.seek(state.current,body.position_ms)
        except Exception:
            raise HTTPException(502,"无法调整播放进度，请检查播放器连接") from None
        if not accepted:
            raise HTTPException(409,"当前歌曲已变化，已取消跳转")
    return {"ok":True}

class Action(Body):
    op:Literal["top","up","down","clear","remove","toggle","next","block","unblock","add","player","launch","restart","near_end"]
    id:int=Field(0,ge=0,le=10**15)
    kind:str=Field("",max_length=16)
    value:str=Field("",max_length=512)

@app.post("/api/admin/action",dependencies=ADMIN)
async def action(body:Action,request:Request):
    svc=request.app.state.svc
    op=body.op
    if op in ("player","launch","restart"):
        require_connections(request)
        if op=="player":
            await svc.switch_player(body.value)
        else:
            async with svc.setup_lock, svc.lock:
                if not isinstance(svc.player,NetEase):
                    raise ValueError("请切换到网易云模式")
                path=body.value or svc.cfg["cloudmusic"]
                try:
                    await launch(svc.player,path,op=="restart")
                except (OSError,subprocess.SubprocessError) as exc:
                    log_problem("启动网易云失败",exc)
                    raise HTTPException(500,"无法启动网易云，请检查客户端路径和运行权限") from None
                # Launch is already requested. Never retry it or rewrite unrelated settings.
                if path!=svc.cfg["cloudmusic"]:
                    cfg=svc.cfg | {"cloudmusic":path}
                    try:
                        await asyncio.to_thread(persist,cfg)
                    except (OSError,subprocess.SubprocessError) as exc:
                        log_problem("已请求启动网易云，但保存客户端路径失败",exc)
                        return {"ok":True,"path_saved":False,
                                "message":"已请求启动网易云，但新路径未保存。请将点歌机放到可写目录。"}
                    svc.cfg=cfg
                return {"ok":True,"path_saved":True,"message":"已请求启动网易云，正在等待连接"}
        return {"ok":True}
    if op=="add":
        return await svc.event(Event("danmaku","manual",secrets.token_hex(16),"admin","主播","点歌 "+str(body.id)),True)
    async with svc.lock:
        if op=="toggle":
            await svc.player.toggle_play_pause()
        elif op=="near_end":
            if not svc.cfg["_rehearsal"] or not isinstance(svc.player,MockPlayer):
                raise HTTPException(403,"仅离线彩排支持快速试播")
            await svc.player.play_last_seconds()
        elif op=="next":
            await svc.player.next_track()
        elif op in ("block","unblock"):
            svc.core.block(body.kind,body.value,op=="unblock")
        else:
            svc.core.move(op,body.id)
    return {"ok":True}

@app.get("/api/admin/search",dependencies=ADMIN)
async def search(q:str,request:Request):
    p=request.app.state.svc.player
    key=song_key(q)
    try:
        return [await p.get_song_detail(key)] if isinstance(key,int) else await p.search_songs(key)
    except Exception:
        raise HTTPException(502,"搜索失败，请检查网易云连接和登录态") from None

@app.post("/api/admin/rules",dependencies=ADMIN)
async def rules(body:dict,request:Request):
    svc=request.app.state.svc
    async with svc.lock:
        svc.core.configure(body)
    return {"ok":True}

@app.get("/api/admin/setup",dependencies=ADMIN)
async def settings(request:Request):
    svc=request.app.state.svc
    c=svc.cfg
    query=urlencode({"token":c["overlay_token"]})
    return dict(adapter=c["adapter"],room_id=auth.clean(c,"bilibili_web")["room_id"],app_id=auth.clean(c,"bilibili")["app_id"],
                cloudmusic=c["cloudmusic"],web_saved=auth.usable(c,"bilibili_web"),open_saved=auth.usable(c,"bilibili"),
                url=f"http://127.0.0.1:{c['port']}/overlay#{query}",
                boot_url=(ROOT/"static/overlay-boot.html").as_uri()+f"?port={c['port']}&{query}")

class Setup(Body):
    adapter:Literal["mock","bilibili","bilibili_web"]
    app_id:str=Field("",max_length=64)
    access_key_id:str=Field("",max_length=256)
    access_key_secret:str=Field("",max_length=256)
    identity_code:str=Field("",max_length=256)
    room_id:str=Field("",max_length=256)
    qr_id:str=Field("",max_length=128)

@app.post("/api/admin/setup",dependencies=CONNECTIONS)
async def save_setup(body:Setup,request:Request):
    svc=request.app.state.svc
    async with svc.setup_lock:
        m=body.adapter
        cfg=svc.cfg|{"adapter":m,"_needs_setup":False}
        if m!="mock":
            g=cfg[m]=auth.clean(cfg,m)
            if m=="bilibili":
                for k in g:
                    g[k]=getattr(body,k).strip() or g[k]
            else:
                g["room_id"]=str(parse_room_id(body.room_id or g["room_id"]))
                if body.qr_id:
                    result=svc.qr.get(body.qr_id)
                    if not result or result["expires"]<time.monotonic() or result.get("status")!="confirmed":
                        raise ValueError("扫码尚未确认或已超时")
                    g.update({k:result[k] for k in ("uid","sessdata","buvid3")})
            if not auth.usable(cfg,m):
                raise ValueError("请完成认证")
            svc.adapter(cfg)
            data=await asyncio.to_thread(auth.publish,cfg,"live-jukebox")
            auth.apply(cfg,data,True)
        await svc.start_adapter(cfg)
        svc.qr.pop(body.qr_id,None)
    return {"ok":True}

@app.post("/api/admin/sync",dependencies=CONNECTIONS)
async def sync(request:Request):
    await request.app.state.svc.sync(True)
    return {"ok":True}

@app.post("/api/admin/migrate",dependencies=CONNECTIONS)
async def migrate(request:Request,body:dict):
    raw=body.get("path","")
    if not isinstance(raw,str) or len(raw)>1024 or raw.startswith(("\\","//")):
        raise ValueError("请指定本机排队机配置")
    source=Path(raw) if raw else ROOT.parent/"live-queue/config.json"
    if not source.is_absolute() or source.name.lower()!="config.json":
        raise ValueError("请选择排队机 config.json 的本机绝对路径")
    await request.app.state.svc.sync(True,source)
    return {"ok":True}

@app.post("/api/admin/qr",dependencies=CONNECTIONS)
async def qr(request:Request,room_id:str=""):
    from adapters.bilibili_web import qr_generate
    svc=request.app.state.svc
    room=str(parse_room_id(room_id)) if room_id.strip() else ""
    key,_,uri=await qr_generate()
    sid=secrets.token_urlsafe(18)
    svc.qr={sid:dict(key=key,room=room,expires=time.monotonic()+300)}
    return dict(id=sid,image=uri)

@app.get("/api/admin/qr",dependencies=CONNECTIONS)
async def poll(id:str,request:Request):
    from adapters.bilibili_web import qr_poll
    svc=request.app.state.svc
    rec=svc.qr.get(id)
    if not rec or rec["expires"]<time.monotonic():
        raise ValueError("二维码已过期")
    if rec.get("status")!="confirmed":
        rec.update(await qr_poll(rec["key"]))
        if svc.qr.get(id) is rec and rec.get("status")=="confirmed" and rec.get("room"):
            await asyncio.to_thread(auth.confirmed_qr,svc.cfg,"live-jukebox",rec["room"],rec)
    return {"status":rec["status"]}

class Shutdown(Body):
    # The original VBS launcher also supports a bodyless, authenticated POST.
    instance_id:str | None=Field(None,max_length=64)

@app.post("/api/admin/shutdown",dependencies=ADMIN)
async def shutdown(request:Request,body:Shutdown | None=None):
    svc=request.app.state.svc
    if body and body.instance_id is not None and body.instance_id!=svc.instance:
        raise HTTPException(409,"点歌机已重新启动，请确认当前页面后重试")
    if svc.stopping:
        return {"ok":True}
    callback=getattr(request.app.state,"shutdown_callback",None)
    if not callable(callback):
        raise HTTPException(409,"当前启动方式不支持页面关闭，请在启动终端停止服务")
    # Signal Uvicorn before waiting on clients. A slow preview must not block exit.
    callback()
    svc.stopping=True
    await asyncio.gather(*(asyncio.wait_for(ws.close(code=1001,reason="jukebox-shutdown"),.5)
                           for ws in list(svc.sockets)),return_exceptions=True)
    return {"ok":True}

class StartupError(Exception):
    """Only messages designed for display may be passed to the Windows dialog."""


def _instance_proof(cfg, nonce):
    message = ("live-jukebox/launch/" + nonce).encode("ascii")
    return hmac.digest(cfg["admin_token"].encode("ascii"), message, "sha256").hex()


@contextmanager
def _owner(config_path):
    """A file lock covers initial port selection, config generation and server lifetime."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    with config_path.with_suffix(".server.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            yield False
            return
        # Closing the file releases the OS lock even after startup failure.
        yield True


def _reserve_port(preferred, cdp_port):
    """Return the actual socket to Uvicorn. Never release a port between checking and serving."""
    last = None
    candidates = [preferred, *range(8010, 8110), 0]
    for port in dict.fromkeys(candidates):
        if port in (cdp_port, 8000):
            continue
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name == "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind(("127.0.0.1", port))
            sock.listen(socket.SOMAXCONN)
            sock.setblocking(False)
        except OSError as exc:
            sock.close()
            last = exc
            if exc.errno not in (errno.EACCES, errno.EADDRINUSE) and getattr(exc, "winerror", 0) not in (10013, 10048):
                raise
            continue
        if sock.getsockname()[1] in (8000, cdp_port):
            sock.close()
            continue
        return sock
    raise StartupError("无法绑定本机端口。已尝试保存的端口、8010 至 8109 和系统自动分配端口。") from last


def _open_admin(cfg):
    if not os.getenv("LIVE_JUKEBOX_NO_BROWSER"):
        webbrowser.open(f"http://127.0.0.1:{cfg['port']}/admin#token={cfg['admin_token']}")


def _reuse_or_stop(stop):
    # A concurrent first launch may still be persisting its generated tokens.
    deadline = time.monotonic() + 10
    with httpx.Client(trust_env=False, timeout=1.5, follow_redirects=False) as client:
        while time.monotonic() < deadline:
            cfg = load_config()
            if not cfg["_needs_setup"]:
                url = f"http://127.0.0.1:{cfg['port']}"
                nonce = secrets.token_hex(16)
                try:
                    response = client.get(url + "/health", headers={"X-Jukebox-Nonce": nonce})
                    info = response.json() if response.status_code == 200 else {}
                except (httpx.HTTPError, ValueError):
                    info = {}
                proof = info.get("proof") if isinstance(info, dict) else None
                if (isinstance(proof, str) and proof.isascii() and
                        secrets.compare_digest(proof, _instance_proof(cfg, nonce))):
                    if stop:
                        client.post(url + "/api/admin/shutdown",
                                    headers={"Authorization": "Bearer " + cfg["admin_token"]}).raise_for_status()
                    else:
                        _open_admin(cfg)
                    return
            time.sleep(.15)
    raise StartupError("已有点歌机进程占用启动锁，但未能验证该实例。请稍后重试，或查看 live-jukebox.log。")


async def _serve(cfg, listener):
    app.state.bootstrap_config = cfg
    server = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=cfg["port"], access_log=False, log_config=None,
        proxy_headers=False, timeout_graceful_shutdown=5,
    ))
    app.state.shutdown_callback = lambda: setattr(server, "should_exit", True)
    task = asyncio.create_task(server.serve(sockets=[listener]))
    while not task.done() and not server.started:
        await asyncio.sleep(.05)
    if server.started:
        Path(cfg["_config_path"]).with_name("live-jukebox.pid").write_text(str(os.getpid()), "utf8")
        print(f"憨批点歌机已启动，实际地址 http://127.0.0.1:{cfg['port']}", file=sys.stderr, flush=True)
        _open_admin(cfg)
    await task
    if not server.started:
        raise StartupError("服务未能启动，请检查配置和数据库的读写权限，或将点歌机完整复制到可写目录。详见 live-jukebox.log。")


def main():
    stop = "--stop" in sys.argv
    cfg_path = config_path()
    pid = cfg_path.with_name("live-jukebox.pid")
    with _owner(cfg_path) as owner:
        if not owner:
            return _reuse_or_stop(stop)
        if stop:
            return
        cfg = load_config()
        preferred = cfg["port"]
        with _reserve_port(preferred, cfg["cdp_port"]) as listener:
            cfg["port"] = listener.getsockname()[1]
            if cfg["port"] != preferred:
                print(f"端口 {preferred} 不可用，改用 {cfg['port']}。", file=sys.stderr, flush=True)
            try:
                asyncio.run(_serve(cfg, listener))
            finally:
                with suppress(OSError):
                    if pid.read_text("utf8").strip() == str(os.getpid()):
                        pid.unlink(missing_ok=True)


def _startup_message(exc):
    if isinstance(exc, StartupError):
        return str(exc)
    if isinstance(exc, json.JSONDecodeError):
        return f"配置文件 JSON 格式错误，请检查第 {exc.lineno} 行、第 {exc.colno} 列。"
    if isinstance(exc, PermissionError):
        return "当前账户没有所需的文件权限，请检查点歌机和配置文件夹的读写权限。"
    if isinstance(exc, ValueError):
        return "请检查 config.json 中的主机、端口、接入方式和令牌格式。"
    return "请查看 live-jukebox.log 中的失败位置和错误码。"


if __name__ == "__main__":
    try:
        if sys.stderr is None:
            folder = config_path().parent
            folder.mkdir(parents=True, exist_ok=True)
            sys.stderr = open(folder / "live-jukebox.log", "a", encoding="utf8")
        main()
    except (Exception, SystemExit) as exc:
        if isinstance(exc, SystemExit) and exc.code in (None, 0):
            raise
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        code = getattr(exc, "winerror", None) or getattr(exc, "errno", None) or getattr(exc, "code", None)
        hint = _startup_message(exc)
        with suppress(OSError):
            print(time.strftime("%Y-%m-%d %H:%M:%S"), "启动或停止失败", type(exc).__name__,
                  Path(frame.filename).name, frame.lineno, code if isinstance(code, int) else "-", hint,
                  file=sys.stderr, flush=True)
        if os.name == "nt" and not os.getenv("LIVE_JUKEBOX_NO_BROWSER"):
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, f"{hint}（{type(exc).__name__}）", "憨批点歌机", 16)
        sys.exit(1)
