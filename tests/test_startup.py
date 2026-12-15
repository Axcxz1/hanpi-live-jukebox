import errno
import json
import socket
import pytest
import app


def test_busy_preferred_is_skipped_and_listener_is_held():
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        reserved = busy.getsockname()[1]
        with app._reserve_port(reserved, 9222) as listener:
            host, port = listener.getsockname()
            assert host == "127.0.0.1" and port not in {reserved, 8000, 9222}
            assert listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN)
            with socket.socket() as contender, pytest.raises(OSError):
                contender.bind((host, port))


def test_exhausted_range_uses_system_port(monkeypatch):
    calls = []
    closed = []
    class Dummy:
        def __init__(self, *args): pass
        def setsockopt(self, *args): pass
        def setblocking(self, value): assert not value
        def bind(self, addr):
            calls.append(addr[1])
            self.port=addr[1]
            if self.port:
                raise OSError(errno.EADDRINUSE, "address in use")
        def listen(self, backlog): assert self.port == 0
        def getsockname(self): return ("127.0.0.1", 55443)
        def close(self): closed.append(self.port)
    monkeypatch.setattr(socket, "socket", Dummy)
    sock = app._reserve_port(8010, 8030)
    assert calls == [p for p in range(8010,8110) if p!=8030] + [0]
    assert closed == calls[:-1]
    assert sock.getsockname()[1]==55443


def test_no_probe_of_foreign_service(monkeypatch,tmp_path):
    cfg_path = tmp_path / "config.json"
    monkeypatch.setenv("LIVE_JUKEBOX_CONFIG", str(cfg_path))
    monkeypatch.setattr(app.sys, "argv", ["app.py"])
    monkeypatch.setattr(app.httpx, "Client", lambda *a, **kw: pytest.fail("Do not query another server"))
    with socket.socket() as busy:
        busy.bind(("127.0.0.1",0))
        busy.listen()
        port=busy.getsockname()[1]
        cfg_path.write_text(json.dumps({"port":port,"admin_token":"test-value-immutable-42"}))
        async def verify(cfg, sock):
            assert cfg["port"] != port
            assert sock.getsockname()[1] == cfg["port"]
            assert cfg["admin_token"] == "test-value-immutable-42"
        monkeypatch.setattr(app,"_serve",verify)
        app.main()
        monkeypatch.setattr(app.sys, "argv", ["app.py", "--stop"])
        app.main()


def test_start_lock_releases(tmp_path):
    cfg_path=tmp_path/"config.json"
    with app._owner(cfg_path) as one:
        assert one
        with app._owner(cfg_path) as two:
            assert not two
    with app._owner(cfg_path) as owner:
        assert owner


def test_wrong_proof_never_gets_credentials(monkeypatch):
    cfg = dict(port=8123, _needs_setup=False, admin_token="test-not-a-real-secret")
    monkeypatch.setattr(app,"load_config",lambda:cfg)
    class Other:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self,*a): pass
        def get(self, url, headers):
            assert set(headers)=={"X-Jukebox-Nonce"}
            return app.httpx.Response(200,json={"app":"live-jukebox","proof":"x"*64})
        def post(self,*args,**kw): pytest.fail("unexpected shutdown")
    monkeypatch.setattr(app.httpx,"Client",Other)
    clock=iter((0,1,11))
    monkeypatch.setattr(app.time,"monotonic",lambda:next(clock))
    with pytest.raises(app.StartupError):
        app._reuse_or_stop(True)


def test_safe_error_messages():
    assert "private-secret" not in app._startup_message(RuntimeError("private-secret"))
    assert "读写权限" in app._startup_message(PermissionError())
    assert "JSON" in app._startup_message(json.JSONDecodeError("secret","broken",1))


@pytest.mark.asyncio
async def test_lifespan_failure_is_not_reported_as_success(tmp_path,monkeypatch):
    class FailedServer:
        started = False

        def __init__(self, config):
            pass

        async def serve(self, sockets):
            # Uvicorn may return normally when application startup failed.
            return

    monkeypatch.setattr(app.uvicorn, "Server", FailedServer)
    monkeypatch.setattr(app.app.state, "bootstrap_config", None, raising=False)
    monkeypatch.setattr(app.app.state, "shutdown_callback", None, raising=False)
    monkeypatch.setattr(app, "_open_admin", lambda _: pytest.fail("Opened browser on failure"))
    cfg = {"port":8010, "_config_path":str(tmp_path/"config.json")}
    with pytest.raises(app.StartupError, match="服务未能启动"):
        await app._serve(cfg, object())
    assert not (tmp_path/"live-jukebox.pid").exists()
