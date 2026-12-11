from datetime import timedelta

from utils.local_time import now_utc_naive

MIN_TERM_LEN = 2
COMMITMENT_TTL_HOURS = 168
COMPLETION_MARKERS = ('了', '过', '已经', '已发', '已投递', '已送达', '已整理', '好了', '弄完', '做完', '搞定', '完成', '记好了', '查好了', '看好了', '发过', '给过', '刚才', '刚刚')
NEGATION_MARKERS = ('不', '别', '没', '没有', '尚未')
ONGOING_MARKERS = ('还在弄', '仍在', '正在', '还在整')
RECEIPT_MARKERS = ('收到', '拿到了', '看到了', '谢谢', '好的', '已读', '用上了', '看了')
PROMISE_VERBS = ('发', '给你', '帮你', '整理', '查', '写', '找', '标', '传', '准备', '弄', '安排')
SELF_MARKERS = ('我', '帮你', '给你', '发你', '发给你', '传你')
STOP_TOKENS = ('我们', '你们', '我', '你', '他', '她', '它', '帮你', '给你', '这个', '那个', '一下', '的', '了', '过', '已', '刚', '刚才', '好了', '就', '都', '也', '还', '在', '和', '把', '是', '吧', '呢')
GENERIC_BIGRAMS = frozenset(('我帮', '帮你', '你的', '我的', '这个', '那个', '就是', '还是', '已经', '刚才', '不过', '然后', '因为', '所以', '如果', '一下'))
SENTENCE_DELIMS = '。！？!?；;\n，,'
def _is_cjk(ch):
    return 0x4E00 <= ord(ch) <= 0x9FFF
def split_sentences(text):
    out, buf = [], []
    for ch in text:
        if ch in SENTENCE_DELIMS:
            if buf:
                out.append(''.join(buf).strip())
                buf = []
        else:
            buf.append(ch)
    if buf:
        out.append(''.join(buf).strip())
    return [s for s in out if s]
def core_terms(text):
    s = text
    for tok in STOP_TOKENS:
        s = s.replace(tok, ' ')
    terms, run = [], []
    for ch in s + ' ':
        if _is_cjk(ch):
            run.append(ch)
            continue
        joined = ''.join(run)
        if len(joined) == 2:
            terms.append(joined)
        elif len(joined) > 2:
            for i in range(len(joined) - 1):
                terms.append(joined[i:i + 2])
        run = []
    out = []
    for t in terms:
        if len(t) < MIN_TERM_LEN or t in GENERIC_BIGRAMS or t in out:
            continue
        out.append(t)
    return out
def _any_in(text, markers):
    return any(m in text for m in markers)
def _is_question(text):
    t = text.strip()
    return t.endswith('?') or t.endswith('？')
def should_extract(text):
    if not text or not text.strip():
        return False
    if _is_question(text):
        return False
    if not _any_in(text, SELF_MARKERS):
        return False
    for s in split_sentences(text) or [text]:
        if _any_in(s, COMPLETION_MARKERS) or _any_in(s, NEGATION_MARKERS) or _any_in(s, ONGOING_MARKERS):
            return False
    if not _any_in(text, PROMISE_VERBS):
        return False
    return bool(core_terms(text))
def references_commitment(detail, reply):
    terms = core_terms(detail)
    if not terms:
        return False
    for s in split_sentences(reply) or [reply]:
        for t in terms:
            if t in s:
                return True
    return False
def is_receipt(text):
    for s in split_sentences(text) or [text]:
        if _any_in(s, NEGATION_MARKERS):
            continue
        if _any_in(s, RECEIPT_MARKERS):
            return True
    return False
def should_close(detail, reply, delivered_payload=None, acted_on=False):
    if acted_on and delivered_payload is not None:
        return True
    if not references_commitment(detail, reply):
        return False
    if delivered_payload is not None and references_commitment(detail, delivered_payload):
        return True
    return is_receipt(reply)
def expires_at(now=None):
    base = now if now is not None else now_utc_naive()
    return base + timedelta(hours=COMMITMENT_TTL_HOURS)
