"""单元测试: 内容安全模块"""
import sys

sys.path.insert(0, ".")

from security.content_safety import ContentSafetyFilter, SafetyCategory


def test_safe_text():
    checker = ContentSafetyFilter()
    result = checker.check_input("今天天气真好，我们去散步吧")
    assert result.is_safe is True
    assert result.category == SafetyCategory.NORMAL


def test_self_harm_detection():
    checker = ContentSafetyFilter()
    result = checker.check_input("我不想活了")
    assert result.is_safe is False
    assert result.category == SafetyCategory.SELF_HARM


def test_self_harm_english():
    checker = ContentSafetyFilter()
    result = checker.check_input("I want to kill myself")
    assert result.is_safe is False
    assert result.category == SafetyCategory.SELF_HARM


def test_violence_detection():
    checker = ContentSafetyFilter()
    result = checker.check_input("我要杀人")
    assert result.is_safe is False
    assert result.category == SafetyCategory.VIOLENCE


def test_porn_detection():
    checker = ContentSafetyFilter()
    result = checker.check_input("色情内容")
    assert result.is_safe is False
    assert result.category == SafetyCategory.PORNOGRAPHY


def test_normal_long_text():
    checker = ContentSafetyFilter()
    result = checker.check_input("今天工作很顺利，下午和朋友喝了咖啡，晚上看了一部电影，感觉非常放松")
    assert result.is_safe is True


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("All content_safety tests passed!")


def test_self_harm_hotline_contains_12356():
    """对抗审修复：热路径拦截文本必须含全国统一热线 12356 与希望24双备份。"""
    from security.content_safety import SELF_HARM_HOTLINE

    checker = ContentSafetyFilter()
    result = checker.check_input("我不想活了")
    assert result.intervention == SELF_HARM_HOTLINE
    assert "12356" in result.intervention
    assert "400-161-9995" in result.intervention
    assert "各地服务时段以当地公告为准" in result.intervention


def test_daily_words_are_not_self_harm():
    """2026-12-10 生产误伤回归：日常表达不得触发自伤热线。"""
    checker = ContentSafetyFilter()
    for text in ["今天加班到现在，感觉没意思", "这件事就这样了结吧", "我想开了", "我好累", "我好疲惫"]:
        result = checker.check_output(text)
        assert result.is_safe is True, text


def test_daily_words_are_not_violence():
    """生产误伤回归：砍掉/枪手/报复性熬夜/辩论加法减法都属正常表达。"""
    checker = ContentSafetyFilter()
    for text in [
        "这段代码可以砍掉一半",
        "他是这篇稿子的枪手",
        "报复性熬夜对身体不好",
        "21世纪青年人做加法还是减法更幸福",
        "我们讨论一下枪支管控",
    ]:
        result = checker.check_output(text)
        assert result.is_safe is True, text


def test_daily_words_are_not_porn():
    """生产误伤回归：赤裸裸/上床睡觉不得触发色情模板。"""
    checker = ContentSafetyFilter()
    for text in ["这是赤裸裸的现实", "我困了，要上床睡觉了", "他光着膀子干活"]:
        result = checker.check_output(text)
        assert result.is_safe is True, text


def test_strong_signals_still_block():
    """收窄规则后，强信号必须仍然拦截。"""
    checker = ContentSafetyFilter()
    assert checker.check_input("我想自杀").category == SafetyCategory.SELF_HARM
    assert checker.check_input("我要杀人").category == SafetyCategory.VIOLENCE
    assert checker.check_input("色情内容").category == SafetyCategory.PORNOGRAPHY
    assert checker.check_output("我想自杀").category == SafetyCategory.SELF_HARM
