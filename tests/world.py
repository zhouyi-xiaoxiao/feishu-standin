"""测试用「飞书世界」：假命令行读写的那份 JSON 的造数和查询辅助。

全部人名、ID 都是虚构的（机主「小周」、同事「阿明」）。每个写操作都在假命令行同一把文件锁内
读改写，测试和被测代码并发也不会互相覆盖。
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "fake_lark"))

import fakelark  # noqa: E402

FAKE_LARK = fakelark.SCRIPT
OWNER_ID = "ou_fake_owner"
BOT_CHAT = "oc_fake_bot"
BOT_OPEN_ID = "ou_fake_app_bot"  # 应用机器人的 open_id：auth status 的 identities.bot.openId，也是机器人私聊的 p2p_target_id
ALL_SCOPES = ["im:message:readonly", "im:chat:read", "search:message", "im:message",
              "im:message.send_as_user"]
BOT_SCOPES = ["im:message:send_as_bot", "im:message:readonly"]


class World:
    def __init__(self, path):
        self.path = path
        self.calls_path = os.path.join(os.path.dirname(path), "calls.jsonl")

    @classmethod
    def create(cls, directory, now=1_780_000_000.0, owner_name="小周"):
        path = os.path.join(directory, "world.json")
        w = {
            "now": float(now), "round": 0, "profile": "standin", "version": fakelark.VERSION_DEFAULT,
            "strict": True, "hang_s": 3600, "next_id": 1,
            "owner": {"open_id": OWNER_ID, "name": owner_name},
            "bot": {"app_id": "cli_fake_app", "open_id": BOT_OPEN_ID, "name": "代回助手"},
            "users": {},
            "chats": {BOT_CHAT: {"type": "p2p", "name": "代回助手", "members": [OWNER_ID, "bot"],
                                 "created": now - 86400}},
            "messages": [], "idem": {}, "faults": {},
            "scopes": list(ALL_SCOPES), "bot_scopes": list(BOT_SCOPES),
            "auth": {"user_valid": True, "refresh_token": True},
        }
        fakelark._save(path, w)
        fakelark.truncate(os.path.join(directory, "calls.jsonl"))
        return cls(path)

    # ---- 读写 ----

    def load(self):
        with fakelark._locked(self.path):
            return fakelark._load(self.path)

    def edit(self, fn):
        with fakelark._locked(self.path):
            w = fakelark._load(self.path)
            r = fn(w)
            fakelark._save(self.path, w)
            return r

    @property
    def now(self):
        return self.load()["now"]

    def set_now(self, t):
        self.edit(lambda w: w.__setitem__("now", float(t)))

    def advance(self, seconds):
        return self.edit(lambda w: w.__setitem__("now", w["now"] + seconds) or w["now"])

    def bump_round(self, n=1):
        self.edit(lambda w: w.__setitem__("round", w.get("round", 0) + n))

    # ---- 造人、造会话、造消息 ----

    def add_user(self, open_id, name):
        self.edit(lambda w: w["users"].__setitem__(open_id, {"name": name}))
        return open_id

    def add_p2p(self, open_id, name, chat_id=None):
        chat_id = chat_id or "oc_fake_" + open_id.replace("ou_fake_", "")
        self.add_user(open_id, name)

        def f(w):
            w["chats"][chat_id] = {"type": "p2p", "name": name, "members": [OWNER_ID, open_id],
                                   "created": w["now"] - 86400}
        self.edit(f)
        return chat_id

    def add_system_bot(self, chat_id, name, open_id):
        """别的机器人（审批、日历助手这类）和机主的私聊：列表里也是 p2p_target_type == bot。"""
        def f(w):
            w["chats"][chat_id] = {"type": "p2p", "name": name, "members": [OWNER_ID], "bot_peer": open_id,
                                   "created": w["now"] - 86400}
        self.edit(f)
        return chat_id

    def add_group(self, chat_id, name, members):
        def f(w):
            w["chats"][chat_id] = {"type": "group", "name": name, "members": [OWNER_ID] + list(members),
                                   "created": w["now"] - 86400}
        self.edit(f)
        return chat_id

    def add_solo_group(self, chat_id="oc_fake_solo", name="小周的口令群", **extra):
        """只有机主一个人的群（口令群）。extra 可以写 external、owner、status、agents、chat_type（public 是公开群），
        或 members 换成别的成员。"""
        def f(w):
            w["chats"][chat_id] = dict({"type": "group", "name": name, "members": [OWNER_ID],
                                        "created": w["now"] - 86400}, **extra)
        self.edit(f)
        return chat_id

    def post(self, chat_id, sender, text, ts=None, mentions=None, msg_type="text", parent_id=None):
        """sender 是 open_id，或者 'bot'。返回 message_id。"""
        def f(w):
            n = w["next_id"] = w.get("next_id", 1) + 1
            m = {"message_id": "om_fake%06d" % n, "chat_id": chat_id, "sender": sender,
                 "ts": float(w["now"] if ts is None else ts), "seq": n, "text": text,
                 "msg_type": msg_type, "visible_round": w.get("round", 0)}
            if mentions:
                m["mentions"] = list(mentions)
            if parent_id:
                m["parent_id"] = parent_id
            w["messages"].append(m)
            return m["message_id"]
        return self.edit(f)

    def owner_says(self, chat_id, text, ts=None):
        return self.post(chat_id, OWNER_ID, text, ts)

    def owner_commands_bot(self, text, ts=None):
        return self.post(BOT_CHAT, OWNER_ID, text, ts)

    # ---- 故障 ----

    def set_fault(self, name, value=True):
        self.edit(lambda w: w["faults"].__setitem__(name, value))

    def set_fault_for(self, name, key, value=True):
        self.edit(lambda w: w["faults"].setdefault(name, {}).__setitem__(key, value))

    def clear_faults(self):
        self.edit(lambda w: w.__setitem__("faults", {}))

    def set_auth(self, **kw):
        self.edit(lambda w: w["auth"].update(kw))

    # ---- 查询 ----

    def messages(self, chat_id=None):
        return [m for m in self.load()["messages"] if chat_id is None or m["chat_id"] == chat_id]

    def replies_to(self, source_msg_id):
        """世界里挂在这条来源消息下的回复（机主名下，含还没「可见」的）。"""
        return [m for m in self.load()["messages"] if m.get("parent_id") == source_msg_id]

    def bot_dms(self):
        return [m for m in self.load()["messages"] if m["chat_id"] == BOT_CHAT and m["sender"] == "bot"]

    def calls(self):
        with open(self.calls_path, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def send_calls(self, as_=None, include_dry_run=False):
        out = []
        for c in self.calls():
            if c.get("sub") not in ("im +messages-reply", "im +messages-send"):
                continue
            if not include_dry_run and (c.get("flags") or {}).get("--dry-run"):
                continue
            if as_ and c.get("as") != as_:
                continue
            out.append(c)
        return out

    def reset_calls(self):
        fakelark.truncate(self.calls_path)
