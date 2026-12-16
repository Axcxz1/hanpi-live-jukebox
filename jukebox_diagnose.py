"""Read-only companion for the v0.1.5 Windows portable edition. No configuration access."""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPECTED = "3.1.41.205564"
BUILD = "83304b1"
PAGE = "orpheus://orpheus/pub/app.html"

# Do not import a launcher, read configuration or transfer raw errors, file paths or page data.
# The existing client's connect() checks the expected app URL and the loopback WebSocket.
# This fixed expression returns a small set of flags. No dispatch, webpack injection or playback.
PROBE = r"""(() => {
  if (location.href.split('?')[0] !== 'orpheus://orpheus/pub/app.html') return {code:'page'};
  const scripts = Array.from(document.scripts, s => s.src || '');
  const exact = scripts.some(s => s.endsWith('/app.chunk.83304b1.js'));
  if (!exact) {
    const hashes = scripts.map(s => /\/app\.chunk\.([a-f0-9]{6,12})\.js$/i.exec(s.split(/[?#]/)[0]))
                          .filter(Boolean).map(m => m[1]);
    if (hashes.includes('83304b1')) return {code:'suffix',build:'83304b1'};
    if (hashes.length) return {code:'build',build:hashes[0]};
    return {code:document.readyState === 'complete' ? 'asset' : 'loading'};
  }
  const root = document.getElementById('root')?._reactRootContainer?._internalRoot?.current;
  if (!root) return {code:'root'};
  const q = [root];
  let store;
  for (let i=0; i<q.length && i<12000 && !store; i++) {
    const f=q[i], p=f.memoizedProps;
    store=[p?.store,p?.value?.store,f.stateNode?.store]
        .find(v=>typeof v?.getState === 'function' && typeof v?.dispatch === 'function');
    if (f.child) q.push(f.child);
    if (f.sibling) q.push(f.sibling);
  }
  if (!store) return {code:'store'};
  const cache=window[Symbol.for('hanpi.jukebox.webpack.83304b1')];
  const api=cache ? (typeof cache==='function' ? 'cached' : 'invalid') :
                   (typeof window.webpackJsonp?.push==='function' ? 'present' : 'missing');
  const data=store.getState(), p=data?.playing, list=data?.playingList?.curPlayingList;
  if (!p || !Array.isArray(list)) return {code:'state',api};
  const current=Number(p.curPlaying?.resourceId);
  if (!p.curTrack || !current) return {code:'idle',api};
  if (!['playOrder','playCycle'].includes(p.playingMode)) return {code:'mode',api};
  const ids=list.map(x=>Number(x?.resourceId));
  if (!ids.includes(current) || ids.some(x=>!Number.isSafeInteger(x)||x<=0) || new Set(ids).size!==ids.length)
    return {code:'list',api};
  return {code:'ready',api};
})()"""

TIPS = {
    "port": "默认调试端口未连通。如果没有手动改端口，请从托盘正常退出网易云，再在点歌机内点一次「调试启动」。",
    "service": "默认端口没有返回可识别的调试信息，请检查是否被其他程序占用。",
    "page": "未找到点歌机可识别的网易云主页面。等主界面加载完成后重试。",
    "fragment": "主页面地址有额外片段，当前点歌机无法识别。请保留报告用于适配。",
    "socket": "调试连接未建立或中断。等网易云打开后重试。",
    "timeout": "网易云本机调试响应超时，等客户端加载完成后重试。",
    "loading": "已连到客户端，主页面仍在加载。等主界面可操作后重试。",
    "build": "前端版本未通过当前点歌机的兼容性检查。请保留报告用于适配，不需要清空登录信息。",
    "suffix": "已识别适配的前端，但资源名带额外参数，当前点歌机会拒绝。请保留报告。",
    "asset": "未识别到已适配的前端资源，可能是资源结构改变或尚未加载。等主界面显示后重试。",
    "root": "当前版本的页面已识别，但应用界面未就绪或页面结构改变。",
    "store": "客户端界面已打开，尚未找到播放器状态。等加载完成后重试。",
    "state": "播放器状态或播放列表数据尚未就绪。尝试手动播放普通在线歌单后重试。",
    "idle": "未识别到当前曲目。请在网易云打开一个普通在线歌单，双击播放其中一首歌。",
    "mode": "当前播放模式不适合插播。请在普通在线歌单中使用列表循环或顺序播放。",
    "list": "当前曲目和播放列表未匹配或有重复条目，请换一个普通在线歌单。",
    "ready": "已读到当前曲目，播放模式和列表初检通过。此次未执行点歌、切歌或账号验证。",
    "interface": "页面已识别，但播放器接口未就绪或结构改变。请保留报告用于适配。",
    "reply": "已收到调试回复，但未能读取页面状态。请保留报告用于排查。",
    "package": "未能加载便携版依赖，请检查排查工具和便携包是否均已完整解压到同一目录。",
    "unknown": "未能完成本机检查。请保留报告和不含地址栏的错误截图。",
}
INTERFACES = {"cached":"已加载", "present":"可见，尚未验证", "missing":"未就绪", "invalid":"结构异常"}
KNOWN = {"root","store","state","idle","mode","list","ready","interface"}

