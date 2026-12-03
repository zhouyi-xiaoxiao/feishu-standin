"""可注入的时钟。

管：给全系统一个「现在几点」的来源，测试里换成可拨动的假时钟。
另有两个时区小工具（配置时区、时段判断），发送时段、安静时段、日志日期共用一个口径。
不管：任何等待循环。
"""

import datetime, os, time
from zoneinfo import ZoneInfo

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
    """配置时区；空串表示系统本地（返回 None，datetime 按本地算）。"""
    return ZoneInfo(name) if name else None

def in_span(spec, now, tzname):
    """spec 是 config.parse_hours 的 (起, 止) 分钟，左闭右开，可跨午夜；None 表示没设，返回 False。"""
    if not spec:
        return False
    d = datetime.datetime.fromtimestamp(now, tz(tzname))
    m, (a, b) = d.hour * 60 + d.minute, spec
    return a <= m < b if a < b else (m >= a or m < b)
