"""Playback is observed, not inferred from duration. Only marked insertions are removable."""
from player.base import Track

class PlaybackScheduler:
    def __init__(self,core,player,key="live"):
        self.core,self.player,self.key=core,player,"playback:"+key
        journal=core.get(self.key,{})
        self.stage=journal.get("stage")
        self.resume=journal.get("resume")
        self.owned=journal.get("owned",{})
        self.base=journal.get("base",[])
        self.previous=None

    def save(self):
        with self.core.db:
            self.core.set(self.key,dict(stage=self.stage,resume=self.resume,owned=self.owned,base=self.base))

    def same_base(self,s):
        return [i for i in s.playlist if str(i) not in self.owned]==self.base

    async def remove(self,s,sid):
        token=self.owned.get(str(sid))
        if not token or s.current==sid:
            return s
        if (sid not in self.base and s.playlist.count(sid)==1 and s.entries and
            s.entries[s.playlist.index(sid)]==token and self.same_base(s)):
            await self.player.remove_from_playlist(sid,token,s)
            s=await self.player.get_state()
        self.owned.pop(str(sid),None)
        self.save()
        return s

    async def unstage(self):
        if self.stage:
            s=await self.player.get_state()
            if s.current!=self.stage["song"]:
                await self.remove(s,self.stage["song"])
                self.stage=None
                self.save()

    async def tick(self):
        s=await self.player.get_state()
        c=self.core
        if not s.current or s.mode not in ("playCycle","playOrder"):
            if c.rows() or self.stage or c.active:
                raise ValueError("请在网易云播放普通循环或顺序歌单")
            return s
        if not s.playlist or s.current not in s.playlist or len(set(s.playlist))!=len(s.playlist):
            raise ValueError("等待当前歌单稳定")
        active=c.active
        if (self.stage or active) and self.base and not self.same_base(s):
            # A replaced playlist invalidates the old cursor. Never delete from the new list.
            self.owned.clear()
            self.stage=self.resume=None
            if active and active["song_id"]!=s.current:
                c.finish()
                active=None
            self.base=s.playlist.copy()
            self.save()
            self.previous=None

        # Recover a marked entry if the process stopped between CDP and SQLite confirmation.
        for sid,token in zip(s.playlist,s.entries):
            if token.startswith("直播点歌·") and sid not in self.base and self.base and str(sid) not in self.owned:
                if [i for i in s.playlist if i!=sid and str(i) not in self.owned]==self.base:
                    self.owned[str(sid)]=token
        finished=bool(active and active["song_id"]!=s.current)
        if finished:
            # If the requested title already was the playlist's next entry, consume
            # that position once instead of immediately starting it a second time.
            if self.resume==active["song_id"] and self.resume in self.base:
                self.resume=self.base[(self.base.index(self.resume)+1)%len(self.base)]
                self.save()
            c.finish()
            active=None
        for sid in list(map(int,self.owned)):
            if sid!=s.current and (not self.stage or self.stage["song"]!=sid):
                s=await self.remove(s,sid)
        q=c.rows()
        head=q[0] if q else None
        if self.stage and self.stage["song"]==s.current:
            if not active and any(x["id"]==self.stage["rid"] for x in q):
                c.start(self.stage["rid"])
                active=c.active
            self.stage=None
            self.save()
            q=c.rows()
            head=q[0] if q else None
        if self.stage and (not head or head["id"]!=self.stage["rid"]):
            s=await self.remove(s,self.stage["song"])
            self.stage=None
            self.save()
        if self.stage and s.current!=self.stage["anchor"]:
            # The entry was already part of the original playlist, or native advance won the race.
            if self.stage["song"] in s.playlist:
                await self.player.play_song(self.stage["song"])
                return s
            self.stage=None
            self.save()

        if not active and not self.stage and not head:
            if finished and self.resume and self.resume in s.playlist and s.current!=self.resume:
                await self.player.play_song(self.resume)
                s=await self.player.get_state()
            if self.base or self.resume:
                self.resume=None
                self.base=[]
                self.save()
        elif head and not self.stage:
            late=bool(self.previous and self.previous.current!=s.current and not active
                      and self.previous.playlist==s.playlist)
            if not active and not finished:
                self.base=s.playlist.copy()
                self.resume=s.current if late else self.base[(self.base.index(s.current)+1)%len(self.base)]
                self.save()
            sid=head["song_id"]
            if sid==s.current:
                c.start(head["id"])
            else:
                if sid not in s.playlist:
                    try:
                        token=await self.player.insert_next(Track(**head["song"]),s)
                    except ValueError:
                        now=await self.player.get_state()
                        if now.current==s.current:
                            raise
                        self.resume=now.current
                        self.previous=s
                        self.save()
                        return now
                    self.owned[str(sid)]=token
                self.stage={"rid":head["id"],"song":sid,"anchor":s.current}
                self.save()
                if late or finished:
                    await self.player.play_song(sid)
        self.previous=s
        return s
