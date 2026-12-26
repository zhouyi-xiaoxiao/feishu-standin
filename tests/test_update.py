"""静默升级：只用临时目录里的本地 git 仓库（一个当远端，一个当程序目录），不碰任何真实仓库。
程序目录里的 ./standin 换成一个小脚本：有 BROKEN 文件时自检不过。"""

import io
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from base import StandinTestCase, gone, read_pids
from standin import __version__, loop, store, update, worker
from tickkit import TickCase

FAKE_ENTRY = """#!/usr/bin/env python3
import json, os, sys
ok = not os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "BROKEN"))
print(json.dumps({"ok": ok}))
sys.exit(0 if ok else 1)
"""


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@example.invalid", GIT_TERMINAL_PROMPT="0",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)  # 机器上的系统级、用户级 git 配置不影响测试
    p = subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
                        "-c", "protocol.file.allow=always", "-C", cwd, *args], capture_output=True, text=True,
                        encoding="utf-8", errors="replace", env=env,
                       stdin=subprocess.DEVNULL)
    if p.returncode:
        raise AssertionError("git %s: %s" % (args, p.stderr))
    return p.stdout.strip()


class UpdateCase(StandinTestCase):
    def setUp(self):
        super().setUp()
        self.origin = os.path.join(self.tmp, "origin")
        self.app = os.path.join(self.tmp, "app")
        os.makedirs(os.path.join(self.origin, "src", "standin"))
        git(self.origin, "init", "-q")
        self.release("0.2.0")
        git(self.tmp, "clone", "-q", self.origin, self.app)
        # 被测代码的 git 会读机器上的配置（Windows 版 git 默认 autocrlf = true），造数用的不读；仓库里写死，两边口径一致
        git(self.app, "config", "core.autocrlf", "false")
        self.cfg = self.write_config()
        self.db = self.open_db(self.cfg)
        self.addCleanup(self.db.close)

    def release(self, ver, tag=None, broken=False, extra=None):
        with open(os.path.join(self.origin, "src", "standin", "__init__.py"), "w", encoding="utf-8", newline="\n") as f:
            f.write('__version__ = "%s"\n' % ver)
        with open(os.path.join(self.origin, "standin"), "w", encoding="utf-8", newline="\n") as f:
            f.write(FAKE_ENTRY)
        if broken:
            open(os.path.join(self.origin, "BROKEN"), "w").close()
        elif os.path.exists(os.path.join(self.origin, "BROKEN")):
            git(self.origin, "rm", "-q", "BROKEN")
        for name, text in (extra or {}).items():
            with open(os.path.join(self.origin, name), "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "-q", "-m", ver)
        git(self.origin, "tag", tag or "v" + ver)

    def run_update(self, root=None, check=False):
        return update.run(root or self.app, self.db, self.cfg, self.clock, check=check, python=sys.executable)

    def head(self):
        return git(self.app, "rev-parse", "HEAD")

    def alerts(self):
        return self.db.execute("SELECT key FROM notices WHERE key LIKE 'update_bad:%'").fetchall()


class Upgrade(UpdateCase):
    def test_fast_forwards_to_highest_tag_and_logs(self):
        self.release("0.2.1")
        self.release("0.3.0")
        res = self.run_update()
        self.assertEqual((res["result"], res["from"], res["to"]), ("updated", "0.2.0", "0.3.0"))
        self.assertEqual(update.version_of(self.app), "0.3.0")
        self.assertEqual(self.head(), git(self.origin, "rev-parse", "v0.3.0^{commit}"))
        self.assertEqual(self.alerts(), [])
        self.assertIn("已自动升级到 0.3.0", update.describe(res))
        self.assertEqual(self.run_update()["result"], "none")

    def test_check_only_does_not_move(self):
        self.release("0.3.0")
        before = self.head()
        res = self.run_update(check=True)
        self.assertEqual((res["result"], res["to"]), ("available", "0.3.0"))
        self.assertEqual(self.head(), before)

    def test_invalid_and_lower_tags_ignored(self):
        for i, tag in enumerate(("v1.2", "release-1", "v9.0.0-rc1", "vv9.0.0", "V9.0.0", "v0.1.9")):
            self.release("0.2.%d" % (i + 1) if tag != "v0.1.9" else "0.1.9", tag=tag)
        self.assertEqual(self.run_update()["result"], "none")
        self.assertEqual(update.version_of(self.app), "0.2.0")

    def test_tag_names_must_be_exactly_vxyz(self):
        for bad in ("v1.2", "release-1", "-v1.0.0", "v1.0.0\n", "v1.0.0\nv9.9.9", " v1.0.0", "v1.0.0-rc1", "v01.0.0x"):
            self.assertIsNone(update._ver(bad), repr(bad))
        self.assertEqual(update._ver("v10.2.3"), (10, 2, 3))

    def test_failed_selfcheck_rolls_back_marks_bad_and_alerts_once(self):
        before = self.head()
        self.release("0.3.0", broken=True)
        res = self.run_update()
        self.assertEqual(res["result"], "rolled_back")
        self.assertEqual((self.head(), update.version_of(self.app)), (before, "0.2.0"))
        self.assertFalse(os.path.exists(os.path.join(self.app, "BROKEN")))
        self.assertIn("v0.3.0", store.get_meta(self.db, "update_bad_tags"))
        self.assertEqual(self.run_update()["result"], "none")  # 坏标签不再试
        self.assertEqual(len(self.alerts()), 1)
        self.release("0.3.1")  # 修好的下一版照常升
        self.assertEqual(self.run_update()["result"], "updated")
        self.assertEqual(update.version_of(self.app), "0.3.1")

    def test_repo_hooks_never_run(self):
        hook = os.path.join(self.app, ".git", "hooks", "post-merge")
        mark = os.path.join(self.tmp, "hook-ran")
        with open(hook, "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/sh\ntouch %s\n" % mark)
        os.chmod(hook, 0o755)
        self.release("0.3.0")
        self.assertEqual(self.run_update()["result"], "updated")
        self.assertFalse(os.path.exists(mark))

    def test_untracked_files_survive_upgrade_and_rollback(self):
        keep = os.path.join(self.app, "standin.ini.local")
        with open(keep, "w", encoding="utf-8", newline="\n") as f:
            f.write("x")
        self.release("0.3.0", broken=True)
        self.assertEqual(self.run_update()["result"], "rolled_back")
        self.assertTrue(os.path.exists(keep))


class CrlfCheckout(UpdateCase):
    """Windows 版 git 默认 core.autocrlf = true：工作区是 CRLF、仓库里是 LF，不能当成有本地改动，升级和回滚都照常。"""

    def setUp(self):
        super().setUp()
        self.app = os.path.join(self.tmp, "app-crlf")
        git(self.tmp, "clone", "-q", "-c", "core.autocrlf=true", self.origin, self.app)

    def worktree_bytes(self):
        with open(os.path.join(self.app, "src", "standin", "__init__.py"), "rb") as f:
            return f.read()

    def test_upgrades(self):
        self.assertIn(b"\r\n", self.worktree_bytes())
        self.release("0.3.0")
        self.assertEqual(self.run_update()["result"], "updated")
        self.assertEqual(self.worktree_bytes(), b'__version__ = "0.3.0"\r\n')
        self.release("0.3.1")  # 升过一次之后还能接着升
        self.assertEqual(self.run_update()["result"], "updated")

    def test_rolls_back(self):
        before = self.head()
        self.release("0.3.0", broken=True)
        self.assertEqual(self.run_update()["result"], "rolled_back")
        self.assertEqual((self.head(), self.worktree_bytes()), (before, b'__version__ = "0.2.0"\r\n'))


class OriginOnly(UpdateCase):
    """候选标签只来自 origin 当前的标签，取到私有命名空间，不碰本地 refs/tags。"""

    def test_falls_back_to_next_descendant_and_names_the_skipped_tag(self):
        self.release("0.3.0")
        git(self.origin, "checkout", "-q", "--orphan", "side")  # 误打在别的历史上的高版本标签
        self.release("1.0.0")
        git(self.origin, "checkout", "-q", "-f", "main")
        res = self.run_update()
        self.assertEqual((res["result"], res["to"]), ("updated", "0.3.0"))
        self.assertIn("v1.0.0", update.describe(res))

    def test_local_and_deleted_tags_are_not_candidates(self):
        git(self.app, "tag", "v9.9.9")  # 使用者本地打的标签
        self.assertEqual(self.run_update()["result"], "none")
        self.release("0.3.0")
        self.assertEqual(self.run_update(check=True)["result"], "available")
        git(self.origin, "tag", "-d", "v0.3.0")  # origin 上删掉了
        self.assertEqual(self.run_update()["result"], "none")
        self.assertEqual(update.version_of(self.app), "0.2.0")

    def test_moved_or_clashing_local_tag_does_not_block_updates(self):
        git(self.app, "tag", "v0.3.0", "HEAD")  # 本地有同名标签指向别处
        mine = git(self.app, "rev-parse", "v0.3.0")
        self.release("0.3.0")
        self.assertEqual(self.run_update()["result"], "updated")
        self.release("0.3.1")
        git(self.origin, "tag", "-f", "v0.3.0", "v0.3.1")  # origin 挪了一个已有的标签
        self.release("0.3.2")
        self.assertEqual((self.run_update()["result"], update.version_of(self.app)), ("updated", "0.3.2"))
        self.assertEqual(git(self.app, "rev-parse", "v0.3.0"), mine)
        self.assertNotIn("v0.3.2", git(self.app, "tag", "--list"))  # 本地 refs/tags 没被动过


class Interrupted(UpdateCase):
    """merge 失败、merge 之后被杀、回滚失败、和本地被忽略的文件同名。"""

    def pending(self):
        return store.get_meta(self.db, "update_pending")

    def test_merge_failure_resets_to_old(self):
        before = self.head()
        self.release("0.3.0", extra={"new.txt": "x"})
        real = update._git

        def half(root, *args, **kw):  # 快进写了一半工作区就失败
            if args[:1] == ("merge",):
                real(root, "checkout", "-q", args[-1], "--", ".")
                return 1, ""
            return real(root, *args, **kw)
        with mock.patch.object(update, "_git", half):
            res = self.run_update()
        self.assertEqual((res["result"], res["why"]), ("skipped", "merge"))
        self.assertEqual(self.head(), before)
        self.assertEqual(git(self.app, "status", "--porcelain", "--untracked-files=no"), "")
        self.assertFalse(os.path.exists(os.path.join(self.app, "new.txt")))
        self.assertIsNone(self.pending())

    def head_moved(self, ver, extra=None, files_too=False):
        """造出「HEAD 已到新标签、还没自检」的现场，返回 (原来的提交, 新标签的提交)。files_too：文件和索引也换成了新版；否则都还停在旧版。"""
        old = self.head()
        self.release(ver, extra=extra)
        sha = git(self.origin, "rev-parse", "HEAD")
        git(self.app, "fetch", "-q", "origin", sha)
        git(self.app, *(("merge", "-q", "--ff-only", sha) if files_too else ("update-ref", "HEAD", sha)))
        store.set_meta(self.db, "update_pending", json.dumps([old, "v" + ver, sha]))
        return old, sha

    def write(self, name, text, mode="w", newline="\n"):
        with open(os.path.join(self.app, name), mode, encoding="utf-8", newline=newline) as f:
            f.write(text)

    def killed_after_merge(self, broken=False):
        old = self.head()
        self.release("0.3.0", broken=broken)
        with mock.patch.object(update, "_selfcheck", side_effect=KeyboardInterrupt):  # 进程在自检前被杀
            with self.assertRaises(KeyboardInterrupt):
                self.run_update()
        self.assertTrue(self.pending())
        self.assertNotEqual(self.head(), old)
        self.cfg = self.write_config(update__auto="off")  # 收拾上次的不看开关和间隔
        return old, update.auto(self.db, self.cfg, self.clock, root=self.app)

    def test_killed_after_merge_runs_selfcheck_next_start(self):
        old, res = self.killed_after_merge()
        self.assertEqual((res["result"], update.version_of(self.app)), ("updated", "0.3.0"))
        self.assertIsNone(self.pending())

    def test_killed_after_merge_with_bad_release_rolls_back(self):
        old, res = self.killed_after_merge(broken=True)
        self.assertEqual((res["result"], self.head(), res["restart"]), ("rolled_back", old, True))  # 这个进程载入的是没过自检的代码
        self.assertIn("v0.3.0", store.get_meta(self.db, "update_bad_tags"))
        self.assertIsNone(self.pending())

    def test_killed_mid_checkout_resets_worktree(self):
        old = self.head()
        self.release("0.3.0")
        store.set_meta(self.db, "update_pending", json.dumps([old, "v0.3.0", git(self.origin, "rev-parse", "v0.3.0")]))
        with open(os.path.join(self.app, "standin"), "a", encoding="utf-8", newline="\n") as f:
            f.write("# 写了一半\n")
        res = update.run(self.app, self.db, self.cfg, self.clock, python=sys.executable)
        self.assertEqual((res["why"], self.head()), ("merge", old))
        self.assertEqual(git(self.app, "status", "--porcelain", "--untracked-files=no"), "")
        self.assertIsNone(self.pending())

    def test_head_moved_but_files_not_written_is_completed_before_selfcheck(self):
        """HEAD 已到新标签、工作区还是旧文件（快进后退回时被停）：先补齐文件再自检，不能拿旧文件过自检、记成已升级。"""
        self.head_moved("0.3.0", {"new.txt": "x"})
        self.assertEqual(update.version_of(self.app), "0.2.0")
        res = self.run_update()
        self.assertEqual((res["result"], update.version_of(self.app)), ("updated", "0.3.0"))
        self.assertTrue(os.path.exists(os.path.join(self.app, "new.txt")))
        self.assertEqual(git(self.app, "status", "--porcelain", "--untracked-files=no"), "")
        self.assertIsNone(self.pending())

    def test_user_edits_made_after_the_interruption_are_kept(self):
        """中断以后用户改过文件（新旧两版都有的，或新版才有的）：不覆盖，写明是哪个；处理完再接着做。"""
        for i, (moved, name) in enumerate(((True, "standin"), (False, "standin"), (False, "new2.txt"))):  # moved：文件已经换成新版；否则还停在旧版
            with self.subTest(moved=moved, name=name):
                n = "0.%d.0" % (3 + i)
                self.head_moved(n, {"new%d.txt" % i: n}, files_too=moved)
                path = os.path.join(self.app, name)
                self.write(name, "# 我改的\n", "a")
                res = self.run_update()
                self.assertEqual((res["result"], res["why"]), ("skipped", "dirty"))
                self.assertIn(name, res["note"])
                with open(path, encoding="utf-8") as f:
                    self.assertTrue(f.read().endswith("# 我改的\n"))
                self.assertIsNotNone(self.pending())
                git(self.app, "checkout", "-q", "HEAD", "--", name)  # 用户放弃自己的改动
                self.assertEqual(self.run_update()["result"], "updated")
                self.assertEqual((update.version_of(self.app), self.pending()), (n, None))

    def test_files_deleted_after_the_interruption_stay_deleted(self):
        """中断以后用户删掉（或改名挪走）了新旧两版都有的文件：不恢复它，写明是哪个；新版才有、还没写出来的不算。"""
        self.head_moved("0.3.0", {"new.txt": "x"})
        path = os.path.join(self.app, "standin")
        os.remove(path)
        res = self.run_update()
        self.assertEqual((res["result"], res["why"]), ("skipped", "dirty"))
        self.assertIn("standin", res["note"])
        self.assertNotIn("new.txt", res["note"])
        self.assertFalse(os.path.exists(path))
        self.assertIsNotNone(self.pending())
        git(self.app, "checkout", "-q", "HEAD", "--", "standin")  # 照状态里写的办法放弃改动
        self.assertEqual(self.run_update()["result"], "updated")
        self.assertEqual((update.version_of(self.app), self.pending()), ("0.3.0", None))

    def test_files_the_new_version_does_not_have_are_kept(self):
        """中断以后用户 git add 的新文件、git mv 出来的文件：新版里没有，补齐会把它们删掉，所以也停下来；照提示处理完就接着升。"""
        self.head_moved("0.3.0")
        mine = ["mine%d.txt" % i for i in range(5)]
        for name in mine:
            self.write(name, "我的")
        git(self.app, "add", *mine)
        git(self.app, "mv", "standin", "renamed")
        res = self.run_update()
        self.assertEqual((res["result"], res["why"]), ("skipped", "dirty"))
        self.assertIn("共 7 个", res["note"])  # 只列前 5 个，写明总数
        self.assertTrue(all(os.path.exists(os.path.join(self.app, name)) for name in mine + ["renamed"]))
        git(self.app, "checkout", "-q", "HEAD", "--", "standin")
        for name in mine + ["renamed"]:  # checkout 会报找不到的，移走
            os.rename(os.path.join(self.app, name), os.path.join(self.tmp, name))
        self.assertEqual(self.run_update()["result"], "updated")
        self.assertEqual((git(self.app, "status", "--porcelain"), self.pending()), ("", None))

    def test_new_files_already_written_are_not_taken_for_edits(self):
        """新版才有的文件已经写好、索引还停在旧版：内容就是新版的，不算用户改的，接着补齐。CRLF 检出也一样。"""
        for ver, crlf in (("0.3.0", False), ("0.4.0", True)):
            with self.subTest(crlf=crlf):
                git(self.app, "config", "core.autocrlf", str(crlf).lower())
                self.head_moved(ver, {"new-%s.txt" % ver: "x\n"})
                self.write("new-%s.txt" % ver, "x\n", newline="\r\n" if crlf else "\n")
                self.assertEqual(self.run_update()["result"], "updated")
                self.assertEqual((update.version_of(self.app), self.pending()), (ver, None))

    def test_files_cannot_be_completed_goes_back_to_old(self):
        old, sha = self.head_moved("0.3.0")
        real = update._git
        with mock.patch.object(update, "_git", lambda root, *a, **kw: (1, "") if a[:1] == ("reset",) and a[-1] == sha
                               else real(root, *a, **kw)):
            res = self.run_update()
        self.assertEqual((res["result"], res["why"], self.head()), ("skipped", "merge", old))
        self.assertIsNone(self.pending())

    def cut_short(self, verb, damage):
        """升级跑到某条 git 命令时进程被杀：先按 damage 把现场弄成写了一半的样子，再抛 KeyboardInterrupt。"""
        real = update._git

        def cut(root, *args, **kw):
            if args[:1] == (verb,):
                damage()
                raise KeyboardInterrupt
            return real(root, *args, **kw)
        with mock.patch.object(update, "_git", cut), self.assertRaises(KeyboardInterrupt):
            self.run_update()
        self.assertTrue(self.pending())

    def test_rollback_cut_short_goes_on_rolling_back(self):
        """自检没过、正在退回时被杀，有文件删了还没写回或只写了一半：下次启动接着退回，不当成用户改的，不停在没过自检的版本上。"""
        for n, damage in ((3, lambda: os.remove(os.path.join(self.app, "standin"))), (4, lambda: self.write("standin", ""))):
            with self.subTest(n=n):
                before, tag = self.head(), "v0.%d.0" % n
                self.release(tag[1:], broken=True)
                self.cut_short("reset", damage)
                self.assertNotEqual(self.head(), before)
                res = self.run_update()
                self.assertEqual((res["result"], self.head()), ("rolled_back", before))
                self.assertIn("已退回 0.2.0", update.describe(res))  # 写的是退回到的旧版本号，不是磁盘上刚才的新版本号
                self.assertEqual(git(self.app, "status", "--porcelain"), "")
                self.assertIn(tag, store.get_meta(self.db, "update_bad_tags").split())
                self.assertIsNone(self.pending())
                self.assertEqual(len(self.alerts()), n - 2)  # 每个坏版本只告警一次

    def stuck(self):
        return [r[0] for r in self.db.execute("SELECT text FROM notices WHERE key LIKE 'alert:update_stuck:%' ORDER BY id")]

    def test_stuck_on_an_unchecked_version_holds_and_tells_once(self):
        """停在没跑过自检的新版本上等人处理：结果带 hold（这一轮不派工人、不发送），紧急通知一次；收拾好了再说一声。"""
        self.head_moved("0.3.0", files_too=True)
        self.write("standin", "# 我改的\n", "a")
        for _ in range(3):
            self.assertIs(self.run_update()["hold"], True)
        self.assertEqual(len(self.stuck()), 1)
        self.assertIn("standin", self.stuck()[0])
        self.assertEqual(self.db.execute("SELECT urgent FROM notices").fetchone()[0], 1)
        git(self.app, "checkout", "-q", "HEAD", "--", "standin")
        res = self.run_update()
        self.assertEqual((res["result"], res.get("hold"), len(self.stuck())), ("updated", None, 2))

    def test_unreadable_head_keeps_the_mark_and_holds(self):
        """git 一时读不出当前提交：不能当成被人挪走了、把标记清掉。"""
        self.head_moved("0.3.0", files_too=True)
        real = update._git
        with mock.patch.object(update, "_git", lambda root, *a, **kw: (1, "") if a == ("rev-parse", "HEAD") else real(root, *a, **kw)):
            self.assertIs(self.run_update()["hold"], True)
        self.assertTrue(self.pending())
        self.assertEqual(self.run_update()["result"], "updated")

    def test_new_files_left_by_an_interrupted_merge_do_not_block_later_upgrades(self):
        """快进写到一半被杀（新文件写出来了、HEAD 还在旧版）：退回时清掉它们，下次照常升；后来别人写的同名文件不动。"""
        before = self.head()
        self.release("0.3.0", extra={"new.txt": "x\n", "empty.txt": "y\n", "mine.txt": "z\n"})
        self.cut_short("merge", lambda: [self.write(*a) for a in (("new.txt", "x\n"), ("empty.txt", ""), ("mine.txt", "我的"))])
        self.assertEqual(self.head(), before)
        self.assertEqual((self.run_update()["why"], self.pending()), ("merge", None))
        self.assertEqual(git(self.app, "status", "--porcelain"), "?? mine.txt")
        res = self.run_update()
        self.assertEqual((res["why"], res["note"]), ("clash", "mine.txt"))
        os.remove(os.path.join(self.app, "mine.txt"))
        self.assertEqual(self.run_update()["result"], "updated")
        self.assertEqual(git(self.app, "status", "--porcelain"), "")

    def test_leftovers_are_cleaned_in_a_crlf_checkout_and_retried_when_git_cannot_list_them(self):
        git(self.app, "config", "core.autocrlf", "true")
        self.release("0.3.0", extra={"new.txt": "x\n"})
        self.cut_short("merge", lambda: self.write("new.txt", "x\n", newline="\r\n"))
        real = update._git
        with mock.patch.object(update, "_git", lambda root, *a, **kw: (1, "") if a[:1] == ("diff",) else real(root, *a, **kw)):
            self.run_update()
        self.assertTrue(self.pending())  # 列不出来：留着标记，下次再清
        self.run_update()
        self.assertFalse(os.path.exists(os.path.join(self.app, "new.txt")))
        self.assertEqual(self.run_update()["result"], "updated")

    def test_half_written_new_file_is_told_to_the_owner_once_per_version(self):
        """新文件只写了一半就被停：以后的升级都报同名。每个新版本通知机主一次，写明是哪个文件；删掉就照常升。"""
        told = lambda: [r[0] for r in self.db.execute("SELECT text FROM notices WHERE key LIKE 'update_clash:%' ORDER BY id")]  # noqa: E731
        self.release("0.3.0", extra={"new.txt": "x\ny\n"})
        self.cut_short("merge", lambda: self.write("new.txt", "x\n"))
        self.assertEqual((self.run_update()["why"], told()), ("merge", []))
        for _ in range(3):
            self.advance(86400)
            self.assertEqual(self.run_update()["why"], "clash")
        self.assertEqual(len(told()), 1)
        self.assertIn("new.txt", told()[0])
        self.assertIn("0.3.0", told()[0])
        self.release("0.4.0")
        self.assertEqual((self.run_update()["why"], len(told())), ("clash", 2))
        os.remove(os.path.join(self.app, "new.txt"))
        self.assertEqual((self.run_update()["result"], len(told())), ("updated", 2))

    def test_rename_target_with_a_local_file_blocks_upgrade(self):
        """新版本把文件改名到你本地已有文件的位置：也算同名，跳过，不覆盖也不清掉你的文件。"""
        git(self.origin, "mv", "standin", "entry")
        git(self.origin, "commit", "-q", "-m", "mv")
        git(self.origin, "tag", "v0.3.0")
        self.write("entry", "")
        self.assertEqual(self.run_update()["why"], "clash")
        self.assertTrue(os.path.exists(os.path.join(self.app, "entry")))

    def test_failed_rollback_holds_only_on_the_new_version(self):
        """退不回去时：还停在没过自检的新版本上就不派工人、不发送；已经是旧版本的照常运行。"""
        real = update._git
        self.release("0.3.0")
        with mock.patch.object(update, "_git", lambda root, *a, **kw: (1, "") if a[:1] in (("reset",), ("merge",)) else real(root, *a, **kw)):
            res = self.run_update()
        self.assertEqual((res["result"], res["hold"]), ("rollback_failed", False))
        self.run_update()
        self.release("0.4.0", broken=True)
        with mock.patch.object(update, "_git", lambda root, *a, **kw: (1, "") if a[:1] == ("reset",) else real(root, *a, **kw)):
            res = self.run_update()
        self.assertEqual((res["result"], res["hold"]), ("rollback_failed", True))

    def test_leftover_index_lock_holds_until_it_is_removed(self):
        """git 被直接杀掉会留下 index.lock，补齐和退回都做不成：文件不是完整的旧版就停住、通知一次；删掉锁，下次启动接着退，那一轮只换代码。"""
        lock = os.path.join(self.app, ".git", "index.lock")
        for n, verb, want in ((3, "merge", "skipped"), (4, "reset", "rolled_back")):  # 快进写到一半（HEAD 还在旧版）；自检没过、退到一半
            with self.subTest(verb=verb):
                self.advance(60)
                before, told = self.head(), len(self.stuck())
                self.release("0.%d.0" % n, broken=True)
                self.cut_short(verb, lambda: (self.write("standin", ""), open(lock, "w").close()))
                for _ in range(2):
                    res = self.run_update()
                    self.assertEqual((res["result"], res["hold"], res.get("restart")), ("rollback_failed", True, None))
                self.assertEqual(len(self.stuck()), told + 1)
                self.assertIn("index.lock", self.stuck()[-1])
                os.remove(lock)
                res = self.run_update()
                self.assertEqual((res["result"], res.get("hold"), res["restart"]), (want, None, True))
                self.assertEqual((self.head(), git(self.app, "status", "--porcelain"), self.pending()), (before, "", None))
                store.set_meta(self.db, "update_bad_tags", "v0.%d.0" % n)

    def test_killed_between_rollback_and_cleanup_still_reports_the_bad_release(self):
        """自检没过、已经退回旧版、还没清理就被杀：照样记成退回并通知；文件已经是完整的旧版，这一轮不用重启。"""
        self.release("0.3.0", broken=True)
        with mock.patch.object(update, "_sweep", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_update()
        res = self.run_update()
        self.assertEqual((res["result"], res.get("restart"), len(self.alerts()), self.pending()), ("rolled_back", None, 1, None))

    def test_cleanup_is_retried_when_git_cannot_hash_a_file(self):
        self.release("0.3.0", extra={"new.txt": "x\n"})
        self.cut_short("merge", lambda: self.write("new.txt", "x\n"))
        real = update._git
        with mock.patch.object(update, "_git", lambda root, *a, **kw: (1, "") if a[:1] == ("hash-object",) else real(root, *a, **kw)):
            self.run_update()
        self.assertTrue(self.pending())
        self.run_update()
        self.assertFalse(os.path.exists(os.path.join(self.app, "new.txt")))

    def test_failed_rollback_is_reported_not_hidden(self):
        before = self.head()
        self.release("0.3.0", broken=True)
        real = update._git
        with mock.patch.object(update, "_git", lambda root, *a, **kw: (1, "") if a[:1] == ("reset",) else real(root, *a, **kw)):
            res = self.run_update()
        self.assertEqual(res["result"], "rollback_failed")
        self.assertNotEqual(self.head(), before)
        text = self.stuck()[0]
        self.assertIn("没能退回", text)
        self.assertIn("reset --hard %s" % before, text)
        self.assertNotIn("已退回", update.describe(res))
        self.assertTrue(self.pending())  # 下次启动再收拾：补跑自检，还是不过，这回退回去了
        res = self.run_update()
        self.assertEqual((res["result"], self.head()), ("rolled_back", before))
        self.assertIsNone(self.pending())

    def test_ignored_local_file_with_same_path_blocks_upgrade(self):
        with open(os.path.join(self.app, ".git", "info", "exclude"), "a", encoding="utf-8", newline="\n") as f:
            f.write("standin.ini\n")
        mine = os.path.join(self.app, "standin.ini")
        with open(mine, "w", encoding="utf-8", newline="\n") as f:
            f.write("我的配置")
        self.release("0.3.0", extra={"standin.ini": "仓库里的"})
        res = self.run_update()
        self.assertEqual((res["result"], res["why"]), ("skipped", "clash"))
        self.assertIn("standin.ini", update.describe(res))
        with open(mine, encoding="utf-8") as f:
            self.assertEqual(f.read(), "我的配置")
        self.assertEqual(update.version_of(self.app), "0.2.0")


@unittest.skipIf(os.name == "nt", "POSIX sh/ps git alias test")
class GitCalls(UpdateCase):
    def timed_out(self, script, *args):
        """让 git 跑一段会超时的脚本，返回它写进最后一个 %s（pid 文件）的进程号。机器太慢、两秒还没写出来时，多给时间再跑一次。"""
        pidfile = os.path.join(self.tmp, "pid")
        for limit in (2, 30):
            rc, _ = update._git(self.app, "-c", "alias.slow=!" + script % (args + (pidfile,)), "slow", timeout=limit)
            self.assertEqual(rc, 1)
            pids = read_pids(pidfile)
            if pids:
                os.remove(pidfile)
                return pids[0]
        self.fail("30 秒还没跑起来")

    def test_timeout_kills_the_whole_process_group(self):
        self.assertTrue(gone(self.timed_out("sleep 90 & echo $! > %s; wait")), "git 的子进程超时后还活着")

    def test_timeout_lets_git_clean_up_its_lock_files_first(self):
        """超时先发 SIGTERM，git 能删掉自己的 .lock；不理 SIGTERM 的照样杀掉。"""
        mark = os.path.join(self.tmp, "cleaned")
        self.timed_out("trap 'touch %s; exit 1' TERM; echo $$ > %s; sleep 90 & wait", mark)
        self.assertTrue(os.path.exists(mark))
        with mock.patch.object(update, "TERM_S", 1):
            pid = self.timed_out("trap '' TERM; echo $$ > %s; while :; do sleep 1; done")
        self.assertTrue(gone(pid), "不理 SIGTERM 的子进程还活着")

    def test_runs_without_a_controlling_terminal(self):
        rc, out = update._git(self.app, "-c", "alias.tty=!ps -o tty= -p $$", "tty")
        self.assertEqual(rc, 0)
        self.assertIn(out.strip(), ("?", "??", ""))


class Skips(UpdateCase):
    def assertSkipped(self, why, root=None):
        before = os.path.isdir(os.path.join(self.app, ".git")) and self.head()
        res = self.run_update(root=root)
        self.assertEqual((res["result"], res["why"]), ("skipped", why))
        if before:
            self.assertEqual(self.head(), before)
        return res

    def test_dirty_tree(self):
        self.release("0.3.0")
        with open(os.path.join(self.app, "standin"), "a", encoding="utf-8", newline="\n") as f:
            f.write("# 本地改动\n")
        self.assertSkipped("dirty")

    def test_detached_head(self):
        self.release("0.3.0")
        git(self.app, "checkout", "-q", "--detach")
        self.assertSkipped("detached")

    def test_local_commit_means_not_descendant(self):
        self.release("0.3.0")
        with open(os.path.join(self.app, "mine.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write("x")
        git(self.app, "add", "mine.txt")
        git(self.app, "commit", "-q", "-m", "mine")
        self.assertSkipped("not_descendant")

    def test_not_a_checkout_or_inside_someone_elses_repo(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        self.assertSkipped("not_git", root=plain)
        self.assertSkipped("not_git", root=os.path.join(self.app, "src"))

    def test_no_origin(self):
        git(self.app, "remote", "remove", "origin")
        self.assertSkipped("no_origin")

    def test_fetch_failure(self):
        git(self.app, "remote", "set-url", "origin", os.path.join(self.tmp, "gone"))
        self.assertEqual(self.run_update()["why"], "fetch")

    def test_busy_with_inflight_send_or_open_approval(self):
        self.release("0.3.0")
        now = self.clock.now()
        self.db.execute("INSERT INTO outbox(chat_id, source_msg_id, idem_key, text_hash, state, created_at, updated_at) "
                        "VALUES ('oc_x', 'om_x', 'k1', 'h', 'unknown', ?, ?)", (now, now))
        self.assertSkipped("busy")
        self.assertIsNone(store.get_meta(self.db, "update_checked_at"))  # 发送一了结就该再看，不等间隔
        self.db.execute("UPDATE outbox SET state = 'sent'")
        self.db.execute("INSERT INTO approvals(draft_id, text_hash, by, created_at, expires_at) VALUES (1, 'h', 'cli', ?, ?)",
                        (now, now + 600))
        self.assertSkipped("busy")
        self.db.execute("UPDATE approvals SET state = 'used'")
        self.db.execute("INSERT INTO runs(chat_id, pgid, started) VALUES ('oc_x', ?, ?)",
                        (os.getpgid(0) if hasattr(os, "getpgid") else os.getpid(), now))
        self.assertSkipped("busy")
        self.db.execute("UPDATE runs SET ended = ?", (now,))
        self.assertEqual(self.run_update()["result"], "updated")


class Auto(UpdateCase):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("STANDIN_AUTO_UPDATE", None)
        self.cfg = self.write_config(update__auto="on", update__interval_h="24")
        self.release("0.3.0")

    def auto(self):
        return update.auto(self.db, self.cfg, self.clock, root=self.app)

    def test_auto_runs_then_waits_for_interval(self):
        said = []
        res = update.auto(self.db, self.cfg, self.clock, said.append, root=self.app)
        self.assertEqual(res["result"], "updated")
        self.assertTrue(said and "0.3.0" in said[0])
        self.release("0.3.1")
        self.advance(3600)
        self.assertEqual(self.auto()["why"], "interval")
        self.advance(24 * 3600)
        self.assertEqual(self.auto()["result"], "updated")

    def test_check_only_does_not_delay_auto_update(self):
        self.assertEqual(update.run(self.app, self.db, self.cfg, self.clock, check=True)["result"], "available")
        self.assertIsNone(store.get_meta(self.db, "update_checked_at"))
        self.assertEqual(self.auto()["result"], "updated")

    def test_off_by_config_or_env_never_fetches(self):
        git(self.app, "remote", "set-url", "origin", os.path.join(self.tmp, "gone"))  # 真去取就会报 fetch
        self.cfg = self.write_config(update__auto="off")
        self.assertEqual(self.auto()["why"], "auto_off")
        self.cfg = self.write_config(update__auto="on")
        with mock.patch.dict(os.environ, {"STANDIN_AUTO_UPDATE": "off"}):
            self.assertEqual(self.auto()["why"], "auto_off")
        self.assertIsNone(store.get_meta(self.db, "update_note"))

    def test_git_env_cannot_redirect(self):
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        git(other, "init", "-q")
        with mock.patch.dict(os.environ, {"GIT_DIR": os.path.join(other, ".git"), "GIT_WORK_TREE": other}):
            self.assertEqual(self.auto()["result"], "updated")
        self.assertEqual(update.version_of(self.app), "0.3.0")


class LoopReexec(TickCase):
    def test_tick_ends_after_update_and_run_reexecs(self):
        self.aming_says("周五的会改到几点？")
        with mock.patch.object(update, "auto", return_value={"result": "updated"}) as auto:
            rc, _ = self.tick()
            self.assertEqual(rc, 0)
            self.assertEqual(self.world.send_calls(), [])  # 这一轮什么都没做
            self.assertFalse(self.rows("SELECT 1 FROM messages"))
            calls = []
            out = io.StringIO()
            rc = loop.run(self.cfg, self.clock, self.lk, out=out, rounds=5, reexec=calls.append)
        self.assertEqual(rc, 0)
        self.assertEqual((len(calls), auto.call_count), (1, 2))  # 升级那一轮之后不再开新一轮
        self.assertEqual(calls[0][0], sys.executable)
        self.assertIn("已自动升级", out.getvalue())


class HoldOnUncheckedVersion(TickCase):
    """程序目录停在没过自检（或没跑成自检）的版本上：不派工人、不发送，批准过的草稿也不发；口令和给机主的通知照常。"""
    mode = "notify"

    def test_no_agent_and_no_send_until_sorted_out(self):
        # 第二条要有内容：六小时里第二句「不在、回来会看」不会再发（见 test_repeat）
        self.script({"mode": "auto"}, {"mode": "auto", "text": "接口文档在公共盘的接口目录里，看第三节。"})
        first = self.aming_says("周五的会改到几点？")
        self.tick()
        self.world.owner_commands_bot("发 1")
        store.record_mode(self.db, "live", self.clock.now(), "test")
        calls = len(self.agent_calls())
        with mock.patch.object(update, "auto", return_value={"result": "skipped", "why": "dirty", "hold": True}):
            second = self.aming_says("在吗")
            for _ in range(2):
                _, out = self.tick()
            self.assertIn("不派工人、不发送", out)
            text = io.StringIO()
            loop.run(self.cfg, self.clock, self.lk, out=text, rounds=1)
        self.assertIn("不派工人、不发送", text.getvalue())
        self.assertEqual((len(self.agent_calls()), self.user_sends()), (calls, []))
        self.assertTrue(any("草稿 1" in c["stdin"] for c in self.bot_sends()[1:]))  # 「发 1」的回执照发给机主
        self.tick()
        self.assertEqual([len(self.world.replies_to(m)) for m in (first, second)], [1, 1])


class RestartAfterRollback(TickCase):
    def test_round_that_went_back_sends_nothing_and_run_restarts(self):
        """退回成功的那一轮，进程里载入的还是没过自检的代码：到此为止，换成旧版代码再跑。"""
        self.aming_says("周五的会改到几点？")
        with mock.patch.object(update, "auto", return_value={"result": "rolled_back", "restart": True}):
            self.tick()
            calls, out = [], io.StringIO()
            loop.run(self.cfg, self.clock, self.lk, out=out, rounds=5, reexec=calls.append)
        self.assertEqual((self.world.send_calls(), self.agent_calls(), len(calls)), ([], [], 1))
        self.assertIn("已退回原来的版本", out.getvalue())


class RunPicksUpNewCode(TickCase):
    def test_run_reexecs_when_code_on_disk_changed(self):
        calls = []
        with mock.patch.object(update, "version_of", return_value="9.9.9"), mock.patch.object(loop, "tick") as tick:
            rc = loop.run(self.cfg, self.clock, self.lk, out=io.StringIO(), rounds=3, reexec=calls.append)
        self.assertEqual((rc, len(calls), tick.call_count), (0, 1, 0))


class RunLoadedMixedFiles(TickCase):
    """常驻的 run 启动时载入了新旧混着的文件，版本号恰好没变；别处把文件收拾好以后，不能接着用混着的代码派工人、发送。"""

    def setUp(self):
        super().setUp()
        self.cfg.standin.tick_interval_s = 0
        self.app = os.path.join(self.tmp, "app")
        for d in ("data", "prompts"):
            os.makedirs(os.path.join(self.app, "src", "standin", d))
        self.write("__init__.py", '__version__ = "%s"\n' % __version__)
        self.write("loop.py", "新版\n")
        for name in os.listdir(worker.PROMPT_DIR):
            self.write(os.path.join("prompts", name), "提示词\n")
        code_of = getattr(update, "code_of", lambda root: None)
        for name, value in (("ROOT", self.app), ("LOADED", code_of(self.app))):
            p = mock.patch.object(update, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)

    def write(self, name, text):
        with open(os.path.join(self.app, "src", "standin", name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

    def test_run_restarts_after_someone_else_put_the_files_back(self):
        self.aming_says("周五的会改到几点？")
        rounds = []

        def auto(*args, **kw):
            rounds.append(1)
            if len(rounds) < 3:
                return {"result": "skipped", "why": "dirty", "hold": True}
            self.write("loop.py", "旧版\n")  # 两轮之间：用户删了锁，手动跑过 ./standin update 或 git reset，标记也清了
            return {"result": "skipped", "why": "interval"}
        calls, out = [], io.StringIO()
        with mock.patch.object(update, "auto", auto):
            loop.run(self.cfg, self.clock, self.lk, out=out, rounds=5, reexec=calls.append)
        self.assertEqual((self.world.send_calls(), self.agent_calls()), ([], []))
        self.assertEqual((len(rounds), len(calls)), (3, 1))
        self.assertIn("重新启动", out.getvalue())
        self.assertNotIn("没有跑完", out.getvalue())

    def test_single_round_ends_when_files_changed_under_it(self):
        mid = self.aming_says("周五的会改到几点？")
        self.write(os.path.join("data", "holding.txt"), "改过的词表\n")
        self.tick()
        self.assertEqual((self.world.send_calls(), self.agent_calls()), ([], []))
        update.LOADED = update.code_of(self.app)  # 下一轮是新起的进程，载入的就是现在的文件
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def changed_prompt(self, name):
        """提示词一个进程只读一次：升级或别人换了提示词，不能接着用旧的那份派工人、发送。"""
        mid = self.aming_says("周五的会改到几点？")
        self.write(os.path.join("prompts", name), "改过的\n")
        self.tick()
        self.assertEqual((self.world.send_calls(), self.agent_calls()), ([], []))
        update.LOADED = update.code_of(self.app)  # 下一轮是新起的进程
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_changed_prompt_text_ends_the_round_too(self):
        self.changed_prompt("core.zh.md")

    def test_changed_prompt_frame_ends_the_round_too(self):
        self.changed_prompt("frame.json")

    def test_unreadable_prompt_holds_the_round(self):
        """读不出的提示词会被当成空的：宁可停住，也不派一个没有规则的工人。只有机主收到一次通知。"""
        self.aming_says("周五的会改到几点？")
        path = os.path.join(self.app, "src", "standin", "prompts", "core.zh.md")
        os.remove(path)
        os.makedirs(path)  # 同名目录，在哪个系统上都打不开
        self.tick()
        self.assertEqual(update.code_state(), "unreadable")
        self.assertEqual((self.user_sends(), self.agent_calls()), ([], []))
        self.assertEqual(len(self.rows("SELECT 1 FROM notices WHERE key LIKE 'alert:code_unreadable:%'")), 1)

    def test_missing_prompt_holds_even_after_a_restart(self):
        """少了一份提示词，重启也补不回来：新进程照样停住，不能带着空的规则代回。放回去就接着跑。"""
        mid = self.aming_says("周五的会改到几点？")
        os.remove(os.path.join(self.app, "src", "standin", "prompts", "core.zh.md"))
        for _ in range(2):
            self.tick()
            update.LOADED = update.code_of(self.app)
        self.assertEqual((self.user_sends(), self.agent_calls()), ([], []))
        self.write(os.path.join("prompts", "core.zh.md"), "提示词\n")
        update.LOADED = update.code_of(self.app)
        self.tick()
        self.assertEqual(len(self.world.replies_to(mid)), 1)

    def test_files_the_program_never_reads_do_not_count(self):
        """编辑器和系统留下的文件不是程序的一部分：不停、不重启。"""
        for name in (".editor-cache.json", "core.zh.md~", "notes.md", "._core.zh.md"):
            self.write(os.path.join("prompts", name), "x\n")
        for name in (".loop.py", "._loop.py", os.path.join("data", "._holding.txt")):
            self.write(name, "x\n")
        self.assertEqual(update.code_state(), "same")

    def test_every_file_the_program_ships_is_compared(self):
        """拿真的 src/standin 逐个改：以后加了新的子目录或新的文件类型，忘了算进来，这里就不过。"""
        real, app = os.path.dirname(os.path.abspath(update.__file__)), os.path.join(self.tmp, "real")
        top = os.path.join(app, "src", "standin")
        shutil.copytree(real, top, ignore=shutil.ignore_patterns("__pycache__", ".*"))
        files = [os.path.join(d, n) for d, _, names in os.walk(top) for n in names]
        self.assertGreater(len(files), 20)
        before, missed = update.code_of(app), []
        self.assertIsNotNone(before)
        for path in files:
            with open(path, "rb") as f:
                old = f.read()
            with open(path, "ab") as f:
                f.write(b"\n")
            if update.code_of(app) == before:
                missed.append(os.path.relpath(path, top))
            with open(path, "wb") as f:
                f.write(old)
        self.assertEqual(missed, [])
        self.assertEqual(update.code_of(app), before)

    def test_no_restart_while_the_upgrade_is_on_hold(self):
        """停住时磁盘上的可能是坏的：换过去连通知都发不出，所以留在现在的进程里，只是不派工人、不发送。"""
        self.aming_says("周五的会改到几点？")
        self.write("loop.py", "写了一半\n")
        calls, held = [], lambda *args, **kw: {"result": "skipped", "why": "dirty", "hold": True}
        with mock.patch.object(update, "auto", held):
            loop.run(self.cfg, self.clock, self.lk, out=io.StringIO(), rounds=2, reexec=calls.append)
        self.assertEqual(update.code_state(), "moved")
        self.assertEqual((calls, self.world.send_calls(), self.agent_calls()), ([], [], []))

    def test_caches_do_not_cause_restarts(self):
        self.write("loop.cpython-39.pyc", "缓存")
        self.assertEqual(update.code_state(), "same")

    def test_unreadable_files_hold_the_round_and_the_owner_is_told_once(self):
        """说不准磁盘上是什么：不派工人、不发送，也不重启（换过去可能起不来）；读得出了照常接着跑。"""
        mid = self.aming_says("周五的会改到几点？")
        calls, out = [], io.StringIO()
        with mock.patch.object(update, "ROOT", os.path.join(self.tmp, "gone")):
            loop.run(self.cfg, self.clock, self.lk, out=out, rounds=3, reexec=calls.append)
        self.assertEqual((calls, self.world.replies_to(mid), self.agent_calls()), ([], [], []))
        self.assertIn("读不出", out.getvalue())
        told = [r[0] for r in self.db.execute("SELECT text FROM notices WHERE key LIKE 'alert:code_unreadable:%'")]
        self.assertEqual(len(told), 1, told)
        self.assertNotIn(self.tmp, told[0])  # 不把本机路径写进飞书
        count = lambda: self.rows("SELECT count(*) FROM notices WHERE key LIKE 'alert:code_unreadable:%'")[0][0]  # noqa: E731
        with mock.patch.object(update, "auto", lambda *args, **kw: {"result": "skipped", "why": "dirty", "hold": True}):
            self.tick()  # 又碰上升级停住：没去比，不能说「读得出了」
        self.assertEqual(count(), 1)
        self.tick()
        self.assertEqual((len(self.world.replies_to(mid)), count()), (1, 2))  # 恢复了也说一声

    def test_restart_waits_for_the_next_interval(self):
        """文件要是一直有人在改，新进程第一轮就又不一样：隔满一个间隔再重启，不空转。"""
        self.cfg.standin.tick_interval_s = 1
        self.write("loop.py", "旧版\n")
        calls, t0 = [], time.monotonic()
        loop.run(self.cfg, self.clock, self.lk, out=io.StringIO(), rounds=5, reexec=lambda argv: calls.append(time.monotonic() - t0))
        self.assertEqual(len(calls), 1)
        self.assertGreaterEqual(calls[0], 1)

    def test_files_that_keep_changing_are_told_to_the_owner_once(self):
        mid = self.aming_says("周五的会改到几点？")
        told = lambda: self.rows("SELECT text FROM notices WHERE key LIKE 'alert:code_moving:%'")  # noqa: E731
        for n in range(1, 8):  # 每一轮都是新进程，载入以后文件又变了
            self.write("loop.py", "第 %d 次改\n" % n)
            self.tick()
            self.assertEqual(len(told()), int(n >= loop.MOVED_ALERT), n)
            update.LOADED = update.code_of(self.app)
        self.assertEqual((self.world.replies_to(mid), self.agent_calls()), ([], []))
        self.assertIn("一直在变", self.bot_sends()[0]["stdin"])
        self.tick()  # 不变了：照常代回，说一声
        self.assertEqual((len(self.world.replies_to(mid)), len(told())), (1, 2))
        self.write("loop.py", "隔了一阵又改一次\n")
        self.tick()
        self.assertEqual(len(told()), 2)  # 重新数，只改一次不算

    def test_unreadable_at_startup(self):
        """启动时就读不出：现在读得出了就换成现在的，还读不出就停住，不管是文件还是目录读不出。
        程序不是从 src/standin 下跑的没法比，照常跑，不会每轮都停。"""
        with mock.patch.object(update, "LOADED", None):
            self.assertEqual(update.code_state(), "moved")
            with mock.patch.object(update, "ROOT", os.path.join(self.tmp, "gone")):
                self.assertEqual(update.code_state(), "unreadable")
                with mock.patch.object(update, "IN_PLACE", False):
                    self.assertEqual(update.code_state(), "same")


class Commands(UpdateCase):
    def cli(self, *args):
        from test_cli import CliCase
        return CliCase.cli(self, *args)

    def test_update_check_and_update_by_hand_even_with_auto_off(self):
        self.release("0.3.0")
        with mock.patch.object(update, "ROOT", self.app):
            rc, out = self.cli("update", "--check")
            self.assertEqual(rc, 0)
            self.assertIn("有新版本 0.3.0", out)
            self.assertEqual(update.version_of(self.app), "0.2.0")
            rc, out = self.cli("update")
            self.assertIn("已自动升级到 0.3.0", out)
            rc, out = self.cli("status")
        self.assertIn("自动升级：已自动升级到 0.3.0", out)
        self.assertEqual(self.db.execute("SELECT count(*) FROM notices").fetchone()[0], 0)  # 升级成功不发通知

    def test_check_only_keeps_the_instructions_while_stuck(self):
        """升级停住、等人处理文件时跑 update --check：说明上次还没做完；status 里仍写着是哪个文件、怎么处理，什么都不动。"""
        self.release("0.3.0")
        with mock.patch.object(update, "ROOT", self.app):
            with mock.patch.object(update, "_selfcheck", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.run_update()  # 换好了文件、还没自检就被停
            with open(os.path.join(self.app, "standin"), "a", encoding="utf-8", newline="\n") as f:
                f.write("# 我改的\n")
            self.cli("update")
            _, before = self.cli("status")
            head = self.head()
            rc, out = self.cli("update", "--check")
            _, after = self.cli("status")
        line = lambda text: [x for x in text.splitlines() if x.startswith("自动升级：")]  # noqa: E731
        self.assertIn("没有动它们：standin", line(before)[0])
        self.assertEqual((rc, line(after)), (0, line(before)))
        self.assertIn("上次自动升级还没做完", out)
        self.assertEqual((self.head(), bool(store.get_meta(self.db, "update_pending"))), (head, True))

    def test_selfcheck_reads_db_without_writing_and_refuses_newer_db(self):
        rc, out = self.cli("selfcheck")
        self.assertEqual(rc, 0)
        self.assertIs(json.loads(out.strip().splitlines()[-1])["ok"], True)
        self.db.execute("PRAGMA user_version = %d" % (len(store.MIGRATIONS) + 1))
        rc, out = self.cli("selfcheck")
        self.assertEqual(rc, 1)
        self.assertIs(json.loads(out.strip().splitlines()[-1])["ok"], False)
