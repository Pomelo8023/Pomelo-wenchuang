# -*- coding: utf-8 -*-
"""可恢复备份：把 story.db + 设定状态打包成一键恢复点，恢复前自动留安全副本。

为什么不只备份 story.db：truth.json / canon.json / chapter_plans.json 在 story/state 下，
只恢复数据库会让正文回到过去、设定却停在现在，前后对不上。这里统一把两者放同一份快照。

三种恢复点：
- restore_points/<id>/   手动备份、每 10 章归档、恢复前自动安全副本（db + state + 可选正文）
- restore_latest/         每章覆盖的“最新进度”快照（db + state）
- backups/<日期>/<项目>/  每日自动备份（db + state + 正文）
旧版 story_latest.db / story_第N章备份.db 仍列出，恢复时按正文库恢复并重建设定前情。
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from config import safe_filename

RESTORE_POINTS_DIR = "restore_points"
LATEST_DIR = "restore_latest"
META_NAME = "meta.json"
KEEP_AUTO_POINTS = 10
KEEP_SAFETY_POINTS = 3


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _backup_dir(proj_dir) -> Path:
    return Path(proj_dir) / "备份"


def _snapshot_db(src_db: Path, dst_db: Path):
    """SQLite 在线备份接口：WAL 模式下也能拿到一致副本。"""
    src_db = Path(src_db)
    dst_db = Path(dst_db)
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(src_db), timeout=30)
    dst = sqlite3.connect(str(dst_db))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _db_info(db_path: Path) -> dict:
    info = {"chapters": 0, "words": 0, "max_chapter": 0}
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=5)
        try:
            row = con.execute(
                "SELECT COUNT(*), COALESCE(SUM(word_count),0), COALESCE(MAX(chapter),0) "
                "FROM chapters WHERE TRIM(COALESCE(content,'')) <> ''"
            ).fetchone()
            info = {"chapters": int(row[0] or 0), "words": int(row[1] or 0),
                    "max_chapter": int(row[2] or 0)}
        finally:
            con.close()
    except Exception:
        pass
    return info


def _dir_stats(path: Path) -> tuple:
    files, total = 0, 0
    try:
        for f in Path(path).rglob("*"):
            if f.is_file():
                files += 1
                total += f.stat().st_size
    except OSError:
        pass
    return files, total


def _copy_state(proj_dir, dst_dir: Path):
    state = Path(proj_dir) / "story" / "state"
    if not state.is_dir():
        return False
    out = Path(dst_dir) / "state"
    shutil.copytree(state, out, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.tmp", "*.lock", "__old", "*.bak_*"))
    return True


def _copy_body(proj_dir, dst_dir: Path):
    body = Path(proj_dir) / "正文"
    if not body.is_dir():
        return False
    shutil.copytree(body, Path(dst_dir) / "正文", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("*.tmp", ".*.tmp"))
    return True


def _point_meta(point_dir: Path, **extra) -> dict:
    meta = {}
    try:
        raw = json.loads((Path(point_dir) / META_NAME).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            meta.update(raw)
    except Exception:
        pass
    meta.update(extra)
    return meta


def _safe_point_name(label: str) -> str:
    return safe_filename(str(label or "备份"), fallback="备份", max_len=18).replace(" ", "_")


def _replace_dir(src: Path, dst: Path):
    """用目录替换方式恢复；先拷到临时目录再换名，失败不破坏原目录。"""
    src, dst = Path(src), Path(dst)
    tmp = dst.with_name(dst.name + ".__restore_new")
    old = dst.with_name(dst.name + ".__restore_old")
    for d in (tmp, old):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(src, tmp, dirs_exist_ok=True)
    if dst.exists():
        dst.rename(old)
    try:
        tmp.rename(dst)
    except Exception:
        if old.exists() and not dst.exists():
            old.rename(dst)
        raise
    shutil.rmtree(old, ignore_errors=True)


def _prune_points(root: Path):
    """只自动清理自动快照，手动备份永不自动删除。"""
    if not root.is_dir():
        return
    dirs = []
    for d in root.iterdir():
        if not d.is_dir():
            continue
        meta = _point_meta(d)
        dirs.append((d.stat().st_mtime, d, meta))
    dirs.sort(key=lambda x: x[0])  # 旧 → 新
    auto = [x for x in dirs if x[2].get("auto")]
    safety = [x for x in dirs if x[2].get("safety")]
    for _t, d, _m in auto[:-KEEP_AUTO_POINTS]:
        shutil.rmtree(d, ignore_errors=True)
    for _t, d, _m in safety[:-KEEP_SAFETY_POINTS]:
        shutil.rmtree(d, ignore_errors=True)


def create_restore_point(proj_dir, label: str = "手动备份", chapter: int = 0,
                         include_body: bool = True, auto: bool = False,
                         safety: bool = False) -> dict:
    """在当前项目下新建一份可恢复快照。"""
    proj_dir = Path(proj_dir)
    root = _backup_dir(proj_dir) / RESTORE_POINTS_DIR
    root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = f"{stamp}_{_safe_point_name(label)}"
    pdir = root / base
    n = 1
    while pdir.exists():
        n += 1
        pdir = root / f"{base}_{n}"
    pdir.mkdir(parents=True)
    try:
        db_src = proj_dir / "story.db"
        db_bytes = 0
        if db_src.exists():
            _snapshot_db(db_src, pdir / "story.db")
            db_bytes = (pdir / "story.db").stat().st_size
        has_state = _copy_state(proj_dir, pdir)
        has_body = _copy_body(proj_dir, pdir) if include_body else False
        info = _db_info(pdir / "story.db") if (pdir / "story.db").exists() else {}
        files, total = _dir_stats(pdir)
        meta = {
            "id": pdir.name,
            "label": str(label or "备份"),
            "created_at": _now_iso(),
            "timestamp": time.time(),
            "chapter": int(chapter or info.get("max_chapter") or 0),
            "chapters": info.get("chapters", 0),
            "words": info.get("words", 0),
            "has_db": (pdir / "story.db").exists(),
            "has_state": has_state,
            "has_body": has_body,
            "files": files + 1,
            "bytes": total + 120,
            "db_bytes": db_bytes,
            "auto": bool(auto and not safety),
            "safety": bool(safety),
        }
        (pdir / META_NAME).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        shutil.rmtree(pdir, ignore_errors=True)
        raise
    _prune_points(root)
    return _point_view(pdir)


def _point_view(pdir: Path) -> dict:
    meta = _point_meta(pdir)
    pid = pdir.name
    if not meta:
        meta = {"label": pid, "created_at": datetime.fromtimestamp(pdir.stat().st_mtime).isoformat(timespec="seconds")}
    meta.setdefault("id", pid)
    meta.setdefault("timestamp", pdir.stat().st_mtime)
    meta.setdefault("label", pid)
    meta.setdefault("has_db", (pdir / "story.db").exists())
    meta.setdefault("has_state", (pdir / "state").is_dir())
    meta.setdefault("has_body", (pdir / "正文").is_dir())
    meta["kind"] = "point"
    meta["point_dir"] = str(pdir)
    meta["id"] = f"rp:{pid}"
    meta["note"] = "完整快照：正文库 + 设定状态" + (" + 正文文件" if meta.get("has_body") else "")
    return meta


def write_latest_bundle(proj_dir, chapter: int = 0):
    """每章覆盖“最新进度”快照（db + state），失败只返回 None，不拖垮章节保存。"""
    try:
        proj_dir = Path(proj_dir)
        bdir = _backup_dir(proj_dir)
        bdir.mkdir(parents=True, exist_ok=True)
        latest = bdir / LATEST_DIR
        tmp = bdir / (LATEST_DIR + ".__new")
        old = bdir / (LATEST_DIR + ".__old")
        for d in (tmp, old):
            if d.exists():
                shutil.rmtree(d, ignore_errors=True)
        tmp.mkdir(parents=True, exist_ok=True)
        db_src = proj_dir / "story.db"
        if not db_src.exists():
            shutil.rmtree(tmp, ignore_errors=True)
            return None
        _snapshot_db(db_src, tmp / "story.db")
        has_state = _copy_state(proj_dir, tmp)
        info = _db_info(tmp / "story.db")
        meta = {
            "label": "最新进度自动快照",
            "created_at": _now_iso(),
            "timestamp": time.time(),
            "chapter": int(chapter or info.get("max_chapter") or 0),
            "chapters": info.get("chapters", 0),
            "words": info.get("words", 0),
            "has_db": True, "has_state": has_state, "has_body": False,
            "auto": True,
        }
        (tmp / META_NAME).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        if latest.exists():
            latest.rename(old)
        try:
            tmp.rename(latest)
        except Exception:
            if old.exists() and not latest.exists():
                old.rename(latest)
            raise
        shutil.rmtree(old, ignore_errors=True)
        return _point_view(latest)
    except Exception:
        return None


def list_restore_points(proj_dir, projects_dir=None) -> list:
    """列出某本书所有可用恢复点（最新在前）。"""
    proj_dir = Path(proj_dir)
    name = proj_dir.name
    out = []

    # 1) 手动/归档/安全快照
    root = _backup_dir(proj_dir) / RESTORE_POINTS_DIR
    if root.is_dir():
        for d in sorted(root.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if d.is_dir():
                try:
                    out.append(_point_view(d))
                except OSError:
                    continue

    # 2) 每章覆盖的“最新进度”
    latest = _backup_dir(proj_dir) / LATEST_DIR
    if latest.is_dir() and (latest / "story.db").exists():
        meta = _point_meta(latest)
        info = _db_info(latest / "story.db")
        for k, v in info.items():
            meta.setdefault(k, v)
        try:
            ts = float(meta.get("timestamp") or latest.stat().st_mtime)
        except (TypeError, ValueError):
            ts = latest.stat().st_mtime
        files, total = _dir_stats(latest)
        out.append({
            "id": "latest", "kind": "latest", "label": meta.get("label") or "最新进度自动快照",
            "created_at": meta.get("created_at") or datetime.fromtimestamp(ts).isoformat(timespec="seconds"),
            "timestamp": ts, "chapter": meta.get("chapter") or info.get("max_chapter") or 0,
            "chapters": info.get("chapters", 0), "words": info.get("words", 0),
            "has_db": True, "has_state": bool(meta.get("has_state", (latest / "state").is_dir())),
            "has_body": False, "files": files, "bytes": total,
            "note": "每章自动覆盖的最新快照：正文库 + 设定状态",
            "point_dir": str(latest),
        })

    # 3) 每日自动备份（db + state + 正文）
    if projects_dir is not None:
        daily_root = Path(projects_dir).parent / "backups"
        if daily_root.is_dir():
            for d in sorted(daily_root.iterdir(), key=lambda x: x.name, reverse=True):
                if not d.is_dir() or not d.name.isdigit():
                    continue
                pd = d / name
                if not (pd / "story.db").exists():
                    continue
                meta = _point_meta(pd)
                info = _db_info(pd / "story.db")
                files, total = _dir_stats(pd)
                try:
                    ts = float(meta.get("timestamp") or (pd / "story.db").stat().st_mtime)
                except OSError:
                    ts = time.time()
                y = d.name[:4] + "-" + d.name[4:6] + "-" + d.name[6:8]
                out.append({
                    "id": f"daily:{d.name}", "kind": "daily",
                    "label": f"每日自动备份（{y}）",
                    "created_at": meta.get("created_at") or datetime.fromtimestamp(ts).isoformat(timespec="seconds"),
                    "timestamp": ts, "chapter": info.get("max_chapter", 0),
                    "chapters": info.get("chapters", 0), "words": info.get("words", 0),
                    "has_db": True, "has_state": (pd / "state").is_dir(),
                    "has_body": (pd / "正文").is_dir(), "files": files, "bytes": total,
                    "note": "每日自动备份：正文库 + 设定状态 + 正文文件",
                    "point_dir": str(pd),
                })

    # 4) 旧版仅有数据库的章节快照（恢复时按正文重建设定前情）
    bdir = _backup_dir(proj_dir)
    if bdir.is_dir():
        legacy = sorted([f for f in bdir.iterdir()
                         if f.is_file() and f.name.startswith("story_") and f.name.endswith(".db")],
                        key=lambda x: x.stat().st_mtime, reverse=True)
        for f in legacy:
            info = _db_info(f)
            ts = f.stat().st_mtime
            out.append({
                "id": f"db:{f.name}", "kind": "db",
                "label": ("最近章节库（旧版）" if f.name == "story_latest.db" else f.name),
                "created_at": datetime.fromtimestamp(ts).isoformat(timespec="seconds"),
                "timestamp": ts, "chapter": info.get("max_chapter", 0),
                "chapters": info.get("chapters", 0), "words": info.get("words", 0),
                "has_db": True, "has_state": False, "has_body": False,
                "files": 1, "bytes": f.stat().st_size,
                "note": "旧版仅正文数据库：恢复后会按正文重建设定前情（可能不含章节外的事实记录）",
                "point_dir": str(bdir),
                "db_name": f.name,
            })

    out.sort(key=lambda x: float(x.get("timestamp") or 0), reverse=True)
    return out


def _sync_body_from_db(proj_dir):
    """按数据库章节重写 正文/*.md，保证恢复后 md 与库一致。"""
    from database import crud
    from database.chapter_files import safe_chapter_title
    proj_dir = Path(proj_dir)
    db = proj_dir / "story.db"
    body = proj_dir / "正文"
    body.mkdir(parents=True, exist_ok=True)
    if not db.exists():
        return 0
    conn = crud.get_conn(db)
    try:
        rows = conn.execute("SELECT chapter, title, content FROM chapters ORDER BY chapter").fetchall()
    finally:
        conn.close()
    wanted = {}
    for r in rows:
        ch = int(r["chapter"] or 0)
        content = str(r["content"] or "")
        if ch <= 0 or not content.strip():
            continue
        title = (str(r["title"] or "").strip() or f"第{ch}章")
        fname = f"第{ch:04d}章 {safe_chapter_title(title)}.md"
        wanted[ch] = (body / fname, f"# {title}\n\n{content}")
    # 删除同章旧文件（标题改过时避免同一章两份 md 并存）
    import re
    for f in list(body.glob("第*章*.md")):
        m = re.match(r"第(\d+)章", f.name)
        if m and int(m.group(1)) in wanted and f != wanted[int(m.group(1))][0]:
            try:
                f.unlink()
            except OSError:
                pass
    n = 0
    for ch, (path, text) in wanted.items():
        try:
            tmp = path.with_name("." + path.name + f".{os.getpid()}.tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, path)
            n += 1
        except OSError:
            continue
    return n


def _restore_db_file(src_db: Path, dst_db: Path):
    """把快照库写回项目库（用 SQLite backup 覆盖，能安全替换 WAL 库）。"""
    src = sqlite3.connect(f"file:{Path(src_db)}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(str(dst_db), timeout=30)
    try:
        src.backup(dst)
        try:
            dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except Exception:
            pass
    finally:
        dst.close()
        src.close()


def restore_point(proj_dir, projects_dir, point_id: str) -> dict:
    """一键恢复到指定快照；恢复前先为当前状态创建安全副本。"""
    proj_dir = Path(proj_dir)
    points = {p["id"]: p for p in list_restore_points(proj_dir, projects_dir)}
    pt = points.get(str(point_id or ""))
    if not pt:
        raise ValueError("备份点不存在或已过期，请刷新备份列表后重试")

    # 先留安全副本：恢复错了还能再退回来
    safety = create_restore_point(proj_dir, label="恢复前自动备份", include_body=True, safety=True)

    src_dir = Path(pt.get("point_dir") or "")
    db_path = proj_dir / "story.db"
    restored_state = False
    restored_body = False
    try:
        if pt.get("kind") == "db":
            # 旧版只有数据库：先按快照库覆盖，再按正文重建 truth
            src_db = src_dir / pt.get("db_name", "")
            if not src_db.exists():
                raise ValueError("备份数据库文件不存在")
            _restore_db_file(src_db, db_path)
            from database import crud
            crud.init_db(db_path)
            from engine import truth_store as _ts
            _ts.discard_staged(proj_dir)
            _ts.backfill_truth(proj_dir, db_path=db_path, force=True)
            try:
                diff_f = proj_dir / "story" / "state" / "truth_diff.json"
                if diff_f.exists():
                    diff_f.unlink()
            except OSError:
                pass
            _sync_body_from_db(proj_dir)
            restored_body = True
        else:
            src_db = src_dir / "story.db"
            if not src_db.exists():
                raise ValueError("备份快照缺少 story.db")
            # 顺序：先恢复状态目录（失败则还没动库），再写库，最后正文
            state_src = src_dir / "state"
            if state_src.is_dir():
                _replace_dir(state_src, proj_dir / "story" / "state")
                restored_state = True
            _restore_db_file(src_db, db_path)
            from database import crud
            crud.init_db(db_path)
            from engine import truth_store as _ts
            _ts.discard_staged(proj_dir)
            if restored_state:
                _ts.project_legacy(proj_dir)
            else:
                _ts.backfill_truth(proj_dir, db_path=db_path, force=True)
            body_src = src_dir / "正文"
            if body_src.is_dir():
                _replace_dir(body_src, proj_dir / "正文")
                restored_body = True
            else:
                _sync_body_from_db(proj_dir)
                restored_body = True
        # 恢复后刷新索引/迁移（老库补齐表）
        from database import crud
        crud.init_db(db_path)
    except Exception as e:
        raise RuntimeError(f"恢复失败：{str(e)[:160]}（恢复前安全副本已保留：{safety.get('id')}）")

    info = _db_info(db_path)
    return {
        "ok": True,
        "restored": {"id": pt["id"], "label": pt.get("label"), "kind": pt.get("kind"),
                     "created_at": pt.get("created_at")},
        "safety": {"id": safety.get("id"), "label": safety.get("label"),
                   "created_at": safety.get("created_at")},
        "chapters": info.get("chapters", 0),
        "words": info.get("words", 0),
        "restored_state": restored_state,
        "restored_body": restored_body,
    }


def make_chapter_backup(proj_dir, chapter: int, db_path=None) -> dict:
    """章节落库后的备份：保留原有 story_latest.db，同时刷新完整最新快照；每 10 章归档一份。"""
    proj_dir = Path(proj_dir)
    db_path = Path(db_path) if db_path else (proj_dir / "story.db")
    bdir = _backup_dir(proj_dir)
    bdir.mkdir(parents=True, exist_ok=True)
    out = {}
    try:
        _snapshot_db(db_path, bdir / "story_latest.db")
    except Exception:
        pass
    out["latest"] = write_latest_bundle(proj_dir, chapter)
    try:
        ch = int(chapter or 0)
        if ch > 0 and ch % 10 == 0:
            pt = create_restore_point(proj_dir, label=f"第{ch}章", chapter=ch,
                                      include_body=False, auto=True)
            out["archive"] = pt
    except Exception:
        pass
    return out
