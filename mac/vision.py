"""Local half of the visual-agent workflow. The caller reads images and submits decisions."""

import argparse
import concurrent.futures
import fcntl
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

import court
import cv2
import numpy as np
import review
import target
from vision_scan import plan_for, propose, require, rim, signals

read, put = court.read, court.put


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def stage(p, label):
    court.status(p, label)


def overview(p, w, d):
    src = court.source(d)
    stage(p, "正在抽取全场画面")
    review.overview(src, d["duration"], w)
    paths = sorted(w.glob("场次-*.jpg"))
    require(paths, "全场抽帧失败")
    put(
        w / "概览.json",
        {"task": p.name, "pages": [f.name for f in paths], "duration": d["duration"]},
    )
    stage(p, "等待模型标注比赛时段与机位")


def planned(p, w, d):
    require((w / "概览.json").exists(), "先执行 overview 并看全场")
    index = read(w / "概览.json")
    require(
        index["task"] == p.name
        and index["pages"]
        and all((w / f).is_file() for f in index["pages"]),
        "缺少概览图",
    )
    return plan_for(p, w, d)


def manifest(p, w, d):
    plan = planned(p, w, d)
    m = read(w / "候选.json")
    require(
        m["task"] == p.name and m["plan"] == digest(plan),
        "计划已修改或任务不符，需另开任务重新扫描",
    )
    require(
        read(w / "索引.json") == {"task": p.name, "hash": digest(m)}, "候选清单改变，请勿手工修改"
    )
    return m


def save(p, w, m):
    put(w / "候选.json", m)
    put(w / "索引.json", {"task": p.name, "hash": digest(m)})
    court.editlog.save(p)


def scan(p, w, d, cpu):
    src = court.source(d)
    plan = planned(p, w, d)
    if (w / "候选.json").exists():
        return summary(manifest(p, w, d), w)
    stage(p, "按全场判断扫描篮筐")
    data = signals(src, w, d, plan, not cpu)
    extra = read(w / "旧时间.json") if (w / "旧时间.json").exists() else []
    shots, gaps = propose(plan, data, extra)
    require(plan == planned(p, w, d), "扫描期间计划被修改，请重跑 scan")
    court.source(d)
    m = {"task": p.name, "plan": digest(plan), "shots": shots, "gaps": gaps}
    save(p, w, m)
    stage(p, "等待逐球与空档复核")
    summary(m, w)


def summary(m, w):
    seen = set()
    for f in w.glob("结论-*.json"):
        b = read(f)
        if b["task"] == m["task"]:
            seen.update(k for k, _ in b["shots"])
    print(
        "候选",
        len(m["shots"]),
        dict(Counter(r["kind"] for r in m["shots"])),
        "复查区间",
        len(m["gaps"]),
    )
    print("未提交编号", [r["id"] for r in m["shots"] if r["id"] not in seen])


def add(p, w, d, m, times):
    views = planned(p, w, d)["views"]
    for t in times:
        t = round(t, 3)
        require(
            0 <= t < d["duration"] and all(abs(q["t"] - t) > 0.4 for q in m["shots"]),
            "重复或时间越界",
        )
        x, y = rim(views, t)
        m["shots"].append(
            {"id": len(m["shots"]) + 1, "t": t, "x": x, "y": y, "kind": "模型补录", "play": True}
        )
    save(p, w, m)
    print(m["shots"][-len(times) :])


def interval(src, start, end, path):
    if path.exists():
        return
    secs = np.linspace(start, end, 12, endpoint=False) + (end - start) / 24
    frames = []
    for t, im in zip(secs, review.captures(src, secs)):
        tile = cv2.resize(im, (384, 216), interpolation=cv2.INTER_AREA)
        cv2.rectangle(tile, (0, 0), (115, 25), (0, 0, 0), -1)
        cv2.putText(tile, f"{t:.2f}s", (5, 19), 0, 0.55, (170, 255, 150), 1, cv2.LINE_AA)
        frames.append(tile)
    require(len(frames) == 12, "区间取帧不完整")
    review.write_image(path, np.vstack([np.hstack(frames[i : i + 3]) for i in range(0, 12, 3)]))


def detail(w, d, args):
    require(
        0 <= args.start < args.end <= d["duration"] and args.end - args.start <= 45,
        "请给出原片范围内不超过 45 秒的区间",
    )
    out = w / "细查"
    out.mkdir(exist_ok=True)
    path = out / f"{args.start:.3f}-{args.end:.3f}.jpg"
    interval(court.source(d), args.start, args.end, path)
    print(path)


def sheets(w, d, m, args):
    src = court.source(d)
    isgap = args.op == "gaps"
    screening = args.op == "screen"
    require(not screening or d.get("personal"), "仅个人集锦支持出手人筛选")
    out = w / ("区间" if isgap else "出手筛选" if screening else "逐球")
    out.mkdir(exist_ok=True)
    records = [r for r in m["gaps" if isgap else "shots"] if args.lo <= r["id"] <= args.hi]

    def render(r):
        if isgap:
            return interval(src, r["start"], r["end"], out / f"{r['id']:04d}.jpg")
        if screening:
            return target.shooter(src, d["duration"], r, out)
        review.evidence(src, d["duration"], r, out)

    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        for i, _ in enumerate(pool.map(render, records), 1):
            if i % 10 == 0:
                print(i, len(records), flush=True)
    print(out, len(records))


