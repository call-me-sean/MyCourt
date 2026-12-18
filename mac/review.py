"""Render evidence sheets and validate the visual decisions for one match."""

from collections import Counter

import court
import cv2
import numpy as np
from vision_scan import require


def write_image(path, im):
    ok, raw = cv2.imencode(".jpg", im, [cv2.IMWRITE_JPEG_QUALITY, 90])
    require(ok, "无法编码图片")
    temp = path.with_suffix(".writing")
    temp.write_bytes(raw)
    temp.replace(path)


def read(p):
    return court.read(p)


def paths(key):
    folder = court.folder(key)
    w = folder / "视觉复核"
    require(w.is_dir() and not w.is_symlink(), "仅可操作本技能新建的视觉复核任务")
    d = read(folder / "task.json")
    require(d["id"] == key, "任务元数据不符")
    return folder, w, d


def captures(src, times):
    cap = cv2.VideoCapture(str(src))
    try:
        for t in times:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, im = cap.read()
            require(ok, f"取帧失败 {t:.2f} 秒")
            yield cv2.resize(im, (1920, 1080)) if im.shape[:2] != (1080, 1920) else im
    finally:
        cap.release()


def overview(src, duration, w):
    # One image every 45 seconds. Use time labels to inspect active intervals and changes.
    times = list(np.arange(min(2, duration / 3), duration - 0.1, 45.0))
    frames = []
    for i, (s, img) in enumerate(zip(times, captures(src, times))):
        thumb = cv2.resize(img, (384, 216), interpolation=cv2.INTER_AREA)
        cv2.rectangle(thumb, (0, 0), (105, 26), (0, 0, 0), -1)
        cv2.putText(thumb, f"{s:.1f}s", (5, 20), 0, 0.55, (190, 255, 170), 1, cv2.LINE_AA)
        frames.append(thumb)
        if len(frames) == 12 or i + 1 == len(times):
            while len(frames) % 3:
                frames.append(np.zeros_like(thumb))
            write_image(
                w / f"场次-{i // 12 + 1:02d}.jpg",
                np.vstack([np.hstack(frames[j : j + 3]) for j in range(0, len(frames), 3)]),
            )
            frames = []


def evidence(src, duration, r, dir):
    # A contiguous decode per basket avoids independent seek drift across the net sequence.
    out = dir / f"{r['id']:04d}.jpg"
    if out.exists():
        return
    cap = cv2.VideoCapture(str(src))
    try:
        fps = cap.get(cv2.CAP_PROP_FPS)
        require(fps > 0, "视频帧率无效")
        t = r["t"]
        start = max(0, t - 2.9)
        cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)

        def pos(s):
            return max(0, min(round((t + s - start) * fps), int((duration - start) * fps) - 2))

        a = [pos(z) for z in [-2.5, -1.9, -1.55, -1.25, -0.96, -0.65]]
        b = [pos(z) for z in [-0.42, -0.28, -0.20, -0.13, -0.07, 0, 0.09, 0.2]]
        frames = {}
        for i in range(max(a + b) + 1):
            if not cap.grab():
                break
            if i in a or i in b:
                ok, im = cap.retrieve()
                if ok:
                    frames[i] = cv2.resize(im, (1920, 1080)) if im.shape[:2] != (1080, 1920) else im
        require(all(i in frames for i in a + b), "缺帧 " + str(r["id"]))
        wide = [
            cv2.resize(frames[i][120:1020], (640, 300), interpolation=cv2.INTER_AREA) for i in a
        ]
        net = []
        for i in b:
            im = frames[i]
            x, y = r["x"], r["y"]
            tile = im[max(0, y - 94) : y + 146, max(0, x - 120) : x + 120]
            net.append(cv2.resize(tile, (160, 160), interpolation=cv2.INTER_AREA))
        sheet = np.vstack([np.hstack(wide[j : j + 2]) for j in (0, 2, 4)] + [np.hstack(net)])
        cv2.putText(sheet, f"#{r['id']}   {t:.2f}s", (10, 30), 0, 0.85, (0, 0, 0), 5)
        cv2.putText(sheet, f"#{r['id']}   {t:.2f}s", (10, 30), 0, 0.85, (170, 255, 155), 2)
        write_image(out, sheet)
    finally:
        cap.release()


def validate(p, w, d):
    court.source(d)
    m = read(w / "候选.json")
    require(m["task"] == p.name, "候选清单来自另一场录像")
    groups = read(w / "穿搭.json")
    require(isinstance(groups, dict) and len(groups) <= 200, "穿搭格式错误")
    import re

    require(
        all(
            re.fullmatch("[A-Z]{1,4}", k) and type(v) is str and 0 < len(v.strip()) <= 40
            for k, v in groups.items()
        ),
        "穿搭编号或名称不合法",
    )
    require(len(groups) == len(set(groups.values())), "穿搭名重复")
    personal = d.get("personal", False)
    if personal:
        require(set(groups) <= {"A"}, "个人集锦只允许目标球员 A 分组")
    excluded = ["-"] + (["!"] if personal else [])
    todo = {r["id"]: r for r in m["shots"]}
    seen = {}
    for label in sorted(w.glob("结论-*.json")):
        batch = read(label)
        require(batch["task"] == p.name, "其他场次的结论 " + label.name)
        for k, g in batch["shots"]:
            require(type(k) is int and k in todo and k not in seen, "重复或无效编号 " + str(k))
            require(g in groups or g in ["?"] + excluded, "未知组别 " + str(g))
            seen[k] = g
    require(seen.keys() == todo.keys(), "尚未完成 " + str(sorted(todo.keys() - seen.keys())))
    rows = [{"id": k, "t": todo[k]["t"], "group": g} for k, g in seen.items() if g not in excluded]
    require(rows or personal, "没有保留项，不生成空任务")
    result = {
        "task": p.name,
        "groups": {k: n for k, n in groups.items() if k in seen.values()},
        "shots": sorted(rows, key=lambda r: r["t"]),
    }
    print("总候选", len(todo), "保留", len(rows), "分组", dict(Counter(seen.values())))
    return result
