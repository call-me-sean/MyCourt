"""Scan a model-specified court view. Cache signals, never discard a scene by head count."""

import hashlib
import itertools
import json
import math
import subprocess as sp

import cv2
import numpy as np
from scipy.ndimage import maximum_filter1d, median_filter
from scipy.signal import find_peaks


def red(im):
    b, g, r = cv2.split(im)
    return ((cv2.subtract(r, g) > 19) & (cv2.subtract(r, b) > 16)).astype("uint8")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def plan_for(p, w, d):
    require((w / "全场.json").is_file(), "先看全场图，再提交全场.json")
    plan = json.loads((w / "全场.json").read_text())
    require(plan.get("task") == p.name, "全场判断不属于本任务")
    require(
        isinstance(plan.get("note"), str) and plan["note"].strip(), "请描述实际看到的场上活动与机位"
    )
    for name in ["views", "play"]:
        items = plan.get(name)
        require(isinstance(items, list) and items, "请给出机位和可能比赛的时段")
        prev = -1
        for row in items:
            require(
                isinstance(row, list)
                and len(row) == (3 if name == "views" else 2)
                and all(type(v) in (int, float) and math.isfinite(v) for v in row),
                "分段格式错误",
            )
            require(prev <= row[0] < d["duration"] and row[0] >= 0, "分段重叠或时间越界")
            if name == "views":
                t, x, y = row
                require(
                    t > prev and type(x) == type(y) == int and 120 <= x <= 1800 and 94 <= y <= 934,
                    "筐心坐标或时间有误",
                )
                prev = t
            else:
                require(row[0] < row[1] <= d["duration"] + 0.001, "比赛时段越界")
                prev = row[1]
    require(plan["views"][0][0] == 0, "机位从 0 秒开始，全片扫描")
    return plan