def validate(p, w, d, m):
    other = set()
    if d.get("personal"):
        target.ready(p, w, d)
        for f in w.glob("结论-*.json"):
            other.update(k for k, g in read(f)["shots"] if g == "!")
    for kind, folder in [("gaps", "区间"), ("shots", "逐球")]:
        missing = []
        for r in m[kind]:
            evidence_folder = "出手筛选" if kind == "shots" and r["id"] in other else folder
            if not (w / evidence_folder / f"{r['id']:04d}.jpg").is_file():
                missing.append(r["id"])
        require(not missing, f"{folder}图缺失 {missing[:15]}")
    if m["gaps"]:
        require((w / "区间结论.json").is_file(), "模型尚未提交区间结论.json")
        audit = read(w / "区间结论.json")
        require(audit["task"] == p.name, "区间结论串场")
        expected = {str(r["id"]) for r in m["gaps"]}
        notes = audit["notes"]
        require(
            set(notes) == expected
            and all(isinstance(n, str) and n.strip() for n in notes.values()),
            "区间结论不完整",
        )
    result = review.validate(p, w, d)
    for a, b in zip(result["shots"], result["shots"][1:]):
        require(
            b["t"] - a["t"] > 1.5,
            f"同一回合可能重复，请再看 {a['id']} 和 {b['id']}，只保留实际穿网",
        )
    return result


def run(args):
    if args.op == "start":
        old = None
        if args.source:
            where = court.folder(args.source)
            old = read(where / "task.json")
            src = court.source(old)
        else:
            src = Path(args.video).expanduser()
        p = court.new(src)
        args.task = p.name
        if args.personal:
            data = read(p / "task.json")
            data["personal"] = True
            put(p / "task.json", data)
        if old:
            times = {r["t"] for r in old["rows"] if not r.get("excluded")}
            put(p / "视觉复核/旧时间.json", sorted(times))
    p, w, d = review.paths(args.task)
    print("TASK", p.name, w, flush=True)
    require(
        d.get("vision") == court.VISION_SCHEMA,
        "该任务格式无法直接续做，请用 start --source 新建独立任务",
    )
    with (w / "任务锁").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("此场已有操作正在执行")
        d = read(p / "task.json")
        court.source(d)
        if d["rows"] or (d.get("personal") and d.get("reviewed")):
            require(args.op == "status", "已有结果，禁止重复发布。如缓存中断请使用 App 重建片段")
            print(d["stage"], len(d["rows"]), "个片段")
            return
        if args.op == "start" and d.get("personal"):
            stage(p, "等待用户选择目标球员")
            return
        if args.op == "target-frame":
            print(json.dumps(target.frame(p, w, d, args.time)))
            return
        if args.op in ("target-pick", "target-undo", "target-confirm"):
            target.select(p, w, d, args)
            return
        if args.op == "status" and d.get("personal") and not target.state(p, w, d)["ready"]:
            print("请在 MyCourt App 选人并确认后再继续")
            return
        target.ready(p, w, d)
        if args.op in ("start", "overview"):
            return overview(p, w, d)
        if args.op == "detail":
            return detail(w, d, args)
        if args.op == "scan":
            return scan(p, w, d, args.cpu)
        if args.op == "status" and not (w / "候选.json").exists():
            print("请继续", "overview" if not (w / "概览.json").exists() else "标注全场并执行 scan")
            return
        m = manifest(p, w, d)
        if args.op == "status":
            return summary(m, w)
        if args.op in ("sheets", "gaps", "screen"):
            return sheets(w, d, m, args)
        if args.op == "add":
            return add(p, w, d, m, args.seconds)
        result = validate(p, w, d, m)
        if args.op == "publish":
            put(w / "提交.json", result)
            if not result["shots"] and d.get("personal"):
                d.update(reviewed=True, completed=time.time(), stage="无可选进球")
                put(p / "task.json", d)
                stage(p, "未找到目标球员的进球")
                return
            court.accept(p, result)
            rows = read(p / "task.json")["rows"]
            require(
                len(rows) == len(result["shots"])
                and all((p / "缓存" / f"{r['id']}.mp4").is_file() for r in rows),
                "片段不完整",
            )
            print("完成", d["title"], len(rows), "个片段")


def main():
    parser = argparse.ArgumentParser()
    subs = parser.add_subparsers(dest="op", required=True)
    start = subs.add_parser("start")
    start.add_argument("--personal", action="store_true")
    g = start.add_mutually_exclusive_group(required=True)
    g.add_argument("--video")
    g.add_argument("--source")
    for op in ["overview", "detail", "scan", "status", "sheets", "gaps", "screen", "add", "check", "publish", "target-frame", "target-pick", "target-undo", "target-confirm"]:
        c = subs.add_parser(op)
        c.add_argument("task")
        if op == "scan":
            c.add_argument("--cpu", action="store_true")
        if op == "detail":
            c.add_argument("start", type=float)
            c.add_argument("end", type=float)
        if op in ("gaps", "sheets", "screen"):
            c.add_argument("--lo", type=int, default=1)
            c.add_argument("--hi", type=int, default=10**7)
        if op in ("target-frame", "target-pick"):
            c.add_argument("time", type=float)
        if op == "target-pick":
            c.add_argument("box", type=float, nargs=4)
        if op == "add":
            c.add_argument("seconds", type=float, nargs="+")
    run(parser.parse_args())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit("未完成，" + str(exc))
