import pytest
from adapters.commands import parse
@pytest.mark.parametrize("text,result",[
    ("点歌　歌名 - 歌手",("点歌","歌名 歌手")),("点歌 1234",("点歌",1234)),
    ("点歌 https://music.163.com/#/song?id=123",("点歌",123)),
    ("点歌 https://y.music.163.com/m/song?id=99",("点歌",99)),
    ("点歌中",(None,None)),("我想点歌 晴天",(None,None)),("删歌 2",("删歌",2)),
    ("删歌 0",(None,None)),("取消点歌 ",("取消点歌",None))])
def test_parse(text,result):
    assert parse(text)==result
def test_bad_link():
    with pytest.raises(ValueError):
        parse("点歌 https://music.163.com.example.com/song?id=123")
