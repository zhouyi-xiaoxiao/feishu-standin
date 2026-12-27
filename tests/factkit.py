"""「没有依据的话」两组测试共用：读例句打分，在闸门上试一句。"""

import json, os

from sendkit import SendCase
from standin import facts, gate, outbox, store

CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fact_cases")
DONE, STATUS, OWNER = "done", "status", "小周"


def score(name, rule):
    """返回 {误拦: (几句, 共几句), 漏拦: (几句, 共几句)}；机主在上下文里说过的话当依据，和真跑时一样。"""
    wrong, total = {"误拦": 0, "漏拦": 0}, {"误拦": 0, "漏拦": 0}
    with open(os.path.join(CASES, name), encoding="utf-8") as f:
        for c in (json.loads(x) for x in f if x.strip()):
            if c["rule"] == rule:
                said = [t for who, t in c["context"] if who == "owner"]
                hit = facts.unfounded(c["text"], "Xiao Zhou" if c["lang"] == "en" else OWNER, said) is not None
                kind = "漏拦" if c["block"] else "误拦"
                total[kind] += 1
                wrong[kind] += hit != c["block"]
    return {k: (wrong[k], total[k]) for k in total}


class FactGate(SendCase):
    config = {"reply__per_chat_per_hour": "60"}

    def _check(self, text, say="报价单呢", mode="live", grounds=()):
        mid = self.incoming(say)
        return gate.check(self.db, self.cfg, self.lk, self.clock, dict(self.batch([mid]), grounds=list(grounds)),
                          self.action(mid, text), mode)

    def _release(self, text, code):
        """存成草稿、机主批准之后再过一次闸门。"""
        mid = self.incoming("报价单呢")
        did = self.db.execute("INSERT INTO drafts(chat_id, source_msg_id, covers, text, text_hash, reason_code, created_at) "
                              "VALUES(?, ?, '[]', ?, ?, ?, ?)",
                              (self.aming, mid, text, store.text_hash(text), code, self.clock.now())).lastrowid
        outbox.create_approval(self.db, self.cfg, self.clock, did, "cli")
        batch, action = outbox.approval_batch(self.db, outbox.due_approvals(self.db, self.clock)[0])
        return gate.check(self.db, self.cfg, self.lk, self.clock, batch, action, "live", True)
