# -*- coding: utf-8 -*-
"""导出 TXT / 单章 / EPUB / PDF（直接依赖 fastapi/config/database，不再反向 import main）"""
import json
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse, Response

import config
from config import safe_project_name
from database import crud

router = APIRouter()


def _get_canon_path(name: str):
    pname = safe_project_name(name)
    return config.PROJECTS_DIR / pname / "story" / "state" / "canon.json"


def _existing_db(name: str):
    """只读导出绝不创建项目目录：项目或数据库不存在就返回 None。"""
    pname = safe_project_name(name)
    pdir = config.PROJECTS_DIR / pname
    db = pdir / "story.db"
    if not pdir.is_dir() or not db.is_file():
        return None
    return db



def _load_canon(canon_path: Path) -> dict:
    """读 canon.json；文件缺失或损坏时按无设定处理，导出不因此 500。"""
    try:
        if canon_path.exists():
            data = json.loads(canon_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def _book_title(canon: dict, safe: str) -> str:
    return str(canon.get("title") or "").strip() or safe


def _book_uid(safe: str) -> str:
    import uuid
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "pomelo-wenchuang:" + safe))

# ===== 导出 TXT =====
@router.get("/api/projects/{name}/export")
async def export_txt(name: str):
    """导出全书为 TXT"""
    safe = safe_project_name(name)
    db_path = _existing_db(safe)
    if not db_path:
        raise HTTPException(404, "项目不存在")
    conn = crud.get_conn(db_path)
    try:
        rows = conn.execute("SELECT title, content FROM chapters ORDER BY chapter").fetchall()
    finally:
        conn.close()
    lines = []
    for r in rows:
        lines.append(r["title"] or "")
        lines.append("")
        lines.append(r["content"] or "")
        lines.append("")
        lines.append("")
    txt = "\n".join(lines)
    filename = quote(f"{safe}.txt")
    return PlainTextResponse(txt, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})


@router.get("/api/projects/{name}/export/epub")
async def export_epub(name: str):
    """导出全书为 EPUB"""
    import zipfile
    from io import BytesIO
    safe = safe_project_name(name)
    db_path = _existing_db(safe)
    if not db_path:
        raise HTTPException(404, "项目不存在")
    with crud.db_session(db_path) as conn:
        rows = conn.execute("SELECT chapter, title, content FROM chapters ORDER BY chapter").fetchall()
    if not rows:
        raise HTTPException(404, "没有章节")

    # 读取书名
    canon_path = _get_canon_path(safe)
    book_title = _book_title(_load_canon(canon_path), safe)
    book_uid = _book_uid(safe)

    # 生成 EPUB
    from xml.sax.saxutils import escape as _xesc

    def _body_html(text: str) -> str:
        return "".join(f"<p>{_xesc(p.strip())}</p>" for p in (text or "").split("\n") if p.strip())

    buf = BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
        # mimetype
        zf.writestr('mimetype', 'application/epub+zip', compress_type=zipfile.ZIP_STORED)
        # container.xml
        zf.writestr('META-INF/container.xml', '''<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>''')
        # content.opf
        manifest_items = []
        spine_items = []
        for i, r in enumerate(rows):
            chap_file = f"chap_{i+1}.xhtml"
            manifest_items.append(f'<item id="chap{i+1}" href="{chap_file}" media-type="application/xhtml+xml"/>')
            spine_items.append(f'<itemref idref="chap{i+1}"/>')
            # 章节内容
            ch_title = _xesc(r["title"] or ("第%d章" % r["chapter"]))
            html = f'''<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN">
<head><title>{ch_title}</title></head>
<body>
<h1>{ch_title}</h1>
{_body_html(r["content"])}
</body></html>'''
            zf.writestr(f'OEBPS/{chap_file}', html)
        opf = f'''<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{_xesc(book_title)}</dc:title>
    <dc:language>zh-CN</dc:language>
    <dc:identifier id="bookid">urn:uuid:{book_uid}</dc:identifier>
  </metadata>
  <manifest>
    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
    {chr(10).join(manifest_items)}
  </manifest>
  <spine toc="ncx">
    {chr(10).join(spine_items)}
  </spine>
</package>'''
        zf.writestr('OEBPS/content.opf', opf)
        # toc.ncx
        nav_points = []
        for i, r in enumerate(rows):
            nav_title = _xesc(r["title"] or ("第%d章" % r["chapter"]))
            nav_points.append(f'''<navPoint id="nav{i+1}">
  <navLabel><text>{nav_title}</text></navLabel>
  <content src="chap_{i+1}.xhtml"/>
</navPoint>''')
        ncx = f'''<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
  <head><meta name="dtb:uid" content="urn:uuid:{book_uid}"/></head>
  <docTitle><text>{_xesc(book_title)}</text></docTitle>
  <navMap>
    {chr(10).join(nav_points)}
  </navMap>
</ncx>'''
        zf.writestr('OEBPS/toc.ncx', ncx)

    buf.seek(0)
    from urllib.parse import quote
    filename = quote(f"{safe}.epub")
    return Response(buf.getvalue(), media_type='application/epub+zip',
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})


