import json
import pytest
import websockets
from player.netease_cdp import NetEase,classify

@pytest.mark.parametrize("trial,url,code,ms,fee,reason",[
    (True,True,200,30000,1,"仅可试听"),(False,True,200,30000,0,"仅可试听"),
    (False,True,200,190000,1,""),(False,False,-110,0,4,"数字专辑未购买"),
    (False,False,404,0,0,"无完整播放权限")])
def test_rights(trial,url,code,ms,fee,reason):
    t=classify(dict(track=dict(id=1,name="song",artist="",duration=190000),fee=fee,trial=trial,
                    code=code,available_ms=ms,has_url=url))
    assert t.reason==reason

@pytest.mark.asyncio
@pytest.mark.parametrize("host",["127.0.0.1","example.org","localhost@evil.test"])
async def test_fake_cdp(host):
    async def http(conn,request):
        if request.path=="/json":
            return conn.respond(200,json.dumps([dict(type="page",url="orpheus://orpheus/pub/app.html",
                webSocketDebuggerUrl=f"ws://{host}:{port}/devtools/page/mock")]))
    async def ws(conn):
        async for raw in conn:
            msg=json.loads(raw)
            assert msg["method"]=="Runtime.evaluate" and msg["params"]["awaitPromise"]
            assert '"state"' in msg["params"]["expression"]
            v=dict(track=None,progress=0,playing=False,playlist=[],entries=[])
            await conn.send(json.dumps({"method":"notification"}))
            await conn.send(json.dumps({"id":msg["id"],"result":{"result":{"value":v}}}))
    async with websockets.serve(ws,"127.0.0.1",0,process_request=http) as srv:
        port=srv.sockets[0].getsockname()[1]
        p=NetEase(port)
        if host=="127.0.0.1":
            assert await p.probe()
        else:
            with pytest.raises(ValueError): await p.probe()
        await p.close()

@pytest.mark.asyncio
async def test_seek_passes_expected_song_and_position_to_bridge(monkeypatch):
    p=NetEase()
    async def call(op,**args):
        assert op=="seek" and args=={"current":125,"position_ms":90250}
        return True
    monkeypatch.setattr(p,"call",call)
    assert await p.seek(125,90250)
