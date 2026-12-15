import re
from urllib.parse import urlsplit, parse_qs

def song_key(raw):
    """Only parse links. Never fetch a URL supplied by a viewer."""
    s = raw.strip()
    if not 1 <= len(s) <= 256 or any(ord(c)<32 for c in s):
        raise ValueError("点歌内容无效")
    if "://" in s:
        url = urlsplit(s)
        if url.scheme not in ("https","http") or url.hostname not in ("music.163.com","y.music.163.com","m.music.163.com"):
            raise ValueError("请使用网易云歌曲链接")
        p = urlsplit(url.fragment) if url.fragment.startswith("/") else url
        m = re.fullmatch(r"/(?:m/)?song(?:/([0-9]+))?/?",p.path)
        if not m:
            raise ValueError("请使用歌曲详情链接或数字 ID")
        s = m[1] or parse_qs(p.query).get("id",[""])[0]
        if not s.isdecimal():
            raise ValueError("缺少歌曲 ID")
    if s.isdecimal():
        if not re.fullmatch(r"[1-9][0-9]{0,14}",s):
            raise ValueError("歌曲 ID 无效")
        return int(s)
    return re.sub(r"\s+-\s+"," ",s)

def parse(text):
    s = text.rstrip(" \t\u3000")
    if s in ("取消点歌","切歌","暂停点歌","恢复点歌"):
        return s, None
    m = re.fullmatch(r"(点歌|删歌)[ \t\u3000]+(\S[^\r\n]*)",s)
    if m:
        if m[1]=="点歌":
            return "点歌", song_key(m[2])
        if re.fullmatch("[1-9][0-9]{0,3}",m[2]):
            return "删歌", int(m[2])
    return None, None
