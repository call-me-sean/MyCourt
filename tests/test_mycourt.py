"""Exercise the real scan, clip encoder and library without any private video."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import court
import cv2
import editlog
import numpy as np
import portraits
import vision


def fixture(dest):
    """A static backboard and two orange discs crossing the ROI, no audio."""
    writer = cv2.VideoWriter(str(dest), cv2.VideoWriter_fourcc(*"mp4v"), 30, (960, 540))
    if not writer.isOpened():
        raise RuntimeError("无法生成合成测试录像")
    try:
        for frame in range(300):
            img = np.full((540, 960, 3), 50, np.uint8)
            cv2.rectangle(img, (468, 187), (492, 200), (255, 255, 255), 2)
            cv2.line(img, (465, 200), (495, 200), (50, 80, 215), 2)
            for event in (120, 240):
                if abs(frame - event) <= 13:
                    cv2.circle(img, (480, 220 + (frame - event) * 4), 9, (0, 84, 245), -1)
            writer.write(img)
    finally:
        writer.release()


def decode(movie):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(movie),
            "-map",
            "0:v",
            "-map",
            "0:a",
            "-f",
            "null",
            "-",
        ],
        check=True,
    )


class MyCourtTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="MyCourt 测试 ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.enterContext(patch.object(court, "ROOT", self.base / "任务"))
        self.src = self.base / "2026-01-01 测试.mp4"
        fixture(self.src)

    def test_personal_highlights(self):
        def run(*args):
            with patch.object(sys, "argv", ["vision.py", *map(str, args)]):
                vision.main()

        run("start", "--personal", "--video", self.src)
        (p,) = court.ROOT.iterdir()
        key = p.name
        w = p / "视觉复核"
        self.assertFalse((w / "概览.json").exists())
        with self.assertRaises(ValueError):
            run("overview", key)
        with self.assertRaises(ValueError):
            run("target-confirm", key)
        # A manual rectangle can be selected even when automatic detection finds nothing.
        run("target-pick", key, 2, .2, .2, .2, .5)
        run("target-undo", key)
        run("target-pick", key, 3, .4, .2, .2, .5)
        run("target-confirm", key)
        target = court.read(w / "目标球员.json")
        self.assertTrue(target["ready"])
        self.assertEqual(len(target["references"]), 1)
        self.assertTrue((w / target["references"][0]["file"]).is_file())
        with self.assertRaises(ValueError):
            run("target-undo", key)
        run("overview", key)
        court.put(w / "全场.json", {"task": key, "note": "test", "views": [[0, 960, 400]], "play": [[0.2, 9.8]]})
        run("scan", key, "--cpu")
        candidates = court.read(w / "候选.json")
        shots = candidates["shots"]
        self.assertGreaterEqual(len(shots), 2)
        my_shot = min(shots, key=lambda r: abs(r["t"] - 4))["id"]
        run("screen", key)
        self.assertFalse((w / "逐球").exists())
        run("sheets", key, "--lo", my_shot, "--hi", my_shot)
        run("gaps", key)
        court.put(w / "区间结论.json", {"task": key, "notes": {str(r["id"]): "test" for r in candidates["gaps"]}})
        court.put(w / "穿搭.json", {"A": "我的进球"})
        court.put(w / "结论-001.json", {"task": key, "shots": [[r["id"], "A" if r["id"] == my_shot else "!"] for r in shots]})
        run("check", key)
        # A personal task also validates when the selected player made no baskets.
        decisions = w / "结论-001.json"
        saved = court.read(decisions)
        court.put(decisions, {"task": key, "shots": [[r["id"], "!"] for r in shots]})
        run("check", key)
        court.put(decisions, saved)
        run("publish", key)
        self.assertEqual(len(court.read(p / "task.json")["rows"]), 1)
        self.assertEqual(len(list((p / "缓存").glob("*.mp4"))), 1)

    def test_workflow(self):
        def run(*args):
            with patch.object(sys, "argv", ["vision.py", *map(str, args)]):
                vision.main()

        put, read = court.put, court.read
        original = self.src.read_bytes()
        run("start", "--video", self.src)
        (p,) = court.ROOT.iterdir()
        k = p.name
        w = p / "视觉复核"
        run("status", k)
        run("detail", k, 3, 5)
        with self.assertRaises(ValueError):
            run("scan", k, "--cpu")
        plan = {"task": k, "note": "合成测试片段", "views": [[0, 960, 400]], "play": [[0.2, 9.8]]}
        for invalid in (dict(plan, task="other"), dict(plan, play=[[0, 5], [4, 7]])):
            put(w / "全场.json", invalid)
            with self.assertRaises(ValueError):
                run("scan", k)
        put(w / "全场.json", plan)
        run("scan", k, "--cpu")
        m = read(w / "候选.json")
        self.assertFalse((p / "缓存").exists())
        self.assertTrue(m["gaps"])
        hits = [min(m["shots"], key=lambda r: abs(r["t"] - t)) for t in (4, 8)]
        for r, t in zip(hits, (4, 8)):
            self.assertLess(abs(r["t"] - t), 0.3)
        with self.assertRaises(ValueError):
            run("add", k, 4)
        run("add", k, 1)
        with self.assertRaises(ValueError):
            run("check", k)
        run("gaps", k)
        run("sheets", k)
        put(w / "穿搭.json", {"P": "粉色短袖"})
        records = [
            [r["id"], "P" if r == hits[0] else "?" if r == hits[1] else "-"]
            for r in read(w / "候选.json")["shots"]
        ]
        put(w / "结论-01.json", {"task": k, "shots": records})
        with self.assertRaises(ValueError):
            run("check", k)
        put(
            w / "区间结论.json",
            {"task": k, "notes": {str(g["id"]): "测试片段边界" for g in m["gaps"]}},
        )
        put(w / "全场.json", dict(plan, note="误改"))
        with self.assertRaises(ValueError):
            run("check", k)
        put(w / "全场.json", plan)
        run("check", k)
        self.assertFalse((p / "缓存").exists())
        run("publish", k)
        with self.assertRaises(ValueError):
            run("publish", k)
        self.assertEqual(read(p / "task.json")["names"], {"A": "粉色短袖"})
        self.assertEqual(len(list((p / "缓存").glob("*.mp4"))), 2)
        ids = [hit["id"] for hit in hits]
        dest = self.base / "example.mp4"
        court.export(p, ids[::-1], "mix", dest)
        with self.assertRaises(FileExistsError):
            court.export(p, ids, "mix", dest)
        decode(dest)
        self.assertAlmostEqual(court.info(dest)["duration"], 14, delta=0.05)
        package = self.base / "players.zip"
        court.export(p, ids, "players", package)
        with zipfile.ZipFile(package) as z:
            self.assertEqual(len(z.namelist()), 2)
            self.assertIsNone(z.testzip())
            for name in z.namelist():
                decode(z.extract(name, self.base))
        snap = (p / "task.json").read_bytes()
        run("start", "--source", k)
        q = next(f for f in court.ROOT.iterdir() if f != p)
        self.assertEqual(read(q / "视觉复核/旧时间.json"), [r["t"] for r in hits])
        self.assertEqual((p / "task.json").read_bytes(), snap)
        self.assertEqual(original, self.src.read_bytes())

    def test_log_lifecycle(self):
        base, src = self.base, self.src

        def call(*args, fail=False):
            proc = subprocess.run(
                [sys.executable, str(Path(court.__file__)), *map(str, args)],
                env=dict(os.environ, COURT_PROJECT=str(base)),
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode != 0, fail, (args, proc.stdout, proc.stderr))
            return proc.stdout.strip()

        p = court.new(src)
        key = p.name
        log = base / "剪辑日志" / key
        assert court.read(p / "task.json")["title"] == "2026-01-01录像"
        assert court.recording_date(Path("VID_20260503_123456.mov")) == "2026-05-03"
        assert court.recording_date(Path("球场2026年4月5日.mp4")) == "2026-04-05"
        assert court.recording_date(Path("录像.mov"), "2026-05-01T12:00:00") == "2026-05-01"
        assert log.is_dir() and (log / "原片指纹.txt").exists()
        (p / "视觉复核" / "笔记-001.md").write_text("实测")
        (p / "视觉复核" / "图片.jpg").write_bytes(b"not archived")
        # Seed a published entry with the same backend used by the publication pipeline.
        court.accept(
            p, {"task": key, "groups": {"P": "白衣"}, "shots": [{"id": 1, "t": 5, "group": "P"}]}
        )
        meta = court.read(p / "task.json")
        completed = meta["completed"]
        assert completed >= meta["created"]
        (p / "勾选.json").write_text('{"ids":[1]}')
        call("tag", key, "[1]", "黑背心")
        call("export", key, "[1]", "mix", base / "导出.mp4")
        group = court.read(p / "task.json")["rows"][0]["g"]
        court.put(
            base / "candidates.json", {"task": key, "candidates": [[1, 48, 800, 450, 210, 300]]}
        )
        portraits.apply(p, base, {group: 1})
        poster = Path("封面") / f"人物-{group}.jpg"
        portrait = (p / poster).read_bytes()
        assert portrait and (log / "视觉复核/人物缩略图.json").exists()
        assert not list(log.rglob("*.mp4")) and not list(log.rglob("*.jpg"))
        assert "黑背心" in (log / "剪辑点.md").read_text()
        assert (log / "视觉复核/笔记-001.md").read_text() == "实测"
        assert (log / "导出.jsonl").read_bytes() == (p / "导出.jsonl").read_bytes()
        assert (log / "勾选.json").read_bytes() == (p / "勾选.json").read_bytes()
        assert (log / "task.json").read_bytes() == (p / "task.json").read_bytes()
        call("restore-log", key, src, fail=True)
        # Simulate the app's pre-trash sync, task move and source relocation.
        call("save-log", key)
        p.rename(base / "旧任务")
        src = src.rename(base / "已找回.mp4")
        os.utime(src, (1000000000, 1000000000))
        wrong = base / "别的场次.mp4"
        shutil.copyfile(src, wrong)
        with wrong.open("r+b") as stream:
            stream.seek(src.stat().st_size // 2)
            byte = stream.read(1)
            stream.seek(-1, 1)
            stream.write(bytes([byte[0] ^ 1]))
        call("restore-log", key, wrong, fail=True)
        assert not p.exists()
        call("restore-log", key, src)
        data = court.read(p / "task.json")
        assert data["completed"] == completed
        assert (p / poster).read_bytes() == portrait
        assert data["stage"] == "可选球" and data["names"][data["rows"][0]["g"]] == "黑背心"
        assert court.read(p / "勾选.json") == {"ids": [1]} and data["src"] == str(src.resolve())
        assert (p / "封面/1.jpg").is_file()
        subprocess.run(
            ["ffmpeg", "-v", "error", "-xerror", "-i", str(p / "缓存/1.mp4"), "-f", "null", "-"],
            check=True,
        )
        src = src.rename(base / "再次移动.mp4")
        call("relink", key, wrong, fail=True)
        assert court.read(p / "task.json") == data
        call("relink", key, src)
        assert court.read(log / "task.json")["src"] == str(src.resolve())
        assert court.read(log / "task.json")["rows"] == data["rows"]
        # Explicit deletion should not undo itself on later changes.
        (p / editlog.DISABLED).touch()
        log.rename(base / "旧日志")
        call("tag", key, "[1]", "蓝衣")
        call("sync-logs")
        call("save-log", key)
        assert not log.exists() and (p / "缓存/1.mp4").is_file()
        call("enable-log", key)
        assert "蓝衣" in (log / "剪辑点.md").read_text() and not (p / editlog.DISABLED).exists()
        log.rename(base / "新日志")
        log.symlink_to(base / "旧日志", target_is_directory=True)
        call("save-log", key, fail=True)
        assert "蓝衣" not in (base / "旧日志/剪辑点.md").read_text()
