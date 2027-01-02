# -*- coding: utf-8 -*-
"""码字日历 / 数据统计 / 错别字 / 敏感词

从 main.py 拆出（原第 3319–3464 行）。
共享对象（Pydantic 模型、路径与查库小工具）统一从 main 借；
main.py 在本文件之后才 include_router，且这些符号定义都更早，不构成循环导入。
"""
from fastapi import APIRouter, HTTPException

from main import (
    PROJECTS_DIR,
    _diag,
    crud,
    datetime,
    find_chapter_file,
    get_project_db,
    list_chapter_files,
    safe_project_name,
)

router = APIRouter()


# 码字日历：获取每天写了多少字
@router.get("/api/writing_calendar")
async def writing_calendar():
    """获取码字日历数据：每天写了多少字"""
    from collections import defaultdict
    daily_words = defaultdict(int)

    try:
        for project_dir in PROJECTS_DIR.iterdir():
            if not project_dir.is_dir():
                continue
            # 读取所有章节文件，按修改日期统计
            for chapter_file in list_chapter_files(project_dir):
                mtime = datetime.fromtimestamp(chapter_file.stat().st_mtime)
                date_str = mtime.strftime("%Y-%m-%d")
                text = chapter_file.read_text(encoding="utf-8")
                daily_words[date_str] += len(text)
    except Exception as e:
        return {"calendar": [], "error": str(e)}

    # 转换成列表
    result = [{"date": d, "words": w} for d, w in sorted(daily_words.items())]
    return {"calendar": result}

# 数据统计：每章字数/每章评分
@router.get("/api/stats")
async def stats(project: str):
    """获取数据统计：每章字数/每章评分"""
    project = safe_project_name(project)
    import config as _cfg
    proj_dir = _cfg.PROJECTS_DIR / project
    if not proj_dir.is_dir():
        raise HTTPException(404, "项目不存在，请从书架重新进入或新建一本书")

    chapters = []
    try:
        # 从数据库读章节，包括 review_score（只读已有库，不因查询顺手建目录/建库）
        db_file = proj_dir / "story.db"
        if not db_file.is_file():
            raise FileNotFoundError("story.db 不存在")
        conn = crud.get_conn(db_file)
        rows = conn.execute("SELECT chapter, title, word_count, review_score FROM chapters ORDER BY chapter").fetchall()
        for row in rows:
            chapters.append({
                "chapter": row["chapter"],
                "title": row["title"],
                "words": row["word_count"],
                "review_score": row["review_score"] or 5,
            })
        conn.close()
    except Exception as e:
        # 降级：从文件系统读
        try:
            chapter_files = list_chapter_files(proj_dir)
            for i, f in enumerate(chapter_files, 1):
                try:
                    text = f.read_text(encoding="utf-8")
                    chapters.append({
                        "chapter": i,
                        "title": f.stem,
                        "words": len(text),
                        "review_score": 5,
                    })
                except Exception as _exc:
                    _diag.swallow(__name__, _exc)
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

    return {"chapters": chapters}

# 错别字检查
@router.post("/api/typo_check")
async def typo_check(req: dict):
    """检查章节里的错别字"""
    project = safe_project_name(req.get("project", ""))
    chapter = req.get("chapter", 1)
    proj_dir = PROJECTS_DIR / project

    try:
        filepath = find_chapter_file(proj_dir, int(chapter))
    except Exception as e:
        raise HTTPException(500, f"定位章节失败: {e}")
    if not filepath:
        raise HTTPException(404, f"章节{chapter}不存在")
    try:
        text = filepath.read_text(encoding="utf-8")
    except Exception as e:
        raise HTTPException(500, f"读取章节失败: {e}")

    common_typos = {
        "的了": "了", "了的": "的", "在在": "在", "是是": "是",
        "做为": "作为", "按装": "安装", "必竟": "毕竟", "参于": "参与",
        "成份": "成分", "耽阁": "耽搁", "倒底": "到底", "掂记": "惦记",
        "烦燥": "烦躁", "防害": "妨害", "贯输": "灌输", "鬼计": "诡计",
        "含胡": "含糊", "寒喧": "寒暄", "即然": "既然", "急待": "亟待",
        "记算": "计算", "家俱": "家具", "建意": "建议", "交待": "交代",
        "脚色": "角色", "接恰": "接洽", "决别": "诀别", "克苦": "刻苦",
        "刻服": "克服", "肯求": "恳求", "烂调": "滥调", "劳骚": "牢骚",
        "冷莫": "冷漠", "连级": "连级", "录相": "录像", "轮廊": "轮廓",
        "摸仿": "模仿", "模胡": "模糊", "那怕": "哪怕", "年青": "年轻",
        "欧打": "殴打", "皮气": "脾气", "僻免": "避免", "偏面": "片面",
        "气慨": "气概", "签定": "签订", "敲榨": "敲诈", "切搓": "切磋",
        "清彻": "清澈", "人情事故": "人情世故", "手屈一指": "首屈一指",
        "水笼头": "水龙头", "说慌": "说谎", "松驰": "松弛", "耸恿": "怂恿",
        "通辑": "通缉", "完壁归赵": "完璧归赵", "消声匿迹": "销声匿迹",
        "小提大做": "小题大做", "修茸": "修葺", "寻序渐进": "循序渐进",
        "眼花撩乱": "眼花缭乱", "再接再励": "再接再厉", "责无旁代": "责无旁贷",
        "张慌失措": "张皇失措", "仗义直言": "仗义执言", "真知卓见": "真知灼见",
        "直接了当": "直截了当", "指高气扬": "趾高气扬", "中流抵柱": "中流砥柱",
        "走头无路": "走投无路",
    }

    typos = []
    lines = text.split('\n')
    for i, line in enumerate(lines, 1):
        for wrong, right in common_typos.items():
            if wrong in line:
                typos.append({"wrong": wrong, "right": right, "line": i})

    return {"typos": typos}

# 敏感词检查
@router.post("/api/sensitive_check")
async def sensitive_check(req: dict):
    """检查章节里的敏感词"""
    project = safe_project_name(req.get("project", ""))
    chapter = req.get("chapter", 1)
    proj_dir = PROJECTS_DIR / project

    try:
        filepath = find_chapter_file(proj_dir, int(chapter))
    except Exception as e:
        raise HTTPException(500, f"定位章节失败: {e}")
    if not filepath:
        raise HTTPException(404, f"章节{chapter}不存在")
    try:
        text = filepath.read_text(encoding="utf-8")
    except Exception as e:
        raise HTTPException(500, f"读取章节失败: {e}")

    sensitive_words = [
        "共产党", "国民党", "毛主席", "邓小平", "江泽民", "胡锦涛", "习近平",
        "社会主义", "资本主义", "共产主义", "封建迷信",
        "杀人", "放火", "强奸", "抢劫", "盗窃",
        "毒品", "吸毒", "贩毒", "卖淫", "嫖娼", "赌博",
        "自杀", "自残", "色情", "裸体", "性爱", "性交",
        "暴力", "血腥", "恐怖", "政治", "政府", "官员",
        "贪污", "腐败", "台独", "港独", "藏独", "疆独",
        "法轮功", "邪教",
    ]

    words = []
    for word in sensitive_words:
        count = text.count(word)
        if count > 0:
            words.append({"word": word, "count": count})

    return {"words": words}
