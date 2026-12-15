"""SQLite is authoritative. Mutations are synchronous transactions on the application loop."""
from __future__ import annotations
import json
import sqlite3
import time
from pathlib import Path
from dataclasses import asdict
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from adapters.base import yuan_to_milli
from adapters.commands import parse
from player.base import Track

class Rules(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)
    accepting: bool = True
    moderators: bool = False
    gate: Literal["all","fans","guard"] = "all"
    medal: int = Field(1,ge=1,le=200)
    guard: int = Field(3,ge=1,le=3)
    capacity: int = Field(50,ge=1,le=500)
    per_user: int = Field(2,ge=1,le=100)
    cooldown: int = Field(60,ge=0,le=86400)
    exempt_guard: bool = True
    exempt_mod: bool = True
    max_seconds: int = Field(420,ge=1,le=86400)
    recent_minutes: int = Field(10,ge=0,le=10080)
    priority_yuan: float = Field(10,ge=0,le=1000000)
    priority_names: str = Field("",max_length=512)
    gift_match: Literal["any","all"] = "any"
    blind_output: bool = False
    voucher_minutes: int = Field(10,ge=1,le=1440)
    skip_yuan: float = Field(0,ge=0,le=1000000)
    skip_names: str = Field("",max_length=512)
    protect: bool = True
    theme: Literal["glass","star","gold","cyber"] = "glass"
    font: int = Field(18,ge=12,le=42)
    rows: int = Field(5,ge=1,le=15)
    radius: int = Field(20,ge=0,le=45)

