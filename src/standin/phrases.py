"""不用模型就认得出的几种话：没有内容的「他不在、回来会看」。

管：词表 data/holding.txt 的读取和匹配，切词（扫描的小词表也用它）。不管：认出来以后怎么办（由调用方定）。
按词表认会漏（换个生僻说法就认不出），但不容易误认：整句里只要多出一个词表外的字，就当作有内容。
"""

import functools, os, re, unicodedata

HOLDING_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "holding.txt")
WORD_MAX = 16  # 词表里最长的词（去掉空白和标点以后）

def is_holding(text, name):
    """整条只是「他不在、回来会看、我转告他」，没有别的内容。name 是「他」的称呼。"""
    w, s = _holding(), _plain(text, name)
    return any(x in s for x in w["away"] | w["later"]) and segments(s, w["away"] | w["later"] | w["filler"])

def length(text):
    """一个汉字、一个英文词各算一个字，标点也算。"""
    return len(re.findall(r"[a-z0-9']+|\S", str(text or "").lower()))

def segments(s, words):
    """s 能不能完全切成 words 里的词（「好的谢谢」= 好的 + 谢谢）。"""
    ok = [True] + [False] * len(s)
    for i in range(1, len(s) + 1):
        ok[i] = any(ok[j] and s[j:i] in words for j in range(max(0, i - WORD_MAX), i))
    return ok[-1]

@functools.lru_cache(maxsize=1)  # 包里自带的词表，一个进程只读一次
def _holding():
    sec, out = None, {}
    with open(HOLDING_FILE, encoding="utf-8") as f:
        for ln in (x.strip() for x in f):
            if re.fullmatch(r"\[\w+\]", ln):
                sec = out.setdefault(ln[1:-1], set())
            elif ln and not ln.startswith("#"):
                sec.add(_plain(ln))
    return out

def _plain(text, name=""):
    """统一写法：NFKC、小写，机主的称呼和她、he、she 等都写成「他」，「您」写成「你」，去掉空白、标点和表情。"""
    s, name = (unicodedata.normalize("NFKC", str(x or "")).lower().strip() for x in (text, name))
    if name:
        s = re.sub(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(name), "他", s)
    s = re.sub(r"(?<![a-z0-9])(?:he|she|him|his|her)(?![a-z0-9])|她", "他", s).replace("您", "你")
    return re.sub(r"[\W_]+", "", s)
