"""Select a target player from the original recording before visual review."""

import base64
import json
import math
import subprocess
import tempfile
from pathlib import Path

import court
import cv2
import review
from vision_scan import require


def state(p, w, d):
    require(d.get("personal"), "此任务不是个人集锦任务")
    path = w / "目标球员.json"
    data = court.read(path) if path.exists() else {"task": p.name, "references": [], "ready": False}
    require(data["task"] == p.name, "目标球员与任务不符")
    return data


def image(w, d, t):
    require(math.isfinite(t) and 0 <= t < d["duration"], "时间超出原片范围")
    return next(review.captures(court.source(d), [t]))


def references(w, data):
    result = []
    for ref in data["references"]:
        file = w / ref["file"]
        require(file.is_file(), "缺少目标球员参考图片，请重新选人")
        result.append(dict(ref, image=base64.b64encode(file.read_bytes()).decode()))
    return result


def frame(p, w, d, t):
    data = state(p, w, d)
    im = image(w, d, t)
    detector = court.BASE.parent / "MyCourt｜球场集锦剪辑.app/Contents/Helpers/PortraitDetector"
    require(detector.is_file(), "缺少 Apple Vision 人体检测组件，请先构建 App")
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "frame.jpg"
        review.write_image(path, im)
        output = subprocess.check_output([str(detector)], input=json.dumps([str(path)]).encode())
        detection = json.loads(output)[0]
        boxes, scores = [], []
        for x, y, right, bottom, score in detection:
            x, y, right, bottom = max(0, x), max(0, y), min(1, right), min(1, bottom)
            if right > x and bottom > y and score >= 0.25:
                boxes.append([x, y, right - x, bottom - y])
                scores.append(score)
        keep = cv2.dnn.NMSBoxes(boxes, scores, 0.25, 0.45) if boxes else []
        # Keep full-resolution crops and show the original frame with detected rectangles.
        return {"time": t, "duration": d["duration"], "image": base64.b64encode(path.read_bytes()).decode(),
                "boxes": [boxes[i] for i in keep], "references": references(w, data), "ready": data["ready"]}


def select(p, w, d, args):
    data = state(p, w, d)
    require(not data["ready"] and not (w / "候选.json").exists(), "目标已经确认，重新选人请新建任务")
    if args.op == "target-pick":
        require(len(data["references"]) < 8, "最多选择 8 张参考图")
        x, y, width, height = args.box
        require(all(math.isfinite(v) for v in args.box) and 0 <= x < x + width <= 1.000001
                and 0 <= y < y + height <= 1.000001 and width >= .01 and height >= .025,
                "请框选完整球员")
        im = image(w, d, args.time)
        left, top = round(x * 1920), round(y * 1080)
        right, bottom = min(1920, round((x + width) * 1920)), min(1080, round((y + height) * 1080))
        file = f"目标-{len(data['references']) + 1:02d}.jpg"
        # Allow removal from the end, ensuring names remain stable on retries.
        review.write_image(w / file, im[top:bottom, left:right])
        data["references"].append({"file": file, "time": args.time, "box": args.box})
    elif args.op == "target-undo":
        require(data["references"], "没有可撤销的参考图片")
        data["references"].pop()
    elif args.op == "target-confirm":
        require(data["references"], "请至少选择一张人物参考图片")
        references(w, data)
        data["ready"] = True
    court.put(w / "目标球员.json", data)
    return data


def ready(p, w, d):
    if d.get("personal"):
        data = state(p, w, d)
        require(data["ready"] and data["references"], "请在 MyCourt App 选人并确认后再继续")
        references(w, data)


def shooter(src, duration, r, folder):
    """A smaller first-pass sheet focused on the last person handling the ball."""
    path = folder / f"{r['id']:04d}.jpg"
    if path.exists():
        return
    times = [max(0, min(duration - .1, r["t"] + offset)) for offset in (-2.5, -1.55, -.65)]
    frames = [cv2.resize(im, (640, 360), interpolation=cv2.INTER_AREA) for im in review.captures(src, times)]
    sheet = cv2.hconcat(frames)
    cv2.putText(sheet, f"#{r['id']}  {r['t']:.2f}s", (8, 28), 0, .8, (170, 255, 155), 2)
    review.write_image(path, sheet)