class Core:
    def __init__(self,path,clock=time.time):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text("utf8"))
        self.clock = clock
        self.rules = Rules(**self.get("rules",{}))

    def get(self,key,default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key=?",(key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self,key,value):
        self.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)",(key,json.dumps(value,ensure_ascii=False)))

    def configure(self,patch):
        r = Rules(**(self.rules.model_dump() | patch))
        for val in (r.priority_yuan,r.skip_yuan):
            yuan_to_milli(val)
        with self.db:
            self.set("rules",r.model_dump())
        self.rules = r

    def block(self,kind,value,remove=False):
        if kind not in ("song","artist","keyword","uid") or not 0<len(value.strip())<=256:
            raise ValueError("黑名单类型或内容无效")
        with self.db:
            self.db.execute("DELETE FROM blacklist WHERE kind=? AND value=?" if remove else
                            "INSERT OR IGNORE INTO blacklist VALUES(?,?)",(kind,value.strip()))

    def blocks(self):
        return [dict(row) for row in self.db.execute("SELECT * FROM blacklist ORDER BY kind,value")]

    def rows(self,what="waiting"):
        sql = ("SELECT * FROM history ORDER BY seq DESC LIMIT 100" if what=="history" else
               "SELECT * FROM queue_items WHERE status=? ORDER BY pos,id")
        rows = self.db.execute(sql,() if what=="history" else (what,))
        return [dict(r) | {"song":json.loads(r["song"])} for r in rows]

    @property
    def active(self):
        return next(iter(self.rows("playing")),None)

    def move(self,action,rid=0):
        q = self.rows()
        with self.db:
            if action=="clear":
                self.db.execute("DELETE FROM queue_items WHERE status='waiting'")
                return
            ids = [x["id"] for x in q]
            if rid not in ids:
                raise ValueError("待播条目已变化")
            i = ids.index(rid)
            if action=="remove":
                self.db.execute("DELETE FROM queue_items WHERE id=?",(rid,))
                return
            j = {"up":max(i-1,0),"down":min(i+1,len(q)-1),"top":0}[action]
            ids.insert(j,ids.pop(i))
            self.order(ids)

    def order(self,ids):
        self.db.executemany("UPDATE queue_items SET pos=? WHERE id=?",enumerate(ids))

    def start(self,rid):
        with self.db:
            if not self.db.execute("UPDATE queue_items SET status='playing' WHERE id=? AND status='waiting'",(rid,)).rowcount:
                raise ValueError("请求已撤销")

    def finish(self):
        with self.db:
            self.db.execute("INSERT INTO history(id,uid,nickname,song_id,song,priority,ended) SELECT id,uid,nickname,song_id,song,priority,? FROM queue_items WHERE status='playing'",(self.clock(),))
            self.db.execute("DELETE FROM queue_items WHERE status='playing'")

    def check(self,e,manual=False):
        if manual:
            return
        r = self.rules
        if not r.accepting:
            raise ValueError("已暂停接歌")
        if r.gate=="fans" and not e.guard_level and e.fans_medal_level<r.medal:
            raise ValueError("粉丝牌等级不足")
        if r.gate=="guard" and not 0<e.guard_level<=r.guard:
            raise ValueError("大航海等级不足")
        if self.db.execute("SELECT count(*) FROM queue_items WHERE uid=?",(e.uid,)).fetchone()[0]>=r.per_user:
            raise ValueError("已达个人上限")
        if not ((r.exempt_guard and e.guard_level) or (r.exempt_mod and e.is_moderator)):
            if self.clock()-self.get("last:"+e.uid,-1e20)<r.cooldown:
                raise ValueError("点歌冷却中")

    def enqueue(self,e,t:Track,current=None,manual=False):
        with self.db:
            self.check(e,manual)
            if t.reason:
                raise ValueError(t.reason)
            if not 0<t.duration<=self.rules.max_seconds*1000:
                raise ValueError("时长超限或未知")
            for b in self.blocks():
                k,v=b["kind"],b["value"]
                if ((k=="uid" and e.uid==v) or (k=="song" and str(t.id)==v)
                    or (k=="artist" and v.casefold() in t.artist.casefold())
                    or (k=="keyword" and v.casefold() in t.name.casefold())):
                    raise ValueError("命中黑名单")
            if t.id==current or self.db.execute("SELECT 1 FROM queue_items WHERE song_id=?",(t.id,)).fetchone():
                raise ValueError("歌曲已排队或正在播放")
            now = self.clock()
            if not manual and self.db.execute("SELECT 1 FROM history WHERE song_id=? AND ended>?",(t.id,now-60*self.rules.recent_minutes)).fetchone():
                raise ValueError("近期已播放")
            q = self.rows()
            if len(q)>=self.rules.capacity:
                raise ValueError("队列已满")
            self.db.execute("DELETE FROM vouchers WHERE expires<=?",(now,))
            priority = self.db.execute("DELETE FROM vouchers WHERE uid=?",(e.uid,)).rowcount
            rid = self.db.execute("INSERT INTO queue_items(uid,nickname,song_id,song,priority,pos,created) VALUES(?,?,?,?,?,?,?)",
                          (e.uid,e.nickname,t.id,json.dumps(asdict(t),ensure_ascii=False),priority,len(q),now)).lastrowid
            if priority:
                self.promote(rid)
            self.set("last:"+e.uid,now)
            return rid

    def promote(self,rid):
        q = [x for x in self.rows() if x["id"]!=rid]
        ids = [x["id"] for x in q]
        ids.insert(max([i+1 for i,x in enumerate(q) if x["priority"]]+[0]),rid)
        self.db.execute("UPDATE queue_items SET priority=1 WHERE id=?",(rid,))
        self.order(ids)

    def gift(self,e):
        r = self.rules
        amount = e.blind_output_milli if r.blind_output and e.blind_output_milli is not None else e.amount_milli
        def match(names,price):
            allowed={s.strip() for s in names.replace("，",",").replace("\n",",").split(",") if s.strip()}
            tests=[]
            if allowed:
                tests.append(bool(allowed & {e.gift_name,e.blind_gift_name}))
            if price:
                tests.append(amount>=yuan_to_milli(price))
            return bool(tests) and (all(tests) if r.gift_match=="all" else any(tests))
        if not e.paid:
            return "忽略"
        if match(r.skip_names,r.skip_yuan):
            if r.protect and (self.active or {}).get("priority") and not match(r.priority_names,r.priority_yuan):
                return "已保护插队歌曲"
            return "切歌"
        if match(r.priority_names,r.priority_yuan):
            with self.db:
                row=next((x for x in self.rows() if x["uid"]==e.uid and not x["priority"]),None)
                if row:
                    self.promote(row["id"])
                    return "已插队"
                self.db.execute("INSERT OR REPLACE INTO vouchers VALUES(?,?)",(e.uid,self.clock()+60*r.voucher_minutes))
            return "已发放插队券"
        return "未达门槛"

    async def dispatch(self,e,player,manual=False):
        if self.db.execute("SELECT 1 FROM blacklist WHERE kind='uid' AND value=?",(e.uid,)).fetchone():
            raise ValueError("观众已被屏蔽")
        with self.db:
            self.db.execute("DELETE FROM events WHERE created<?",(self.clock()-86400,))
            if not self.db.execute("INSERT OR IGNORE INTO events VALUES(?,?,?)",(e.source,e.event_id,self.clock())).rowcount:
                return "重复事件"
        if e.kind!="danmaku":
            result=self.gift(e)
            if result=="切歌":
                await player.next_track()
            return result
        op,arg=parse(e.text)
        if op=="取消点歌":
            rid=max((x["id"] for x in self.rows() if x["uid"]==e.uid),default=None)
            if rid:
                self.move("remove",rid)
                return "已撤回"
            return "没有待播歌曲"
        if op=="点歌":
            self.check(e,manual)
            if isinstance(arg,str):
                songs=await player.search_songs(arg)
                if not songs:
                    raise ValueError("未找到歌曲")
                arg=next((x.id for x in songs if not x.reason),songs[0].id)
            song=await player.get_song_detail(arg)
            state=await player.get_state()
            self.enqueue(e,song,state.current,manual)
            return "已加入队列"
        if op and self.rules.moderators and e.is_moderator:
            if op=="切歌":
                await player.next_track()
            elif op=="删歌":
                q=self.rows()
                if arg>len(q):
                    raise ValueError("序号超出队列")
                self.move("remove",q[arg-1]["id"])
            else:
                self.configure({"accepting":op=="恢复点歌"})
            return op
        return "忽略"
