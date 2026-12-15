import pytest
from adapters.base import Event
from jukebox_core import Core
from player.base import Track
from player.mock_player import MockPlayer

@pytest.fixture
def core():
    c=Core(":memory:",clock=lambda:1000)
    yield c
    c.db.close()

def user(uid="a",**kw):
    return Event("danmaku","mock","evt",uid,uid,**kw)
def song(i=9):
    return Track(i,"hello","singer",5000)
def gift(**kw):
    return Event("gift","mock","gift","a","a",paid=True,**kw)

def test_voucher(core):
    core.enqueue(user("b"),song(1))
    assert core.gift(gift(amount_milli=10000))=="已发放插队券"
    with pytest.raises(ValueError): core.enqueue(user(),song(1))
    core.enqueue(user(),song())
    assert core.rows()[0]["priority"] and core.rows()[0]["uid"]=="a"
    assert not list(core.db.execute("SELECT * FROM vouchers"))
    with pytest.raises(ValueError): core.enqueue(user(),song(2))
    core.start(core.rows()[0]["id"])
    core.finish()
    with pytest.raises(ValueError): core.enqueue(user("z"),song())

def test_blind_and_expiry(core):
    core.configure({"blind_output":True,"priority_names":"盒","gift_match":"all"})
    assert core.gift(gift(blind_output_milli=20000,blind_gift_name="盒"))=="已发放插队券"
    core.clock=lambda:1600
    core.enqueue(user(),song())
    assert not core.rows()[0]["priority"]

@pytest.mark.parametrize("kind,v",[("uid","a"),("artist","ING"),("song","9"),("keyword","Hell")])
def test_block(core,kind,v):
    core.block(kind,v)
    with pytest.raises(ValueError): core.enqueue(user(),song())
    core.block(kind,v,True)
    core.enqueue(user(),song())

def test_gate(core):
    core.configure({"gate":"fans","medal":3})
    with pytest.raises(ValueError): core.enqueue(user(fans_medal_level=2),song())
    core.configure({"gate":"guard","guard":2})
    with pytest.raises(ValueError): core.enqueue(user(guard_level=3),song())
    for t in (Track(9,"x","a",430000),Track(9,"x","a",12000,reason="仅可试听")):
        with pytest.raises(ValueError): core.enqueue(user(guard_level=2),t)
    core.enqueue(user(guard_level=2),song())
    core.enqueue(user(guard_level=2),song(8))
    with pytest.raises(ValueError): core.enqueue(user(guard_level=2),song(7))

@pytest.mark.asyncio
async def test_commands(core):
    p=MockPlayer()
    for idx,txt in enumerate(["点歌 123","取消点歌","暂停点歌"]):
        e=Event("danmaku","mock",str(idx),"a","A",text=txt,is_moderator=True)
        await core.dispatch(e,p)
        assert await core.dispatch(e,p)=="重复事件"
    assert not core.rows() and core.rules.accepting
    core.configure({"moderators":True})
    await core.dispatch(user(text="暂停点歌",is_moderator=True),p)
    assert not core.rules.accepting
