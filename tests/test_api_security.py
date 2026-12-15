import asyncio
import concurrent.futures
import json
from fastapi.testclient import TestClient
import pytest
import app

@pytest.fixture
def client(tmp_path,monkeypatch):
    monkeypatch.setenv("HANPI_SHARED_AUTH_PATH",str(tmp_path/"auth.json"))
    monkeypatch.setenv("LIVE_JUKEBOX_CONFIG",str(tmp_path/"config.json"))
    cfg=app.load_config()
    cfg.update(player="mock",_needs_setup=False)
    monkeypatch.setattr(app.app.state,"bootstrap_config",cfg,raising=False)
    with TestClient(app.app,base_url="http://127.0.0.1") as c:
        yield c,{"Authorization":"Bearer "+cfg["admin_token"]},{"Authorization":"Bearer "+cfg["overlay_token"]}

def test_local_author_avatar_is_scoped_to_console(client):
    c,_,_=client
    avatar="/static/author-avatar.jpg"
    image=c.get(avatar)
    assert image.status_code==200 and image.headers["content-type"].startswith("image/jpeg")
    assert image.content.startswith(b"\xff\xd8\xff")
    page=c.get("/admin").text
    assert 'rel="icon"' in page and f'href="{avatar}"' in page
    for tag in ("header","footer"):
        block=page.split("<"+tag,1)[1].split("</"+tag+">",1)[0]
        assert f'src="{avatar}"' in block and "B站UP 一个憨批_" in block
    for path in ("/overlay","/static/overlay-boot.html"):
        html=c.get(path).text
        assert avatar not in html and "一个憨批_" not in html


def test_roles(client):
    c,a,o=client
    assert c.get("/api/snapshot").status_code==401
    for action in ("setup","rules","sync","migrate","qr","action","simulate","seek","shutdown"):
        assert c.post("/api/admin/"+action,headers=o,json={}).status_code==401
    assert c.post("/api/admin/qr",headers=a|{"origin":"https://example.org"}).status_code==403
    assert c.get("/health",headers={"host":"example.org"}).status_code==400
    assert c.post("/api/admin/rules",headers=a,json={"capacity":-1}).status_code==422
    assert c.post("/api/admin/setup",headers=a,json={"adapter":"mock","secret":"not-public"}).status_code==422
    assert c.get("/static/../config.json").status_code==404
    body=dict(uid="321",nickname="听众",text="点歌 123")
    assert c.post("/api/admin/simulate",headers=a,json=body).json()["ok"]
    snap=c.get("/api/snapshot",headers=o).json()
    assert "uid" not in snap["queue"][0] and "rules" not in snap
    with c.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.send_text(o["Authorization"][7:])
        assert "history" not in ws.receive_json()

def test_duplicate_concurrency(client):
    c,a,_=client
    def send(i):
        return c.post("/api/admin/simulate",headers=a,json=dict(uid=str(i),nickname="a",text="点歌 678")).json()
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        results=list(pool.map(send,range(16)))
    assert sum(x["ok"] for x in results)==1
    assert len(c.get("/api/snapshot",headers=a).json()["queue"])==1


def test_seek_is_private_bounded_and_preserves_pause_and_queue(client):
    c,admin,overlay=client
    svc=c.app.state.svc
    def snap(headers=admin):
        return c.get("/api/snapshot",headers=headers).json()
    assert c.post("/api/admin/action",headers=admin,json={"op":"toggle"}).is_success
    assert c.post("/api/admin/simulate",headers=admin,json=dict(uid="2",nickname="test",text="点歌 724")).json()["ok"]
    # Advance the scheduler deterministically on the TestClient event loop.
    c.portal.call(svc.tick)
    before=snap()
    assert not before["playing"] and "seek_id" not in snap(overlay)
    body={"seek_id":before["seek_id"],"position_ms":90000}
    url="/api/admin/seek"
    assert c.post(url,json=body,headers=overlay).status_code==401
    assert c.post(url,json=body).status_code==401
    for invalid in (-1,180000,180001,True,"1000",1.2,None):
        assert c.post(url,json=body|{"position_ms":invalid},headers=admin).status_code==422
    for ms in (90000,17000,179999,0):
        assert c.post(url,json=body|{"position_ms":ms},headers=admin).json()["ok"]
        c.portal.call(svc.tick)
        after=snap()
        assert after["progress"]==snap(overlay)["progress"]==ms
        for key in ("playing","track","queue","staged","history","active","seek_id"):
            assert after[key]==before[key]


