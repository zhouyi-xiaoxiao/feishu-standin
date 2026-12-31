"""不用模型就认得出的几种话：没有内容的「他不在、回来会看」，话里许没许以后的事，对方的 AI 助手代回的消息。

管：词表 data/holding.txt 的读取和匹配，切词（扫描的小词表也用它），对方助手的自我声明。不管：认出来以后怎么办（由调用方定）。
按词表和固定句式认会漏（换个生僻说法就认不出），但不容易误认：空话里只要多出一个词表外的字，就当作有内容。
"""

import functools, os, re, unicodedata

HOLDING_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "holding.txt")
WORD_MAX = 16  # 词表里最长的词（去掉空白和标点以后）
_END = r"[,，.。:：;；!！()（）\[\]【】\n]"
_NAME = r"[^\s,，.。:：;；、?？!！你您我想问说看用装要找做写给在帮负]{1,12}?"
_BOT = r"(?:ai|人工智能|智能)\s*小?(?:助手|助理|秘书|分身)"
_AUTO_RE = re.compile(
    # 开头的括号和招呼可有可无；名字里不许有你、我、想、问这类字：「我是想问你的 AI 助手怎么装」不算
    r"[\s(（\[【]*(?:(?:你好|您好|hi|hello)[\s,，.。!！~～]*)?(?:"
    # 后面要断句或者接「代回、替、先」：「我是 AI 助手项目的负责人」不算
    r"(?:我是|这里是|这边是)\s*(?:(?P<zh>" + _NAME + r"(?:\s" + _NAME + r")?)\s*(?:的\s*)?)?" + _BOT +
    r"(?=\s*(?:$|" + _END + r"|代[回为替发]|先?[替帮]|先[代回给]|自动[回答应发]))"
    r"|[本此这][条则]?(?:消息|信息|回复)由\s*(?:(?P<by>" + _NAME + r"(?:\s" + _NAME + r")?)\s*(?:的\s*)?)?" + _BOT +
    r"\s*(?:自动|代)?(?:发送|回复|发出|代发|代回|发|回)(?=\s*(?:$|" + _END + r"))"
    r"|(?:this is|i'm|i am)\s+(?:(?P<en>[^,.:;!?\n]{1,40}?)'s|an)\s+(?:ai|virtual|automated)\s+assistant"
    r"(?=\s*(?:$|" + _END + r"|repl|respon))"
    r"|(?:i'm|i am)\s+(?:the|an)\s+(?:ai|virtual|automated)\s+assistant\s+(?:for|of)\s+(?P<of>[^,.:;!?\n]{1,40}?)(?=\s*(?:$|" + _END + r"))"
    r"|this is an auto(?:mated|matic)\s+(?:reply|response|message)(?=\s*(?:$|" + _END + r"))"
    r"|(?:自动回复|自动答复|自动应答|auto(?:mated|matic)?[- ]?(?:reply|response))\s*[\]】)）:：])", re.I)
# 声明后面那半句「先替某某回一下：」，同一个分句里才算，免得把正文开头也去掉
_AUTO_LEAD_RE = re.compile(r"(?:\s|" + _END + r")*(?:[^,，.。:：\n]{0,20}?(?:代|替|回一下|回复|回答|repl|respon)[^,，.。:：\n]{0,20}[:：])?[\s:：]*", re.I)

def is_holding(text, name):
    """整条只是「他不在、回来会看、我转告他」，没有别的内容。name 是「他」的称呼。"""
    w, s = _holding(), _plain(text, name, True)
    return any(x in s for x in w["away"] | w["later"]) and segments(s, w["away"] | w["later"] | w["filler"])

def promises(text, name):
    """话里许了以后的事：回来会看、晚点回你、转告他。「你稍后再试」「请稍后」是让对方等，不算。"""
    s = _plain(text, name).replace("lateral", "")  # bilateral、collateral 里的 later 不算
    return bool(re.search("(?<![你请])(?:%s)" % "|".join(_holding()["later"]), s))

def auto_reply(text, me):
    """对方的消息开头就写明是 AI 助手代回的、或带「自动回复」标记：返回 (替谁回的, 声明后面的内容)，不是就返回 None。
    声明里的名字是机主自己（me）的不算：那是对方贴回我们发过的话。"""
    s = str(text or "").replace("\u2019", "'").strip()
    m = _AUTO_RE.match(s)
    who = next((x for x in m.groups() if x), "").strip() if m else ""
    if not m or who and who.lower() == str(me or "").strip().lower():
        return None
    return who, s[_AUTO_LEAD_RE.match(s, m.end()).end():].strip()  # 「先替某某回一下：」也去掉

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
                sec.add(_plain(ln, "", True))
    return out

def _plain(text, name="", me=False):
    """统一写法：NFKC、小写，机主的称呼和她、he、she 等都写成「他」，「您」写成「你」，去掉空白、标点和表情。
    me 为真时「我不在」「I'm away」里的「我」也写成「他」；「告诉我」「让我看」这类是在说对方要做什么，不动。"""
    s, name = (unicodedata.normalize("NFKC", str(x or "")).lower().strip() for x in (text, name))
    if name:
        s = re.sub(r"(?<![a-z0-9])%s(?![a-z0-9])" % re.escape(name), "他", s)
    if me:
        s = re.sub(r"(?<![a-z0-9])(?:i['’]?m|i am)(?![a-z0-9])", "他 is", s)
        s = re.sub(r"(?<![a-z0-9])i(?![a-z0-9])|(?<![诉让醒告跟和给找系向对达知])我(?!们)", "他", s)
    s = re.sub(r"(?<![a-z0-9])(?:he|she|him|his|her)(?![a-z0-9])|她", "他", s).replace("您", "你")
    return re.sub(r"[\W_]+", "", s)
