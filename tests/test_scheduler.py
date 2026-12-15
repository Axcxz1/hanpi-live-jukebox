import pytest
from jukebox_core import Core
from scheduler import PlaybackScheduler
from player.mock_player import MockPlayer
from adapters.base import Event

pytestmark=pytest.mark.asyncio

@pytest.fixture
def rig():
    core=Core(":memory:")
    p=MockPlayer()
    yield core,p,PlaybackScheduler(core,p)
    core.db.close()

async def queue(c,p,*ids):
    for i in ids:
        c.enqueue(Event("danmaku","mock",str(i),str(i),"观众"),await p.get_song_detail(i))

async def step(p,s):
    await p.next_track()
    await s.tick()
    await s.tick()

async def test_gift_reorder_cleanup_restart(rig):
    c,p,s=rig
    await queue(c,p,201,202)
    await s.tick()
    assert p.ids==[101,201,102,103]
    c.gift(Event("gift","mock","1","202","b",paid=True,amount_milli=10000))
    await s.tick()
    assert p.ids==[101,202,102,103]
    await step(p,s)
    assert c.active["song_id"]==202 and p.ids==[101,202,201,102,103]
    s=PlaybackScheduler(c,p)
    await step(p,s)
    assert p.current==201 and p.ids==[101,201,102,103]
    await step(p,s)
    assert p.current==102 and p.ids==[101,102,103] and not c.rows() and not c.active
    assert [x["song_id"] for x in c.rows("history")]==[201,202]

@pytest.mark.parametrize("ids",[(103,),(102,),(103,204),(201,103),(103,102)])
async def test_never_delete_original(rig,ids):
    c,p,s=rig
    await queue(c,p,*ids)
    await s.tick()
    for sid in ids:
        await step(p,s)
        assert p.current==sid
    await step(p,s)
    assert p.current==(103 if 102 in ids else 102) and p.ids==[101,102,103]
    assert not set(p.removed).intersection(p.ids)

async def test_clear_and_change(rig):
    c,p,s=rig
    await queue(c,p,210,211)
    await s.tick()
    c.move("top",2)
    await s.tick()
    assert p.ids[1]==211
    c.move("clear")
    await s.tick()
    assert p.ids==[101,102,103]

async def test_replaced_entry(rig):
    c,p,s=rig
    await queue(c,p,220)
    await s.tick()
    p.keys[220]="user"
    c.move("clear")
    await s.tick()
    assert not p.removed and 220 in p.ids

async def test_late_arrival(rig):
    c,p,s=rig
    await s.tick()
    await queue(c,p,221)
    await p.next_track()
    await s.tick()
    await s.tick()
    assert p.current==221
    await step(p,s)
    assert p.current==102 and p.ids==[101,102,103]

async def test_pause_does_not_advance(rig):
    c,p,s=rig
    await queue(c,p,230)
    await p.toggle_play_pause()
    await s.tick()
    assert not p.playing and c.active is None
    await s.unstage()
    assert p.ids==[101,102,103]

async def test_user_replaced_playlist(rig):
    c,p,s=rig
    await queue(c,p,201)
    await s.tick()
    p.ids=[103,102,101]
    p.current=103
    await s.tick()
    assert p.ids==[103,201,102,101] and not p.removed
    await step(p,s)
    await step(p,s)
    assert p.ids==[103,102,101] and p.current==102

async def test_single_original_successor_is_not_replayed(rig):
    c,p,s=rig
    await queue(c,p,102,220)
    await s.tick()
    for sid in [102,220,103]:
        await step(p,s)
        assert p.current==sid
    assert p.removed==[220]
