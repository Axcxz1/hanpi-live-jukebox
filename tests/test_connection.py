import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app
from player.base import PlayerState
from player.netease_cdp import NetEase, bridge_error
import shared_auth as auth


@pytest.fixture
def live_client(tmp_path,monkeypatch):
    path=tmp_path/"config.json"
    monkeypatch.setenv("LIVE_JUKEBOX_CONFIG",str(path))
    monkeypatch.setenv("HANPI_SHARED_AUTH_PATH",str(tmp_path/"empty-auth.json"))
    cfg=app.load_config()
    cfg.update(player="netease",adapter="mock")
    monkeypatch.setattr(app.app.state,"bootstrap_config",cfg,raising=False)
    async def state(_):
        return PlayerState(track=None,progress=0,playing=False,playlist=[])
    monkeypatch.setattr(NetEase,"get_state",state)
    calls=[]
    async def launch(player,value,restart):
        calls.append((value,restart))
    monkeypatch.setattr(app,"launch",launch)
    with TestClient(app.app,base_url="http://127.0.0.1") as client:
        yield client,path,cfg,calls,{"Authorization":"Bearer "+cfg["admin_token"]}


@pytest.mark.parametrize("operation",["launch","restart"])
@pytest.mark.parametrize("value",["","same"])
def test_same_path_does_not_rewrite_settings(live_client,monkeypatch,operation,value):
    client,path,cfg,calls,headers=live_client
    previous=path.read_bytes()
    monkeypatch.setattr(app,"persist",lambda _:pytest.fail("unexpected configuration write"))
    body={"op":operation,"value":cfg["cloudmusic"] if value else ""}
    assert client.post("/api/admin/action",json=body).status_code==401 and not calls
    r=client.post("/api/admin/action",headers=headers,json=body)
    assert r.status_code==200 and r.json()["path_saved"] and "等待连接" in r.json()["message"]
    assert calls==[(cfg["cloudmusic"],operation=="restart")]
    assert path.read_bytes()==previous


def test_launch_and_save_are_distinct_outcomes(live_client,monkeypatch,capsys):
    client,path,cfg,calls,headers=live_client
    before=path.read_bytes()
    choice=r"D:\private-location\cloudmusic.exe"
    def fail(_):
        raise PermissionError(13,"private-location")
    with monkeypatch.context() as m:
        m.setattr(app,"persist",fail)
        r=client.post("/api/admin/action",headers=headers,json={"op":"launch","value":choice})
        assert r.status_code==200 and r.json()["ok"] and not r.json()["path_saved"]
        assert "未保存" in r.json()["message"] and "private-location" not in r.text
        assert path.read_bytes()==before and calls==[(choice,False)]
        assert client.get("/api/admin/setup",headers=headers).json()["cloudmusic"]==cfg["cloudmusic"]
        err=capsys.readouterr().err
        assert "保存客户端路径失败" in err and "private-location" not in err
    r=client.post("/api/admin/action",headers=headers,json={"op":"restart","value":choice})
    assert r.status_code==200 and r.json()["path_saved"] and len(calls)==2
    assert json.loads(path.read_bytes())["cloudmusic"]==choice
    assert client.get("/api/admin/setup",headers=headers).json()["cloudmusic"]==choice


def test_cannot_start_is_not_auth_failure(live_client,monkeypatch,capsys):
    client,path,cfg,calls,headers=live_client
    async def fail(*args):
        raise PermissionError(13,"private-location")
    monkeypatch.setattr(app,"launch",fail)
    monkeypatch.setattr(app,"persist",lambda _:pytest.fail("must not persist on launch failure"))
    r=client.post("/api/admin/action",headers=headers,json={"op":"launch","value":"irrelevant"})
    assert r.status_code==500 and "无法启动" in r.json()["detail"]
    assert "private-location" not in r.text+capsys.readouterr().err


@pytest.mark.parametrize("number,attempts,ok",[(5,2,True),(32,2,True),(33,2,True),(5,5,False),(2,1,False)])
def test_atomic_windows_lock_does_not_corrupt_or_repeat_launch(tmp_path,monkeypatch,number,attempts,ok):
    path=tmp_path/"config.json"
    auth.atomic(path,{"version":"original"})
    original=auth.os.replace
    tried=[]
    def replace(src,dst):
        assert json.loads(path.read_bytes())=={"version":"original"}
        tried.append(src)
        if ok and len(tried)==attempts:
            return original(src,dst)
        exc=PermissionError()
        exc.winerror=number
        raise exc
    monkeypatch.setattr(auth.os,"replace",replace)
    monkeypatch.setattr(auth,"time",SimpleNamespace(sleep=lambda _:None))
    if ok:
        auth.atomic(path,{"version":"new"})
    else:
        with pytest.raises(PermissionError):
            auth.atomic(path,{"version":"new"})
    assert json.loads(path.read_bytes())=={"version":"new" if ok else "original"}
    assert len(tried)==attempts and len(set(tried))==1 and not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("value,key",[
    ({"exception":{"description":"Error: 客户端版本未验证\n at private-detail"}},"3.1.41.205564"),
    ({"text":"Uncaught (in promise) Error: 播放器未就绪"},"正在重试"),
    ({"text":"private-detail token=secret"},"未能读取"),
    ({"exception":{"description":"Error: 客户端版本未验证 private-detail"}},"未能读取"),
    ({"exception":[]},"未能读取"),
    (None,"未能读取")])
def test_safe_cdp_message(value,key):
    result=bridge_error({"exceptionDetails":value},"state")
    assert key in result and "private-detail" not in result and "token" not in result


@pytest.mark.asyncio
async def test_diagnostic_logged_only_when_changed(tmp_path,monkeypatch,capsys):
    monkeypatch.setenv("LIVE_JUKEBOX_CONFIG",str(tmp_path/"config.json"))
    svc=app.Service(app.load_config())
    async def fail():
        raise ValueError(app.STATE_ISSUES["客户端版本未验证"])
    monkeypatch.setattr(svc.scheduler,"tick",fail)
    try:
        await svc.tick()
        await svc.tick()
        assert "前端未识别" in svc.snapshot(True)["problem"] and "problem" not in svc.snapshot(False)
        assert capsys.readouterr().err.count("前端未识别")==1
    finally:
        await svc.close_player()
