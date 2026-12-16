"""HanpiLive v1. Only the two Bilibili credential groups cross the application boundary."""
from __future__ import annotations
import csv
import functools
import json
import os
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

GROUPS={"bilibili":("app_id","access_key_id","access_key_secret","identity_code"),
        "bilibili_web":("room_id","sessdata","buvid3","uid")}
WRITERS=("live-queue","live-jukebox")

def location():
    override=os.getenv("HANPI_SHARED_AUTH_PATH")
    if override:
        return Path(override).absolute()
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()/".local/share")/"HanpiLive"/"bilibili_auth.json"

@functools.lru_cache(maxsize=1)
def sid():
    who=Path(os.environ.get("SystemRoot",r"C:\Windows"))/"System32/whoami.exe"
    raw=subprocess.check_output([str(who),"/user","/fo","csv","/nh"],creationflags=0x08000000,timeout=5)
    val=next(csv.reader([raw.decode("ascii","ignore").strip()]))[-1]
    if not val.startswith("S-1-"):
        raise PermissionError("无法确定 Windows 用户")
    return val

def restrict(path):
    if os.name!="nt":
        os.chmod(path,0o600)
        return
    # Removing inherited permissions alone leaves other explicit grants in place.
    # Replace the entire DACL with one protected, full-access rule for our SID.
    import ctypes
    from ctypes import wintypes

    advapi=ctypes.WinDLL("advapi32",use_last_error=True)
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    convert=advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes=(wintypes.LPCWSTR,wintypes.DWORD,ctypes.POINTER(wintypes.LPVOID),
                      ctypes.POINTER(wintypes.DWORD))
    convert.restype=wintypes.BOOL
    set_security=advapi.SetFileSecurityW
    set_security.argtypes=(wintypes.LPCWSTR,wintypes.DWORD,wintypes.LPVOID)
    set_security.restype=wintypes.BOOL
    free=kernel.LocalFree
    free.argtypes=(wintypes.LPVOID,)
    free.restype=wintypes.LPVOID

    descriptor=wintypes.LPVOID()
    if not convert(f"D:P(A;;FA;;;{sid()})",1,ctypes.byref(descriptor),None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        # DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION
        if not set_security(str(path),0x80000004,descriptor):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        free(descriptor)

def atomic(path,data):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(dir=path.parent,prefix=path.name+".",suffix=".tmp")
    try:
        with os.fdopen(fd,"w",encoding="utf8") as stream:
            restrict(name)  # no credential bytes written until ACL succeeds
            json.dump(data,stream,ensure_ascii=False,indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        # Windows scanners and readers can hold a short-lived lock. Retain the
        # protected temporary file and the original until one atomic replace succeeds.
        for delay in (0.05,0.1,0.2,0.4):
            try:
                os.replace(name,path)
                break
            except PermissionError as exc:
                if getattr(exc,"winerror",None) not in (5,32,33):
                    raise
                time.sleep(delay)
        else:
            os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)

@contextmanager
def locked(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    file=path.with_suffix(path.suffix+".lock")
    with file.open("a+b") as stream:
        if os.name=="nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(),msvcrt.LK_LOCK,1)
        else:
            import fcntl
            fcntl.flock(stream,fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name=="nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(stream,fcntl.LOCK_UN)

def clean(data,mode):
    group=data.get(mode) or {}
    if not isinstance(group,dict):
        raise ValueError("认证分组格式错误")
    result={}
    for key in GROUPS[mode]:
        val=group.get(key,"")
        if not isinstance(val,(str,int)) or isinstance(val,bool) or len(str(val))>2048:
            raise ValueError("认证字段格式错误")
        val=str(val).strip()
        if any(c in val for c in "\r\n\0"):
            raise ValueError("认证字段含非法字符")
        result[key]=(int(val) if val.isascii() and val.isdecimal() else 0) if key=="uid" else val
    return result

def usable(data,mode):
    if mode not in GROUPS:
        return False
    g=clean(data,mode)
    if mode=="bilibili":
        return all(g.values()) and g["app_id"].isascii() and g["app_id"].isdigit() and int(g["app_id"])>0
    return bool(g["room_id"].isascii() and g["room_id"].isdigit() and int(g["room_id"])>0 and
                g["sessdata"] and not any(c in g["sessdata"] for c in "; \t="))

def _read(path):
    if not path.exists():
        return None
    if path.is_symlink() or path.stat().st_size>65536:
        raise ValueError("认证文件不安全")
    d=json.loads(path.read_text("utf-8-sig"))
    if (not isinstance(d,dict) or d.get("schema_version")!=1 or d.get("updated_by") not in WRITERS
        or type(d.get("updated_at_ms")) is not int or not usable(d,d.get("preferred_adapter"))):
        raise ValueError("共享认证档案无效")
    return {k:d[k] for k in ("schema_version","updated_at_ms","updated_by","preferred_adapter")} | {m:clean(d,m) for m in GROUPS}

def read():
    path=location()
    if not path.is_file():
        return None
    with locked(path):
        return _read(path)

def publish(config,writer,initial=False):
    mode=config.get("adapter")
    if writer not in WRITERS or not usable(config,mode):
        return None
    path=location()
    with locked(path):
        prev=_read(path)
        if initial and prev:
            return prev
        data={m:clean(config if not prev or m==mode else prev,m) for m in GROUPS}
        data.update(schema_version=1,preferred_adapter=mode,updated_by=writer,
                    updated_at_ms=max(time.time_ns()//1000000,(prev or {}).get("updated_at_ms",0)+1))
        atomic(path,data)
        return data

def confirmed_qr(config, writer, room, result):
    """An explicit room number makes a newly confirmed QR login immediately reusable."""
    if not room or result.get("status")!="confirmed":
        return None
    group=clean({"bilibili_web":result},"bilibili_web")
    group["room_id"]=str(room)
    return publish(config | {"adapter":"bilibili_web","bilibili_web":group},writer)

def migrate(path):
    path=Path(path)
    if path.name.lower()!="config.json" or not path.is_file() or path.is_symlink() or path.stat().st_size>1024*1024:
        raise ValueError("找不到旧版排队机 config.json")
    data=json.loads(path.read_text("utf-8-sig"))
    if not isinstance(data,dict):
        raise ValueError("旧版配置无效")
    if not usable(data,data.get("adapter")):
        data["adapter"]=next((m for m in GROUPS if usable(data,m)),None)
    return publish(data,"live-queue",initial=True)

def apply(config,data,force=False):
    if not data:
        return False
    stamp=data["updated_at_ms"]
    if not force and stamp<=config.get("auth_updated_at_ms",0):
        return False
    for m in GROUPS:
        config[m]=clean(data,m)
    if force or config.get("adapter")!="mock" or config.get("_needs_setup"):
        config["adapter"]=data["preferred_adapter"]
        config["_needs_setup"]=False
    config["auth_updated_at_ms"]=stamp
    return True

def startup(config,writer,legacy=None):
    """Prefer timestamp of last credential edit. File mtime is only for pre-v1 clients."""
    data=read()
    if not data and legacy and Path(legacy).is_file() and not usable(config,config.get("adapter")):
        data=migrate(legacy)
    if usable(config,config.get("adapter")):
        path=Path(config.get("_config_path","config.json"))
        stamp=config.get("auth_updated_at_ms") or (path.stat().st_mtime_ns//1000000 if path.is_file() else 0)
        if not data or stamp>data["updated_at_ms"]:
            data=publish(config,writer,initial=not data)
    return apply(config,data)
