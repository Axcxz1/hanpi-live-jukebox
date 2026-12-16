"""Single-flight loopback CDP client. No remote script or arbitrary expression API."""
import asyncio
import json
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import websockets
from adapters.base import ws_connect_kwargs
from player.base import PlayerState, Track

BRIDGE = Path(__file__).with_name("bridge.js").read_text("utf8")

# Only these fixed messages can reach the console and log. A CDP exception
# may otherwise include user data, a full URL, a stack trace or a credential.
STATE_ISSUES={
    "非网易云主页面":"未找到网易云主页面，请等待客户端加载",
    "客户端版本未验证":"网易云前端未识别，请核对客户端版本 3.1.41.205564",
    "播放器未就绪":"网易云播放器尚未就绪，正在重试",
    "读取失败":"网易云已响应，但未能读取播放状态",
}

def bridge_error(msg,op):
    details=msg.get("exceptionDetails")
    if isinstance(details,dict):
        exception=details.get("exception")
        description=exception.get("description") if isinstance(exception,dict) else None
        for raw in (description,details.get("text")):
            if isinstance(raw,str):
                first=raw.partition("\n")[0].strip().removeprefix("Uncaught (in promise) ")
                if first.startswith("Error: ") and first[7:] in STATE_ISSUES:
                    return STATE_ISSUES[first[7:]]
    return STATE_ISSUES["读取失败"] if op=="state" else "网易云操作未确认，请检查播放器和歌单"

def classify(data):
    t = Track(**data["track"])
    if t.reason:
        return t
    if data.get("trial") or 0 < data.get("available_ms",0) < t.duration-2000:
        reason = "仅可试听"
    elif data.get("code")!=200 or not data.get("has_url") or not data.get("available_ms"):
        reason = {4:"数字专辑未购买",1:"当前会员无完整播放权限"}.get(data.get("fee"),"无完整播放权限")
    else:
        return t
    return Track(**(data["track"] | {"reason":reason}))

class NetEase:
    def __init__(self,port=9222):
        if type(port)!=int or not 1<=port<=65535:
            raise ValueError("端口无效")
        self.port=port
        self.ws=None
        self.serial=0
        self.lock=asyncio.Lock()
        self.fallback=False

    async def connect(self):
        async with httpx.AsyncClient(trust_env=False,timeout=2) as client:
            pages=(await client.get(f"http://127.0.0.1:{self.port}/json")).raise_for_status().json()
        ws=next((p.get("webSocketDebuggerUrl","") for p in pages if p.get("type")=="page" and
                 p.get("url","").split("?")[0]=="orpheus://orpheus/pub/app.html"),"")
        u=urlsplit(ws)
        if (u.scheme!="ws" or u.hostname not in ("localhost","127.0.0.1") or u.port!=self.port
            or u.username is not None or u.password is not None or not u.path.startswith("/devtools/page/")
            or u.query or u.fragment):
            raise ValueError("未找到受信任的本机网易云页面")
        kwargs=ws_connect_kwargs(websockets.connect,ws)
        kwargs.update(host="127.0.0.1",port=self.port)
        self.ws=await websockets.connect(ws,open_timeout=3,close_timeout=1,ping_interval=None,**kwargs)

    async def close(self):
        if self.ws:
            ws,self.ws=self.ws,None
            await ws.close()

    async def call(self,op,**args):
        async with self.lock:
            try:
                if self.ws is None:
                    await self.connect()
                self.serial+=1
                expression=BRIDGE.rstrip()+"("+json.dumps(op)+","+json.dumps(args)+")"
                await self.ws.send(json.dumps({"id":self.serial,"method":"Runtime.evaluate",
                    "params":{"expression":expression,"returnByValue":True,"awaitPromise":True}}))
                async def response():
                    while True:
                        msg=json.loads(await self.ws.recv())
                        if msg.get("id")==self.serial:
                            return msg.get("result",{})
                msg=await asyncio.wait_for(response(),10)
                res=msg.get("result",{})
                if "exceptionDetails" in msg or "value" not in res:
                    raise ValueError(bridge_error(msg,op))
                return res["value"]
            except BaseException:
                await self.close()
                raise

    async def probe(self):
        await self.get_state()
        return True

    async def get_state(self):
        data=await self.call("state")
        if data["track"]:
            data["track"]=Track(**data["track"])
        data["entries"]=tuple(data["entries"])
        return PlayerState(**data)

    async def search_songs(self,query):
        return [Track(**d) for d in await self.call("search",query=query)]

    async def get_song_detail(self,song_id):
        return classify(await self.call("detail",id=song_id))

    async def insert_next(self,track,before):
        token="直播点歌·"+uuid.uuid4().hex
        await self.call("insert",id=track.id,current=before.current,playlist=before.playlist,token=token)
        after=await self.get_state()
        expected=before.playlist.copy()
        expected.insert(expected.index(before.current)+1,track.id)
        if expected!=after.playlist or after.entries[expected.index(track.id)]!=token:
            raise ValueError("无法确认插入位置，已中止")
        return token

    async def play_song(self,song_id):
        await self.call("play",id=song_id)

    async def remove_from_playlist(self,song_id,token,before):
        args=dict(id=song_id,token=token,current=before.current,playlist=before.playlist)
        expected=[i for i in before.playlist if i!=song_id]
        if not self.fallback:
            try:
                await self.call("remove",**args)
            except ValueError:
                pass
        now=await self.get_state()
        if now.playlist==before.playlist and now.current==before.current:
            await self.call("restore",**args)
            self.fallback=True
            now=await self.get_state()
        if now.playlist!=expected:
            raise ValueError("无法确认移除结果")

    async def next_track(self):
        await self.call("next")

    async def toggle_play_pause(self):
        await self.call("toggle")

    async def seek(self, song_id, position_ms):
        return await self.call("seek", current=song_id, position_ms=position_ms) is True
