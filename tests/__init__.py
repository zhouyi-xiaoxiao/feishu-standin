"""让 `python3 -m unittest tests/test_x.py` 和 `python3 -m unittest discover tests` 都能找到测试辅助模块和包代码。"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(os.path.dirname(_HERE), "src"), _HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