@router.get("/api/projects/{name}/export/pdf")
async def export_pdf(name: str):
    """导出全书为 PDF"""
    try:
        from reportlab.lib.pagesizes import A5
        from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
    except ImportError:
        raise HTTPException(503, "PDF 导出需要可选组件 reportlab（安装后重启即可）；现在可先使用「导出 TXT / EPUB」。")
    from io import BytesIO

    safe = safe_project_name(name)
    db_path = _existing_db(safe)
    if not db_path:
        raise HTTPException(404, "项目不存在")
    with crud.db_session(db_path) as conn:
        rows = conn.execute("SELECT chapter, title, content FROM chapters ORDER BY chapter").fetchall()
    if not rows:
        raise HTTPException(404, "没有章节")

    # 读取书名
    canon_path = _get_canon_path(safe)
    book_title = _book_title(_load_canon(canon_path), safe)

    # 注册中文字体：优先使用随项目分发的字体（APK/Linux/macOS/Windows 通用）
    font_candidates = [
        Path(__file__).resolve().parents[1] / "web" / "fonts" / "ChillRoundM.ttf",
        Path(r"C:\Windows\Fonts\msyh.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
    ]
    font_path = next((p for p in font_candidates if p.exists()), None)
    if font_path is None:
        raise HTTPException(503, "未找到可用中文字体，暂无法导出 PDF；请先使用 TXT / EPUB 导出。")
    try:
        pdfmetrics.registerFont(TTFont('PomeloCN', str(font_path)))
        font_name = 'PomeloCN'
    except Exception:
        raise HTTPException(503, "中文字体加载失败，暂无法导出 PDF；请先使用 TXT / EPUB 导出。")

    # 生成 PDF
    from reportlab.lib.styles import ParagraphStyle
    from xml.sax.saxutils import escape as _xesc
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A5, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()
    # wordWrap='CJK'：中文没有空格分词，不设这个长段会整行冲出页面右边被裁掉
    title_style = ParagraphStyle('BookTitle', parent=styles['Title'], fontName=font_name, fontSize=20,
                                 leading=30, wordWrap='CJK')
    head_style = ParagraphStyle('ChapTitle', parent=styles['Heading2'], fontName=font_name, fontSize=14,
                                leading=24, spaceAfter=8, wordWrap='CJK')
    body_style = ParagraphStyle('Body', parent=styles['Normal'], fontName=font_name,
                                fontSize=10.5, leading=18, firstLineIndent=21, spaceAfter=6,
                                wordWrap='CJK')
    story = []

    # 书名
    story.append(Paragraph(_xesc(book_title), title_style))
    story.append(Spacer(1, 20))

    # 章节
    for r in rows:
        ch_title = r["title"] or ("第%d章" % r["chapter"])
        story.append(Paragraph(_xesc(ch_title), head_style))
        story.append(Spacer(1, 10))
        # 分段
        content = r["content"] or ""
        for para in content.split('\n'):
            if para.strip():
                story.append(Paragraph(_xesc(para.strip()), body_style))
        story.append(Spacer(1, 18))

    doc.build(story)
    buf.seek(0)

    from urllib.parse import quote
    filename = quote(f"{safe}.pdf")
    return Response(buf.getvalue(), media_type='application/pdf',
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})


@router.get("/api/projects/{name}/export/{chapter}")
async def export_chapter_txt(name: str, chapter: int):
    """导出单章为 TXT"""
    safe = safe_project_name(name)
    db_path = _existing_db(safe)
    if not db_path:
        raise HTTPException(404, "项目不存在")
    conn = crud.get_conn(db_path)
    try:
        row = conn.execute("SELECT title, content FROM chapters WHERE chapter=?", (chapter,)).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "章节不存在")
    txt = f"{row['title'] or ''}\n\n{row['content'] or ''}"
    filename = quote(f"{safe}_第{chapter}章.txt")
    return PlainTextResponse(txt, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"})
