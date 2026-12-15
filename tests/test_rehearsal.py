import json

import pytest
from fastapi.testclient import TestClient

import app
from player.mock_player import MockPlayer


@pytest.fixture
def profile(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setenv("LIVE_JUKEBOX_CONFIG", str(path))
    monkeypatch.setenv("HANPI_SHARED_AUTH_PATH", str(tmp_path / "profile.json"))
    monkeypatch.setattr(app.sys, "argv", ["app.py"])
    monkeypatch.setattr(app.app.state, "bootstrap_config", None, raising=False)
    return path


def client():
    return TestClient(app.app, base_url="http://127.0.0.1")


def headers(token="admin_token"):
    return {"Authorization":"Bearer " + app.app.state.svc.cfg[token]}


def test_rehearsal_ignores_live_settings_and_denies_external_actions(profile, monkeypatch):
    profile.write_bytes(b"not a readable live config")
    shared = profile.parent / "profile.json"
    shared.write_bytes(b"do not import")
    monkeypatch.setattr(app.sys, "argv", ["app.py", "--rehearsal"])
    path = app.config_path()
    assert path == profile.parent / "rehearsal/config.json"
    path.parent.mkdir()
    path.write_text(json.dumps(dict(adapter="bilibili",player="netease",database_path=str(profile),
                                    bilibili={"access_key_secret":"private-fixture"})), "utf8")

    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected access to shared credentials or a real player")

    for op in ("read", "publish", "startup", "migrate"):
        monkeypatch.setattr(app.auth, op, forbidden)
    monkeypatch.setattr(app.Service, "watch", forbidden)
    monkeypatch.setattr(app.NetEase, "__init__", forbidden)
    with client() as c:
        svc = app.app.state.svc
        assert svc.path.parent == path.parent
        assert svc.cfg["adapter"] == svc.cfg["player"] == "mock"
        assert not svc.cfg["bilibili"] and not svc.cfg["bilibili_web"]
        for op in ("launch","restart","player"):
            r = c.post("/api/admin/action", headers=headers(), json={"op":op,"value":"netease"})
            assert r.status_code == 403
        for op in ("sync","migrate","qr","setup"):
            r = c.post("/api/admin/"+op, headers=headers(), json={"adapter":"bilibili_web"})
            assert r.status_code == 403
        assert c.get("/api/admin/qr?id=a",headers=headers()).status_code == 403
        assert c.post("/api/admin/sync",headers=headers("overlay_token")).status_code == 401
        assert c.post("/api/admin/action",headers=headers(),json={"op":"near_end"}).status_code == 200
        body = dict(uid="1", nickname="viewer", text="点歌 501")
        assert c.post("/api/admin/simulate",headers=headers(),json=body).json()["ok"]
        data = c.get("/api/snapshot",headers=headers("overlay_token")).json()
        assert data["rehearsal"] and data["queue"][0]["song"]["id"] == 501
        assert "uid" not in data["queue"][0] and "rules" not in data
    assert set(json.loads(path.read_text("utf8"))) == set(app.REHEARSAL_FIELDS)
    assert profile.read_bytes() == b"not a readable live config"
    assert shared.read_bytes() == b"do not import"
    assert (path.parent/"jukebox.mock.db").is_file()
    assert not (profile.parent/"jukebox.mock.db").exists()


def test_alternate_config_does_not_migrate_real_queue(profile,monkeypatch):
    calls = []
    monkeypatch.delenv("HANPI_SHARED_AUTH_PATH")
    monkeypatch.setattr(app.auth, "startup", lambda cfg,writer,legacy: calls.append(legacy))
    monkeypatch.setattr(app.auth, "read", lambda: None)
    profile.write_text('{"player":"mock"}')
    with client():
        assert calls == [None]


def test_simulation_requires_matching_player_and_keeps_separate_queues(profile,monkeypatch):
    class StubNetEase(MockPlayer):
        def __init__(self, port):
            super().__init__()

        async def close(self):
            pass

    monkeypatch.setattr(app,"NetEase",StubNetEase)
    profile.write_text('{"player":"netease"}')
    with client() as c:
        def post(endpoint,**data):
            return c.post("/api/admin/"+endpoint,headers=headers(),json=data)

        def queue():
            return [x["song_id"] for x in c.get("/api/snapshot",headers=headers()).json()["queue"]]

        song = dict(uid="1",nickname="test",text="点歌 507",request_id="same")
        assert post("simulate",**song).status_code == 409
        assert post("simulate",**song,target_player="mock").status_code == 409
        assert post("action",op="near_end").status_code == 403
        assert queue() == []
        assert post("simulate",**song,target_player="netease").json()["ok"]
        assert queue() == [507]
        assert post("action",op="player",value="mock").is_success
        assert post("simulate",**song,target_player="netease").status_code == 409
        assert queue() == []
        assert post("simulate",uid="2",nickname="mock",text="点歌 508").json()["ok"]
        assert queue() == [508]
        assert post("action",op="player",value="netease").is_success
        assert queue() == [507]


@pytest.mark.asyncio
async def test_failed_player_change_preserves_old_player(profile,monkeypatch):
    profile.write_text('{"player":"mock"}')
    svc = app.Service(app.load_config())
    before = svc.player

    def fail(_):
        raise PermissionError

    monkeypatch.setattr(app,"persist",fail)
    try:
        with pytest.raises(PermissionError):
            await svc.switch_player("netease")
        assert svc.player is before and svc.snapshot(True)["player"] == "mock"
        assert svc.core.rows() == []
    finally:
        await svc.close_player()


@pytest.mark.asyncio
async def test_simulation_rechecks_after_waiting_for_player_lock(profile):
    import asyncio
    from fastapi import HTTPException

    profile.write_text('{"player":"mock"}')
    svc = app.Service(app.load_config())
    event = app.Event("danmaku","mock","test","1","listener","点歌 666")
    try:
        async with svc.lock:
            change = asyncio.create_task(svc.switch_player("netease"))
            await asyncio.sleep(0)
            simulation = asyncio.create_task(svc.event(event,target_player="mock"))
            await asyncio.sleep(0)
        await change
        with pytest.raises(HTTPException) as exc:
            await simulation
        assert exc.value.status_code == 409 and not svc.core.rows()
    finally:
        await svc.close_player()


@pytest.mark.asyncio
async def test_fast_forward_finishes_naturally_and_resumes():
    now = 0
    player = MockPlayer(clock=lambda:now)
    core = app.Core(":memory:")
    scheduler = app.PlaybackScheduler(core,player,"mock")
    try:
        event = app.Event("danmaku","mock","test","1","listener","点歌 666")
        await core.dispatch(event,player)
        await scheduler.tick()
        await player.toggle_play_pause()
        await player.play_last_seconds()
        now += 4
        assert (await scheduler.tick()).current == 101
        now += 1
        assert (await scheduler.tick()).current == 666
        assert core.active["song_id"] == 666
        await player.play_last_seconds()
        now += 5
        assert (await scheduler.tick()).current == 102
        assert player.ids == [101,102,103] and core.active is None
        assert core.rows("history")[0]["song_id"] == 666
    finally:
        core.db.close()
