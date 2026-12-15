"""Sample players in the local 1080p video clips. Review by outfit before saving."""

import argparse
import json
import os
import tempfile
from pathlib import Path

import court


def sample(p, out, ids):
    d = court.read(p / "task.json")
    groups = {}
    for r in d["rows"]:
        if not r.get("excluded") and not r.get("check") and r["g"] in d["names"]:
            groups.setdefault(r["g"], []).append(r["id"])
    if not groups:
        print("没有已确认的穿搭组，跳过缩略图")
        return
    os.environ.update(YOLO_OFFLINE="true", YOLO_CONFIG_DIR=str(out), MPLCONFIGDIR=str(out))
    import cv2
    import numpy as np
    import torch
    from ultralytics import YOLO

    torch.set_num_threads(4)
    weights = Path(__file__).resolve().parent.parent / "models/yolov8n.pt"
    if not weights.is_file():
        raise FileNotFoundError("缺少人物模型，请先在项目根目录执行 bash setup.sh")
    model = YOLO(str(weights), task="detect")
    data = {"task": p.name, "candidates": []}
    tiles = []

    def flush():
        if not tiles:
            return
        n = len(data["candidates"])
        while len(tiles) % 10:
            tiles.append(np.zeros_like(tiles[0]))
        sheet = np.vstack([np.hstack(tiles[i : i + 10]) for i in range(0, len(tiles), 10)])
        file = out / f"players-{n:04}.jpg"
        if not cv2.imwrite(str(file), sheet, [cv2.IMWRITE_JPEG_QUALITY, 93]):
            raise OSError(file)
        court.put(out / "candidates.json", data)
        print(file, flush=True)
        tiles.clear()

    choices = ids or list(
        dict.fromkeys(
            k for g in sorted(groups) for k in [groups[g][0], groups[g][len(groups[g]) // 2]]
        )
    )
    for k in choices:
        cap = cv2.VideoCapture(str(p / "缓存" / f"{k}.mp4"))
        try:
            for i in [28, 76, 111, 150, 188] if ids else [58, 160]:
                cap.set(cv2.CAP_PROP_POS_FRAMES, i)
                ok, frame = cap.read()
                if not ok:
                    continue
                boxes = (
                    model.predict(
                        frame, classes=[0], imgsz=960, device="cpu", verbose=False, conf=0.40
                    )[0]
                    .boxes.xyxy.cpu()
                    .numpy()
                )
                for x, y, u, v in sorted(boxes, key=lambda box: box[0]):
                    if v < 535 or v - y < 175 or v - y < (u - x) * 1.55 or x < 3 or u > 1917:
                        continue
                    h = 2 * round((v - y) * 0.55)
                    w = 2 * round(h * 0.35)
                    left = max(0, min(1920 - w, round((x + u - w) / 2)))
                    top = max(0, min(1080 - h, round((y + v - h) / 2)))
                    data["candidates"].append([k, i, left, top, w, h])
                    n = len(data["candidates"])
                    tile = cv2.resize(
                        frame[top : top + h, left : left + w],
                        (98, 140),
                        interpolation=cv2.INTER_AREA,
                    )
                    tile = cv2.copyMakeBorder(tile, 0, 17, 0, 2, cv2.BORDER_CONSTANT)
                    cv2.putText(
                        tile, f"{n}  /{k}", (3, 153), 0, 0.41, (160, 255, 240), 1, cv2.LINE_AA
                    )
                    tiles.append(tile)
                    if len(tiles) == 100:
                        flush()
        finally:
            cap.release()
    flush()
    if not data["candidates"]:
        print("没有可用人物候选，请尝试其他片段")


def render(p, d, manifest):
    """Re-extract reviewed crops from the same clips after a cache restore."""
    import re
    import subprocess

    if manifest.get("task") != p.name or (p / "封面").is_symlink() or (p / "缓存").is_symlink():
        raise ValueError("人物缩略图与任务不符")
    ids = {r["id"] for r in d["rows"]}
    with tempfile.TemporaryDirectory(dir=p / "封面") as td:
        for g, item in manifest["groups"].items():
            if not re.fullmatch("[A-Z]{1,4}", g) or d["names"].get(g) != item["name"]:
                continue
            k, i, x, y, w, h = item["crop"]
            if (
                not all(type(n) == int for n in item["crop"])
                or k not in ids
                or not 0 <= i < 210
                or not (0 <= x < x + w <= 1920 and 0 <= y < y + h <= 1080)
            ):
                raise ValueError("请核对人物截图的片段和坐标")
            path = p / "缓存" / f"{k}.mp4"
            if path.is_symlink() or not path.is_file():
                raise ValueError("找不到人物截图对应的高清片段")
            target = Path(td) / f"人物-{g}.jpg"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-threads",
                    "2",
                    "-i",
                    str(path),
                    "-vf",
                    f"select=eq(n\\,{i}),crop={w}:{h}:{x}:{y}:exact=1,scale=224:320:flags=lanczos",
                    "-frames:v",
                    "1",
                    "-q:v",
                    "2",
                    str(target),
                ],
                check=True,
            )
            if not target.stat().st_size:
                raise ValueError("截图失败")
        for file in Path(td).glob("*.jpg"):
            file.replace(p / "封面" / file.name)


def apply(p, out, picks):
    d = court.read(p / "task.json")
    work = p / "视觉复核"
    if work.is_symlink() or (p / "task.json").is_symlink():
        raise ValueError("任务路径异常")
    work.mkdir(exist_ok=True)
    path = work / "人物缩略图.json"
    if path.is_symlink():
        raise ValueError("缩略图路径异常")
    manifest = court.read(path) if path.exists() else {"task": p.name, "groups": {}}
    data = court.read(out / "candidates.json")
    if data["task"] != p.name:
        raise ValueError("候选图属于另一场录像")
    for g, n in picks.items():
        if g not in d["names"] or type(n) != int or not 1 <= n <= len(data["candidates"]):
            raise ValueError("无效组号或候选图编号")
        manifest["groups"][g] = {"name": d["names"][g], "crop": data["candidates"][n - 1]}
    render(p, d, manifest)
    court.put(path, manifest)
    if not (p / court.editlog.DISABLED).exists():
        log = court.editlog.location(p)
        if (log / "task.json").exists() and (log / "task.json").read_bytes() == (
            p / "task.json"
        ).read_bytes():
            folder = log / "视觉复核"
            if folder.is_symlink():
                raise ValueError("日志路径异常")
            folder.mkdir(exist_ok=True)
            court.editlog.write(folder / path.name, path.read_bytes())
    print("人物缩略图", len(manifest["groups"]), "/", len(d["names"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("task")
    parser.add_argument("output", type=Path)
    parser.add_argument("clips", type=int, nargs="*")
    parser.add_argument(
        "--pick", type=json.loads, help='Group to reviewed player number, e.g. {"A":12}'
    )
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    p = court.folder(args.task)
    if args.pick is not None:
        apply(p, args.output, args.pick)
    else:
        sample(p, args.output, args.clips)
