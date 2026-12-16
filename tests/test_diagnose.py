import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import websockets

import jukebox_diagnose as diag
from player.netease_cdp import STATE_ISSUES
from scripts.verify_pair import shared_contract


def reply(value):
    return {"id":1,"result":{"result":{"value":value}}}


@pytest.mark.parametrize("payload,expected",[
    (reply({"code":"build","build":"123abcd","api":"unrecognized"}),("build","123abcd","")),
    (reply({"code":"build","build":"private.invalid"}),("build","","")),
    (reply({"code":"ready","api":"missing"}),("interface",diag.BUILD,"missing")),
    (reply({"code":[]}),("reply","","")),
    (reply({"code":"private.invalid"}),("reply","","")),
    ({"result":{"exceptionDetails":{"description":"private.invalid"}}},("reply","","")),
])
def test_diagnostic_only_accepts_known_fields(payload,expected):
    assert diag.parse_reply(payload)==expected


def test_report_combines_public_messages_and_old_trace_without_raw_data(tmp_path):
    (tmp_path/"version.py").write_text('APP_VERSION = "v0.1.5"\n',"utf8")
    (tmp_path/"live-jukebox.log").write_text(
        "RuntimeError: stale\n憨批点歌机已启动，实际地址 http://private.invalid\n"
        '  File "D:\\private.invalid\\shared_auth.py", line 74, in atomic\n'
        "PermissionError: [WinError 5] private.invalid\n"
        "2026-12-16 11:00:02 已请求启动网易云，但保存客户端路径失败 （系统错误 32）\n"
        "2026-12-16 11:00:03 "+STATE_ISSUES["客户端版本未验证"]+"\n",encoding="utf8")
    text=diag.report(tmp_path,[("loading","",""),("build","123abcd","")],("测试",diag.EXPECTED))
    assert "系统错误 5" in text and "系统错误 32" in text and "前端未识别" in text
    assert "private.invalid" not in text and "RuntimeError" not in text
    assert "123abcd" in text and "v0.1.5" in text


def test_report_on_ascii_locale_and_same_second_retries(tmp_path,monkeypatch):
    # Python 3.11 on Windows encodes strftime formats with the active locale.
    def timestamp(fmt):
        assert fmt.isascii()
        return "20261216-110003" if fmt=="%Y%m%d-%H%M%S" else "2026-12-16 11:00:03"
    async def check():
        return [("port","","")]
    monkeypatch.setattr(diag,"HERE",tmp_path)
    monkeypatch.setattr(diag,"time",SimpleNamespace(strftime=timestamp))
    monkeypatch.setattr(diag,"check",check)
    monkeypatch.setattr(diag,"detect_version",lambda:("测试",diag.EXPECTED))
    diag.main()
    diag.main()
    for suffix in ("","-2"):
        path=tmp_path/("点歌机连接诊断-20261216-110003"+suffix+".txt")
        assert "本机检查时间  2026-12-16 11:00:03" in path.read_text("utf-8-sig")


@pytest.mark.asyncio
async def test_read_only_diagnosis_retries_loading_and_never_dispatches():
    replies=[{"code":"loading"},{"code":"ready","api":"cached"}]
    async def http(conn,request):
        if request.path=="/json":
            return conn.respond(200,json.dumps([dict(type="page",url=diag.PAGE,
                webSocketDebuggerUrl=f"ws://127.0.0.1:{port}/devtools/page/test")]))
    async def ws(conn):
        async for raw in conn:
            data=json.loads(raw)
            assert data["method"]=="Runtime.evaluate"
            assert data["params"]==dict(expression=diag.PROBE,returnByValue=True,silent=True)
            assert ".dispatch(" not in diag.PROBE and "webpackJsonp.push(" not in diag.PROBE
            await conn.send(json.dumps(reply(replies.pop(0))))
    async with websockets.serve(ws,"127.0.0.1",0,process_request=http) as server:
        port=server.sockets[0].getsockname()[1]
        assert await diag.check(port)==[("loading","",""),("ready",diag.BUILD,"cached")]
        assert not replies


def test_pair_comparison_rejects_changed_credential_fields_and_lock_logic(tmp_path):
    root=Path(__file__).resolve().parents[1]
    src=(root/"shared_auth.py").read_text("utf8")
    for original,changed in [('\"sessdata\"','\"new_field\"'),('with locked(path):','if True:')]:
        assert original in src
        (tmp_path/"shared_auth.py").write_text(src.replace(original,changed,1),"utf8")
        assert shared_contract(tmp_path)!=shared_contract(root)
