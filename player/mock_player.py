import hashlib
import time
import uuid
from player.base import Track, PlayerState

class MockPlayer:
    def __init__(self, ids=(101,102,103), clock=time.monotonic):
        self.clock = clock
        self.last = clock()
        self.ids = list(ids)
        self.keys = {i:str(i) for i in ids}
        self.songs = {i:Track(i,n,"演示歌单",180000) for i,n in zip(ids,("晨间电台","沿海公路","晚风"))}
        self.current = self.ids[0]
        self.elapsed = 0
        self.playing = True
        self.removed = []

    async def probe(self):
        return True

    async def search_songs(self, query):
        i = 1000 + int(hashlib.sha256(query.encode()).hexdigest()[:10],16)
        return [self.songs.setdefault(i,Track(i,query,"离线演示",180000))]

    async def get_song_detail(self, song_id):
        return self.songs.setdefault(song_id,Track(song_id,f"歌曲 {song_id}","离线演示",180000))

    async def get_state(self):
        now = self.clock()
        if self.playing:
            self.elapsed += max(0, now-self.last)*1000
        self.last = now
        while self.elapsed >= (await self.get_song_detail(self.current)).duration:
            self.elapsed -= self.songs[self.current].duration
            self.current = self.ids[(self.ids.index(self.current)+1)%len(self.ids)]
        return PlayerState(await self.get_song_detail(self.current),int(self.elapsed),self.playing,self.ids.copy(),entries=tuple(self.keys[i] for i in self.ids))

    async def insert_next(self, track, before):
        if track.id in self.ids or self.current!=before.current or self.ids!=before.playlist:
            raise ValueError("列表已变化")
        self.ids.insert(self.ids.index(self.current)+1,track.id)
        self.songs[track.id] = track
        self.keys[track.id] = uuid.uuid4().hex
        return self.keys[track.id]

    async def play_song(self, song_id):
        if song_id not in self.ids:
            raise ValueError("曲目已不在列表")
        self.current,self.elapsed,self.last,self.playing = song_id,0,self.clock(),True

    async def remove_from_playlist(self,song_id,token,before):
        if self.keys.get(song_id)!=token or self.current==song_id or self.ids!=before.playlist:
            raise ValueError("无法确认临时条目")
        self.removed.append(song_id)
        self.ids.remove(song_id)
        del self.keys[song_id]

    async def next_track(self):
        await self.play_song(self.ids[(self.ids.index(self.current)+1)%len(self.ids)])

    async def seek(self, song_id, position_ms):
        state = await self.get_state()
        if state.current != song_id or not 0 <= position_ms < state.track.duration:
            return False
        self.elapsed = position_ms
        return True

    async def play_last_seconds(self, seconds=5):
        state = await self.get_state()
        self.elapsed = max(0, state.track.duration - seconds * 1000)
        self.playing = True

    async def toggle_play_pause(self):
        await self.get_state()
        self.playing = not self.playing
