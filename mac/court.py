"""MyCourt library, clip rendering and exports."""

import datetime
import json
import math
import os
import re
import shutil
import subprocess as sp
import sys
import tempfile
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import editlog

BASE = Path(__file__).resolve().parent
PROJECT = Path(os.environ.get("COURT_PROJECT", BASE.parent))
ROOT = PROJECT / "任务"
# On-disk task schema, independent of the application release.
VISION_SCHEMA = 2


def read(p):
    return json.loads(p.read_text())


def put(p, data):
    with tempfile.NamedTemporaryFile("w", dir=p.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    Path(f.name).replace(p)
    if p.name == "task.json" and p.parent.parent == ROOT:
        editlog.save(p.parent)


def folder(k):
    if not re.fullmatch("[a-f0-9]{32}", k):
        raise ValueError("无效的任务编号")
    p = ROOT / k
    if p.is_symlink() or ROOT.is_symlink():
        raise ValueError("不能使用替身作为任务目录")
    return p


def info(src):
    meta = json.loads(
        sp.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration:format_tags=creation_time,com.apple.quicktime.creationdate:stream=codec_type,width,height",
                "-of",
                "json",
                str(src),
            ]
        )
    )
    video = next((s for s in meta["streams"] if s["codec_type"] == "video"), None)
    if not video or video["width"] * 9 != video["height"] * 16:
        raise ValueError("请选择横屏 16:9 的球场录像")
    if float(meta["format"]["duration"]) < 7:
        raise ValueError("录像至少需 7 秒")
    tags = meta["format"].get("tags", {})
    recorded = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
    return {
        "recorded": recorded,
        "duration": float(meta["format"]["duration"]),
        "audio": any(s["codec_type"] == "audio" for s in meta["streams"]),
        "size": src.stat().st_size,
        "mtime": src.stat().st_mtime_ns,
    }


def status(p, msg):
    print(msg, flush=True)
    put(p / "progress.json", {"message": msg})


def recording_date(src, recorded=None):
    for match in re.finditer(
        r"(?<!\d)((?:19|20)\d{2})[-_.年 ]?(\d{1,2})[-_.月 ]?(\d{1,2})(?!\d)", src.stem
    ):
        try:
            return datetime.date(*map(int, match.groups())).isoformat()
        except ValueError:
            continue
    if recorded:
        try:
            captured = datetime.datetime.fromisoformat(recorded)
            if captured.year >= 1970:
                return captured.astimezone().date().isoformat()
        except ValueError:
            pass
    return datetime.date.fromtimestamp(src.stat().st_mtime).isoformat()


def new(src):
    src = Path(src).resolve(strict=True)
    if ROOT.resolve() in src.parents or (ROOT.parent / "剪辑日志").resolve() in src.parents:
        raise ValueError("请把原片放在任务和剪辑日志目录以外")
    meta = info(src)
    k = uuid.uuid4().hex
    p = folder(k)
    p.mkdir(parents=True)
    date = recording_date(src, meta.pop("recorded", None))
    meta.update(
        id=k,
        src=str(src),
        date=date,
        title=date + "录像",
        created=time.time(),
        names={},
        rows=[],
        vision=VISION_SCHEMA,
        stage="等待模型看全场",
    )
    (p / "视觉复核").mkdir()
    put(p / "task.json", meta)
    return p


def source(d):
    src = Path(d["src"])
    if not src.is_file() or src.stat().st_size != d["size"] or src.stat().st_mtime_ns != d["mtime"]:
        raise ValueError("找不到原片或文件已改变，请确认原片仍在原位置")
    return src


def encode(p, d, r):
    src = source(d)
    key = str(r["id"])
    cache = p / "缓存"
    start = max(0, min(round(r["t"] * 30) / 30 - 5, d["duration"] - 7))
    target = cache / (key + ".mp4")
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=cache) as td:
            out = Path(td) / "clip.mp4"
            audio = (
                []
                if d["audio"]
                else ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
            )
            cmd = [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-threads",
                "3",
                "-ss",
                str(start),
                "-i",
                str(src),
                *audio,
                "-t",
                "7",
                "-map",
                "0:v:0",
                "-map",
                "0:a:0" if d["audio"] else "1:a:0",
                "-map_metadata",
                "-1",
                "-vf",
                "fps=30:start_time=0,scale=1920:1080:out_range=tv,format=yuv420p,setsar=1,tpad=stop_mode=clone:stop_duration=0.2",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "19",
                "-bf",
                "0",
                "-g",
                "60",
                "-threads",
                "3",
                "-af",
                "aresample=48000:async=1:first_pts=0,apad,afade=t=in:d=0.035,afade=t=out:st=6.965:d=0.035",
                "-ac",
                "2",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                str(out),
            ]
            sp.run(cmd, check=True)
            if (
                sp.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-select_streams",
                        "v",
                        "-show_entries",
                        "stream=nb_frames",
                        "-of",
                        "csv=p=0",
                        str(out),
                    ]
                ).strip()
                != b"210"
            ):
                raise ValueError("原片时间异常，请检查第 " + key + " 球")
            out.replace(target)
    poster = p / "封面" / (key + ".jpg")
    if not poster.exists():
        sp.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-ss",
                str(max(0, min(6.8, r["t"] - start - 1.45))),
                "-i",
                str(target),
                "-frames:v",
                "1",
                "-vf",
                "scale=768:432",
                "-q:v",
                "3",
                "-y",
                str(poster),
            ],
            check=True,
        )
    return target.stat().st_size


