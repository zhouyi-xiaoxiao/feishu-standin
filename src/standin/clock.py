"""可注入的时钟。

管：给全系统一个「现在几点」的来源，测试里换成可拨动的假时钟。
另有两个时区小工具（配置时区、时段判断），发送时段、安静时段、日志日期共用一个口径。
不管：任何等待循环。
"""

import datetime, os, re, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_FIXED_TZ = {"UTC": 0, "Etc/UTC": 0, "GMT": 0, "Asia/Shanghai": 480, "Asia/Chongqing": 480,
             "Asia/Hong_Kong": 480, "Asia/Taipei": 480, "Asia/Singapore": 480, "PRC": 480,
             "Asia/Tokyo": 540, "Asia/Seoul": 540}
_OFFSET_RE = re.compile(r"(?i)(?:UTC)?([+-])(\d{1,2})(?::?(\d{2}))?")

class SystemClock:
    now = staticmethod(time.time)
    monotonic = staticmethod(time.monotonic)

class FakeClock:
    """测试用：时间只在 advance/set 时变化。monotonic 跟着一起走，超时逻辑也能被测试拨动。"""
    def __init__(self, start=1_780_000_000.0):
        self.t = float(start)

    def now(self):
        return self.t

    monotonic = now

    def advance(self, seconds):
        return self.set(self.t + float(seconds))

    def set(self, t):
        self.t = float(t)
        return self.t

def from_env(environ=None):
    """子进程形式跑 ./standin 的测试没法传对象，只能用 STANDIN_TEST_NOW 固定「现在」。"""
    raw = (os.environ if environ is None else environ).get("STANDIN_TEST_NOW")
    return FakeClock(float(raw)) if raw else SystemClock()

def tz(name):
    """配置时区；空串表示系统本地（返回 None，datetime 按本地算）。无 tzdata（如原生 Windows）时兜底固定时区与 UTC±HH:MM。"""
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except Exception:
        if name in _FIXED_TZ:
            return datetime.timezone(datetime.timedelta(minutes=_FIXED_TZ[name]), name)
        m = _OFFSET_RE.fullmatch(name)
        if m:
            sign, hh, mm = (1 if m.group(1) == "+" else -1), int(m.group(2)), int(m.group(3) or 0)
            if hh <= 14 and mm <= 59:
                return datetime.timezone(datetime.timedelta(minutes=sign * (hh * 60 + mm)), name)
        raise ValueError("时区 %r 加载不了" % name)

def in_span(spec, now, tzname):
    """spec 是 config.parse_hours 的 (起, 止) 分钟，左闭右开，可跨午夜；None 表示没设，返回 False。"""
    if not spec:
        return False
    d = datetime.datetime.fromtimestamp(now, tz(tzname))
    m, (a, b) = d.hour * 60 + d.minute, spec
    return a <= m < b if a < b else (m >= a or m < b)
