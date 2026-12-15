"""Portable text-only log, kept outside the disposable match directory."""

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

DISABLED = ".停用剪辑日志"


def location(task):
    if not re.fullmatch("[0-9a-f]{32}", task.name):
        raise ValueError("无效的任务编号")
    log = task.parent.parent / "剪辑日志" / task.name
    for directory in (task.parent, task, log.parent, log):
        if directory.is_symlink():
            raise ValueError("任务和剪辑日志目录不能使用替身")
    return log


def read_task(directory, key):
    path = directory / "task.json"
    if path.is_symlink():
        raise ValueError("任务清单不能使用替身")
    data = json.loads(path.read_bytes())
    if data.get("id") != key or not isinstance(data.get("rows"), list):
        raise ValueError("剪辑日志与任务不匹配")
    return data


def records(directory):
    for name in ("勾选.json", "导出.jsonl"):
        path = directory / name
        if path.is_symlink():
            raise ValueError("记录文件不能使用替身")
        if path.exists():
            yield path
    for name in ("视觉复核", "历史"):
        base = directory / name
        if base.is_symlink():
            raise ValueError("记录目录不能使用替身")
        if not base.exists():
            continue
        for folder, dirs, files in os.walk(base, onerror=raise_error):
            for child in dirs + files:
                if (Path(folder) / child).is_symlink():
                    raise ValueError("记录目录内有替身，请检查后再归档")
            for filename in files:
                f = Path(folder) / filename
                if f.suffix in (".json", ".jsonl", ".md", ".csv", ".txt") or filename.endswith(
                    ".json.used"
                ):
                    yield f


def raise_error(error):
    raise error


def write(path, data):
    if path.is_symlink():
        raise ValueError("日志文件不能使用替身")
    if path.exists() and path.read_bytes() == data:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    Path(f.name).replace(path)


def copy_records(src, dst):
    for f in records(src):
        rel = f.relative_to(src)
        sub = dst
        for part in rel.parts[:-1]:
            sub = sub / part
            if sub.is_symlink():
                raise ValueError("日志子目录不能使用替身")
            sub.mkdir(exist_ok=True)
        if f.name.endswith(".json") and (f.parent / (f.name + ".used")).exists():
            continue
        data = f.read_bytes()
        write(dst / rel, data)
        if (dst / rel).read_bytes() != data:
            raise ValueError("记录校验未通过，已停止操作")


def fingerprint(src):
    # Sample the same three blocks even when the original was renamed or copied.
    h = hashlib.sha256()
    size = src.stat().st_size
    with src.open("rb") as f:
        for start in (0, size // 2, max(0, size - 65536)):
            f.seek(start)
            h.update(f.read(65536))
    return h.hexdigest()


def index(d):
    def clock(s):
        ms = round(s * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02}.{ms % 1000:03}"

    def clean(s):
        return " ".join(s.split()).replace("|", "／")

    rows = d["rows"]
    count = sum(not r.get("excluded") for r in rows)
    out = [
        f"# {d['date']}录像",
        "",
        f"原片　{clean(Path(d['src']).name)}",
        f"时长　{clock(d['duration'])}　·　保留 {count} 个片段",
        "",
        f"任务编号　`{d['id']}`",
        "",
        "日志只保存剪辑数据。重建视频时，请在 MyCourt 中选择同一份原片。",
        "",
    ]
    if rows:
        out += [
            "| 编号 | 进球时间 | 片段起点 | 片段终点 | 组 | 穿搭 | 状态 |",
            "|--:|:--|:--|:--|:--|:--|:--|",
        ]
    else:
        out.append("尚未生成正式剪辑点，现有记录仅供复核。")
    for r in rows:
        g = r.get("g", "?")
        state = "排除" if r.get("excluded") else "待确认" if r.get("check") else "保留"
        start = max(0, min(round(r["t"] * 30) / 30 - 5, d["duration"] - 7))
        out.append(
            f"| {r['id']} | {clock(r['t'])} | {clock(start)} | {clock(start + 7)} | {clean(g)} | {clean(d['names'].get(g, ''))} | {state} |"
        )
    return ("\n".join(out) + "\n").encode()


def save(task, enable=False):
    log = location(task)
    marker = task / DISABLED
    if marker.exists() and not enable:
        return
    d = read_task(task, task.name)
    if (log / "task.json").exists():
        prev = read_task(log, task.name)
        if (prev["rows"] and not d["rows"]) or prev["size"] != d["size"]:
            raise ValueError("已有日志与任务不一致，已保留原日志")
    log.mkdir(parents=True, exist_ok=True)
    copy_records(task, log)
    signature = log / "原片指纹.txt"
    src = Path(d["src"])
    if not signature.exists() and src.is_file():
        stat = src.stat()
        if stat.st_size == d["size"] and stat.st_mtime_ns == d["mtime"]:
            try:
                digest = fingerprint(src)
            except OSError:
                pass  # Offline originals must not prevent saving edit decisions.
            else:
                write(signature, digest.encode())
    write(log / "剪辑点.md", index(d))
    raw = (task / "task.json").read_bytes()
    if json.loads(raw) != d:
        raise ValueError("任务正在更新，请稍后重试")
    write(log / "task.json", raw)
    if read_task(log, task.name) != d:
        raise ValueError("剪辑日志未验证通过")
    if enable and marker.exists():
        marker.unlink()
    return log


def match_source(task, d, src, info):
    log = location(task)
    src = Path(src).resolve(strict=True)
    if task.parent.resolve() in src.parents or log.parent.resolve() in src.parents:
        raise ValueError("请将原片放在任务和剪辑日志目录之外")
    meta = info(src)
    if (
        meta["size"] != d["size"]
        or abs(meta["duration"] - d["duration"]) > 0.01
        or meta["audio"] != d["audio"]
    ):
        raise ValueError("录像大小、时长或音轨不匹配，请选择同一份原片")
    signature = log / "原片指纹.txt"
    if signature.is_symlink() or (signature.exists() and signature.read_text() != fingerprint(src)):
        raise ValueError("原片内容校验不符，请重新选择")
    return dict(meta, src=str(src))


def restore(task, src, info, verify):
    log = location(task)
    if task.exists():
        raise ValueError("资料库已有此任务，不能覆盖")
    d = read_task(log, task.name)
    verify(d)
    if not d["rows"]:
        raise ValueError("尚无剪辑点，无法重建片段")
    meta = match_source(task, d, src, info)
    task.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=task.parent) as temp:
        staging = Path(temp) / task.name
        staging.mkdir()
        copy_records(log, staging)
        d.update(meta, stage="待重建")
        for f in (staging / "历史").glob("*.json"):
            old = json.loads(f.read_bytes())
            if old.get("id") != task.name:
                raise ValueError("历史分组与任务不匹配")
            old.update(meta)
            write(f, json.dumps(old, ensure_ascii=False, indent=1).encode())
        write(staging / "task.json", json.dumps(d, ensure_ascii=False, indent=1).encode())
        if task.exists() or task.is_symlink():
            raise ValueError("资料库已有此任务，不能覆盖")
        staging.rename(task)