def build(p):
    d = read(p / "task.json")
    source(d)
    for member in ["缓存", "封面"]:
        if (p / member).is_symlink():
            raise ValueError("目录异常")
        (p / member).mkdir(exist_ok=True)
    status(p, "正在生成高清片段")
    with ThreadPoolExecutor(3) as pool:
        for i, (r, n) in enumerate(
            zip(d["rows"], pool.map(lambda r: encode(p, d, r), d["rows"])), 1
        ):
            r["bytes"] = n
            status(p, f"生成高清片段  {i} / {len(d['rows'])}")
    if d["stage"] not in ("可选球", "待重建"):
        d.setdefault("completed", time.time())
    elif "completed" not in d:
        d["rebuilt"] = True
    d["stage"] = "可选球"
    put(p / "task.json", d)
    manifest = p / "视觉复核/人物缩略图.json"
    if manifest.is_file() and not manifest.is_symlink():
        import portraits

        try:
            portraits.render(p, d, read(manifest))
        except (ValueError, OSError, KeyError, TypeError, sp.CalledProcessError) as exc:
            print("人物缩略图恢复失败", str(exc)[:160], file=sys.stderr)
    status(p, "处理完成")


def verify_rows(d):
    if not all(
        type(r["id"]) is int
        and 0 < r["id"] <= 9999999
        and math.isfinite(r["t"])
        and 0 <= r["t"] <= d["duration"]
        for r in d["rows"]
    ):
        raise ValueError("进球编号或时间不合法")
    if len({r["id"] for r in d["rows"]}) != len(d["rows"]):
        raise ValueError("编号重复")
    if not all(re.fullmatch("[A-Z]{1,4}", g) for g in d["names"]):
        raise ValueError("组号请使用 1 至 4 位大写字母")


