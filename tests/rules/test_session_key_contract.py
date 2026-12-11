"""会话键的通道判据是主动投递/提醒/微信发送的共同边界。"""

from utils.session_key import build, is_wechat_key, owner_of, parse, peer_of


def test_wechat_suffix_is_preserved():
    key = "2:o9cq80-_yMyfY247BTeFL5JvNgoI@im.wechat"
    parsed = parse(key)

    assert parsed.owner == 2
    assert parsed.peer == "o9cq80-_yMyfY247BTeFL5JvNgoI@im.wechat"
    assert parsed.is_wechat is True
    assert owner_of(key) == 2
    assert peer_of(key) == parsed.peer


def test_web_key_is_not_wechat_even_when_owner_is_numeric():
    assert is_wechat_key("2:web:8f3a1c2d") is False
    assert is_wechat_key("2:2:web:8f3a1c2d") is False


def test_legacy_bare_peer_remains_wechat():
    assert is_wechat_key("o9cq80-_yMyfY247BTeFL5JvNgoI@im.wechat") is True


def test_build_round_trips_owner_and_peer():
    key = build(30, "wxid@im.wechat")
    assert key == "30:wxid@im.wechat"
    assert owner_of(key) == 30
    assert peer_of(key) == "wxid@im.wechat"
