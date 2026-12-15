from dataclasses import dataclass
from typing import Protocol

@dataclass(frozen=True)
class Track:
    id: int
    name: str
    artist: str
    duration: int  # ms
    cover: str = ""
    reason: str = ""
    vip: bool = False

@dataclass(frozen=True)
class SearchResult:
    songs: list[Track]

@dataclass(frozen=True)
class PlayerState:
    track: Track | None
    progress: int
    playing: bool
    playlist: list[int]
    mode: str = "playCycle"
    entries: tuple[str,...] = ()
    @property
    def current(self):
        return self.track.id if self.track else None

class PlayerAdapter(Protocol):
    async def probe(self) -> bool: ...
    async def get_state(self) -> PlayerState: ...
    async def search_songs(self, query: str) -> list[Track]: ...
    async def get_song_detail(self, song_id: int) -> Track: ...
    async def insert_next(self, track: Track, before: PlayerState) -> str: ...
    async def play_song(self, song_id: int) -> None: ...
    async def remove_from_playlist(self, song_id: int, token: str, before: PlayerState) -> None: ...
    async def next_track(self) -> None: ...
    async def toggle_play_pause(self) -> None: ...
    async def seek(self, song_id: int, position_ms: int) -> bool:
        """Seek only if the same track is still current and the position is in range."""
        ...