def letter(i):
    return (letter(i // 26 - 1) if i >= 26 else "") + chr(65 + i % 26)


def accept(p, result):
    d = read(p / "task.json")
    verify_rows(d)
    if result.get("task") != p.name:
        raise ValueError("清单属于其他任务")
    labels = result.get("groups", {})
    if (
        not isinstance(labels, dict)
        or len(labels) > 200
        or not all(
            re.fullmatch("[A-Z]{1,4}", g) and type(v) is str and 0 < len(v.strip()) <= 40
            for g, v in labels.items()
        )
    ):
        raise ValueError("请检查组号和穿搭名称")
    if len(set(labels.values())) != len(labels):
        raise ValueError("穿搭名称不能重复")
    old = {r["id"]: r for r in d["rows"]}
    shots = result["shots"]
    if type(shots) is not list or not shots:
        raise ValueError("清单缺少进球")
    seen = set()
    for s in shots:
        k = s["id"]
        g = s["group"]
        if type(k) is not int or k in seen or (old and k not in old):
            raise ValueError("存在无效、重复或跨场编号")
        if g not in labels and g not in ("?", "-"):
            raise ValueError("缺少对应的穿搭组")
        seen.add(k)
    if old and seen != set(old):
        raise ValueError("请为所有候选给出结论，不确定的用 ?")
    mapped = {}
    for i, g in enumerate(labels):
        mapped[g] = letter(i)
    rows = []
    for s in shots:
        k, g = s["id"], s["group"]
        r = old[k] if old else {"id": k, "t": float(s["t"])}
        r.update(g=mapped.get(g, "?"), check=g == "?", excluded=g == "-")
        rows.append(r)
    if not any(not r["excluded"] for r in rows):
        raise ValueError("没有可保留的片段")
    d.update(
        rows=sorted(rows, key=lambda r: r["t"]),
        names={mapped[k]: v for k, v in labels.items()},
        reviewed=True,
    )
    verify_rows(d)
    if old:
        backup = p / "历史"
        backup.mkdir(exist_ok=True)
        shutil.copyfile(p / "task.json", backup / (str(time.time_ns()) + ".json"))
    d["custom"] = True
    put(p / "task.json", d)
    if not old:
        build(p)
    status(p, "已更新穿搭分组")


def tag(p, ids, name):
    d = read(p / "task.json")
    verify_rows(d)
    if not ids or not set(ids) <= {r["id"] for r in d["rows"]}:
        raise ValueError("请选择有效片段")
    if name == "-":
        key = "-"
    elif name == "?":
        key = "?"
    else:
        if not name.strip() or len(name) > 40:
            raise ValueError("请填写 1 到 40 字的穿搭名称")
        key = next((k for k, v in d["names"].items() if v == name), letter(len(d["names"])))
        d["names"][key] = name
    accept(
        p,
        {
            "task": p.name,
            "groups": d["names"],
            "shots": [
                {
                    "id": r["id"],
                    "group": key
                    if r["id"] in ids
                    else "-"
                    if r.get("excluded")
                    else "?"
                    if r["check"]
                    else r["g"],
                }
                for r in d["rows"]
            ],
        },
    )


def safe(s):
    return re.sub(r"[^\w.-]", "_", s)[:55].strip(".") or "集锦"


def export(p, ids, mode, dest):
    d = read(p / "task.json")
    verify_rows(d)
    picks = [r for r in d["rows"] if r["id"] in ids and not r.get("excluded")]
    if not picks or len(picks) != len(ids):
        raise ValueError("所选片段不完整")
    if mode not in ("players", "mix"):
        raise ValueError("未知格式")
    dest = Path(dest).absolute()
    if (
        ROOT.resolve() in dest.resolve().parents
        or editlog.location(p).parent.resolve() in dest.resolve().parents
        or dest.resolve() == Path(d["src"]).resolve()
        or dest.suffix.lower() != (".mp4" if mode == "mix" else ".zip")
    ):
        raise ValueError("请另选任务目录以外的位置，勿覆盖原片")

    def clip(r):
        return p / "缓存" / f"{r['id']}.mp4"

    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        td = Path(td)
        final = td / "output"

        def movie(group):
            if len(group) == 1:
                return clip(group[0])
            lst = td / "list.txt"
            out = td / "joined.mp4"
            lst.write_text(
                "".join(
                    "file '" + str(clip(r)).replace("'", "'\\''") + "'\nduration 7\n" for r in group
                )
            )
            sp.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-itsoffset",
                    "-0.021333",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(lst),
                    "-map",
                    "0:v",
                    "-map",
                    "0:a",
                    "-c:v",
                    "copy",
                    "-af",
                    "aresample=async=1:first_pts=0,apad",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-t",
                    str(len(group) * 7),
                    "-movflags",
                    "+faststart",
                    str(out),
                ],
                check=True,
            )
            return out

        status(p, f"正在导出 {len(picks)} 球")
        if mode == "mix":
            shutil.copyfile(movie(picks), final)
        else:
            groups = {}
            for r in picks:
                k = "待确认" if r["check"] else r["g"] + "-" + safe(d["names"][r["g"]])
                groups.setdefault(k, []).append(r)
            with zipfile.ZipFile(final, "w", allowZip64=True) as z:
                for k, group in groups.items():
                    z.write(movie(group), f"{k}-{len(group)}球.mp4")
        if not final.stat().st_size:
            raise ValueError("导出为空")
        # Never replace an existing file from an agent or the desktop.
        os.link(final, dest)
    with (p / "导出.jsonl").open("a") as f:
        f.write(
            json.dumps({"time": time.time(), "path": str(dest), "ids": ids}, ensure_ascii=False)
            + "\n"
        )
    editlog.save(p)
    status(p, "已导出")


def main(args):
    if not args or args[0] in ("--help", "-h"):
        print(
            "court.py list | sync-logs | build TASK | tag TASK IDS NAME | export TASK IDS mix|players PATH | save-log TASK | enable-log TASK | restore-log TASK VIDEO | relink TASK VIDEO"
        )
        return
    name = args[0]
    if name == "list":
        tasks = []
        for path in ROOT.glob("*/task.json"):
            task = read(path)
            tasks.append(
                {
                    "task": path.parent.name,
                    "title": task["date"] + "录像",
                    "date": task["date"],
                    "folder": str(path.parent),
                    "count": sum(not row.get("excluded") for row in task["rows"]),
                    "stage": task.get("stage", ""),
                }
            )
        print(json.dumps(tasks, ensure_ascii=False))
        return
    if name == "sync-logs":
        for f in ROOT.glob("*/task.json"):
            log = editlog.save(folder(f.parent.name))
            if log:
                print(log.name)
        return
    p = folder(args[1])
    if name == "restore-log":
        editlog.restore(p, args[2], info, verify_rows)
        return build(p)
    if not (p / "task.json").exists():
        raise ValueError("找不到该任务")
    if name in ("save-log", "enable-log"):
        editlog.save(p, enable=name == "enable-log")
        return
    if name == "relink":
        d = editlog.read_task(p, p.name)
        d.update(editlog.match_source(p, d, args[2], info))
        put(p / "task.json", d)
        return
    if name == "tag":
        return tag(p, json.loads(args[2]), args[3])
    if name == "export":
        return export(p, json.loads(args[2]), args[3], args[4])
    if name == "build":
        return build(p)
    raise ValueError("未知的资料库操作")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (ValueError, OSError, KeyError, IndexError, TypeError, sp.CalledProcessError) as e:
        print("失败：" + str(e)[:400], file=sys.stderr)
        sys.exit(1)
