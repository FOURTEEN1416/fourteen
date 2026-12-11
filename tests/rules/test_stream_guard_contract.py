"""流式只放完整句，已发前缀不回滚，用户原话回声不发出。"""

from utils.stream_guard import IncrementalReplyGuard


def test_only_complete_sentences_are_released():
    guard = IncrementalReplyGuard(user_msg="今天好累", reply_mode="immersive")

    assert guard.feed("抱抱你，") == []
    assert guard.feed("先喝口水。明天") == ["抱抱你，先喝口水。"]
    assert guard.finish() == "明天"
    assert guard.emitted_text == "抱抱你，先喝口水。"


def test_user_echo_is_not_released():
    guard = IncrementalReplyGuard(user_msg="今天好累", reply_mode="immersive")

    assert guard.feed("今天好累。") == []
    assert guard.finish() == ""
