"""CLAIMS.md 里点名的每个测试都真的存在：改名或删掉测试而没改清单时，这里会红。"""

import importlib
import os
import re
import unittest

from base import ROOT

NAME_RE = re.compile(r"`(?:tests\.)?(test_\w+)\.([A-Za-z_]\w*)\.(test_\w+)`")
LOOSE_RE = re.compile(r"`(?:tests\.)?test_\w+[^`]*`")  # 像测试名但格式不对的（少了类名、漏了反引号里的一段）


def _claims():
    with open(os.path.join(ROOT, "CLAIMS.md"), encoding="utf-8") as f:
        return f.read()


def missing(text):
    """清单里点名却找不到的测试，按出现顺序。"""
    out = []
    for mod, cls, name in dict.fromkeys(NAME_RE.findall(text)):
        try:
            case = getattr(importlib.import_module(mod), cls, None)
        except ImportError:
            case = None
        if not (isinstance(case, type) and issubclass(case, unittest.TestCase) and callable(getattr(case, name, None))):
            out.append("%s.%s.%s" % (mod, cls, name))
    return out


class Claims(unittest.TestCase):
    def test_every_named_test_exists(self):
        text = _claims()
        self.assertGreater(len(set(NAME_RE.findall(text))), 200)  # 表格格式变了、一个都没认出来时不能算过
        self.assertEqual(missing(text), [])

    def test_every_table_row_names_a_test(self):
        """「能力 → 测试」表里每一行至少点名一个测试，写法都认得出来。"""
        bad = []
        for ln in _claims().splitlines():
            cells = [c.strip() for c in ln.strip().strip("|").split(" | ")] if ln.startswith("| ") else []
            if len(cells) < 2 or cells[-1] == "测试":
                continue
            loose = [s for s in LOOSE_RE.findall(cells[-1]) if not NAME_RE.fullmatch(s)]
            if loose or not NAME_RE.search(cells[-1]):
                bad.append(ln[:80])
        self.assertEqual(bad, [])

    def test_checker_catches_missing_names(self):
        text = "`test_claims.Claims.test_every_named_test_exists`、`test_claims.Claims.test_gone`、`test_nope.A.test_b`"
        self.assertEqual(missing(text), ["test_claims.Claims.test_gone", "test_nope.A.test_b"])


if __name__ == "__main__":
    unittest.main()
