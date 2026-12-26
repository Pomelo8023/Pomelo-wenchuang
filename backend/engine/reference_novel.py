# -*- coding: utf-8 -*-
"""参考小说：上传解析、按方式提取节选、给写作链路注入参考锚点。

存储结构（项目目录下）：
  reference/source.txt    规范化后的全文（UTF-8）
  reference/meta.json     文件名 / 字数 / 章节数 / 上传时间
  reference/chapters.json 章节标题与字符偏移（不重复存正文）

参考方式（reference_mode）：
  style     只学文风，原创新书
  structure 参考节奏结构，原创新书
  setting   沿用设定人物，写新故事
  full_new  全书参考，开一本新书
  rewrite   改写原文
  continue  接着原文续写
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

REF_DIR_NAME = "reference"
SOURCE_NAME = "source.txt"
META_NAME = "meta.json"
CHAPTERS_NAME = "chapters.json"

ALLOWED_EXTS = {".txt", ".md", ".markdown"}
MAX_BYTES = 20 * 1024 * 1024      # 20 MB
MAX_CHARS = 5_000_000             # 500 万字，足够容纳长篇
DEFAULT_MODE = "style"

MODE_LABELS = {
    "style": "只学文风·原创新书",
    "structure": "参考节奏结构·原创新书",
    "setting": "沿用设定人物·写新故事",
    "full_new": "全书参考·开新书",
    "rewrite": "改写原文",
    "continue": "接着原文续写",
}

MODE_RULES = {
    "style": (
        "【参考方式·只学文风】\n"
        "- 只学习参考小说的叙述视角、句子长短、节奏、对话方式、用词习惯和氛围。\n"
        "- 不沿用参考小说的人物姓名、地名、世界观、金手指和具体情节；按【题材】重新原创一本新书。\n"
        "- style_anchors 要写成可执行的写法要求（例：短句为主，每段不超过三句，对话夹动作）。"
    ),
    "structure": (
        "【参考方式·参考节奏结构】\n"
        "- 参考原书的开篇钩子、分卷节奏、爽点/反转密度、章节卡点方式。\n"
        "- 不沿用原书的人物姓名、世界观和具体情节；结合【题材】原创一本新书。\n"
        "- chapter_outline 的节奏要能看出原书那种推进方式（每几章一个小高潮、每卷一个大高潮）。"
    ),
    "setting": (
        "【参考方式·沿用设定人物写新故事】\n"
        "- 沿用参考小说的世界观、时代背景、力量/能力体系、主要人物设定与人物关系。\n"
        "- 必须写一个新的故事：不要照抄原书已有情节，不要逐段复述原文。\n"
        "- 主角名、反派名、世界观、金手指等字段要准确对应参考小说。"
    ),
    "full_new": (
        "【参考方式·全书参考开新书】\n"
        "- 把参考小说的世界观、人物关系、主线结构、核心爽点、文风全部读透，作为新书蓝本。\n"
        "- 写一本结构完整的新书：人物姓名、地名、具体桥段要做原创化替换，禁止逐句照抄原文。\n"
        "- 保留原书让读者上头的核心模式和情绪节奏，但设定与剧情要能独立成书。"
    ),
    "rewrite": (
        "【参考方式·改写原文】\n"
        "- 以参考小说原文为底稿改写：保留主要人物、世界观、事件走向和结果，用新的叙述和措辞重写。\n"
        "- 不得整段照抄原句，不要跳过或提前写后面的情节。\n"
        "- chapter_outline 按原文章节顺序列出每章改写要点，格式仍为「第1章：xxx」。"
    ),
    "continue": (
        "【参考方式·接着原文续写】\n"
        "- 这是原书的续写：主角、世界观、人物关系、文风都沿用原书，剧情从原书结局之后开始。\n"
        "- 严禁重写、复述原书已经发生过的情节；第一章必须紧接原书结尾留下的状态。\n"
        "- 书名可以自拟（与原书续写相关），protagonist_name 等人物字段沿用原书，outline 和 chapter_outline 只写结局之后的新剧情。"
    ),
}

_CACHE: dict[str, tuple[tuple[int, int], object]] = {}


def normalize_mode(mode: str) -> str:
    mode = str(mode or "").strip()
    return mode if mode in MODE_LABELS else ""


def mode_label(mode: str) -> str:
    return MODE_LABELS.get(normalize_mode(mode) or DEFAULT_MODE, MODE_LABELS[DEFAULT_MODE])


def decode_text(raw: bytes) -> str:
    """把上传的字节解码成文本：兼容 UTF-8 / UTF-8 BOM / UTF-16 / GB18030 / Big5。"""
    if not raw:
        raise ValueError("文件内容为空")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw.decode("utf-16")
        except UnicodeDecodeError:
            text = ""
    else:
        text = ""
    if not text:
        for enc in ("utf-8-sig", "utf-8", "gb18030", "big5"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
    if not text:
        raise ValueError("无法识别文本编码，请另存为 UTF-8 编码的 TXT 或 MD 后再上传")
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{4,}", "\n\n\n", text).strip()
    if not text:
        raise ValueError("文件内容为空")
    if len(text) > MAX_CHARS:
        raise ValueError(f"参考小说过长（超过 {MAX_CHARS // 10000} 万字），请分卷上传或精简后再试")
    return text


_CHAPTER_HEAD_RE = re.compile(
    r"(?m)^[ \t]*(第[ \t]*[0-9零〇一二两三四五六七八九十百千万]+[ \t]*[章节回卷][^\n]{0,50}?)[ \t]*$"
)
_MD_HEAD_RE = re.compile(r"(?m)^[ \t]*(#{1,3})[ \t]+([^\n#]{1,80}?)[ \t]*$")


def _guess_title(text: str, filename: str) -> str:
    stem = Path(filename or "参考小说").stem.strip() or "参考小说"
    for line in text.split("\n")[:6]:
        s = re.sub(r"^#+\s*", "", line).strip()
        if not s:
            continue
        if _CHAPTER_HEAD_RE.match(s):
            continue
        if 1 <= len(s) <= 30:
            return s
        break
    return stem[:60]


def split_chapters(text: str, filename: str = "") -> list[dict]:
    """切分章节，返回 [{index,title,start,end,length}]，start/end 是正文在全文中的偏移。"""
    chapters = []
    matches = list(_CHAPTER_HEAD_RE.finditer(text))
    if matches:
        for i, m in enumerate(matches):
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            while start < end and text[start] in " \t\r\n":
                start += 1
            while end > start and text[end - 1] in " \t\r\n":
                end -= 1
            title = re.sub(r"\s+", " ", m.group(1)).strip()
            if end - start >= 20:
                chapters.append({
                    "index": len(chapters) + 1, "title": title,
                    "start": start, "end": end, "length": end - start,
                })
    if not chapters:
        md = list(_MD_HEAD_RE.finditer(text))
        if len(md) >= 2:
            for i, m in enumerate(md):
                start = m.end()
                end = md[i + 1].start() if i + 1 < len(md) else len(text)
                while start < end and text[start] in " \t\r\n":
                    start += 1
                while end > start and text[end - 1] in " \t\r\n":
                    end -= 1
                title = re.sub(r"\s+", " ", m.group(2)).strip()
                if end - start >= 20:
                    chapters.append({
                        "index": len(chapters) + 1, "title": title,
                        "start": start, "end": end, "length": end - start,
                    })
    if not chapters:
        chapters = [{
            "index": 1, "title": _guess_title(text, filename),
            "start": 0, "end": len(text), "length": len(text),
        }]
    return chapters[:5000]


def _ref_dir(proj_dir) -> Path:
    return Path(proj_dir) / REF_DIR_NAME


def _invalidate_cache(proj_dir):
    prefix = str(_ref_dir(proj_dir))
    for k in [k for k in _CACHE if k.startswith(prefix)]:
        _CACHE.pop(k, None)


def _cached_json(path: Path):
    try:
        stamp = (path.stat().st_mtime_ns, path.stat().st_size)
    except OSError:
        return None
    hit = _CACHE.get(str(path))
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    _CACHE[str(path)] = (stamp, data)
    return data


def _cached_text(path: Path) -> str:
    try:
        stamp = (path.stat().st_mtime_ns, path.stat().st_size)
    except OSError:
        return ""
    hit = _CACHE.get(str(path))
    if hit and hit[0] == stamp:
        return hit[1]  # type: ignore[return-value]
    try:
        data = path.read_text(encoding="utf-8")
    except Exception:
        return ""
    _CACHE[str(path)] = (stamp, data)
    return data


def load_meta(proj_dir) -> dict | None:
    if not proj_dir:
        return None
    ref = _ref_dir(proj_dir)
    if not (ref / SOURCE_NAME).exists():
        return None
    meta = _cached_json(ref / META_NAME)
    if isinstance(meta, dict):
        return meta
    try:
        size = (ref / SOURCE_NAME).stat().st_size
    except OSError:
        size = 0
    return {"filename": "参考小说.txt", "chars": 0, "chapters": 0, "bytes": size}


def load_source(proj_dir) -> str:
    if not proj_dir:
        return ""
    return _cached_text(_ref_dir(proj_dir) / SOURCE_NAME)


def load_chapters(proj_dir) -> list[dict]:
    if not proj_dir:
        return []
    data = _cached_json(_ref_dir(proj_dir) / CHAPTERS_NAME)
    if isinstance(data, dict) and isinstance(data.get("chapters"), list):
        return data["chapters"]
    return []


def save_upload(proj_dir, filename: str, raw: bytes) -> dict:
    """保存并解析上传的参考小说；调用方负责先确认项目存在。"""
    name = Path(str(filename or "参考小说.txt").replace("\\", "/")).name.strip()[:120]
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise ValueError("只支持上传 TXT 或 MD 文件")
    if len(raw) > MAX_BYTES:
        raise ValueError(f"文件不能超过 {MAX_BYTES // (1024 * 1024)}MB")
    text = decode_text(raw)
    chapters = split_chapters(text, name)
    ref = _ref_dir(proj_dir)
    ref.mkdir(parents=True, exist_ok=True)
    (ref / SOURCE_NAME).write_text(text, encoding="utf-8")
    meta = {
        "filename": name,
        "title": _guess_title(text, name),
        "chars": len(text),
        "chapters": len(chapters),
        "bytes": len(raw),
        "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    (ref / META_NAME).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (ref / CHAPTERS_NAME).write_text(
        json.dumps({"chapters": chapters}, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    _invalidate_cache(proj_dir)
    return meta


def delete_reference(proj_dir):
    ref = _ref_dir(proj_dir)
    _invalidate_cache(proj_dir)
    shutil.rmtree(ref, ignore_errors=True)


def describe(proj_dir, canon: dict | None = None) -> dict:
    meta = load_meta(proj_dir) or {}
    canon = canon or {}
    mode = normalize_mode(canon.get("reference_mode")) or normalize_mode(meta.get("mode")) or ""
    if not meta:
        return {"exists": False, "mode": mode, "modes": MODE_LABELS}
    return {
        "exists": True,
        "filename": meta.get("filename") or "参考小说.txt",
        "title": meta.get("title") or "",
        "chars": int(meta.get("chars") or 0),
        "chapters": int(meta.get("chapters") or 0),
        "uploaded_at": meta.get("uploaded_at") or "",
        "mode": mode or DEFAULT_MODE,
        "modes": MODE_LABELS,
    }


def _chars_label(n: int) -> str:
    return f"{n / 10000:.1f}万字" if n >= 10000 else f"{n}字"


def _spread_samples(text: str, count: int = 5, per: int = 1400) -> list[tuple[str, str]]:
    """按位置均匀抽样，返回 [(位置说明, 片段)]。"""
    n = len(text)
    if n <= per:
        return [("全文", text)]
    out = []
    for i in range(count):
        pos = int((i + 0.5) * n / count - per / 2)
        pos = max(0, min(pos, max(0, n - per)))
        # 尽量从段落边界开始
        nl = text.rfind("\n", 0, pos + 1)
        if nl != -1 and pos - nl < 120:
            pos = nl + 1
        seg = text[pos:pos + per].strip()
        if seg:
            pct = int(pos * 100 / max(1, n))
            out.append((f"约 {pct}% 处", seg))
    return out


def _title_list(chapters: list[dict], limit: int = 80) -> str:
    if not chapters:
        return ""
    titles = [f"{c.get('title') or ('第' + str(i + 1) + '章')}" for i, c in enumerate(chapters)]
    if len(titles) > limit:
        half = limit // 2
        titles = titles[:half] + [f"……（中间省略 {len(titles) - limit} 章）……"] + titles[-half:]
    return "｜".join(titles)


def outline_prompt_block(proj_dir, mode: str = "", max_chars: int = 9500) -> str:
    """给“AI 一键生成大纲”的参考小说提示块；未上传参考小说时返回空字符串。"""
    meta = load_meta(proj_dir)
    if not meta:
        return ""
    text = load_source(proj_dir)
    if not text:
        return ""
    norm_mode = normalize_mode(mode) or DEFAULT_MODE
    chapters = load_chapters(proj_dir)
    rules = MODE_RULES.get(norm_mode, MODE_RULES[DEFAULT_MODE])

    parts = [
        f"【参考小说】文件名：{meta.get('filename', '参考小说.txt')}｜约 {_chars_label(int(meta.get('chars') or len(text)))}"
        f"｜{int(meta.get('chapters') or len(chapters) or 1)} 章",
        f"【参考方式】{MODE_LABELS[norm_mode]}",
        "参考小说是本次设定的最高依据：必须按【参考方式】执行，不能忽略参考内容，也不能违背下面的硬要求。",
    ]

    if norm_mode == "style":
        parts.append("【参考原文节选（只看文风：句式、节奏、叙述视角、对话方式，不得抄人物/情节）】")
        for pos, seg in _spread_samples(text, 5, 1350):
            parts.append(f"--- 节选（{pos}）---\n{seg}")
    elif norm_mode == "continue":
        titles = _title_list(chapters, 80)
        if titles:
            parts.append("【参考小说章节标题】" + titles)
        parts.append("【参考原文开头节选（了解人物与叙事口吻）】\n" + text[:1600])
        mid = max(0, len(text) // 2 - 400)
        parts.append("【参考原文中段节选】\n" + text[mid:mid + 800])
        tail_len = 3400
        parts.append("【参考原文结尾（续写必须紧接这里，不得重写已发生内容）】\n" + text[-tail_len:])
    else:
        titles = _title_list(chapters, 80)
        if titles:
            parts.append("【参考小说章节标题】" + titles)
        parts.append("【参考原文节选】")
        for pos, seg in _spread_samples(text, 4, 1500):
            parts.append(f"--- 节选（{pos}）---\n{seg}")

    parts.append(rules)
    block = "\n\n".join(parts)
    if len(block) > max_chars + 2500:
        block = block[:max_chars + 2500]
    return block


# ===== 写作阶段注入 =====

def _rewrite_chunk(proj_dir, chapter: int, total: int) -> str:
    text = load_source(proj_dir)
    n = len(text)
    if n == 0:
        return ""
    chapter = max(1, int(chapter))
    total = max(chapter, min(int(total or 1), 5000))
    chapters = load_chapters(proj_dir)
    if len(chapters) >= total:
        m = len(chapters)
        s_i = (chapter - 1) * m // total
        e_i = chapter * m // total
        if e_i <= s_i:
            e_i = min(m, s_i + 1)
        try:
            s = int(chapters[s_i]["start"])
            e = int(chapters[e_i - 1]["end"])
            seg = text[s:e].strip()
            if seg:
                return seg
        except Exception:
            pass
    # 章节数不够分：按全长均分，尽量落在换行边界
    s = round((chapter - 1) * n / total)
    e = round(chapter * n / total)
    if chapter > 1 and s < e - 80:
        nl = text.find("\n", s)
        if nl != -1 and nl < s + 200:
            s = nl + 1
    if chapter < total and e > s + 120:
        nl = text.rfind("\n", s + 80, e)
        if nl != -1:
            e = nl
    return text[s:e].strip()


def chapter_brief(proj_dir, canon: dict | None, chapter: int, total: int = 0) -> str:
    """写作上下文里的参考锚点：改写时给对应原文节选，续写第一章给原书结尾。"""
    if not proj_dir:
        return ""
    canon = canon or {}
    mode = normalize_mode(str(canon.get("reference_mode") or ""))
    if mode not in ("rewrite", "continue"):
        return ""
    meta = load_meta(proj_dir)
    if not meta:
        return ""
    ch = int(chapter or 1)
    if mode == "rewrite":
        try:
            tot = int(total or canon.get("total_ch_max") or canon.get("chapters") or 100)
        except (TypeError, ValueError):
            tot = 100
        chunk = _rewrite_chunk(proj_dir, ch, max(1, tot))
        if not chunk:
            return ""
        cap = 3000
        note = ""
        if len(chunk) > cap:
            chunk = chunk[:cap].rstrip()
            note = f"\n（参考原文较长，以上为第{ch}章对应原文的前{cap}字节选；按这部分的人物、事件和结果改写，不要写到后面的情节。）"
        return (
            f"【参考原文·第{ch}章（改写底稿，禁止照抄原句）】\n{chunk}{note}\n"
            "【改写硬要求】保留这一章的人物、事件顺序和结果，用新的叙述与措辞重写；"
            "不得整段照抄原文，不得跳过或提前写后面的情节；章末停在原文这一章的落点。"
        )
    # continue：只在第一章注入原书结尾，后续章节靠已生成的上一章自然衔接
    if ch != 1:
        return ""
    text = load_source(proj_dir)
    tail = text[-1500:].strip()
    if not tail:
        return ""
    return (
        "【参考小说·续写锚点（第一章必须紧接原书结尾，不得重写原书已发生内容）】\n"
        f"原书名：{meta.get('title') or meta.get('filename') or '参考小说'}｜原书约 {_chars_label(int(meta.get('chars') or len(text)))}"
        f"｜{int(meta.get('chapters') or 0)} 章\n"
        "【原书结尾节选】\n" + tail + "\n"
        "【续写硬要求】从原书结尾的最后状态往后写新剧情；沿用原书人物名、称呼、世界观和文风；"
        "严禁把原书已经写过的情节再写一遍，也不要总结前文。"
    )