def parse_reply(message):
    """Accept only our enums and short hex identifiers, never error text or object descriptions."""
    if not isinstance(message, dict) or "error" in message:
        return "reply", "", ""
    result=message.get("result")
    if not isinstance(result, dict) or "exceptionDetails" in result:
        return "reply", "", ""
    remote=result.get("result")
    value=remote.get("value") if isinstance(remote, dict) else None
    if not isinstance(value, dict):
        return "reply", "", ""
    code=value.get("code")
    if not isinstance(code,str) or code not in KNOWN | {"loading","build","asset","suffix","page"}:
        return "reply", "", ""
    raw=value.get("build")
    build=BUILD if code in KNOWN or code=="suffix" else ""
    if code=="build" and isinstance(raw,str) and re.fullmatch("[a-fA-F0-9]{6,12}",raw):
        build=raw
    api=value.get("api")
    if not isinstance(api,str) or api not in INTERFACES:
        api=""
    if api in ("missing","invalid"):
        code="interface"
    return code, build, api

async def page_failure(httpx,port):
    # Only inspect the same local discovery endpoint already used by the app. Never follow redirects.
    try:
        async with httpx.AsyncClient(trust_env=False,timeout=2,follow_redirects=False) as client:
            response=await client.get(f"http://127.0.0.1:{port}/json")
            pages=response.raise_for_status().json()
        if not isinstance(pages,list):
            return "service"
        for item in pages:
            if isinstance(item,dict) and item.get("type")=="page" and str(item.get("url","")).startswith(PAGE+"#"):
                return "fragment"
        return "page"
    except Exception:
        return "service"

async def check_once(port=9222):
    try:
        import httpx
        from player.netease_cdp import NetEase
    except Exception:
        return "package","",""
    player=NetEase(port)
    try:
        try:
            await player.connect()
        except httpx.ConnectError:
            return "port","",""
        except httpx.TimeoutException:
            return "timeout","",""
        except httpx.HTTPError:
            return "service","",""
        except (ValueError, AttributeError, TypeError):
            return await page_failure(httpx,port),"",""
        await player.ws.send(json.dumps({"id":1,"method":"Runtime.evaluate",
            "params":{"expression":PROBE,"returnByValue":True,"silent":True}}))
        while True:
            response=json.loads(await player.ws.recv())
            if isinstance(response,dict) and response.get("id")==1:
                return parse_reply(response)
    except TimeoutError:
        return "timeout","",""
    except Exception:
        return "socket","",""
    finally:
        try:
            await player.close()
        except Exception:
            pass

async def check(port=9222):
    history=[]
    for attempt in range(3):
        if attempt:
            await asyncio.sleep(1.5)
        try:
            item=await asyncio.wait_for(check_once(port),6)
        except TimeoutError:
            item=("timeout","","")
        history.append(item)
        if item[0] not in {"loading","root","store","state","socket","port","page","timeout","asset","interface","reply"}:
            break
    return history

# String FileVersion is intentional. The numeric low word may truncate 205564 to 8956.
VERSION_PS=r"""
$running = @(Get-Process -Name cloudmusic -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) {
  'running'
  foreach ($instance in $running) {
    try {
      $version = $instance.FileVersionInfo.FileVersion
      if ($version) { $version; break }
    } catch {}
  }
} else {
  'stopped'
  $file = Join-Path $env:ProgramFiles 'NetEase\CloudMusic\cloudmusic.exe'
  if (Test-Path -LiteralPath $file -PathType Leaf) {
    (Get-Item -LiteralPath $file).VersionInfo.FileVersion
  }
}
"""

def detect_version():
    try:
        ps=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        r=subprocess.run([str(ps),"-NoLogo","-NoProfile","-NonInteractive","-Command",VERSION_PS],
                         stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                         timeout=5,creationflags=subprocess.CREATE_NO_WINDOW)
        rows=r.stdout.decode("ascii",errors="ignore").strip().splitlines()
        label={"running":"运行中的客户端","stopped":"未发现运行进程，检查默认安装位置"}.get(rows[0])
        if label:
            if len(rows)>1 and re.fullmatch(r"\d{1,6}(\.\d{1,6}){3}",rows[1],re.ASCII):
                return label,rows[1]
            return label,"未读取到"
    except Exception:
        pass
    return "进程状态未知","未读取到"

