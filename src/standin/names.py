"""开头叫错人：在这个会话里，回复一开头喊的是白名单里另一个联系人。

管：认出来，返回喊错的那个名字。不管：认出来以后怎么办（gate 按拒绝码处理）。
只在认得准时才算：知道对方叫什么；那个名字在聊天里谁都没提过；后面是在跟这个人说话。认不准就放行。
"""

import re, unicodedata

_HELLO = r"(?:你好|您好|早上好|上午好|下午好|晚上好|早|嗨|哈喽|hi|hello|hey|dear|good (?:morning|afternoon|evening))"
_TO_YOU = re.compile(r"[你您]|\byour?\b", re.I)
_ABOUT = re.compile(r"[她他]|找|问|联系|谁|哪位|\b(?:she|her|him|who|contact|ask)\b", re.I)

def called(text, peer, others, heard):
    """text 开头喊的是 others 里的谁；没有或说不准返回 None。peer 是对方的名字们，heard 是聊天里出现过的话。"""
    mine = [a for n in peer for a in _aliases(n)]
    if not mine:
        return None
    t, said = _norm(text), "\n".join(_norm(h) for h in heard)
    if re.search(r"谁|哪位|\bwho\b", said):  # 「合同找谁？」「阿红，你直接联系就行」：是在回答，不是在喊人
        return None
    for name in others:
        for a in _aliases(name):
            if any(a in m or m in a for m in mine) or a in said:
                continue
            w = re.escape(a)
            if re.match(r"%s[\s,]*%s(?![a-z])\s*(?:[,:!。\n]|$)|%s[\s,]*%s(?![a-z])" % (_HELLO, w, w, _HELLO), t):
                return name
            m = re.match(w + r"\s*[,:!]([^。!?\n]*)", t)
            if m and _TO_YOU.search(m.group(1)) and not _ABOUT.search(m.group(1)):
                return name
    return None

def _norm(s):
    return unicodedata.normalize("NFKC", str(s or "")).strip().lower()

def _aliases(name):
    """全名；三个字的中文名再加后两个字，英文名再加第一个词。一个字的不算。"""
    n = re.sub(r"\(.*?\)|\[.*?\]", "", _norm(name)).strip()
    out = [n, n[1:]] if re.fullmatch(r"[\u4e00-\u9fff]{3}", n) else [n] + n.split()[:1]
    return [a for a in dict.fromkeys(out) if len(a) >= 2]