def decode(src, start, stop, cx, cy, hw, settle=0):
    # Crop after autorotation. The same normalized canvas is used by the evidence sheets.
    L = max(0, min(1600, (cx - 160) // 2 * 2))
    T = max(0, min(800, (cy - 130) // 2 * 2))
    args = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "4"]
    if hw:
        args += ["-hwaccel", "videotoolbox"]
    args += [
        "-ss",
        str(start),
        "-i",
        str(src),
        "-t",
        str(stop - start),
        "-an",
        "-vf",
        f"scale=1920:1080,crop=320:280:{L}:{T},fps=30,format=bgr24",
        "-f",
        "rawvideo",
        "-",
    ]
    x, y = cx - L, cy - T
    conf = 0.0
    template = None
    rows = []
    with sp.Popen(args, stdout=sp.PIPE) as proc:
        try:
            while True:
                raw = proc.stdout.read(320 * 280 * 3)
                if not raw:
                    break
                require(len(raw) == 320 * 280 * 3, "解码截断")
                im = np.frombuffer(raw, np.uint8).reshape(280, 320, 3)
                if len(rows) % 15 == 0 and len(rows) >= settle * 30:
                    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
                    if template is None:
                        template = gray[y - 49 : y + 34, x - 35 : x + 35].copy()
                    _, conf, _, (u, v) = cv2.minMaxLoc(
                        cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED)
                    )
                    if conf > 0.60 and 46 <= u + 35 < 274 and 50 <= v + 49 < 210:
                        x, y = u + 35, v + 49
                roi = im[y - 40 : y + 70, x - 45 : x + 45]
                c = red(roi)
                g = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
                rows.append(
                    [
                        x + L,
                        y + T,
                        conf,
                        cv2.countNonZero(c[5:35, 16:74]),
                        cv2.countNonZero(c[49:68, 27:63]),
                        cv2.countNonZero(c[68:93, 23:67]),
                        cv2.countNonZero(c[83:109, 11:79]),
                        cv2.countNonZero(cv2.compare(g[52:76, 30:60], 140, cv2.CMP_GT)),
                        cv2.countNonZero(cv2.compare(g[79:95, 17:73], 140, cv2.CMP_GT)),
                    ]
                )
        except BaseException:
            proc.kill()
            raise
        require(
            proc.wait() == 0 and len(rows) >= max(1, round((stop - start) * 30) - 3), "视频解码异常"
        )
    return np.array(rows, dtype=np.float32)


def signals(src, w, d, plan, hardware=True):
    cache = w / "信号"
    cache.mkdir(exist_ok=True)
    output = []
    for i, (t, x, y) in enumerate(plan["views"]):
        end = plan["views"][i + 1][0] if i + 1 < len(plan["views"]) else d["duration"]
        # Overlap at camera transitions so a shot can straddle the boundary.
        start = max(0, t - 2)
        stop = min(end + 2, d["duration"])
        parts = []
        while start < stop:
            finish = min(stop, start + 300)
            if stop - finish < 1:
                finish = stop
            # A transition starts with overlap from the previous camera. Do not learn
            # the new backboard template from those frames.
            settle = min(t - start + 1, (finish - start) / 2) if start < t else 0
            key = hashlib.sha256(
                str((3 if settle else 2, d["size"], d["mtime"], start, finish, x, y)).encode()
            ).hexdigest()[:24]
            f = cache / (key + ".npy")
            if not f.exists():
                try:
                    arr = decode(src, start, finish, x, y, hardware, settle)
                except ValueError:
                    if not hardware:
                        raise
                    print("硬件解码不可用，改用软件解码", flush=True)
                    hardware = False
                    arr = decode(src, start, finish, x, y, False, settle)
                temp = f.with_suffix(".tmp")
                with temp.open("wb") as fp:
                    np.save(fp, arr)
                temp.replace(f)
            rows = np.load(f, allow_pickle=False)
            print("扫描至", round(finish, 1), "秒", len(rows), "帧", flush=True)
            parts.append(rows)
            start = finish
        output.append((max(0, t - 2), t, end, np.vstack(parts)))
    return output


def responses(a):
    """Independent colour / motion proposals. Scores rank work, not goal probabilities."""
    _, _, _, up, mid, low, out, white, mesh = a.T

    def peak(v, left, right):
        return maximum_filter1d(
            v, left + right + 1, origin=(left + right) // 2 - right, mode="nearest"
        )

    change = abs(white - median_filter(white, 61))
    middle = mid - median_filter(mid, 61)
    entry = peak(up, 25, 1)
    through = peak(middle, 14, 1)
    exit_ = peak(out, 0, 7)
    swing = peak(change, 10, 7)
    broad = ((low >= 65) & ((through > 32) | (entry > 80) | (swing > 80))) | (
        (swing > 130) & (entry > 110) & ((mesh > 45) | (middle > 64))
    )
    score = (
        sum(
            np.clip(v / n, 0, 1)
            for v, n in [(through, 100), (low, 240), (exit_, 240), (entry, 250), (swing, 145)]
        )
        + 0.0005 * low
    )
    return broad, score


def rim(views, t):
    return next((x, y) for start, x, y in reversed(views) if start <= t)


def propose(plan, segments, extra=()):
    shots = []
    backup = []
    checks = []

    def add(t, x, y, kind, score):
        t = round(float(t), 3)
        in_play = any(a <= t <= b for a, b in plan["play"])
        shots.append(
            {
                "t": t,
                "x": int(x),
                "y": int(y),
                "kind": kind,
                "play": in_play,
                "score": round(float(score), 2),
            }
        )

    for offset, start, end, a in segments:
        broad, score = responses(a)
        selected = find_peaks(score * broad, height=0.1, distance=21)[0]
        for i in selected:
            t = offset + i / 30
            if start <= t < end:
                add(t, *a[i, :2], "主候选" if score[i] >= 4.2 else "弱候选", score[i])
        for i in find_peaks(score, height=1.7, distance=45)[0]:
            t = offset + i / 30
            if start <= t < end:
                backup.append((float(score[i]), t, *a[i, :2]))
        # Poor alignment for 3s or more must be inspected, even outside the play ranges.
        edges = np.flatnonzero(np.diff(np.r_[0, (a[:, 2] < 0.60).astype(int), 0]))
        for lo, hi in edges.reshape(-1, 2):
            left = max(start, offset + lo / 30)
            right = min(end, offset + hi / 30)
            if right - left >= 3:
                checks.append((left, right, "跟踪丢失"))
    for t in extra:
        if not any(abs(t - r["t"]) <= 0.4 for r in shots):
            add(t, *rim(plan["views"], t), "旧任务补充", 0)
    main = [r["t"] for r in shots if r["kind"] == "主候选"]
    for lo, hi in plan["play"]:
        ticks = [lo] + sorted(t for t in main if lo < t < hi) + [hi]
        for left, right in itertools.pairwise(ticks):
            if right - left >= 65:
                checks.append((left, right, "比赛空档"))
    for t, *_ in plan["views"][1:]:
        checks.append((max(0, t - 8), min(segments[-1][2], t + 8), "机位变化"))
    # Inspect both sides of coarse 45s boundaries even if the model was too conservative.
    for t in sorted({t for interval in plan["play"] for t in interval}):
        if 0 < t < segments[-1][2] - 0.01:
            checks.append((max(0, t - 23), min(segments[-1][2], t + 23), "比赛边界"))
    gaps = []
    for start, end, label in sorted(checks):
        while end - start > 0.001:
            stop = min(end, start + 90)
            # Lower the threshold locally. Promote weak events into the same required review queue.
            possible = sorted((x for x in backup if start <= x[1] < stop), reverse=True)
            found = []
            for score, t, x, y in possible:
                if any(abs(r["t"] - t) <= 0.55 for r in shots):
                    continue
                add(t, x, y, "空档补查", score)
                found.append(round(t, 3))
                if len(found) >= max(1, math.ceil((stop - start) / 30)):
                    break
            gaps.append(
                {
                    "id": len(gaps) + 1,
                    "start": round(start, 3),
                    "end": round(stop, 3),
                    "reason": label,
                    "extra": found,
                }
            )
            start = stop
    ordered = []
    for r in sorted(shots, key=lambda r: r["t"]):
        if ordered and r["t"] - ordered[-1]["t"] <= 0.4:
            if r["score"] > ordered[-1]["score"]:
                ordered[-1] = r
        else:
            ordered.append(r)
    for k, r in enumerate(ordered, 1):
        r["id"] = k
    return ordered, gaps