def app_version(folder):
    try:
        raw=(folder/"version.py").read_text("utf-8-sig")
        m=re.search(r"""^APP_VERSION\s*=\s*['"](v\d{1,3}\.\d{1,3}\.\d{1,3})['"]""",raw,re.M|re.ASCII)
        return m[1] if m else "未知"
    except (OSError, UnicodeError):
        return "未知"

def log_summary(folder):
    # Look at a bounded tail after the latest launch, with no original lines copied to the report.
    try:
        with (folder/"live-jukebox.log").open("rb") as stream:
            stream.seek(max(0,os.fstat(stream.fileno()).st_size-65536))
            tail=stream.read(65536).decode("utf8",errors="replace")
    except OSError:
        return "未找到或无法读取正式版日志"
    started="点歌机已启动，实际地址" in tail
    block=tail.rsplit("点歌机已启动，实际地址",1)[-1]
    names=r"(PermissionError|FileNotFoundError|OSError|TimeoutError|CalledProcessError|TimeoutExpired|ConnectionError|RuntimeError|ValueError|TypeError|KeyError|AttributeError|OperationalError|IntegrityError|WinError|UnicodeEncodeError|UnicodeDecodeError|ExceptionGroup)"
    found=[]
    frame=""
    for line in block.splitlines():
        # Current releases log fixed, sanitized summaries instead of raw tracebacks.
        event=re.fullmatch(
            r"[0-9-]{10} [0-9:]{8} (启动网易云失败|已请求启动网易云，但保存客户端路径失败|"
            r"网易云前端未识别，请核对客户端版本 3\.1\.41\.205564|网易云播放器尚未就绪，正在重试|"
            r"未找到网易云主页面，请等待客户端加载|网易云已响应，但未能读取播放状态)"
            r"(?: （系统错误 ([0-9]{1,6})）)?",line.strip())
        if event:
            error=event[1]+(f"（系统错误 {event[2]}）" if event[2] else "")
            if error not in found:
                found.append(error)
            frame=""
            continue
        f=re.search(r'File "(?:[^"]*[/\\])?(app|launcher|shared_auth|netease_cdp)\.py", line ([0-9]{1,5})\b',line)
        if f:
            frame=f"{f[1]}.py:{f[2]} "
        m=re.match(r"^\s*(?:\|\s*)?(?:(?:subprocess|sqlite3|builtins)\.)?"+names+r"(?::|$)",line)
        startup=re.search(r"启动或停止失败 "+names+r"\s",line)
        if m or startup:
            number=re.search(r"\[(?:WinError|Errno) ([0-9]{1,6})\]",line)
            error=frame+(m or startup)[1]+(f"（系统错误 {number[1]}）" if number else "")
            if error not in found:
                found.append(error)
            frame=""
    prefix="最近一次启动后" if started else "文件末尾"
    return prefix+"，"+(" / ".join(found[-3:]) if found else "无可识别异常（旧版未记录全部连接错误）")

def report(folder,history,client):
    source,version=client
    code,build,api=history[-1]
    lines=[
        "憨批点歌机 · 网易云连接排查 01",
        "本机检查时间  "+time.strftime("%Y-%m-%d %H:%M:%S"),
        "点歌机版本  "+app_version(folder),
        "网易云文件版本  "+version+"（"+source+"）",
        f"点歌机已验证的客户端  {EXPECTED}，前端 {BUILD}",
        "检测范围  点歌机默认的本机调试连接，未读取自定义端口设置",
        "检查过程  "+" → ".join(h[0] for h in history),
        "当前前端标识  "+(build or "未确认"),
    ]
    if api:
        lines.append("播放器接口  "+INTERFACES[api])
    lines.extend(["启动日志摘要  "+log_summary(folder),"",TIPS[code]])
    if version not in (EXPECTED,"未读取到"):
        lines.append("客户端文件版本与已验证版本不同，是否兼容还要结合前端检查结果判断。")
    lines.append("本次仅检查本机连接，未验证账号登录、会员权限或实际插播。")
    return "\n".join(lines)+"\n"

def main():
    try:
        history=asyncio.run(check())
    except Exception:
        history=[("unknown","","")]
    text=report(HERE,history,detect_version())
    name="点歌机连接诊断-"+time.strftime("%Y%m%d-%H%M%S")
    for suffix in [""]+[f"-{n}" for n in range(2,100)]:
        try:
            with (HERE/(name+suffix+".txt")).open("x",encoding="utf-8-sig",newline="\r\n") as stream:
                stream.write(text)
            return
        except FileExistsError:
            continue
    raise FileExistsError

if __name__=="__main__":
    main()
