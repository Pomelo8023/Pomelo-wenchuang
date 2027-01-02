# -*- coding: utf-8 -*-
"""章节正文双写（md 文件 + SQLite）与 md 备份的统一实现。

原先 main.py 的 /api/save_chapter、chat_edit、routes/project.py 的 PUT chapters 各写一套，
导致 chat_edit 只写库漏写 md、备份时间戳同秒互相覆盖等问题；这里收敛成一份。
"""
import logging
import os
import re
import shutil
from datetime import datetime
from pathlib import Path

from config import get_project_db, get_project_dir, safe_filename, safe_project_name
from database import crud

log = logging.getLogger("chapter_files")


def safe_chapter_title(title: str, fallback: str = "未命名") -> str:
    return safe_filename(title, fallback or "未命名")


def strip_md_header(md_text: str) -> tuple[str, str]:
    """从 md 文本里拆出 (标题, 纯正文)。首行是 `# 标题` 才拆，否则标题返回空串。"""
    text = md_text or ""
    lines = text.splitlines()
    if lines and lines[0].strip().startswith("#"):
        title = lines[0].strip().lstrip("#").strip()
        body = "\n".join(lines[1:]).lstrip("\n")
        return title, body
    return "", text


def find_chapter_md(proj_dir, chapter: int):
    """按章号找正文 md（同名多份取修改时间最新的一份，排除 .v1.md 备份）。"""
    body_dir = Path(proj_dir) / "正文"
    if not body_dir.exists():
        return None
    matched = []
    for f in body_dir.iterdir():
        if not f.is_file() or not f.name.endswith(".md") or f.name.endswith(".v1.md"):
            continue
        m = re.match(r"第(\d+)章", f.name)
        if m and int(m.group(1)) == int(chapter):
            matched.append(f)
    return max(matched, key=lambda p: p.stat().st_mtime) if matched else None


def backup_chapter_md(proj_dir, filename: str):
    """覆盖正文 md 前先备份到 story/backup_md/，只保留最近 200 份（同秒多次修改也不互相覆盖）。"""
    src = Path(proj_dir) / "正文" / filename
    if not src.exists():
        return None
    dst_dir = Path(proj_dir) / "story" / "backup_md"
    try:
        dst_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        dst = dst_dir / f"{src.stem}.{stamp}{src.suffix}"
        shutil.copy2(src, dst)
        olds = sorted(dst_dir.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in olds[200:]:
            old.unlink(missing_ok=True)
        return str(dst)
    except Exception as e:
        log.warning("章节 md 备份失败：%s", e)
        return None


def save_chapter_both(project: str, chapter: int, title: str, content: str,
                      with_header: bool = True) -> dict:
    """先备份并原子写 md 文件，再 UPSERT 写 story.db（保留原 summary / review_score / commit_json）。

    with_header=True：md 写 "# 标题\\n\\n正文"（与生成章节格式一致）；False：md 只写正文。
    返回 {"file": 文件名, "db": bool, "warning": 可选}
    """
    pname = safe_project_name(project)
    ch = int(chapter)
    if ch <= 0:
        raise ValueError("章号必须大于 0")
    body = content or ""
    raw_title = (title or "").strip().replace("\r", " ").replace("\n", " ")
    clean_t = safe_chapter_title(raw_title) if raw_title else f"第{ch}章"
    # 标题留空交给调用方保旧标题：这里先置空，写库时回退到库里已有的标题，避免把自定义标题冲成“第N章”
    db_title = raw_title

    proj_dir = get_project_dir(pname)
    chapters_dir = Path(proj_dir) / "正文"
    chapters_dir.mkdir(parents=True, exist_ok=True)
    existing = find_chapter_md(proj_dir, ch)
    target = existing if existing is not None else chapters_dir / f"第{ch:04d}章 {clean_t}.md"

    # 路径二次确认必须落在本项目“正文”目录内
    if os.path.commonpath([os.path.abspath(target), os.path.abspath(chapters_dir)]) != os.path.abspath(chapters_dir):
        raise ValueError("章节标题包含非法路径")

    backup_chapter_md(proj_dir, target.name)
    if with_header:
        md_text = body if body.lstrip().startswith("# ") else f"# {clean_t}\n\n{body}"
    else:
        md_text = body
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(md_text, encoding="utf-8")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass

    # 同步写库
    db_ok, db_err = True, ""
    try:
        db = get_project_db(pname)
        crud.init_db(db)
        conn = crud.get_conn(db)
        try:
            old = crud.get_chapter(conn, ch) or {}
            final_title = db_title or (old.get("title") or "").strip() or f"第{ch}章"
            crud.save_chapter(conn, ch, title=final_title, content=body,
                              summary=old.get("summary", ""))
        finally:
            conn.close()
    except Exception as e:
        db_ok, db_err = False, str(e)[:120]
        log.warning("save_chapter_both 写库失败 %s#%s: %s", pname, ch, e)

    resp = {"file": target.name, "db": db_ok}
    if not db_ok:
        resp["warning"] = f"正文已存文件，但写数据库失败：{db_err}"
    return resp