def test_seek_rejects_track_switch_before_and_after_next_tick(client):
    c,admin,_=client
    svc=c.app.state.svc
    c.portal.call(svc.tick)
    body=dict(seek_id=svc.seek_id,position_ms=120000)
    assert c.post("/api/admin/action",headers=admin,json={"op":"next"}).is_success
    def reject_stale():
        assert c.post("/api/admin/seek",headers=admin,json=body).status_code==409
        assert svc.player.elapsed<10000
    reject_stale()
    c.portal.call(svc.tick)
    reject_stale()
    c.portal.call(svc.player.play_song,101)
    c.portal.call(svc.tick)
    assert svc.state.current==101 and svc.seek_id!=body["seek_id"]
    reject_stale()


def test_seek_reports_connection_failure_without_exposing_details(client,monkeypatch):
    c,admin,_=client
    svc=c.app.state.svc
    async def unavailable(*args):
        raise OSError("internal-error")
    monkeypatch.setattr(svc.player,"seek",unavailable)
    c.portal.call(svc.tick)
    r=c.post("/api/admin/seek",headers=admin,json=dict(seek_id=svc.seek_id,position_ms=3000))
    assert r.status_code==502 and "internal-error" not in r.text


def test_shutdown_requires_live_instance_and_admin_then_notifies_other_tabs(client,monkeypatch):
    c,admin,overlay=client
    state=c.app.state
    url="/api/admin/shutdown"
    stops=[]
    monkeypatch.setattr(state,"shutdown_callback",lambda:stops.append(True),raising=False)
    body={"instance_id":state.svc.instance}
    assert c.post(url,json=body).status_code==401
    assert c.post(url,headers=overlay,json=body).status_code==401
    assert c.post(url,headers=admin|{"origin":"https://example.org"},json=body).status_code==403
    assert c.post(url,headers=admin,json={"instance_id":"old"}).status_code==409
    assert not stops and not state.svc.stopping
    with c.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.send_text(admin["Authorization"][7:])
        assert ws.receive_json()["instance_id"]==state.svc.instance
        assert c.post(url,headers=admin,json=body).json()=={"ok":True}
        event=ws.receive()
        assert event["type"]=="websocket.close" and event["code"]==1001
        assert event["reason"]=="jukebox-shutdown"
    assert c.post(url,headers=admin).is_success
    assert stops==[True]


def test_shutdown_unavailable_keeps_control_then_vbs_can_retry(client,monkeypatch):
    c,admin,_=client
    state=c.app.state
    url="/api/admin/shutdown"
    monkeypatch.setattr(state,"shutdown_callback",None,raising=False)
    assert c.post(url,headers=admin,json={}).status_code==409
    assert not state.svc.stopping
    stops=[]
    state.shutdown_callback=lambda:stops.append(True)
    assert c.post(url,headers=admin).is_success
    assert stops==[True]


@pytest.mark.asyncio
async def test_stalled_websocket_does_not_block_shutdown():
    from types import SimpleNamespace
    stops=[]
    class Stalled:
        async def close(self,code,reason):
            assert stops==[True]
            await asyncio.sleep(30)
    svc=SimpleNamespace(sockets={Stalled()},stopping=False)
    state=SimpleNamespace(svc=svc,shutdown_callback=lambda:stops.append(True))
    request=SimpleNamespace(app=SimpleNamespace(state=state))
    result=await asyncio.wait_for(app.shutdown(request),1.5)
    assert result["ok"] and svc.stopping and stops==[True]
