import concurrent.futures
import json
import os
import subprocess
import sys
from pathlib import Path
import pytest
import shared_auth as a

OPEN={"app_id":"13","access_key_id":"abc","access_key_secret":"secret","identity_code":"room"}
WEB={"room_id":"213","sessdata":"test-only-123456","buvid3":"b","uid":44}

@pytest.fixture
def path(tmp_path,monkeypatch):
    path=tmp_path/"profile"/"bilibili_auth.json"
    monkeypatch.setenv("HANPI_SHARED_AUTH_PATH",str(path))
    return path

def test_isolation_time_acl(path):
    p=a.publish(dict(adapter="bilibili",bilibili=OPEN|{"token":"NO"},database_path="NO",port=7777,
        admin_token="NO",overlay_token="NO"),"live-queue")
    assert set(p)=={"bilibili","bilibili_web","schema_version","updated_at_ms","updated_by","preferred_adapter"}
    assert "NO" not in path.read_text() and "7777" not in str(p.get("port",""))
    q=a.publish(dict(adapter="bilibili_web",bilibili_web=WEB),"live-jukebox")
    assert q["bilibili"]==OPEN and q["updated_at_ms"]>p["updated_at_ms"]
    cfg=dict(adapter="bilibili",port=8010,database_path="path",admin_token="A",overlay_token="B")
    assert a.apply(cfg,q) and not a.apply(cfg,p) and cfg["adapter"]=="bilibili_web"
    assert [cfg[k] for k in ["port","database_path","admin_token","overlay_token"]]==[8010,"path","A","B"]
    if os.name=="nt":
        acl=subprocess.check_output(["icacls",str(path)])
        assert acl.count(b":(F)")==1 and b"(I)" not in acl and acl.count(b":(")==1
    else:
        assert path.stat().st_mode&0o777==0o600

@pytest.mark.skipif(os.name!="nt",reason="Windows file permissions")
def test_restrict_replaces_existing_explicit_grants(tmp_path):
    # Some Windows hosts give new temporary files explicit grants as well as inherited ones.
    scratch=tmp_path/"空白测试文件.tmp"
    scratch.touch()
    subprocess.run(["icacls",str(scratch),"/grant:r","*S-1-5-18:F","*S-1-5-32-544:F"],
                   check=True,capture_output=True)
    assert subprocess.check_output(["icacls",str(scratch)]).count(b":(F)")>=2
    a.restrict(scratch)
    acl=subprocess.check_output(["icacls",str(scratch)])
    assert acl.count(b":(")==acl.count(b":(F)")==1 and b"(I)" not in acl
    scratch.write_text("test",encoding="utf8")
    assert scratch.read_text(encoding="utf8")=="test"

@pytest.mark.skipif(os.name!="nt",reason="Windows file permissions")
def test_invalid_windows_descriptor_keeps_previous_file(path,monkeypatch):
    a.atomic(path,{"revision":1})
    before=path.read_bytes()
    monkeypatch.setattr(a,"sid",lambda:"invalid-sid")
    with pytest.raises(OSError):
        a.atomic(path,{"revision":2})
    assert path.read_bytes()==before and not list(path.parent.glob("*.tmp"))

def test_initial_migration(path,tmp_path):
    src=tmp_path/"config.json"
    src.write_text(json.dumps(dict(adapter="bilibili_web",bilibili_web=WEB,port=8000,admin_token="NO")))
    old=src.read_bytes()
    cfg=dict(adapter="mock",_needs_setup=True,port=8010)
    assert a.startup(cfg,"live-jukebox",src)
    assert cfg["adapter"]=="bilibili_web" and cfg["bilibili_web"]==WEB and cfg["port"]==8010
    assert src.read_bytes()==old and "NO" not in path.read_text()
    a.publish(dict(adapter="bilibili",bilibili=OPEN),"live-queue")
    assert a.migrate(src)["preferred_adapter"]=="bilibili"

def test_lock_cross_process(path):
    def write(i):
        mode,group,writer=("bilibili",OPEN,"live-queue") if i%2 else ("bilibili_web",WEB,"live-jukebox")
        code=f"import shared_auth as a; a.publish({{'adapter':{mode!r},{mode!r}:{group!r}}},{writer!r})"
        subprocess.run([sys.executable,"-c",code],cwd=Path(__file__).resolve().parents[1],check=True,timeout=30)
    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(write,range(6)))
    p=a.read()
    assert p["bilibili"]==OPEN and p["bilibili_web"]==WEB and not list(path.parent.glob("*.tmp"))

def test_corrupt_and_fail_closed(path,monkeypatch):
    path.parent.mkdir()
    path.write_text("{}")
    with pytest.raises(ValueError): a.read()
    path.unlink()
    def deny(_): raise PermissionError()
    monkeypatch.setattr(a,"restrict",deny)
    with pytest.raises(PermissionError): a.publish(dict(adapter="bilibili",bilibili=OPEN),"live-queue")
    assert not path.exists() and not list(path.parent.glob("*.tmp"))

def test_confirmed_qr_requires_known_room(path):
    payload=WEB|{"status":"confirmed","other":"secret-extra"}
    assert a.confirmed_qr({},"live-queue","",payload) is None
    assert not path.exists()
    a.confirmed_qr({},"live-queue","213",payload)
    assert a.read()["bilibili_web"]==WEB
    assert "secret-extra" not in path.read_text()
