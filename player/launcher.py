import asyncio
import os
from pathlib import Path
import subprocess

def installed(user_path=""):
    default=Path(os.getenv("ProgramFiles",r"C:\Program Files"))/"NetEase/CloudMusic/cloudmusic.exe"
    p=Path(user_path) if user_path else default
    if not p.is_absolute() or str(p).startswith("\\\\") or p.name.lower()!="cloudmusic.exe" or not p.is_file():
        raise ValueError("请选择本机 cloudmusic.exe")
    return p.resolve()

def running():
    res=subprocess.run(["tasklist","/FI","IMAGENAME eq cloudmusic.exe","/FO","CSV","/NH"],
                       capture_output=True,timeout=5,creationflags=0x08000000,check=True)
    return b'"cloudmusic.exe"' in res.stdout.lower()

async def launch(player,path,restart=False):
    p=installed(path)
    if await asyncio.to_thread(running):
        if not restart:
            raise ValueError("网易云已运行，请先退出或选择确认重启")
        try:
            await asyncio.wait_for(player.call("exit"),3)
        except Exception:
            pass
        for _ in range(20):
            await asyncio.sleep(.4)
            if not await asyncio.to_thread(running):
                break
        else:
            raise ValueError("现有客户端未开放调试，请从托盘正常退出后再点启动")
    subprocess.Popen([str(p),f"--remote-debugging-port={player.port}","--remote-debugging-address=127.0.0.1"],cwd=p.parent)
