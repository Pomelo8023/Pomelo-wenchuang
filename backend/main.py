# -*- coding: utf-8 -*-
"""灵云文创 · FastAPI entry（产品级）"""
import asyncio
import json
import os
import re
import threading
import time
import logging
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse, FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from config import get_project_db, get_project_dir, PROJECTS_DIR, VERSION, KEYS_PATH, safe_project_name
from security import (
    get_auth_token, is_loopback_client, host_allowed, token_ok, is_static_path,
)
from database import crud
from engine import engine as engine_module
from engine.llm import chat
from engine import canon_consistency
from engine import rulebook, incidents
import diagnostics as _diag
from json_io import atomic_write_json

# 直接 `python main.py` 启动时本模块名为 __main__；提前登记为 "main"，
# 避免 routes/quality.py 等子路由 `from main import ...` 时二次加载整个 main.py 造成循环导入。
import sys as _sys
_sys.modules.setdefault("main", _sys.modules[__name__])

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("lingyun")
PLATFORM = "android" if os.environ.get("POMELO_ANDROID") == "1" else ("windows" if os.name == "nt" else "desktop")


def _volumes_to_text(volumes) -> str:
    """卷级大纲 → 多行文本（每卷一行）。已经是一段文字就原样返回，list of dict 不再直接落库。"""
    if not volumes:
        return ""
    if isinstance(volumes, str):
        return volumes.strip()
    if isinstance(volumes, dict):
        volumes = volumes.get("volumes") or volumes.get("phases") or []
    if not isinstance(volumes, (list, tuple)):
        return str(volumes)
    lines = []
    for v in volumes:
        if isinstance(v, dict):
            name = v.get("name") or v.get("title") or v.get("volume") or ""
            rng = v.get("chapters") or v.get("range") or v.get("chapter_range") or ""
            desc = v.get("summary") or v.get("desc") or v.get("content") or ""
            head = " ".join(x for x in [str(name).strip(),
                                        f"（{rng}）" if rng else ""] if x).strip()
            lines.append((head + "：" if head else "") + str(desc).strip())
        else:
            lines.append(str(v).strip())
    return "\n".join(x for x in lines if x)


def _daily_backup():
    """每天第一次启动，把各项目的数据库、正文文件、状态文件复制一份，只留最近 7 天"""
    import shutil

    def _copy_db(src_db, dst_db):
        """WAL 模式下 copy2 只拷主文件，-wal 里的最近提交会丢；用 SQLite 在线备份接口拿一致副本"""
        import sqlite3
        src = sqlite3.connect(str(src_db), timeout=30)
        dst = sqlite3.connect(str(dst_db))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

    try:
        if not PROJECTS_DIR.exists():
            return
        root = PROJECTS_DIR.parent / "backups"
        stamp = time.strftime("%Y%m%d")
        target = root / stamp
        if target.exists():
            return
        target.mkdir(parents=True, exist_ok=True)
        for d in PROJECTS_DIR.iterdir():
            if not d.is_dir() or d.name.startswith("_删除中_"):
                continue
            out = target / d.name
            out.mkdir(parents=True, exist_ok=True)
            db = d / "story.db"
            if db.exists():
                try:
                    _copy_db(db, out / "story.db")
                except Exception as e:
                    log.warning(f"备份 {d.name}/story.db 失败: {e}")
            # 正文 md 里可能有"手动编辑/AI 局部修改"的内容，光备库不够
            body = d / "正文"
            if body.exists():
                try:
                    shutil.copytree(body, out / "正文", dirs_exist_ok=True)
                except Exception as e:
                    log.warning(f"备份 {d.name}/正文 失败: {e}")
            state = d / "story" / "state"
            if state.exists():
                try:
                    shutil.copytree(state, out / "state", dirs_exist_ok=True)
                except Exception as e:
                    log.warning(f"备份 {d.name}/state 失败: {e}")
        # 只保留 7 份（只轮转日期目录，别动用户手工建的"修复_xxx"这类目录）
        olds = sorted([x for x in root.iterdir() if x.is_dir() and x.name.isdigit()])
        for x in olds[:-7]:
            shutil.rmtree(x, ignore_errors=True)
        log.info(f"每日备份完成：{target}")
    except Exception as e:
        log.warning(f"每日备份失败: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 每日备份放后台线程异步执行，不阻塞服务启动
    try:
        asyncio.create_task(asyncio.to_thread(_daily_backup))
    except Exception as _be:
        log.warning("每日备份启动失败: %s", _be)
    # 启动：清理上次未删除成功的项目
    if PROJECTS_DIR.exists():
        import shutil
        import gc
        for d in PROJECTS_DIR.iterdir():
            if d.is_dir() and d.name.startswith("_删除中_"):
                log.info(f"清理待删除目录: {d.name}")
                # 多次尝试删除
                for attempt in range(5):
                    try:
                        shutil.rmtree(d)
                        break
                    except PermissionError:
                        gc.collect()
                        time.sleep(0.5)
    
    # 启动：自动继续上次 running 的项目
    if PROJECTS_DIR.exists():
        running_projects = []
        for d in PROJECTS_DIR.iterdir():
            if d.is_dir():
                try:
                    db = get_project_db(d.name)
                    crud.init_db(db)
                    conn = crud.get_conn(db)
                    pr = crud.get_progress(conn)
                    conn.close()
                    if pr.get("status") == "running":
                        running_projects.append((d.name, pr))
                except Exception as e:
                    log.warning(f"检查项目 {d.name} status 失败: {e}")
        # 自动继续上次 running 的项目（默认关闭，避免一开机就悄悄烧 API 额度）
        auto_resume = os.environ.get("POMELO_AUTO_RESUME", "0") in ("1", "true", "True")
        if running_projects and not auto_resume:
            for name, _pr in running_projects:
                try:
                    conn = crud.get_conn(get_project_db(name))
                    crud.update_progress(
                        conn, status="stopped", current_step="interrupted",
                        last_error=f"服务重启，第{_pr.get('current_chapter', '?')}章未写完，已中断（点「继续」接着写）")
                    conn.close()
                    log.info(f"上次未完成的项目 {name} 已置为暂停，可在界面点继续")
                except Exception as e:
                    log.warning(f"重置项目 {name} 状态失败: {e}")
            running_projects = []
        if running_projects:
            name, pr = running_projects[0]
            log.info(f"自动继续上次项目: {name}")
            try:
                spawn_engine_job(
                    name,
                    pr.get("total_chapters", 100),
                    start_chapter=pr.get("current_chapter", 1),
                    on_event=lambda event, _n=name: push_event(_n, event),
                )
            except Exception as e:
                log.warning(f"自动继续项目 {name} 失败: {e}")
                # 失败的话重置为 stopped
                _set_progress_quiet(name, status="stopped", current_step="interrupted",
                                    last_error=f"自动继续失败：{str(e)[:120]}")
    _start_watchdog()
    yield


app = FastAPI(title="柚子文创 API", version=VERSION, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8000", "http://localhost:8000"],
    allow_methods=["*"], allow_headers=["*"],
)


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    """默认本机访问；局域网访问必须带访问令牌，并拒绝 DNS rebinding / 跨站写请求。"""
    path = request.url.path
    host = request.headers.get("host", "")
    if not host_allowed(host):
        return JSONResponse(status_code=400, content={"error": "非法 Host 请求头"})
    # 跨站写请求保护：浏览器跨站表单/脚本通常带 Origin 或 Sec-Fetch-Site
    if request.method not in ("GET", "HEAD", "OPTIONS") and path.startswith("/api/"):
        origin = request.headers.get("origin", "")
        if origin:
            from urllib.parse import urlparse as _urlparse
            o_host = _urlparse(origin).netloc.lower()
            if o_host and o_host != host.lower():
                return JSONResponse(status_code=403, content={"error": "跨站写请求被拒绝"})
        if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
            return JSONResponse(status_code=403, content={"error": "跨站写请求被拒绝"})
    # 应用层请求体上限（防止恶意超大 JSON 拖垮内存）
    try:
        if int(request.headers.get("content-length") or 0) > 64 * 1024 * 1024:
            return JSONResponse(status_code=413, content={"error": "请求体超过 64MB 上限"})
    except ValueError:
        pass

    def _with_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    client_host = request.client.host if request.client else ""
    if not is_loopback_client(client_host):
        if path in ("/health", "/api/health") or (request.method == "GET" and is_static_path(path)):
            return _with_headers(await call_next(request))
        supplied = request.cookies.get("pomelo_token") or ""
        auth = request.headers.get("authorization", "")
        if not supplied and auth.lower().startswith("bearer "):
            supplied = auth[7:].strip()
        if not supplied:
            supplied = request.headers.get("x-pomelo-token", "")
        if not supplied and request.method == "GET":
            supplied = request.query_params.get("token", "")
        if not token_ok(supplied):
            return JSONResponse(status_code=401, content={
                "error": "需要访问令牌：请从电脑端窗口复制带 ?token= 的局域网地址后打开"
            })
        if path == "/" and request.query_params.get("token"):
            from fastapi.responses import RedirectResponse
            resp = RedirectResponse(url="/", status_code=302)
            resp.set_cookie("pomelo_token", get_auth_token(), httponly=True,
                            samesite="strict", max_age=30 * 24 * 3600)
            return resp
    return _with_headers(await call_next(request))

class _JobRegistry(dict):
    """线程安全的任务登记表：生成线程、看门狗、健康探针和 API 会并发读写。"""

    def __init__(self):
        super().__init__()
        self._lock = threading.RLock()

    def get(self, key, default=None):
        with self._lock:
            return super().get(key, default)

    def pop(self, key, *args):
        with self._lock:
            return super().pop(key, *args)

    def __setitem__(self, key, value):
        with self._lock:
            super().__setitem__(key, value)

    def __delitem__(self, key):
        with self._lock:
            super().__delitem__(key)

    def __contains__(self, key):
        with self._lock:
            return super().__contains__(key)

    def items(self):
        with self._lock:
            return list(super().items())

    def keys(self):
        with self._lock:
            return list(super().keys())

    def values(self):
        with self._lock:
            return list(super().values())


running_jobs: _JobRegistry = _JobRegistry()

# 生成卡死判定：这么长时间没有任何事件，就当它卡住了，自动暂停（可用环境变量覆盖）。
# 正常一章 20~35 分钟，但每几分钟就有一次事件；整整 20 分钟一个事件都没有才算异常，
# 阈值太短会误杀正常的长调用（大纲/审稿动辄 3~5 分钟）。
try:
    STALL_SECONDS = int(os.environ.get("POMELO_STALL_SECONDS", "1200") or 1200)
except ValueError:
    STALL_SECONDS = 1200
if STALL_SECONDS < 300:
    STALL_SECONDS = 300


def _set_progress_quiet(project: str, **fields):
    """改进度状态，出错只记日志，绝不把调用方带崩。"""
    try:
        conn = crud.get_conn(get_project_db(project))
        try:
            crud.update_progress(conn, **fields)
        finally:
            conn.close()
    except Exception as e:  # 项目被删/库被锁都可能失败，不影响主流程
        log.warning(f"更新项目 {project} 进度失败: {e}")


def spawn_engine_job(project: str, total_chapters: int, start_chapter: int = 1,
                     end_chapter: int = 0, on_event=None, skip_existing: bool = False,
                     force_replan: bool = False, rewrite_note: str = "") -> dict:
    """起一个生成线程，并在线程结束时自动销号。

    以前只登记不注销：跑完的项目会永远留在 running_jobs 里，/api/health 一直报"在跑"，
    界面上那个项目也永远显示"生成中"。
    """
    stop_event = threading.Event()
    job = {
        "thread": None,
        "stop_event": stop_event,
        "started_at": time.time(),
        "last_event": time.time(),
        "stalled": False,
    }

    def _push(ev):
        job["last_event"] = time.time()
        if on_event:
            on_event(ev)

    def _target():
        try:
            engine_module.run_engine(project, total_chapters, _push, stop_event,
                                     start_chapter, end_chapter, skip_existing=skip_existing,
                                     force_replan=force_replan, rewrite_note=rewrite_note)
        except BaseException as e:  # 线程里抛什么都别静默带走
            msg = f"{type(e).__name__}: {str(e)[:150]}"
            log.exception(f"生成线程异常退出：{project}")
            try:
                push_event(project, {"type": "error", "chapter": 0,
                                     "msg": f"生成线程异常退出：{msg}"})
            except Exception as _exc:
                _diag_swallow(_exc)
            _set_progress_quiet(project, status="error", current_step="crashed",
                                last_error=f"生成线程异常退出：{msg}")
        finally:
            if running_jobs.get(project) is job:
                running_jobs.pop(project, None)

    t = threading.Thread(target=_target, daemon=True)
    job["thread"] = t
    running_jobs[project] = job
    t.start()
    return job


def _diag_swallow(exc):
    try:
        _diag.swallow(__name__, exc)
    except Exception:
        pass


def _watchdog_loop():
    """看门狗：每隔 30 秒扫一遍（具体判定在 _watchdog_tick，方便单独测）。"""
    while True:
        time.sleep(30)
        try:
            _watchdog_tick()
        except Exception as e:  # 看门狗自己挂了就没人看门了
            log.warning(f"看门狗巡检出错: {e}")


def _watchdog_tick():
    """扫一遍：清掉已结束的任务，把长时间没动静的任务按暂停收尾。"""
    now = time.time()
    for name, job in list(running_jobs.items()):
        t = job.get("thread")
        if t is None or not t.is_alive():
            if running_jobs.get(name) is job:
                running_jobs.pop(name, None)
            continue
        if job.get("stalled"):
            continue
        last = job.get("last_event") or job.get("started_at") or now
        idle = now - last
        if idle < STALL_SECONDS:
            continue
        job["stalled"] = True
        job["stop_event"].set()
        mins = int(idle // 60)
        reason = (f"生成卡住：{mins} 分钟没有任何进展，已自动暂停。"
                  f"可以点「继续」从本章重试；反复卡同一章就换模型或缩小字数再试。")
        log.warning(f"任务卡死：{name}，静默 {mins} 分钟，已自动暂停")
        push_event(name, {"type": "error", "chapter": 0, "msg": reason})
        # 等引擎自己收尾（它可能也会写一次 paused），再盖一次章，确保原因不被"已暂停"覆盖
        time.sleep(2)
        _set_progress_quiet(name, status="paused", current_step="stalled", last_error=reason)


def _start_watchdog():
    if any(getattr(t, "name", "") == "pomelo-watchdog" for t in threading.enumerate()):
        return
    threading.Thread(target=_watchdog_loop, name="pomelo-watchdog", daemon=True).start()


# 市场雷达缓存（一次 LLM 调用十几秒，重复点开不该重算）
_RADAR_CACHE: dict = {"ts": 0.0, "data": None}
# 静态文件路径（兼容打包后）
import sys
if getattr(sys, 'frozen', False):
    # 打包后
    HTML_DIR = Path(sys._MEIPASS) / "web"
else:
    # 开发时
    HTML_DIR = Path(__file__).parent / "web"
event_queues: dict[str, deque] = {}

# 拆分出去的路由
from routes.toggles import router as toggles_router
from routes.project import router as project_router
app.include_router(toggles_router)
app.include_router(project_router)


def push_event(project: str, event: dict):
    event["id"] = int(time.time() * 1000)
    if project not in event_queues:
        event_queues[project] = deque(maxlen=200)
    event_queues[project].append(event)


def list_chapter_files(proj_dir) -> list:
    """列出项目正文目录下的章节 md 文件，排除 .v1.md 备份"""
    proj_dir = Path(proj_dir)
    files = sorted(proj_dir.glob("正文/第*章*.md"))
    return [f for f in files if not f.name.endswith(".v1.md")]


def find_chapter_file(proj_dir, chapter: int):
    """按章号取正文文件（同章号有多份时取最新的一份），找不到返回 None"""
    import re as _re
    matched = []
    for f in list_chapter_files(proj_dir):
        m = _re.match(r"第(\d+)章", f.name)
        if m and int(m.group(1)) == chapter:
            matched.append(f)
    if not matched:
        return None
    return max(matched, key=lambda p: p.stat().st_mtime)


def safe_chapter_title(title: str, fallback: str = "") -> str:
    """章节标题只保留安全字符：防止标题里的路径分隔符把文件写到项目目录之外"""
    from config import safe_filename
    return safe_filename(title, fallback or "未命名")


_CN_DIGITS = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
              "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def parse_chapter_no(text: str, default: int = 0) -> int:
    """从“第X章”“第12章”里解析章号，解析不出返回 default"""
    import re as _re
    m = _re.search(r'第([一二三四五六七八九十百千零两\d]+)章', text or "")
    if not m:
        return default
    s = m.group(1)
    if s.isdigit():
        return int(s)
    total, num = 0, 0
    for ch in s:
        if ch in _CN_DIGITS:
            num = _CN_DIGITS[ch]
        elif ch == "十":
            total += (num or 1) * 10
            num = 0
        elif ch == "百":
            total += (num or 1) * 100
            num = 0
        elif ch == "千":
            total += (num or 1) * 1000
            num = 0
    return (total + num) or default


@app.exception_handler(ValueError)
async def value_error_handler(request, exc):
    # 项目名/参数校验 ValueError 属于客户端输入问题，返回 400 而不是 500
    log.warning("参数校验失败 %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(status_code=400, content={"error": str(exc) or "参数无效", "detail": str(exc) or "参数无效"})


from starlette.exceptions import HTTPException as _StarletteHTTPException


@app.exception_handler(_StarletteHTTPException)
async def http_exception_handler(request, exc):
    """统一 HTTPException 响应：保留真实 4xx/5xx 状态码，同时带 detail 与 error 兼容前端新旧取值。"""
    detail = exc.detail
    err_msg = detail if isinstance(detail, str) else str(detail)
    return JSONResponse(status_code=exc.status_code,
                        content={"detail": detail, "error": err_msg},
                        headers=getattr(exc, "headers", None))


@app.exception_handler(Exception)
async def global_error_handler(request, exc):
    log.exception("未处理异常 %s %s: %s", request.method, request.url.path, exc)
    # 详细堆栈只写服务端日志，不把绝对路径/SQL/密钥URL等内部细节回传给客户端
    msg = "服务器内部错误，请稍后重试（详情见后端日志）"
    return JSONResponse(status_code=500, content={"error": msg, "detail": msg})


@app.get("/login")
async def login():
    from fastapi.responses import RedirectResponse
    return RedirectResponse("/", status_code=302)

@app.get("/health")
async def health_check():
    """存活探针：只反映服务是否在线，返回固定结构，和 diagnostics 分开。"""
    return {"status": "ok", "version": VERSION}


@app.get("/api/diagnostics")
async def get_diagnostics(limit: int = 50):
    """诊断：被吞掉的异常统计 + 最近日志（排障用）"""
    return {"stats": _diag.stats(), "recent": _diag.recent(limit)}


@app.get("/api/health")
async def health():
    # 顺手清掉已经跑完的登记：以前只登记不注销，健康探针会把完成的项目一直报成"在跑"
    for _name, _job in list(running_jobs.items()):
        _t = _job.get("thread")
        if _t is None or not _t.is_alive():
            running_jobs.pop(_name, None)
    return {"status": "ok", "version": VERSION, "platform": PLATFORM,
            "running": list(running_jobs.keys()),
            "stall_seconds": STALL_SECONDS}


@app.get("/api/version")
async def version():
    return {"version": VERSION, "platform": PLATFORM}


@app.get("/api/capabilities")
async def capabilities():
    pdf_ok = False
    try:
        import reportlab  # noqa: F401
        pdf_ok = True
    except Exception:
        pass
    return {"pdf_export": pdf_ok, "platform": PLATFORM}


@app.get("/api/lan-ip")
async def lan_ip(request: Request):
    """返回局域网 IP（带一次性访问令牌展示，仅本机/已认证用户可读）"""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
    except OSError as _exc:
        _diag.swallow(__name__, _exc, "取本机内网 IP 失败，回退 127.0.0.1")
        return {"ip": "127.0.0.1", "url": f"http://127.0.0.1:{request.url.port or 8000}"}
    port = request.url.port or int(os.environ.get("POMELO_PORT", "8000") or 8000)
    token = get_auth_token()
    return {"ip": ip, "url": f"http://{ip}:{port}/?token={token}", "token_required": True}


@app.get("/api/genres")
async def genres_list():
    from engine.genres import list_genres
    return {"genres": list_genres()}


class GenerateRequest(BaseModel):
    project_name: str
    total_chapters: int = 100
    start_chapter: int = 1  # 续写时从第N章开始
    words_per: int = 2000
    end_chapter: int = 0    # >0 时只写这一章（单章重写），不往后顺延
    force: bool = False     # 明确要覆盖已有章节时才允许
    force_replan: bool = False   # 重写模式：强制重新规划本章任务单，不复用旧任务单
    rewrite_note: str = ""       # 用户对重写的具体要求（可选）


class StopRequest(BaseModel):
    project_name: str


class SettingsRequest(BaseModel):
    title: str = ""
    tags: str = ""
    intro: str = ""
    style: str = ""
    genre: str = "都市重生智斗"
    total_ch_min: str = ""
    total_ch_max: str = ""
    words_min: str = ""
    words_max: str = ""
    protagonist_name: str = ""
    protagonist_realm: str = ""
    protagonist_personality: str = ""
    character_tag: str = ""
    short_goal: str = ""
    emotion_hook: str = ""
    world_setting: str = ""
    outline: str = ""
    volume_outline: str = ""
    chapter_outline: str = ""
    phases: str = ""
    power_system: str = ""
    gold_finger: str = ""
    villain: str = ""
    must_include: str = ""
    forbidden_words: str = ""
    era: str = ""
    era_year: str = ""
    tech_level: str = ""
    style_anchors: str = ""
    taboos: str = ""
    reference_mode: str = ""  # 参考小说使用方式：style/structure/setting/full_new/rewrite/continue
    force: bool = False  # 已有正文的书改书名时，必须显式确认


class NewProjectRequest(BaseModel):
    name: str = ""
    title: str = ""


class KeysRequest(BaseModel):
    BASE_URL1: str = ""
    MODEL1: str = ""
    API_KEY1: str = ""
    PROVIDER1: str = ""
    BASE_URL2: str = ""
    MODEL2: str = ""
    API_KEY2: str = ""
    PROVIDER2: str = ""
    BASE_URL3: str = ""
    MODEL3: str = ""
    API_KEY3: str = ""
    PROVIDER3: str = ""
    MAX_TOKENS: str = ""
    TEMPERATURE: str = ""
    PRICE_INPUT: str = ""
    PRICE_CACHED_INPUT: str = ""
    PRICE_OUTPUT: str = ""
    ZHIPU_KEY: str = ""
    SILICONFLOW_KEY: str = ""
    DEEPSEEK_KEY: str = ""


class OutlineRequest(BaseModel):
    topic: str = ""
    style: str = "都市重生智斗"
    chapters: int = 30
    project_name: str = ""
    force: bool = False  # 已有正文的书，一键生成会覆盖设定，必须显式确认
    reference_mode: str = ""  # 参考小说使用方式，空则读 canon 里已保存的


# ===== 项目 =====
# 记录已清空的项目名，阻止旧页面轮询把空目录重新建出来；持久化到 projects/_cleared.json
_CLEARED_STATE_PATH = PROJECTS_DIR / "_cleared.json"


def _load_cleared_projects() -> set[str]:
    try:
        if _CLEARED_STATE_PATH.exists():
            data = json.loads(_CLEARED_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return {str(x) for x in data if str(x)}
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    return set()


_CLEARED_PROJECTS: set[str] = _load_cleared_projects()


def _save_cleared_projects():
    try:
        if _CLEARED_PROJECTS:
            PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
            _CLEARED_STATE_PATH.write_text(
                json.dumps(sorted(_CLEARED_PROJECTS), ensure_ascii=False), encoding="utf-8"
            )
        elif _CLEARED_STATE_PATH.exists():
            _CLEARED_STATE_PATH.unlink()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)


@app.middleware("http")
async def reject_cleared_project(request: Request, call_next):
    path = request.url.path
    prefixes = ("/api/projects/", "/api/get_feedback/", "/api/clear_feedback/", "/api/get_modify_log/")
    matched_prefix = next((p for p in prefixes if path.startswith(p)), "")
    if matched_prefix:
        from urllib.parse import unquote
        raw_name = unquote(path[len(matched_prefix):].split("/", 1)[0])
        if raw_name:
            try:
                pname = safe_project_name(raw_name)
            except ValueError:
                msg = "项目名不合法"
                return JSONResponse({"detail": msg, "error": msg}, status_code=400)
            # 清空/删除后记下墓碑：旧页面还会拿着旧项目名轮询，不能因为目录被某次请求
            # 重新 mkdir 出来就放行，否则会“删了又复活成空书”。用户重新新建同名书时
            # create_project 会显式 discard 这个墓碑，不会误伤正常新建。
            if pname in _CLEARED_PROJECTS:
                msg = "项目不存在或已被删除"
                return JSONResponse({"detail": msg, "error": msg}, status_code=404)
            # 只读/写入项目接口统一先确认项目目录真实存在：
            # 否则章节/进度/导出等路由里的 get_project_db() 会 mkdir，把误访问或残留请求
            # 变成一本“凭空出现的空书”。只有 POST /api/projects 负责新建项目。
            if not (PROJECTS_DIR / pname).is_dir():
                msg = "项目不存在，请从书架重新进入或新建一本书"
                return JSONResponse({"detail": msg, "error": msg}, status_code=404)
    return await call_next(request)


@app.post("/api/projects")
def create_project(req: NewProjectRequest):
    """真正在服务器上建一本书：目录 + 空库 + 空设定，避免只改前端变量、结果写进旧书。"""
    raw = (req.name or req.title or "").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="项目名不能为空")
    name = safe_project_name(raw)
    p = PROJECTS_DIR / name
    if p.exists():
        raise HTTPException(status_code=409, detail=f"项目《{name}》已存在，换个名字")
    _CLEARED_PROJECTS.discard(name)
    _save_cleared_projects()
    p.mkdir(parents=True)
    (p / "正文").mkdir(exist_ok=True)
    (p / "设定集").mkdir(exist_ok=True)
    (p / "story" / "state").mkdir(parents=True, exist_ok=True)
    title = (req.title or raw).strip() or name
    db = get_project_db(name)
    crud.init_db(db)
    conn = crud.get_conn(db)
    try:
        crud.update_meta(conn, title=title)
        if conn.execute("SELECT COUNT(*) FROM progress").fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO progress (id, current_chapter, total_chapters, status, current_step, retry_count, last_error) "
                "VALUES (1, 0, 100, 'idle', '', 0, '')"
            )
            conn.commit()
    finally:
        conn.close()
    canon = {"title": title, "chapter_outline": [], "outline": "", "must_include": "", "forbidden_words": ""}
    (p / "story" / "state" / "canon.json").write_text(
        json.dumps(canon, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"ok": True, "name": name, "title": title}


def _me_project_dirs():
    """「我的」页统计口径：只认带 story.db 的正式项目目录，跳过 _ 开头的内部项。"""
    if not PROJECTS_DIR.exists():
        return []
    out = []
    for d in PROJECTS_DIR.iterdir():
        try:
            if d.is_dir() and not d.name.startswith("_") and (d / "story.db").exists():
                out.append(d)
        except OSError:
            continue
    return out


def _me_dir_stats(path: Path):
    total = 0
    files = 0
    latest = 0.0
    try:
        for f in path.rglob("*"):
            if f.is_file():
                st = f.stat()
                total += st.st_size
                files += 1
                if st.st_mtime > latest:
                    latest = st.st_mtime
    except OSError:
        pass
    return total, files, latest


def _me_cache_files(proj_dir: Path):
    """可安全清理的草稿缓存：拒收草稿与未提交工作稿，不动已落库正文/备份/设定。"""
    drafts = proj_dir / "story" / "drafts"
    if not drafts.is_dir():
        return []
    out = []
    try:
        for f in drafts.iterdir():
            if not f.is_file():
                continue
            name = f.name
            if "_拒收_" in name or name.startswith("working_"):
                out.append(f)
    except OSError:
        pass
    return out


def _me_collect():
    overview = {
        "projects": 0, "chapters": 0, "words": 0,
        "storage_bytes": 0,
        "cache_files": 0, "cache_bytes": 0,
        "rejected_drafts": 0, "working_drafts": 0,
        "backup_files": 0, "backup_bytes": 0, "latest_backup": 0,
        "version": VERSION, "platform": PLATFORM,
    }
    backups = []
    for d in _me_project_dirs():
        overview["projects"] += 1
        size, _files, _latest = _me_dir_stats(d)
        overview["storage_bytes"] += size
        # 章节 / 字数：单本书坏库或正在写入时不影响整页统计
        conn = None
        try:
            conn = crud.get_conn(d / "story.db")
            row = conn.execute("SELECT COUNT(*), COALESCE(SUM(word_count), 0) FROM chapters").fetchone()
            overview["chapters"] += int(row[0] or 0)
            overview["words"] += int(row[1] or 0)
        except Exception as _exc:
            _diag.swallow(__name__, _exc, f"我的页统计跳过 chapters：{d.name}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        for f in _me_cache_files(d):
            try:
                overview["cache_bytes"] += f.stat().st_size
                overview["cache_files"] += 1
                if "_拒收_" in f.name:
                    overview["rejected_drafts"] += 1
                else:
                    overview["working_drafts"] += 1
            except OSError:
                continue
        bdir = d / "备份"
        if bdir.is_dir():
            bsize, bfiles, blast = _me_dir_stats(bdir)
            overview["backup_files"] += bfiles
            overview["backup_bytes"] += bsize
            if blast > overview["latest_backup"]:
                overview["latest_backup"] = blast
            title = d.name
            canon_path = d / "story" / "state" / "canon.json"
            if canon_path.exists():
                try:
                    canon = json.loads(canon_path.read_text(encoding="utf-8"))
                    title = canon.get("title", d.name)
                except Exception:
                    pass
            latest_file = ""
            for f in bdir.rglob("*"):
                try:
                    if f.is_file() and f.stat().st_mtime == blast:
                        latest_file = f.name
                        break
                except OSError:
                    continue
            backups.append({
                "project": d.name, "title": title,
                "files": bfiles, "bytes": bsize,
                "latest_at": blast, "latest_file": latest_file,
            })
    backups.sort(key=lambda x: x.get("latest_at", 0), reverse=True)
    return overview, backups


@app.get("/api/me/overview")
async def me_overview():
    """「我的」页顶部创作概览 + 存储/缓存/备份统计，全部来自本机真实数据。"""
    overview, _backups = _me_collect()
    return overview


@app.get("/api/me/backups")
async def me_backups():
    """我的 → 备份与恢复：按每本书列出可一键恢复的快照（每日备份 + 手动/章节归档 + 最新进度）。"""
    _overview, backups = _me_collect()
    try:
        from engine import backup_store as _bkstore
    except Exception:
        _bkstore = None
    title_map = {b.get("project"): b.get("title") for b in backups}
    projects, flat = [], []
    if _bkstore is not None:
        for d in _me_project_dirs():
            try:
                pts = _bkstore.list_restore_points(d, PROJECTS_DIR)
            except Exception as e:
                log.warning(f"列出 {d.name} 恢复点失败: {e}")
                continue
            for pt in pts:
                pt["project"] = d.name
                pt["title"] = title_map.get(d.name) or d.name
                flat.append(pt)
            projects.append({"project": d.name, "title": title_map.get(d.name) or d.name, "points": pts})
    projects.sort(key=lambda g: max([float(x.get("timestamp") or 0) for x in g.get("points") or []] or [0]), reverse=True)
    flat.sort(key=lambda x: float(x.get("timestamp") or 0), reverse=True)
    return {"backups": backups, "projects": projects, "points": flat}


@app.post("/api/me/cache/clear")
async def me_cache_clear():
    """清理草稿缓存（拒收草稿 + 未提交工作稿）。不动正文、备份、设定与密钥。"""
    removed = 0
    freed = 0
    failed = 0
    for d in _me_project_dirs():
        for f in _me_cache_files(d):
            try:
                size = f.stat().st_size
                f.unlink()
                removed += 1
                freed += size
            except OSError:
                failed += 1
    return {"removed": removed, "freed_bytes": freed, "failed": failed}


class AppFeedbackBody(BaseModel):
    content: str = ""
    contact: str = ""


@app.post("/api/me/feedback")
async def me_feedback(body: AppFeedbackBody):
    """意见反馈先落本机；App 不自动外发，由用户复制后发给作者。"""
    content = (body.content or "").strip()
    contact = (body.contact or "").strip()[:100]
    if not content:
        raise HTTPException(status_code=400, detail="请先填写反馈内容")
    if len(content) > 2000:
        raise HTTPException(status_code=400, detail="反馈内容请控制在 2000 字以内")
    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    path = PROJECTS_DIR / "_app_feedback.json"
    items = []
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                items = raw
        except Exception:
            items = []
    item = {
        "id": int(time.time() * 1000),
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "content": content,
        "contact": contact,
        "version": VERSION,
        "platform": PLATFORM,
    }
    items.append(item)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items[-200:], ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return {"ok": True, "id": item["id"], "created_at": item["created_at"]}


@app.get("/api/projects")
async def list_projects():
    if not PROJECTS_DIR.exists():
        return []
    result = []
    for d in PROJECTS_DIR.iterdir():
        if not d.is_dir() or d.name.startswith("_"):
            continue
        db = d / "story.db"
        if not db.exists():
            continue
        conn = None
        written_chapters = 0
        latest_chapter = 0
        meta_title = ""
        try:
            conn = crud.get_conn(db)
            p = crud.get_progress(conn)
            # 书架展示用真实已落库章数：导入书/手工写库的书不一定推进度指针
            try:
                _crow = conn.execute(
                    "SELECT COUNT(*), COALESCE(MAX(chapter),0) FROM chapters "
                    "WHERE TRIM(COALESCE(content,'')) <> ''"
                ).fetchone()
                written_chapters = int(_crow[0] or 0)
                latest_chapter = int(_crow[1] or 0)
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
            try:
                meta_title = str(crud.get_meta(conn).get("title") or "").strip()
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
        except Exception as _exc:
            # 单个残留的空库/坏库不能让整个书架 500
            _diag.swallow(__name__, _exc, f"跳过未初始化或损坏的项目库：{d.name}")
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception as _exc:
                    _diag.swallow(__name__, _exc)
        # 书名优先 canon.json；没有 canon 时回退 project_meta（导入接口写入的书名）
        canon_path = d / "story" / "state" / "canon.json"
        title = ""
        if canon_path.exists():
            try:
                canon = json.loads(canon_path.read_text(encoding="utf-8"))
                if isinstance(canon, dict):
                    title = str(canon.get("title") or "").strip()
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
        title = title or meta_title or d.name
        result.append({
            "name": d.name,
            "title": title,
            "status": p.get("status", "idle"),
            "current_chapter": p.get("current_chapter", 0),
            "total_chapters": p.get("total_chapters", 0),
            "written_chapters": written_chapters,
            "latest_chapter": latest_chapter,
            # 把中断原因带到列表上，否则界面只能显示一个没有理由的"已停止"
            "current_step": p.get("current_step", ""),
            "last_error": p.get("last_error", ""),
        })
    result.sort(key=lambda x: (x["status"] != "running", -int(x["current_chapter"] or 0), -int(x.get("written_chapters") or 0)))
    return result


@app.delete("/api/projects")
async def clear_projects():
    """清空书架：停止任务，把所有项目目录移入回收站，返回删除数量。"""
    import gc
    import shutil
    import time as _time
    if not PROJECTS_DIR.exists():
        return {"status": "cleared", "deleted": 0, "failed": []}
    dirs = [d for d in PROJECTS_DIR.iterdir() if d.is_dir() and not d.name.startswith("_")]
    for d in dirs:
        pname = d.name
        job = running_jobs.get(pname)
        if job and job.get("thread") is not None and job["thread"].is_alive():
            job["stop_event"].set()
            for _ in range(50):
                if not job["thread"].is_alive():
                    break
                await asyncio.sleep(0.1)
        try:
            db = get_project_db(pname)
            conn = crud.get_conn(db)
            try:
                conn.execute("UPDATE progress SET status = 'stopped'")
                conn.commit()
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                conn.close()
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
        event_queues.pop(pname, None)
        running_jobs.pop(pname, None)
    gc.collect()
    await asyncio.sleep(0.2)
    trash = PROJECTS_DIR.parent / "projects_trash"
    trash.mkdir(parents=True, exist_ok=True)
    stamp = _time.strftime("%Y%m%d_%H%M%S")
    moved = 0
    failed = []
    for d in dirs:
        if not d.exists():
            continue
        target = trash / f"{d.name}_cleared_{stamp}"
        suffix = 1
        while target.exists():
            suffix += 1
            target = trash / f"{d.name}_cleared_{stamp}_{suffix}"
        ok = False
        for _ in range(8):
            try:
                shutil.move(str(d), str(target))
                ok = True
                break
            except Exception:
                gc.collect()
                await asyncio.sleep(0.2)
        if ok:
            moved += 1
            _CLEARED_PROJECTS.add(d.name)
        else:
            failed.append(d.name)
    _save_cleared_projects()
    # 清空瞬间旧页面可能在并发请求里回建空目录，稍等再扫一遍
    await asyncio.sleep(0.4)
    for d in list(PROJECTS_DIR.iterdir()):
        if d.is_dir() and not d.name.startswith("_") and d.name in _CLEARED_PROJECTS:
            target = trash / f"{d.name}_cleared_{stamp}_sweep"
            suffix = 1
            while target.exists():
                suffix += 1
                target = trash / f"{d.name}_cleared_{stamp}_sweep_{suffix}"
            try:
                shutil.move(str(d), str(target))
                moved += 1
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
    if failed:
        log.warning(f"清空书架：成功 {moved} 个，失败 {len(failed)} 个：{failed}")
    else:
        log.info(f"清空书架：已移入回收站 {moved} 个项目")
    return {"status": "cleared" if not failed else "partial", "deleted": moved, "failed": failed}


@app.delete("/api/projects/{name}")
async def delete_project(name: str):
    import shutil
    import time
    import gc
    pname = safe_project_name(name)
    pdir = PROJECTS_DIR / pname
    
    # 先停止生成线程
    job = running_jobs.get(pname)
    if job and job["thread"].is_alive():
        job["stop_event"].set()
        # 等待线程结束，最多等10秒
        for _ in range(100):
            if not job["thread"].is_alive():
                break
            await asyncio.sleep(0.1)
    
    # 把status改成stopped，让SSE连接退出
    try:
        db = get_project_db(pname)
        conn = crud.get_conn(db)
        conn.execute("UPDATE progress SET status = 'stopped'")
        conn.commit()
        # 清空WAL文件
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    
    # 等待SSE连接关闭
    await asyncio.sleep(0.5)

    # 清理SSE连接
    if pname in event_queues:
        del event_queues[pname]

    # 强制垃圾回收，回收所有未关闭的SQLite连接
    gc.collect()
    await asyncio.sleep(0.2)
    
    # 删除目录：不是真删，移进回收站，误删能捞回来
    if pdir.exists():
        import shutil
        trash = PROJECTS_DIR.parent / "projects_trash"
        try:
            trash.mkdir(exist_ok=True)
        except Exception as e:
            log.warning(f"回收站创建失败: {e}")
        stamp = time.strftime("%Y%m%d_%H%M%S")
        target = trash / f"{pname}_{stamp}"
        moved = False
        for attempt in range(10):
            try:
                shutil.move(str(pdir), str(target))
                moved = True
                break
            except Exception:
                gc.collect()
                await asyncio.sleep(0.3)
        if not moved:
            try:
                pdir.rename(PROJECTS_DIR / f"_删除中_{pname}_{int(time.time())}")
                _CLEARED_PROJECTS.add(pname)
                _save_cleared_projects()
                return {"status": "deleted_pending", "message": "项目已移入待清理区，将在下次启动时处理"}
            except Exception:
                raise HTTPException(500, f"删除失败：文件被占用，请关闭所有打开此项目的页面后重试")
        log.info(f"项目 {pname} 已移入回收站：{target}")
    _CLEARED_PROJECTS.add(pname)
    _save_cleared_projects()
    
    # 清理running_jobs
    running_jobs.pop(pname, None)
    
    return {"status": "deleted"}


# ===== 生成 =====
def _llm_providers_configured() -> bool:
    """开写前检查是否至少有一个可用模型槽（BASE_URL/MODEL/API_KEY 齐全）。"""
    try:
        from engine import llm
        return bool(llm._build_providers(crud.load_keys())[0])
    except Exception:
        return False


def _require_existing_db(project_name: str):
    """按项目名取数据库路径；项目不存在直接 404，绝不顺手 mkdir 出一本空书。"""
    pname = safe_project_name(project_name)
    pdir = PROJECTS_DIR / pname
    if not pdir.is_dir():
        raise HTTPException(404, "项目不存在，请从书架重新进入或新建一本书")
    return pdir / "story.db"


@app.post("/api/generate/start")
async def start_generate(req: GenerateRequest):
    try:
        pname = safe_project_name(req.project_name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    job = running_jobs.get(pname)
    if job and job.get("thread") is not None and job["thread"].is_alive():
        return {"status": "already_running"}

    # 项目不存在就直接报错：以前会顺手把目录建出来，跑空线程
    if not (PROJECTS_DIR / pname).exists():
        raise HTTPException(404, "项目不存在，先在书架新建一本书")
    if not 1 <= int(req.total_chapters or 0) <= 5000:
        raise HTTPException(400, "总章数需在 1–5000 之间")
    if not 300 <= int(req.words_per or 0) <= 10000:
        raise HTTPException(400, "每章字数需在 300–10000 之间")

    # 全书续写模式（非强制、非单章重写）：自动从“第一处缺章”继续，已有章节由引擎跳过保留。
    # 不再信任前端传来的 start_chapter（旧前端用进度指针+1，暂停在第7章会直接跳去写第8章，留下缺章）。
    full_book_mode = req.end_chapter <= 0
    auto_resume = full_book_mode and not req.force
    start_chapter = max(1, int(req.start_chapter or 1))
    _have_chs = set()
    if auto_resume:
        try:
            _conn0 = crud.get_conn(get_project_db(pname))
            try:
                _rows0 = _conn0.execute(
                    "SELECT chapter, content FROM chapters WHERE chapter BETWEEN 1 AND ?",
                    (int(req.total_chapters or 0),)
                ).fetchall()
                _have_chs = {int(r[0]) for r in _rows0 if str(r[1] or "").strip()}
            finally:
                _conn0.close()
        except Exception:
            _have_chs = set()
        _missing_chs = [i for i in range(1, int(req.total_chapters or 0) + 1) if i not in _have_chs]
        if not _missing_chs:
            _set_progress_quiet(pname, status="completed", current_step="done", last_error="")
            return {"status": "already_completed", "message": "全书章节已经齐全，不需要继续生成"}
        start_chapter = _missing_chs[0]

    # 设定自洽检查（自动化）：能推导的直接修并记台账，涉及创作意图的才拦人
    if not req.force:
        try:
            _cp = PROJECTS_DIR / pname / "story" / "state" / "canon.json"
            if _cp.exists():
                import json as _gjson
                _proj = PROJECTS_DIR / pname
                _stats = incidents.stats(_proj)
                _canon = _gjson.loads(_cp.read_text(encoding="utf-8"))
                _raw = canon_consistency.check(_canon)
                _cr = rulebook.annotate(_raw, _stats, _raw.get("era_kind"))
                _dec = rulebook.decide(_cr["errors"] + _cr["warnings"], _stats)

                if _dec["must_ask"]:
                    for _f in _dec["must_ask"]:
                        incidents.log(_proj, _f["code"], _f["msg"], "blocked")
                    raise HTTPException(
                        status_code=409,
                        detail="设定有需要你拍板的问题，先处理再开写：" +
                               "；".join(f["msg"] for f in _dec["must_ask"][:3]) +
                               "。到设定页点「设定体检」查看，或一键修复可自动处理的项。",
                    )

                if _dec["auto_fix"]:
                    _fixed = canon_consistency.repair(_canon)
                    if _fixed["changes"]:
                        _bak = _cp.with_suffix(f".json.bak_{time.strftime('%Y%m%d_%H%M%S')}")
                        _bak.write_text(_gjson.dumps(_canon, ensure_ascii=False, indent=2), encoding="utf-8")
                        _cp.write_text(_gjson.dumps(_fixed["canon"], ensure_ascii=False, indent=2), encoding="utf-8")
                        for _ch in _fixed["changes"]:
                            incidents.log(_proj, "AUTO_FIX",
                                          f"{_ch['field']}: {_ch['before']} → {_ch['after']}", "fixed")
                        print(f"[CANON GATE] 已自动修复 {len(_fixed['changes'])} 项，备份 {_bak.name}", flush=True)
                    _cr2 = canon_consistency.check(_fixed["canon"])
                    if _cr2["errors"]:
                        for _e in _cr2["errors"]:
                            incidents.log(_proj, _e["code"], _e["msg"], "blocked")
                        raise HTTPException(
                            status_code=409,
                            detail="自动修复后仍有冲突：" + "；".join(e["msg"] for e in _cr2["errors"][:3]),
                        )
        except HTTPException:
            raise
        except Exception as _e:
            print(f"[CANON GATE] skipped: {type(_e).__name__}: {_e}", flush=True)

    # 自动续写模式由后端按已落库章节挑第一处缺章；已有章节由引擎跳过保留，不再整段覆盖重写。

    # 图纸校验：书名/主角/世界观/大纲是空的，不许开写（可 force 硬来）
    if not req.force and start_chapter <= 1:
        try:
            import json as _json2
            _bp = PROJECTS_DIR / pname / "story" / "state" / "canon.json"
            if _bp.exists():
                _canon_bp = _json2.loads(_bp.read_text(encoding="utf-8"))
                _exist = 0
                try:
                    _c0 = crud.get_conn(get_project_db(pname))
                    _exist = int(_c0.execute("SELECT COUNT(*) FROM chapters").fetchone()[0] or 0)
                    _c0.close()
                except Exception:
                    _exist = 0
                if _exist == 0:
                    from engine import blueprint as _blueprint
                    _chk = _blueprint.check(_canon_bp)
                    if not _chk["ok"]:
                        raise HTTPException(
                            status_code=409,
                            detail="开写前先把图纸补齐：" + "；".join(_chk["blockers"])
                                   + "。没有这些，模型只能靠题材默认值即兴写（想硬写可带 force=true）。",
                        )
        except HTTPException:
            raise
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

    # 把words_per存到项目canon
    try:
        canon_path = PROJECTS_DIR / pname / "story" / "state" / "canon.json"
        if canon_path.exists():
            import json
            canon = json.loads(canon_path.read_text(encoding="utf-8"))
            canon["words_per"] = req.words_per
            atomic_write_json(canon_path, canon, indent=2)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    def on_event(event):
        push_event(pname, event)

    # 同一时间只跑一本书：另一本正在生成时明确拒绝，不再静默停掉用户没让停的任务
    for other_name, job in list(running_jobs.items()):
        if other_name == pname:
            continue
        _t = job.get("thread")
        if _t is not None and _t.is_alive():
            raise HTTPException(
                status_code=409,
                detail=f"《{other_name}》正在生成中，同一时间只运行一本书；请等它完成或先点暂停后再开始《{pname}》。",
            )

    # 开写前最后一道预检：没配置密钥就别起后台线程再失败，直接告诉用户去哪里配
    if not _llm_providers_configured():
        raise HTTPException(
            status_code=400,
            detail="尚未配置模型 API Key：请先到「我的 → AI 模型与密钥」填写并保存（或配置自己的 OpenAI 兼容接口）后再开始创作。",
        )

    spawn_engine_job(pname, req.total_chapters, start_chapter, req.end_chapter,
                     on_event=on_event, skip_existing=auto_resume,
                     force_replan=req.force_replan, rewrite_note=req.rewrite_note)
    return {"status": "started", "start_chapter": start_chapter,
            "auto_resume": auto_resume, "written_chapters": len(_have_chs) if auto_resume else None}


@app.post("/api/generate/stop")
async def stop_generate(req: StopRequest):
    pname = safe_project_name(req.project_name)
    job = running_jobs.get(pname)
    if job and job.get("thread") is not None and job["thread"].is_alive():
        job["stop_event"].set()
        return {"status": "stopping"}
    return {"status": "not_running"}


@app.post("/api/restart")
async def restart_backend():
    """重启后端（Android 端由 WebView 壳管理，不支持进程内重启）。"""
    if PLATFORM == "android":
        raise HTTPException(400, "安卓端无需重启后端；如页面异常，请直接重新打开 App。")
    import os, sys, subprocess
    jobs = list(running_jobs.values())
    for job in jobs:
        job["stop_event"].set()
    # 给正在收尾的任务一点时间，避免粗暴退出留下半写入状态
    for job in jobs:
        th = job.get("thread")
        if th is not None and th.is_alive():
            try:
                th.join(timeout=3)
            except Exception:
                pass
    # 延迟重启：用 subprocess 启动新进程，然后退出当前进程
    def _restart():
        import time
        time.sleep(2)
        cmd = [sys.executable]
        if not getattr(sys, "frozen", False):
            cmd.append(sys.argv[0])
        cmd.extend(sys.argv[1:])
        try:
            subprocess.Popen(cmd, cwd=os.getcwd())
        except Exception as e:
            log.error("重启后端失败: %s", e)
            return
        os._exit(0)
    threading.Thread(target=_restart, daemon=True).start()
    return {"status": "restarting", "platform": PLATFORM}


# ===== SSE =====
@app.get("/api/projects/{name}/stream")
async def stream(name: str, request: Request):
    name = safe_project_name(name)  # 统一用safe_project_name后的名字
    async def event_gen():
        db_path = get_project_db(name)
        conn = crud.get_conn(db_path)
        last_id = int(time.time() * 1000)
        idle_ticks = 0
        try:
            logs = crud.list_logs(conn, limit=30)
            for item in reversed(logs):
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                await asyncio.sleep(0.01)

            while True:
                if await request.is_disconnected():
                    break
                # 事件队列轻量轮询 0.25 秒，进度落库查询降到每 2 秒一次，
                # 既降低多端同时连接时的 SQLite 压力，也保持事件推送延迟足够低。
                await asyncio.sleep(0.25)
                q = event_queues.get(name)
                if q:
                    for evt in list(q):
                        if evt.get("id", 0) > last_id:
                            last_id = evt.get("id", 0)
                            yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
                # 每 12 秒发一次心跳，避免代理/浏览器掐断空闲连接
                idle_ticks += 1
                if idle_ticks >= 48:
                    idle_ticks = 0
                    yield ": ping\n\n"
                if idle_ticks % 8 == 0:
                    p = crud.get_progress(conn)
                    if p.get("status") in ("completed", "error", "paused", "stopped"):
                        yield f"data: {json.dumps({'done': True}, ensure_ascii=False)}\n\n"
                        break
        except asyncio.CancelledError:
            pass
        finally:
            conn.close()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ===== 大纲生成 =====


# ===== 拒收草稿留档 =====
@app.get("/api/projects/{name}/drafts/rejected/latest")
async def latest_rejected_draft(name: str):
    pname = safe_project_name(name)
    if not (PROJECTS_DIR / pname).exists():
        raise HTTPException(404, "项目不存在")
    from engine import draft_store
    data = draft_store.latest_rejected(get_project_dir(pname))
    if not data:
        raise HTTPException(404, "暂无被落库闸门拒收的草稿")
    return data


# ===== 进度 =====
@app.get("/api/projects/{name}/progress")
async def get_progress(name: str):
    db = get_project_db(name)
    crud.init_db(db)
    conn = crud.get_conn(db)
    p = crud.get_progress(conn)
    # 实际落库章数（只统计有正文的章节），别再把中途暂停的“正在写第N章”当成已写完N章
    try:
        row = conn.execute(
            "SELECT COUNT(*), COALESCE(MAX(chapter),0) FROM chapters "
            "WHERE TRIM(COALESCE(content,'')) <> ''"
        ).fetchone()
        p["written_chapters"] = int(row[0] or 0)
        p["latest_written_chapter"] = int(row[1] or 0)
    except Exception:
        p["written_chapters"] = 0
        p["latest_written_chapter"] = 0
    # 全书累计真实 Token 用量（来自每章写入的 token_usage；无记录时返回 0）
    try:
        trow = conn.execute(
            "SELECT COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0), "
            "COALESCE(SUM(total_tokens),0), COALESCE(SUM(calls),0), "
            "COALESCE(SUM(estimated_calls),0), COUNT(*) FROM token_usage"
        ).fetchone()
        # 按阶段汇总全书已经落账的 Token，并带上最近章节明细（界面直接展示钱烧在哪一步）
        by_stage = {}
        by_provider = {}
        recent = []
        cache_read = 0
        cache_write = 0
        try:
            # 缓存读/写存在 detail_json 里：按全书所有章节累计，不能只算最近 20 章
            all_detail_rows = conn.execute("SELECT detail_json FROM token_usage").fetchall()
            for ar in all_detail_rows:
                try:
                    ad = json.loads(ar[0] or "{}") if ar[0] else {}
                except Exception:
                    ad = {}
                cache_read += int(ad.get("cached_tokens") or 0)
                cache_write += int(ad.get("cache_write_tokens") or 0)
                for k, v in (ad.get("by_provider") or {}).items():
                    if not isinstance(v, dict):
                        continue
                    cur = by_provider.setdefault(str(k), {
                        "calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                        "cached_tokens": 0, "cache_write_tokens": 0,
                    })
                    for f in ("calls", "input_tokens", "output_tokens", "total_tokens", "cached_tokens", "cache_write_tokens"):
                        cur[f] += int(v.get(f) or 0)
            drows = conn.execute(
                "SELECT chapter,input_tokens,output_tokens,total_tokens,calls,estimated_calls,detail_json "
                "FROM token_usage ORDER BY chapter DESC LIMIT 20"
            ).fetchall()
            for dr in drows:
                detail = {}
                try:
                    detail = json.loads(dr[6] or "{}") if dr[6] else {}
                except Exception:
                    detail = {}
                st = detail.get("by_stage") if isinstance(detail.get("by_stage"), dict) else {}
                item = {"chapter": int(dr[0] or 0), "input_tokens": int(dr[1] or 0),
                        "output_tokens": int(dr[2] or 0), "total_tokens": int(dr[3] or 0),
                        "calls": int(dr[4] or 0), "estimated_calls": int(dr[5] or 0),
                        "cached_tokens": int(detail.get("cached_tokens") or 0),
                        "cache_write_tokens": int(detail.get("cache_write_tokens") or 0),
                        "by_stage": st}
                if len(recent) < 6:
                    recent.append(item)
                for k, v in st.items():
                    cur = by_stage.setdefault(str(k), {"calls": 0, "input_tokens": 0,
                                                        "output_tokens": 0, "total_tokens": 0})
                    for f in ("calls", "input_tokens", "output_tokens", "total_tokens"):
                        cur[f] += int((v or {}).get(f) or 0)
        except Exception:
            pass
        try:
            from engine import llm as _llm_mod
            _budget = {"max_calls": int(_llm_mod.DEFAULT_CHAPTER_CALL_BUDGET or 0),
                       "max_tokens": int(_llm_mod.DEFAULT_CHAPTER_TOKEN_BUDGET or 0)}
        except Exception:
            _budget = {"max_calls": 0, "max_tokens": 0}
        p["token_usage"] = {
            "input_tokens": int(trow[0] or 0),
            "output_tokens": int(trow[1] or 0),
            "total_tokens": int(trow[2] or 0),
            "calls": int(trow[3] or 0),
            "estimated_calls": int(trow[4] or 0),
            "chapters": int(trow[5] or 0),
            "cached_tokens": int(cache_read),
            "cache_write_tokens": int(cache_write),
            "by_stage": by_stage,
            "by_provider": by_provider,
            "recent_chapters": recent,
            "budget": _budget,
        }
    except Exception:
        try:
            from engine import llm as _llm_mod
            _budget = {"max_calls": int(_llm_mod.DEFAULT_CHAPTER_CALL_BUDGET or 0),
                       "max_tokens": int(_llm_mod.DEFAULT_CHAPTER_TOKEN_BUDGET or 0)}
        except Exception:
            _budget = {"max_calls": 0, "max_tokens": 0}
        p["token_usage"] = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                            "calls": 0, "estimated_calls": 0, "chapters": 0,
                            "cached_tokens": 0, "cache_write_tokens": 0,
                            "by_stage": {}, "by_provider": {}, "recent_chapters": [], "budget": _budget}
    # 当前章还在生成时，token_usage 表里还没有这一章；把内存里实时账本叠加展示，
    # 避免界面在整章写完前只显示上一章数据。写完落库后以 DB 为准，不重复累加。
    try:
        _live = (engine_module.active_token_usage(safe_project_name(name))
                 or engine_module.active_token_usage(name))
        _live_ch = int((_live or {}).get("chapter") or 0)
        if _live_ch:
            _has_row = conn.execute(
                "SELECT 1 FROM token_usage WHERE chapter=? LIMIT 1", (_live_ch,)).fetchone()
            if not _has_row:
                p["token_usage"]["input_tokens"] += int(_live.get("input_tokens") or 0)
                p["token_usage"]["output_tokens"] += int(_live.get("output_tokens") or 0)
                p["token_usage"]["total_tokens"] += int(_live.get("total_tokens") or 0)
                p["token_usage"]["calls"] += int(_live.get("calls") or 0)
                p["token_usage"]["estimated_calls"] += int(_live.get("estimated_calls") or 0)
                live_cached = int(_live.get("cached_tokens") or 0)
                live_write = int(_live.get("cache_write_tokens") or 0)
                p["token_usage"]["cached_tokens"] = int(p["token_usage"].get("cached_tokens") or 0) + live_cached
                p["token_usage"]["cache_write_tokens"] = int(p["token_usage"].get("cache_write_tokens") or 0) + live_write
                p["token_usage"]["chapters"] += 1
                p["token_usage"]["live_chapter"] = _live_ch
                p["token_usage"]["live_by_stage"] = _live.get("by_stage") or {}
                p["token_usage"]["live"] = {
                    "chapter": _live_ch,
                    "input_tokens": int(_live.get("input_tokens") or 0),
                    "output_tokens": int(_live.get("output_tokens") or 0),
                    "total_tokens": int(_live.get("total_tokens") or 0),
                    "cached_tokens": live_cached,
                    "cache_write_tokens": live_write,
                    "calls": int(_live.get("calls") or 0),
                    "estimated_calls": int(_live.get("estimated_calls") or 0),
                    "by_stage": _live.get("by_stage") or {},
                    "by_provider": _live.get("by_provider") or {},
                    "budget": _live.get("budget") or {},
                }
                for k, v in (_live.get("by_provider") or {}).items():
                    if not isinstance(v, dict):
                        continue
                    cur = p["token_usage"]["by_provider"].setdefault(str(k), {
                        "calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0,
                        "cached_tokens": 0, "cache_write_tokens": 0,
                    })
                    for f in ("calls", "input_tokens", "output_tokens", "total_tokens", "cached_tokens", "cache_write_tokens"):
                        cur[f] += int(v.get(f) or 0)
    except Exception:
        pass
    # 缓存命中率 + 费用估算（单价来自作者在 API 配置里填写；没填只展示 token，不编造金额）
    try:
        from engine import cache_aware as _cache_aware
        _tu = p["token_usage"]
        try:
            _price_keys = crud.load_keys() or {}
        except Exception:
            _price_keys = {}
        _cm = _cache_aware.cache_metrics(
            int(_tu.get("input_tokens") or 0), int(_tu.get("total_tokens") or 0),
            int(_tu.get("cached_tokens") or 0), int(_tu.get("cache_write_tokens") or 0),
            int(_tu.get("output_tokens") or 0), _price_keys,
        )
        _tu["cache"] = _cm
        _tu["cost"] = _cm.get("cost") or {}
    except Exception:
        pass
    conn.close()
    return p




def _get_canon_path(name: str):
    pname = safe_project_name(name)
    return PROJECTS_DIR / pname / "story" / "state" / "canon.json"


# ===== 世界地图 =====


# ===== Expand 扩写 =====


# ===== 分章大纲（卷级） =====


# ===== 只读查询 API 已全部拆到 routes/project.py =====
# 这里原先有两份同路径实现（一份在本文件、一份在 routes），FastAPI 先注册的 routes 那份生效，
# 本地那份是死代码 —— 改这边不会生效，容易踩坑，故删除。要改就改 routes/project.py。

# /api/projects/{name}/all-relationships 同样由 routes/project.py 提供

# ===== Keys =====


# ===== 模型分工 / 文风锚 / 评测台 =====


@app.get("/api/projects/{name}/voice")
async def get_voice(name: str):
    from engine import voice
    data = voice.collect(name)
    return {"voice": data, "block": voice.prompt_block(name)}


@app.post("/api/projects/{name}/voice")
async def set_voice(name: str, req: dict = None):
    from engine import voice
    data = voice.save(name, req or {})
    return {"voice": data, "block": voice.prompt_block(name)}


@app.get("/api/projects/{name}/bench")
async def get_bench(name: str):
    from engine import bench
    return bench.latest(name)


@app.post("/api/projects/{name}/bench")
def run_bench(name: str, req: dict = None):
    from engine import bench
    req = req or {}
    return bench.run(name, int(req.get("chapter") or 0), int(req.get("words") or 1000))


# ===== 通用房子：风格指纹 / 段落库 / 节拍库 / 黄金集 =====
def _must_exist(name: str) -> str:
    """读接口不许顺手建项目：名字打错就 404，别把 projects 目录刷出一堆空壳"""
    name = safe_project_name(name)
    if not (PROJECTS_DIR / name).exists():
        raise HTTPException(status_code=404, detail="项目不存在")
    return name


@app.get("/api/projects/{name}/style")
async def get_style(name: str):
    name = _must_exist(name)
    from engine import style_profile
    data = style_profile.ensure(name)
    return {"profile": data, "block": style_profile.prompt_block(name)}


@app.post("/api/projects/{name}/style")
def build_style(name: str, req: dict = None):
    name = _must_exist(name)
    from engine import style_profile
    req = req or {}
    return style_profile.build(name, int(req.get("top_n") or 8))


@app.get("/api/projects/{name}/paralib")
async def get_paralib(name: str):
    name = _must_exist(name)
    from engine import paragraph_lib
    data = paragraph_lib.ensure(name)
    return {"built": data.get("built"), "types": data.get("types"), "at": data.get("at")}


@app.post("/api/projects/{name}/paralib")
def build_paralib(name: str, req: dict = None):
    name = _must_exist(name)
    from engine import paragraph_lib
    req = req or {}
    return paragraph_lib.build(name, int(req.get("per_type") or 24))


@app.get("/api/projects/{name}/beatlib")
async def get_beatlib(name: str):
    name = _must_exist(name)
    from engine import beatlib
    return {"types": beatlib.LIB, "block": beatlib.prompt_block()}


@app.get("/api/projects/{name}/golden")
async def get_golden(name: str):
    name = _must_exist(name)
    from engine import golden
    data = golden.load(name)
    return {"items": [{"chapter": i["chapter"], "words": i["words"], "ref_score": i["ref_score"],
                       "ref_style": i["ref_style"]} for i in data.get("items") or []],
            "runs": data.get("runs") or []}


@app.post("/api/projects/{name}/golden")
def post_golden(name: str, req: dict = None):
    name = _must_exist(name)
    from engine import golden
    req = req or {}
    if req.get("run"):
        return golden.run(name, int(req.get("limit") or 3), int(req.get("words") or 0))
    return golden.build(name, int(req.get("n") or 4))


# ===== 导出 =====
@app.get("/api/projects/{name}/doctor")
async def doctor(name: str):
    """一键体检：检查项目文件/DB/配置完整性"""
    issues = []
    warnings = []
    info = []
    try:
        db = get_project_db(name)
        pdir = get_project_dir(name)
    except Exception as e:
        return {"ok": False, "issues": [f"项目路径错误: {e}"], "warnings": [], "info": []}

    if not db.exists():
        issues.append("story.db 不存在")
    else:
        try:
            conn = crud.get_conn(db)
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            need = ["project_meta", "chapters", "entities", "foreshadow_contracts", "events", "progress", "logs"]
            for t in need:
                if t not in tables:
                    issues.append(f"缺表: {t}")
            p = crud.get_progress(conn)
            info.append(f"已写 {p.get('current_chapter',0)}/{p.get('total_chapters',0)} 章")
            ch_count = conn.execute("SELECT COUNT(*) c FROM chapters").fetchone()["c"]
            info.append(f"DB 中 {ch_count} 章")
            if ch_count > 0:
                last = conn.execute("SELECT chapter, title, word_count, created_at FROM chapters ORDER BY chapter DESC LIMIT 1").fetchone()
                info.append(f"最新: 第{last['chapter']}章 {last['title']} ({last['word_count']}字)")
                # 章节号断档：跳章/回滚会在正文里留下缺口，用户只看列表很难发现
                nums = [r["chapter"] for r in conn.execute(
                    "SELECT chapter FROM chapters ORDER BY chapter").fetchall()]
                top = int(last["chapter"] or 0)
                gaps = [n for n in range(1, top + 1) if n not in set(nums)]
                if gaps:
                    shown = "、".join(f"第{n}章" for n in gaps[:8])
                    more = f" 等 {len(gaps)} 章" if len(gaps) > 8 else ""
                    issues.append(f"正文缺章：{shown}{more}（章节号断档，需补写或确认是有意跳过）")
            conn.close()
        except Exception as e:
            issues.append(f"DB 损坏: {e}")

    for d in ["正文", "设定集"]:
        if not (pdir / d).exists():
            warnings.append(f"缺目录: {d}")

    if (pdir / "story" / "state").exists():
        state_files = list((pdir / "story" / "state").glob("*.json"))
        info.append(f"状态文件 {len(state_files)} 个")

    return {"ok": len(issues) == 0, "issues": issues, "warnings": warnings, "info": info}


# ===== 对标书拆解 =====
class DeconstructReq(BaseModel):
    text: str
    genre: str = ""


@app.post("/api/deconstruct")
def deconstruct(req: DeconstructReq):
    """拆解对标小说文本，提取可迁移的爽点节奏/钩子结构"""
    from engine.llm import chat
    text = req.text[:6000]  # 最多 6000 字
    prompt = f"""你是网文编辑。拆解以下对标小说片段，提取可迁移的创作模式。

【对标文本】
{text}

输出 JSON：
{{
  "hook_type": "开篇钩子类型（悬念/冲突/反差/重生/金手指）",
  "opening_analysis": "开篇500字怎么抓人",
  "cool_point_pattern": "爽点节奏（铺垫多久/爆发在哪/怎么收）",
  "chapter_hook": "章末钩子怎么留",
  "protagonist_impression": "主角第一印象怎么立",
  "pacing": "节奏快慢",
  "transferable_rules": ["可迁移规则1", "可迁移规则2", "可迁移规则3"],
  "do_not_copy": ["不要照搬的原作专有元素1"]
}}

直接输出 JSON。"""
    result = chat(messages=[{"role": "user", "content": prompt}], temperature=0.3, max_tokens=1000, fast=True)
    if result.startswith("```"):
        result = result.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(result)
    except Exception:
        raise HTTPException(502, "拆解失败：模型返回非 JSON 格式")


# ===== 文风学习 =====
class StyleReq(BaseModel):
    text: str
    project: str = ""


@app.post("/api/styleguide/extract")
async def styleguide_extract(req: StyleReq):
    """从参考文本提取文风指南"""
    from engine.styleguide import extract_style_guide
    guide = extract_style_guide(req.text)
    if req.project:
        try:
            pname = safe_project_name(req.project)
            pdir = PROJECTS_DIR / pname
            db = pdir / "story.db"
            if pdir.is_dir() and db.is_file():
                conn = crud.get_conn(db)
                crud.update_meta(conn, style=guide)
                conn.close()
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    return {"guide": guide}


# ===== 封面生成 =====
class CoverReq(BaseModel):
    title: str
    genre: str = "都市重生智斗"
    protagonist: str = ""
    extra_prompt: str = ""


@app.post("/api/cover/generate")
def generate_cover(req: CoverReq):
    """用 Agnes Image 生成网文封面（3:4 竖版）"""
    import requests
    keys = {}
    for kp in (KEYS_PATH, Path(__file__).parent / "api_keys.json", Path(__file__).resolve().parent.parent / "api_keys.json"):
        if kp.exists():
            try:
                keys = json.loads(kp.read_text(encoding="utf-8"))
                break
            except Exception:
                continue
    agnes_keys = keys.get("AGNES_KEYS") or []
    if isinstance(agnes_keys, str):
        agnes_keys = [agnes_keys]
    agnes_key = (agnes_keys[0] if agnes_keys else "") or keys.get("AGNES_KEY", "") or keys.get("API_KEY1", "")
    if not agnes_key:
        raise HTTPException(400, "未配置 Agnes key：请在「密钥」页填写主密钥，或在使用说明里配置 AGNES_KEYS")

    # 根据题材拼 prompt
    genre_styles = {
        "修仙": "古风仙侠，云海山峰，御剑飞行，金色法术光效，水墨风",
        "都市重生智斗": "现代都市夜景，高楼大厦，西装男主，霓虹灯光，电影感",
        "系统流": "赛博朋克，全息屏幕，科技感UI，蓝色光效",
        "无限流": "诡异空间，多副本拼接，暗色恐怖氛围",
        "悬疑灵异": "昏暗古宅，烛火，阴影，中式恐怖",
        "甜宠言情": "唯美古风，粉色花瓣，俊男美女，浪漫柔光",
        "末世": "废墟城市，灰暗天空，孤独背影，荒凉感",
        "规则怪谈": "日式恐怖，诡异走廊，红色灯光，不可名状",
    }
    style = genre_styles.get(req.genre, "电影感，高细节，网文封面风格")

    prompt = f"网文小说封面，书名《{req.title}》，主角{req.protagonist or '主角'}，{style}，竖版构图，高细节，专业封面设计，不要文字"
    if req.extra_prompt:
        prompt += "，" + req.extra_prompt

    try:
        resp = requests.post(
            "https://apihub.agnes-ai.cn/v1/images/generations",
            headers={"Authorization": f"Bearer {agnes_key}"},
            json={
                "model": "agnes-image-2.1-flash",
                "prompt": prompt,
                "size": "1K",
                "ratio": "2:3",
                "extra_body": {"response_format": "url"},
            },
            timeout=120,
        )
        resp.raise_for_status()
        data = resp.json()
        return {"url": data["data"][0]["url"], "prompt": prompt}
    except Exception as e:
        raise HTTPException(500, f"封面生成失败: {e}")


# ===== 市场雷达 =====
@app.get("/api/radar")
def radar():
    """市场雷达：当前热门题材+可执行切入建议（结果缓存 6 小时，避免每次点开都等十几秒）"""
    import time as _time
    if _RADAR_CACHE["data"] and (_time.time() - _RADAR_CACHE["ts"] < 6 * 3600):
        return {**_RADAR_CACHE["data"], "cached": True,
                "age_seconds": int(_time.time() - _RADAR_CACHE["ts"])}
    from engine.llm import chat
    from engine.genres import list_genres
    available = list_genres()
    prompt = f"""你是网文市场分析师+资深编辑。当前平台可写题材：{', '.join(available)}

分析当前（2026年Q4）网文市场，输出：
1. 5个正在上升的题材/细分方向
2. 每个方向：为什么火、读者在追什么爽点、新人怎么切入（具体到开篇钩子）
3. 哪些题材已经红海中晚期，新人别碰
4. 给3个"现在写必出效果"的开篇设定建议

输出 JSON：
{{
  "rising": [{{"genre":"...","why":"...","hook":"开篇钩子建议","tip":"..."}}],
  "avoid": ["别碰的题材1","别碰的题材2"],
  "golden_ideas": ["开篇设定1","开篇设定2","开篇设定3"]
}}
直接输出 JSON。"""
    result = chat(messages=[{"role": "user", "content": prompt}], temperature=0.6, max_tokens=2000, fast=True)
    # 清理 markdown 包裹
    r = result.strip()
    if r.startswith("```"):
        r = r.split("\n", 1)[1] if "\n" in r else r[3:]
        if r.endswith("```"):
            r = r[:-3]
        r = r.strip()
    try:
        data = json.loads(r)
    except Exception:
        return {"rising": [], "avoid": [], "golden_ideas": [], "error": r[:300]}
    if isinstance(data, dict) and data.get("rising"):
        _RADAR_CACHE["data"] = data
        _RADAR_CACHE["ts"] = _time.time()
    return data


# ===== research_web：真上网搜 =====
@app.get("/api/research")
def research(q: str):
    """真上网搜热门题材（DuckDuckGo免费）"""
    import urllib.request, urllib.parse, re
    query = urllib.parse.quote(f"2026 网文 热门题材 番茄 起点 {q}")
    url = f"https://html.duckduckgo.com/html/?q={query}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        html = urllib.request.urlopen(req, timeout=10).read().decode("utf-8", errors="ignore")
        # 提取标题+摘要
        results = re.findall(r'class="result__a"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>', html, re.S)
        out = []
        for title, snippet in results[:5]:
            out.append({
                "title": re.sub(r"<[^>]+>", "", title).strip(),
                "snippet": re.sub(r"<[^>]+>", "", snippet).strip()[:200]
            })
        return {"results": out}
    except Exception as e:
        return {"results": [], "error": str(e)[:200]}


# ===== AI对话 =====
class ChatReq(BaseModel):
    message: str
    project: str = ""
    history: list = []

@app.post("/api/chat")
async def chat_ai(req: ChatReq):
    """AI对话：理解用户意图，自动生成创作建议"""
    from engine.llm import chat
    # 注入当前项目设定+全本摘要
    ctx = ""
    if req.project:
        try:
            pname = safe_project_name(req.project)
            pdir = PROJECTS_DIR / pname
            if not pdir.is_dir():
                raise ValueError("项目不存在，跳过项目上下文")
            db = pdir / "story.db"
            from database import crud
            conn = crud.get_conn(db)
            meta = crud.get_meta(conn)
            p = crud.get_progress(conn)
            conn.close()
            ctx = f"\n\n【当前项目】书名：{meta.get('title','')}，题材：{meta.get('genre','')}，已写{p.get('current_chapter',0)}章"
            
            # 读取设定文件（统一用绝对路径）
            import os, json
            proj_dir = str(pdir)
            canon_path = os.path.join(proj_dir, "story", "state", "canon.json")
            if os.path.exists(canon_path):
                with open(canon_path, 'r', encoding='utf-8') as f:
                    canon = json.load(f)
                    ctx += f"\n\n【设定】"
                    if canon.get('title'): ctx += f"\n书名：{canon['title']}"
                    if canon.get('genre'): ctx += f"\n题材：{canon['genre']}"
                    if canon.get('protagonist_name'): ctx += f"\n主角：{canon['protagonist_name']}"
                    if canon.get('outline'):
                        outline_str = str(canon['outline'])[:300]
                        ctx += f"\n总大纲：{outline_str}..."
            
            # 读取所有章节的标题+每章前200字（让AI知道全本书的内容）
            chapters_dir = os.path.join(proj_dir, "正文")
            if os.path.exists(chapters_dir):
                files = sorted([f for f in os.listdir(chapters_dir) if f.endswith('.md')])
                ctx += f"\n\n【全本书章节列表】"
                for f in files:
                    with open(os.path.join(chapters_dir, f), 'r', encoding='utf-8') as fp:
                        content = fp.read()[:200]
                        ctx += f"\n{f}：{content}..."
                
                # 检测用户问的是哪一章，只读取一次完整内容（旧版这段逻辑重复粘贴了两遍）
                import re
                ch_num = parse_chapter_no(req.message, 0)
                if ch_num > 0:
                    for f in files:
                        f_num_match = re.search(r'第(\d+)章', f)
                        if f_num_match and int(f_num_match.group(1)) == ch_num:
                            with open(os.path.join(chapters_dir, f), 'r', encoding='utf-8') as fp:
                                full_content = fp.read()
                            ctx += f"\n\n【用户询问的章节完整内容】\n{f}：\n{full_content[:5000]}..."
                            break
        except Exception as e:
            import traceback
            print(f"[chat] 读取项目信息失败: {e}")
            traceback.print_exc()
            ctx += f"\n\n(读取项目信息失败: {e})"
    # 限制context总长度（防止爆token）
    if len(ctx) > 8000:
        ctx = ctx[:8000] + "\n\n...(内容已截断)"
    system = f"""你是网文创作助手Pomelo，你已经读取了当前项目的全部设定和章节内容。{ctx}

重要：你已经有了这些内容，不要再说"我无法读取你的文件"或"请粘贴内容给我"。直接基于上面的内容回答用户问题。

回复要简短（300字内），直接给可执行建议。不要长篇大论。

【重要】你需要理解用户的意图！如果用户要修改某一章（不管他说"修改"、"改"、"优化"、"润色"、"调整"、"把这一章改得更好"等任何说法），你都需要在回复的最后加上一个特殊标记：
<<<MODIFY_CHAPTER:章节号>>>
比如用户说"帮我润色一下第25章"，你就在回复最后加上：<<<MODIFY_CHAPTER:25>>>
注意：只要用户的意图是要修改某一章，不管他用什么词，你都要加这个标记！"""
    # 多轮对话：把历史消息传进去
    history = req.history or []
    messages = [{"role": "system", "content": system}]
    for h in history[-10:]:  # 最近10轮
        messages.append({"role": h.get("role", "user"), "content": h.get("content", "")})
    messages.append({"role": "user", "content": req.message})
    reply = await asyncio.to_thread(chat, messages=messages, temperature=0.7, max_tokens=4000, fast=True)
    print(f"[chat] AI回复: {reply[:200]}...")  # 打印前200字
    
    # 检测AI回复里有没有修改章节的标记，如果有，自动加到接收器队列里
    import re
    modify_match = re.search(r'<<<MODIFY_CHAPTER:(\d+)>>>', reply)
    if modify_match and req.project:
        try:
            ch_num = int(modify_match.group(1))
            clean_reply = re.sub(r'<<<MODIFY_CHAPTER:\d+>>>', '', reply)
            pname = safe_project_name(req.project)
            if pname not in feedback_queue:
                feedback_queue[pname] = load_feedback_queue(pname)  # 从文件里加载
            feedback_queue[pname].append({
                "chapter_num": ch_num,
                "feedback": clean_reply[:300],
                "time": str(datetime.now())
            })
            save_feedback_queue(pname, feedback_queue[pname])  # 保存到文件
            print(f"[chat] 已把修改建议加到接收器队列：第{ch_num}章")
        except Exception as e:
            print(f"[chat] 加到接收器队列失败: {e}")
    
    # 检测回复里有没有修改建议，自动保存到项目设定里
    import re
    # 只有用户明确说"修改"、"优化"、"改"等关键词时，才保存user_feedback
    feedback_keywords = ["修改", "优化", "重写", "润色", "改一改", "调整"]
    has_feedback = any(kw in req.message for kw in feedback_keywords)
    if has_feedback and req.project:
        try:
            pname = safe_project_name(req.project)
            import os, json
            from config import get_project_dir
            proj_dir = str(get_project_dir(pname))
            canon_path = os.path.join(proj_dir, "story", "state", "canon.json")
            if os.path.exists(canon_path):
                with open(canon_path, 'r', encoding='utf-8') as f:
                    canon = json.load(f)
                # 把最新的用户反馈加到canon里
                canon["user_feedback"] = reply[:500]  # 只存前500字
                with open(canon_path, 'w', encoding='utf-8') as f:
                    json.dump(canon, f, ensure_ascii=False, indent=2)
                print(f"[chat] 已保存用户反馈到 {pname} 的canon.json")
        except Exception as e:
            print(f"[chat] 保存用户反馈失败: {e}")
    
    return {"reply": reply}


# ===== 接收器：保存修改建议到队列 =====
class FeedbackReq(BaseModel):
    project: str
    chapter_num: int
    feedback: str

feedback_queue = {}  # {项目名: [ {chapter_num, feedback, time} ]}
modify_log_queue = {}  # {项目名: [ {chapter_num, status, time, message} ]}

def load_modify_log_queue(pname):
    """从文件里加载修改日志队列"""
    log_path = PROJECTS_DIR / pname / "story" / "state" / "modify_log.json"
    if log_path.exists():
        try:
            data = json.loads(log_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []
    return []

def save_modify_log_queue(pname, queue):
    """保存修改日志队列到文件，只保留最近 50 条；不存在的项目不顺手建目录"""
    proj_dir = PROJECTS_DIR / pname
    if not proj_dir.is_dir():
        return
    log_path = proj_dir / "story" / "state" / "modify_log.json"
    # 只保留最近 50 条，更早的都删掉
    recent = queue[-50:] if len(queue) > 50 else queue
    atomic_write_json(log_path, recent, indent=2)

# 从文件加载接收器队列（只读：项目不存在时直接返回空，不创建目录）
def load_feedback_queue(pname):
    feedback_path = PROJECTS_DIR / pname / "story" / "state" / "feedback.json"
    if feedback_path.exists():
        try:
            data = json.loads(feedback_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []
    return []

# 保存接收器队列到文件，只保留最近 50 条；项目已被删除时不写盘
def save_feedback_queue(pname, queue):
    proj_dir = PROJECTS_DIR / pname
    if not proj_dir.is_dir():
        return
    feedback_path = proj_dir / "story" / "state" / "feedback.json"
    # 只保留最近 50 条，更早的都删掉
    recent = queue[-50:] if len(queue) > 50 else queue
    atomic_write_json(feedback_path, recent, indent=2)

@app.post("/api/add_feedback")
async def add_feedback(req: FeedbackReq):
    pname = safe_project_name(req.project)
    if not (PROJECTS_DIR / pname).is_dir():
        raise HTTPException(404, "项目不存在，请从书架重新进入或新建一本书")
    if pname not in feedback_queue:
        feedback_queue[pname] = load_feedback_queue(pname)
    feedback_queue[pname].append({
        "chapter_num": req.chapter_num,
        "feedback": req.feedback,
        "time": str(datetime.now())
    })
    save_feedback_queue(pname, feedback_queue[pname])
    return {"ok": True, "count": len(feedback_queue[pname])}

@app.delete("/api/feedback/{project}/{index}")
async def delete_feedback(project: str, index: int):
    """删除单条修改建议：原子删除并保留其余条目的原始时间，避免旧版“清空+逐条重加”中断丢数据。"""
    pname = safe_project_name(project)
    if not (PROJECTS_DIR / pname).is_dir():
        raise HTTPException(404, "项目不存在，请从书架重新进入或新建一本书")
    if pname not in feedback_queue:
        feedback_queue[pname] = load_feedback_queue(pname)
    items = feedback_queue.get(pname, [])
    if index < 0 or index >= len(items):
        raise HTTPException(404, "这条修改建议已不存在，请刷新后重试")
    items.pop(index)
    feedback_queue[pname] = items
    save_feedback_queue(pname, items)
    return {"ok": True, "count": len(items)}

@app.get("/api/get_feedback/{project}")
async def get_feedback(project: str):
    pname = safe_project_name(project)
    if pname not in feedback_queue:
        feedback_queue[pname] = load_feedback_queue(pname)
    return {"feedback": feedback_queue.get(pname, [])}

@app.delete("/api/clear_feedback/{project}")
async def clear_feedback(project: str):
    pname = safe_project_name(project)
    feedback_queue[pname] = []
    save_feedback_queue(pname, feedback_queue[pname])
    return {"ok": True}

@app.get("/api/get_modify_log/{project}")
def get_modify_log(project: str):
    pname = safe_project_name(project)
    # 从文件里加载
    if pname not in modify_log_queue:
        modify_log_queue[pname] = load_modify_log_queue(pname)
    return {"log": modify_log_queue.get(pname, [])}


# ===== 保存修改后的章节 =====
class SaveChapterReq(BaseModel):
    project: str
    chapter_num: int
    title: str
    content: str


def _backup_chapter_md(proj_dir, filename: str):
    """覆盖正文 md 前先留一份：story/backup_md/，只保留最近 200 份（统一委托 chapter_files）。"""
    from database.chapter_files import backup_chapter_md
    return backup_chapter_md(proj_dir, filename)


def _sync_chapter_to_db(project: str, chapter: int, title: str, content: str) -> tuple[bool, str]:
    """把正文写回数据库。

    阅读页/编辑页回显/导出/审计/字数统计全都读库（chapters 表），
    只写 正文/*.md 等于"用户改了但系统不知道"，刷新就变回旧内容。
    review_score / summary 由 crud.save_chapter 的 UPSERT 自动保留。
    """
    try:
        db = get_project_db(project)
        crud.init_db(db)
        conn = crud.get_conn(db)
        try:
            old = crud.get_chapter(conn, chapter) or {}
            final_title = (title or "").strip() or (old.get("title") or "").strip() or f"第{chapter}章"
            crud.save_chapter(conn, chapter, title=final_title, content=content,
                              summary=old.get("summary", ""))
            return True, ""
        finally:
            conn.close()
    except Exception as e:
        return False, str(e)[:120]


@app.post("/api/save_chapter")
async def save_chapter(req: SaveChapterReq):
    from database.chapter_files import save_chapter_both
    pname = safe_project_name(req.project)
    if not (PROJECTS_DIR / pname).is_dir():
        raise HTTPException(404, "项目不存在，请从书架重新进入或新建一本书")
    if int(req.chapter_num or 0) <= 0:
        raise HTTPException(400, "章号必须大于 0")
    if not (req.content or "").strip():
        raise HTTPException(400, "正文不能为空")
    # 手动编辑弹窗只回传正文不带标题：沿用库里原标题，并统一写回 "# 标题" 头，
    # 否则文件丢标题，后续 AI 修改会连带把数据库里的自定义章节名冲成“第N章”。
    title = (req.title or "").strip()
    if not title:
        try:
            conn = crud.get_conn(get_project_db(pname))
            try:
                old = crud.get_chapter(conn, req.chapter_num) or {}
                title = (old.get("title") or "").strip()
            finally:
                conn.close()
        except Exception:
            title = ""
    r = save_chapter_both(pname, req.chapter_num, title, req.content, with_header=True)
    return {"ok": True, "file": r["file"], "db": r["db"],
            **({"warning": r["warning"]} if r.get("warning") else {})}


# ===== 修改章节（需要用户确认） =====
class ModifyChapterReq(BaseModel):
    project: str
    chapter_num: int
    modify_request: str  # 用户的修改要求
    modify_suggestion: str = ""  # AI之前给出的修改建议
    save: bool = True  # 是否保存到文件里！默认保存！如果是AI优化，先不保存！

@app.post("/api/modify_chapter")
async def modify_chapter(req: ModifyChapterReq):
    import os, re
    from config import get_project_dir
    from engine.llm import chat
    from datetime import datetime
    
    pname = safe_project_name(req.project)
    if not (PROJECTS_DIR / pname).is_dir():
        raise HTTPException(404, "项目不存在，请从书架重新进入或新建一本书")
    proj_dir = str(get_project_dir(pname))
    chapters_dir = os.path.join(proj_dir, "正文")
    if not os.path.isdir(chapters_dir):
        raise HTTPException(404, f"第{req.chapter_num}章不存在")
    
    # 记录修改日志：正在处理
    if pname not in modify_log_queue:
        modify_log_queue[pname] = []
    modify_log_queue[pname].append({
        "chapter_num": req.chapter_num,
        "status": "processing",
        "time": datetime.now().isoformat(),
        "message": f"开始修改第{req.chapter_num}章..."
    })
    
    # 找到对应章节文件：同名多份（第0010章 A.md / 第0010章 B.md）时一律取最新的一份，
    # 和 save_chapter / PUT chapters 保持一致，避免改到旧稿。
    files = [f for f in os.listdir(chapters_dir)
             if f.endswith('.md') and not f.endswith('.v1.md')]
    matched = []
    for f in files:
        m = re.match(r'第(\d+)章', f)
        if m and int(m.group(1)) == req.chapter_num:
            matched.append(f)
    target_file = None
    if matched:
        matched.sort(key=lambda x: os.path.getmtime(os.path.join(chapters_dir, x)), reverse=True)
        target_file = matched[0]
    
    if not target_file:
        modify_log_queue[pname].append({
            "chapter_num": req.chapter_num,
            "status": "error",
            "time": datetime.now().isoformat(),
            "message": f"第{req.chapter_num}章不存在"
        })
        raise HTTPException(404, f"第{req.chapter_num}章不存在")
    
    # 读取章节内容（剥离 md 的 "# 标题" 头，只把纯正文给模型，避免标题被混进正文/数据库）
    from database.chapter_files import strip_md_header
    old_title = ""
    with open(os.path.join(chapters_dir, target_file), 'r', encoding='utf-8') as f:
        _raw_md = f.read()
    old_title, old_content = strip_md_header(_raw_md)
    if not old_title:
        # 兼容旧版手动编辑丢过标题的 md：从库里补回原标题，保存时不把章节名冲掉
        try:
            conn = crud.get_conn(get_project_db(pname))
            try:
                _row = crud.get_chapter(conn, req.chapter_num) or {}
                old_title = (_row.get("title") or "").strip()
            finally:
                conn.close()
        except Exception:
            old_title = ""
    
    modify_log_queue[pname].append({
        "chapter_num": req.chapter_num,
        "status": "processing",
        "time": datetime.now().isoformat(),
        "message": f"已读取第{req.chapter_num}章，共{len(old_content)}字"
    })
    
    modify_log_queue[pname].append({
        "chapter_num": req.chapter_num,
        "status": "processing",
        "time": datetime.now().isoformat(),
        "message": "正在调用AI进行局部修改..."
    })
    
    # 用LLM修改（局部修改，不要重写整个章节）
    modify_prompt = f"""以下是小说第{req.chapter_num}章的内容。请根据用户的要求和AI之前给出的修改建议，进行**局部修改**：

【用户要求】
{req.modify_request}

【AI之前给出的修改建议】
{req.modify_suggestion}

【章节原文】
{old_content}

【修改要求（非常重要！）】
1. **只修改有问题的部分！不要重写整个章节！**
2. **其他部分必须保持原样！一个字都不要改！**
3. **保持原来的风格、剧情、人物性格！**
4. **不要加新内容！不要加新场景！不要加新人物！**
5. **直接输出修改后的完整章节！**

记住：这是局部修改！不是重写！其他部分必须保持原样！"""
    new_content = await asyncio.to_thread(
        chat,
        messages=[
            {"role": "system", "content": "你是网文编辑，进行局部修改！只改有问题的部分！其他部分保持原样！直接输出修改后的章节，不要解释。"},
            {"role": "user", "content": modify_prompt}
        ],
        temperature=0.3,  # 降低温度，让LLM更保守
        max_tokens=6000,
    )
    
    _, new_content = strip_md_header(new_content or "")
    if not new_content or len(new_content) < 500:
        modify_log_queue[pname].append({
            "chapter_num": req.chapter_num,
            "status": "error",
            "time": datetime.now().isoformat(),
            "message": f"修改失败，返回内容太短"
        })
        raise HTTPException(502, "修改失败：模型返回内容过短，未采纳")
    
    # 字数检查：统一用"非空白字数"口径；只有超出拒收上界(words_per ±15%)才让AI精简，合格带(±10%)内不折腾
    _wmax_rej = None
    _vis_wc = lambda s: len(re.sub(r"\s", "", s or ""))
    try:
        canon_path = os.path.join(proj_dir, "story", "state", "canon.json")
        canon = {}
        if os.path.exists(canon_path):
            with open(canon_path, "r", encoding="utf-8") as f:
                canon = json.load(f)
        try:
            _wp = int(canon.get("words_per") or 0)
        except Exception:
            _wp = 0
        if not _wp:
            try:
                _wp = (int(canon.get("words_min") or 0) + int(canon.get("words_max") or 0)) // 2
            except Exception:
                _wp = 0
        _wp = _wp or 2000
        _wmax_rej = int(round(_wp * 1.15))   # 拒收上界：超过才精简
        _wt_hi = int(round(_wp * 1.05))       # 精简目标：回到目标带上沿以内
        _now_vis = _vis_wc(new_content)
        if _now_vis > _wmax_rej:
            modify_log_queue[pname].append({
                "chapter_num": req.chapter_num,
                "status": "processing",
                "time": datetime.now().isoformat(),
                "message": f"字数超出可接受上限({_now_vis}字 > {_wmax_rej}字)，正在精简到{_wt_hi}字左右..."
            })
            # 让AI来精简！不是截断！
            trim_prompt = f"""以下是小说第{req.chapter_num}章的内容，现在有{_now_vis}字，超过了可接受上限{_wmax_rej}字。

请精简内容！目标：精简到{_wt_hi}字以内（最好在{int(round(_wp * 0.95))}-{_wt_hi}字之间）！

【精简要求】
1. 保留核心剧情和关键对话！
2. 删除冗余描写和废话！
3. 保持原来的风格、人物性格！
4. 不要加新内容！
5. 直接输出精简后的完整章节！

【章节内容】
{new_content}"""

            _trimmed = await asyncio.to_thread(
                chat,
                messages=[
                    {"role": "system", "content": "你是网文编辑，精简章节内容！删除冗余描写！保留核心剧情！"},
                    {"role": "user", "content": trim_prompt}
                ],
                temperature=0.3,
                max_tokens=6000,
            )
            _trimmed_vis = _vis_wc(_trimmed)
            if not _trimmed or _trimmed_vis < int(round(_wp * 0.85)):
                raise RuntimeError(f"精简返回异常（{_trimmed_vis}字，明显过短或为空），丢弃本次精简结果")
            new_content = _trimmed

            modify_log_queue[pname].append({
                "chapter_num": req.chapter_num,
                "status": "processing",
                "time": datetime.now().isoformat(),
                "message": f"精简完成，共{_trimmed_vis}字"
            })
    except Exception as e:
        # 如果精简失败，兜底：按可见字数硬截到拒收上界以内，尽量停在句末
        import traceback
        traceback.print_exc()
        try:
            if _wmax_rej and _vis_wc(new_content) > _wmax_rej:
                # 逐字累加到上界（按非空白字数计）
                _acc, _cut = 0, len(new_content)
                for _i, _ch in enumerate(new_content):
                    if not _ch.isspace():
                        _acc += 1
                    if _acc >= _wmax_rej:
                        _cut = _i + 1
                        break
                _head = new_content[:_cut]
                _last_p = max(_head.rfind("。"), _head.rfind("！"), _head.rfind("？"))
                if _last_p + 1 >= int(_wmax_rej * 0.5):
                    _head = _head[:_last_p + 1]
                new_content = _head
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
    
    # ===== 三十维验收（复制写作台的流程） =====
    modify_log_queue[pname].append({
        "chapter_num": req.chapter_num,
        "status": "processing",
        "time": datetime.now().isoformat(),
        "message": f"正在验收第{req.chapter_num}章..."
    })
    
    def _log(msg):
        modify_log_queue[pname].append({
            "chapter_num": req.chapter_num,
            "status": "processing",
            "time": datetime.now().isoformat(),
            "message": msg,
        })

    def _audit_once(content):
        from engine import auditor
        res = auditor.run_audit(content, old_content, project=pname)
        if res.get("ok"):
            try:
                conn = crud.get_conn(get_project_db(pname))
                crud.save_audit(conn, req.chapter_num, res.get("detail", {}))
                conn.close()
            except Exception as _exc:
                _diag.swallow(__name__, _exc)
        return res

    audit_score, audit_detail = None, {}
    try:
        audit_result = _audit_once(new_content)
        audit_score = audit_result.get("score")
        audit_detail = audit_result.get("detail") or {}
        if not audit_result.get("ok"):
            _log(f"验收未完成：{audit_result.get('error') or '模型输出异常'}（不按通过处理）")
        else:
            n_fail = len(audit_detail.get("fails") or [])
            _log(f"验收完成：{audit_score}/10，不通过 {n_fail} 维，待复核 {audit_detail.get('warn_count', 0)} 维")
    except Exception as e:
        _log(f"验收跳过：{e}")

    # 只在出现硬伤（fail 维度）时修一次，改完再验一次；分数不再当门槛
    fails = audit_detail.get("fails") or []
    if fails:
        fix_lines = "\n".join(f"- 第{f['id']}维 {f['name']}：{f['note']}" for f in fails[:8])
        fix_prompt = f"""第{req.chapter_num}章验收发现 {len(fails)} 处不通过，只改这些地方，其余一字不动。

【必须修正】
{fix_lines}

【硬约束】
1. 人物、情节、场景顺序都不许改；
2. 不新增情节、不删段，字数变化控制在上下 10% 以内；
3. 每处只做最小改动，改完要能一一对应上面的条目；
4. 直接输出修正后的完整章节，不要解释。

【章节内容】
{new_content}"""

        _log(f"按 {len(fails)} 处问题做一次定点修正…")
        fixed = await asyncio.to_thread(
            chat,
            messages=[
                {"role": "system", "content": "你是网文编辑，只做定点修正：只改被点名的问题，其余原文照抄。"},
                {"role": "user", "content": fix_prompt},
            ],
            temperature=0.25,
            max_tokens=7000,
        )
        if not fixed or len(fixed) < max(200, int(len(new_content) * 0.5)):
            _log("修正结果异常（过短或为空），保留当前版本")
        else:
            new_content = fixed
            try:
                audit_result = _audit_once(new_content)
                audit_score = audit_result.get("score")
                audit_detail = audit_result.get("detail") or {}
                left = len(audit_detail.get("fails") or [])
                _log(f"修正完成，复查：{audit_score}/10，仍不通过 {left} 维")
            except Exception:
                _log("修正完成，但复查失败，建议人工复核")
    elif audit_score is not None:
        _log(f"验收通过：{audit_score}/10，无硬伤" + (f"，另有 {audit_detail.get('warn_count', 0)} 维待复核" if audit_detail.get("warn_count") else ""))
    # 保存修改后的内容（如果save=True）
    db_ok = False
    if req.save:
        modify_log_queue[pname].append({
            "chapter_num": req.chapter_num,
            "status": "processing",
            "time": datetime.now().isoformat(),
            "message": f"正在保存第{req.chapter_num}章..."
        })
        
        from database.chapter_files import save_chapter_both
        r = save_chapter_both(pname, req.chapter_num, old_title, new_content, with_header=True)
        db_ok, db_err = r["db"], (r.get("warning") or "").replace("正文已存文件，但写数据库失败：", "")
        if not db_ok:
            modify_log_queue[pname].append({
                "chapter_num": req.chapter_num,
                "status": "error",
                "time": datetime.now().isoformat(),
                "message": f"正文已存文件，但写数据库失败：{db_err}（刷新后可能还是旧内容）"
            })

        # 记录修改日志：成功
        modify_log_queue[pname].append({
            "chapter_num": req.chapter_num,
            "status": "success",
            "time": datetime.now().isoformat(),
            "message": f"第{req.chapter_num}章修改完成，共{len(new_content)}字"
        })
    
    # 保存修改日志到文件
    save_modify_log_queue(pname, modify_log_queue[pname])
    
    return {"ok": True, "chapter_num": req.chapter_num, "file": target_file,
            "new_content": new_content, "db": db_ok}


# ===== 导入已有小说 =====
class ImportReq(BaseModel):
    project: str
    title: str
    content: str  # 整篇小说或多章粘贴，用"第X章"分隔
    force: bool = False  # 往已有正文的书里导入会覆盖同号章节，必须显式确认


@app.post("/api/import")
def import_novel(req: ImportReq):
    """导入已有小说：自动切分章节、建项目、提取人物"""
    import re as _re
    import shutil as _shutil
    pname = safe_project_name(req.project)
    pdir = PROJECTS_DIR / pname
    dir_existed = pdir.is_dir()

    # 先切分校验，再动数据库：识别不到章节时不留下空项目目录
    title = (req.title or req.project or pname).strip() or pname
    parts = _re.split(r'(?=第[一二三四五六七八九十百千零两\d]+章)', req.content or "")
    chapters = [part.strip() for part in parts if len(part.strip()) > 50]
    parsed = []
    used_nums = set()
    for idx, ch_text in enumerate(chapters, 1):
        lines = ch_text.split('\n', 1)
        head = lines[0].strip()
        ch_content = lines[1].strip() if len(lines) > 1 else ch_text
        num = parse_chapter_no(head, idx)
        while num in used_nums:
            num += 1
        used_nums.add(num)
        ch_title = _re.sub(r'^第[一二三四五六七八九十百千零两\d]+章\s*', '', head)[:30] or f"第{num}章"
        parsed.append((num, ch_title, ch_content))
    if not parsed:
        raise HTTPException(400, "没有识别到章节：请确认文本里有“第X章”这样的章节标题")

    db_path = get_project_db(pname)
    if not Path(db_path).exists():
        crud.init_db(db_path)
    # 防覆盖：导入按章节号 UPSERT，往已有正文的书里导入会直接顶掉旧章节
    if not req.force:
        try:
            _c = crud.get_conn(db_path)
            _row = _c.execute("SELECT COUNT(*), COALESCE(MAX(chapter),0) FROM chapters").fetchone()
            _c.close()
            if int(_row[0] or 0) > 0:
                raise HTTPException(
                    status_code=409,
                    detail=(f"《{pname}》已经有 {_row[0]} 章正文，导入会按章节号覆盖同名章节。"
                            f"请导进一个新项目，或确认 force 后再导。"),
                )
        except HTTPException:
            raise
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

    conn = crud.get_conn(db_path)
    crud.update_meta(conn, title=title)
    # 整本导入原子化：中途出错不留半本
    conn.begin_atomic("import")
    try:
        for num, ch_title, ch_content in parsed:
            crud.save_chapter(conn, num, ch_title, ch_content)
        conn.end_atomic(True)
    except Exception:
        conn.end_atomic(False)
        try:
            conn.close()
        except Exception:
            pass
        if not dir_existed:
            _shutil.rmtree(pdir, ignore_errors=True)
        raise

    imported = len(parsed)
    last_ch = max(used_nums) if used_nums else imported
    # 同步进度：导入后的书在书架/设定页都应显示真实章数，而不是 0 章 / 默认 100 章
    try:
        crud.update_progress(conn, current_chapter=last_ch,
                             total_chapters=max(last_ch, imported),
                             status="idle", current_step="", last_error="")
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 同步书名到 canon.json：书架、导出、设定页统一读这份，避免只认项目名
    try:
        cpath = pdir / "story" / "state" / "canon.json"
        cpath.parent.mkdir(parents=True, exist_ok=True)
        canon = {}
        if cpath.exists():
            try:
                canon = json.loads(cpath.read_text(encoding="utf-8")) or {}
            except Exception:
                canon = {}
        if not isinstance(canon, dict):
            canon = {}
        canon["title"] = title
        atomic_write_json(cpath, canon, indent=2)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)

    # 逆向重建设定：自动提取人物/事件（前5章）；没配密钥就不白跑一次必然失败的请求
    reconstruct = "成功"
    try:
        from engine import llm as _llm_mod
        _providers = _llm_mod._build_providers(crud.load_keys())[0]
    except Exception:
        _providers = []
    if not _providers:
        reconstruct = "未配置模型密钥：正文已导入，可正常阅读和手动编辑；配置模型密钥后可启用 AI 重建设定。"
        conn.close()
    else:
        try:
            from engine.llm import chat
            for num, _title, ch_content in parsed[:5]:
                brief = f"从以下章节提取人物和事件：\n{ch_content[:2000]}"
                result = chat(messages=[{"role": "user", "content": brief + "\n输出JSON：{\"characters\":[], \"events\":[]}"}], temperature=0.3, max_tokens=500, fast=True)
                try:
                    data = json.loads(result)
                    for c in data.get("characters", []):
                        cname = c.get("name", "")
                        if not cname:
                            continue
                        crud.upsert_character(conn, {
                            "id": f"char_{cname}",
                            "name": cname,
                            "aliases": "[]",
                            "role_type": c.get("role_type", "support"),
                            "realm": "", "personality": "", "abilities": "[]",
                            "state": c.get("state", ""),
                            "first_chapter": num, "last_chapter": num, "notes": "",
                        })
                    for e in data.get("events", []):
                        crud.add_event(conn, chapter=num, etype=e.get("type", "plot"),
                                       summary=e.get("summary", ""))
                except Exception as _exc:
                    _diag.swallow(__name__, _exc)
        except Exception as e:
            reconstruct = f"失败: {e}"
        finally:
            conn.close()

    return {"imported_chapters": imported, "project": pname,
            "title": title, "reconstruct": reconstruct}

# ===== EPUB/PDF 上传导入 =====
from fastapi import UploadFile, File

MAX_IMPORT_BYTES = 30 * 1024 * 1024  # 30 MB，防止超大上传撑爆内存


def _strip_html_text(html_bytes: bytes) -> str:
    """纯标准库 HTML 转纯文本：去 script/style，块级标签换行，解实体。"""
    import html as _html
    import re as _re
    txt = html_bytes.decode("utf-8", "ignore") if isinstance(html_bytes, bytes) else str(html_bytes)
    txt = _re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1>", "\n", txt)
    txt = _re.sub(r"(?i)</?(?:p|div|br|h[1-6]|li|tr|section|article|chapter)\b[^>]*>", "\n", txt)
    txt = _re.sub(r"(?s)<[^>]+>", "", txt)
    txt = _html.unescape(txt)
    lines = [_re.sub(r"[ \t\u3000]+", " ", l).strip() for l in txt.splitlines()]
    return "\n".join(l for l in lines if l).strip()


def _parse_epub_stdlib(raw: bytes) -> str:
    """无 ebooklib/bs4 环境下的兜底 EPUB 解析：container.xml -> OPF spine 顺序读取正文。"""
    import io
    import posixpath
    import xml.etree.ElementTree as ET
    import zipfile

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        infos = zf.infolist()
        if len(infos) > 2000:
            raise HTTPException(413, "EPUB 文件条目过多，请拆分后再导入")
        if sum(max(0, i.file_size) for i in infos) > 80 * 1024 * 1024:
            raise HTTPException(413, "EPUB 解压后总大小过大，请拆分后再导入")
        if any(i.compress_size > 0 and i.file_size / i.compress_size > 200 for i in infos):
            raise HTTPException(413, "EPUB 压缩比异常，已拒绝导入")
        container = ET.fromstring(zf.read("META-INF/container.xml"))
        rootfile = None
        for el in container.iter():
            if el.tag.endswith("rootfile") and el.attrib.get("full-path"):
                rootfile = el.attrib["full-path"]
                break
        if not rootfile:
            raise ValueError("EPUB 缺少 OPF 根文件路径")
        opf_dir = posixpath.dirname(rootfile)
        opf = ET.fromstring(zf.read(rootfile))
        manifest = {}
        spine = []
        for el in opf.iter():
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "item":
                manifest[el.attrib.get("id", "")] = el.attrib.get("href", "")
            elif tag == "itemref":
                spine.append(el.attrib.get("idref", ""))
        ordered = [manifest[i] for i in spine if i in manifest] or list(manifest.values())
        chapters, total = [], 0
        for href in ordered:
            if not href or href.lower().endswith((".ncx", ".css", ".png", ".jpg", ".jpeg", ".svg")):
                continue
            path = posixpath.normpath(posixpath.join(opf_dir, href)) if opf_dir else posixpath.normpath(href)
            try:
                info = zf.getinfo(path)
            except KeyError:
                # 兼容部分制作工具路径大小写差异
                matches = [n for n in zf.namelist() if n.lower() == path.lower()]
                if not matches:
                    continue
                info = zf.getinfo(matches[0])
            if info.file_size > 5 * 1024 * 1024:
                raise HTTPException(413, "EPUB 单章节文件过大，请拆分后再导入")
            data = zf.read(info)
            if len(data) > 5 * 1024 * 1024:
                raise HTTPException(413, "EPUB 单章节文件过大，请拆分后再导入")
            text = _strip_html_text(data)
            if len(text) > 100:
                total += len(text)
                if total > 20_000_000:
                    raise HTTPException(413, "EPUB 解压后正文过大，请拆分后再导入")
                chapters.append(text)
        return "\n\n".join(chapters)


def _parse_epub_text(raw: bytes) -> str:
    """优先 ebooklib+bs4（装了可选依赖时），缺包自动降级到标准库解析。"""
    try:
        import ebooklib  # noqa: F401
        from ebooklib import epub
        from bs4 import BeautifulSoup  # noqa: F401
    except ImportError:
        return _parse_epub_stdlib(raw)
    import io as _io
    try:
        book = epub.read_epub(_io.BytesIO(raw))
        chapters, total = [], 0
        for item in book.get_items_of_type(ebooklib.ITEM_DOCUMENT):
            from bs4 import BeautifulSoup
            if len(item.get_content()) > 5 * 1024 * 1024:
                raise HTTPException(413, "EPUB 单章节文件过大，请拆分后再导入")
            soup = BeautifulSoup(item.get_content(), "html.parser")
            text = soup.get_text()
            if len(text) > 100:
                total += len(text)
                if total > 20_000_000:
                    raise HTTPException(413, "EPUB 解压后正文过大，请拆分后再导入")
                chapters.append(text)
        return "\n\n".join(chapters)
    except HTTPException:
        raise
    except Exception:
        return _parse_epub_stdlib(raw)


def _import_file_sync(project: str, filename: str, raw: bytes, force: bool = False):
    """在后台线程里解析 EPUB/TXT 并执行导入（不阻塞事件循环）。"""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext == "epub":
        try:
            content = _parse_epub_text(raw)
            if not content.strip():
                raise ValueError("未解析到有效章节正文")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(400, f"EPUB 文件解析失败：{str(e)[:120]}")
    elif ext == "txt":
        # 中文 txt 大量是 GBK/GB18030，只按 utf-8 解码会直接失败
        for enc in ("utf-8-sig", "gb18030", "utf-16"):
            try:
                content = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise HTTPException(400, "无法识别文件编码，请另存为 UTF-8 后重试")
    else:
        raise HTTPException(400, "只支持 EPUB/TXT 文件")

    # 复用文本导入逻辑（默认书名取文件名去扩展名，避免书名带着 .txt）
    stem = Path(filename).stem.strip() or "未命名"
    proj_name = (project or "").strip()
    if proj_name:
        try:
            proj_name = safe_project_name(proj_name)
        except ValueError as _e:
            raise HTTPException(400, str(_e))
        # 导入到已有作品时保留原书名，不能拿上传文件名把书名冲掉
        try:
            _cp = PROJECTS_DIR / proj_name / "story" / "state" / "canon.json"
            if _cp.exists():
                _old_title = str((json.loads(_cp.read_text(encoding="utf-8")) or {}).get("title") or "").strip()
                if _old_title:
                    stem = _old_title
        except Exception:
            pass
    else:
        try:
            proj_name = safe_project_name(stem)
        except ValueError:
            proj_name = "imported"
    req = ImportReq(project=proj_name, title=stem, content=content, force=bool(force))
    return import_novel(req)


@app.post("/api/import-file")
async def import_file(project: str = "", force: bool = False, file: UploadFile = File(...)):
    """上传EPUB/TXT文件导入（project/force 走查询参数；解析与 LLM 导入放线程池避免卡死）"""
    raw = await file.read(MAX_IMPORT_BYTES + 1)
    await file.close()
    if len(raw) > MAX_IMPORT_BYTES:
        raise HTTPException(413, "文件过大，单个文件不能超过 30 MB")
    return await asyncio.to_thread(_import_file_sync, project or "", file.filename or "", raw, bool(force))


# ===== 风格指纹提取 =====
class ExtractStyleReq(BaseModel):
    project: str
    reference_text: str

@app.post("/api/extract-style")
def extract_style(req: ExtractStyleReq):
    """从参考文本提取风格指纹"""
    from engine.llm import chat
    prompt = f"""分析以下参考文本，提取可迁移的写作风格指纹（不要复制内容，只提取方法）：

{req.reference_text[:3000]}

输出JSON格式：
{{
  "narrative_distance": "叙事距离（远/中/近）",
  "paragraph_rhythm": "段落节奏（长短句比例）",
  "dialogue_density": "对话占比（高/中/低）",
  "sensory_selection": "感官偏好（视觉/听觉/触觉）",
  "sentence_movement": "句段运动（快/慢/张弛交替）",
  "info_release": "信息释放方式（直给/埋伏笔/倒叙）",
  "style_guide": "100字以内的风格指南"
}}

只输出JSON。"""
    project = (req.project or "").strip()
    pname = ""
    if project:
        pname = safe_project_name(project)
        if not (PROJECTS_DIR / pname).is_dir():
            raise HTTPException(404, "项目不存在，请从书架重新进入或新建一本书")
    result = chat(messages=[{"role": "user", "content": prompt}], temperature=0.3, max_tokens=500, fast=True)
    try:
        from engine.output_contract import extract_json
        style = extract_json(result)
        if not isinstance(style, dict) or not style:
            raise HTTPException(502, "文风提取失败：模型没有返回可解析的 JSON，请重试")
        # 只有当前确实选了书才写入项目设定；不再为了读风格顺手建出一本空书
        if pname:
            db = _require_existing_db(pname)
            conn = crud.get_conn(db)
            try:
                crud.update_meta(conn, style=json.dumps(style, ensure_ascii=False))
            finally:
                conn.close()
        return {"style": style}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"文风提取失败: {e}")
class DeslopReq(BaseModel):
    project: str
    chapter: int


@app.post("/api/deslop")
def deslop_chapter(req: DeslopReq):
    """对已有章节做深度去AI味重写"""
    from engine.llm import chat
    db_path = _require_existing_db(req.project)
    conn = crud.get_conn(db_path)
    row = crud.get_chapter(conn, req.chapter)
    if not row:
        conn.close()
        raise HTTPException(404, "章节不存在")
    content = row["content"]
    conn.close()

    # 分段重写：旧版只把前 3000 字发给模型，却把结果当整章写回，长章节尾部会被吃掉
    def _chunks(text: str, size: int = 2400) -> list:
        parts, buf = [], ""
        for para in text.split("\n"):
            if len(buf) + len(para) + 1 > size and buf:
                parts.append(buf)
                buf = para
            else:
                buf = (buf + "\n" + para) if buf else para
        if buf:
            parts.append(buf)
        return parts or [text]

    pieces = _chunks(content)
    rewritten = []
    for i, seg in enumerate(pieces):
        prompt = f"""你是网文编辑。下面这段文字有AI味，请重写得更自然、更像人写的：

要求：
1. 删掉所有"缓缓/淡淡/微微/轻轻/仿佛/似乎/不由得"这类副词
2. 删掉"瞳孔微缩/心中一凛/嘴角勾起"等套路反应，换成具体动作
3. 对话要短、有打断、有潜台词
4. 段落长短不一，有的一句话一段
5. 不要改变剧情和人物，不要新增情节
6. 保持字数差不多
7. 这是第 {i+1}/{len(pieces)} 段，只输出本段重写结果，不要写解释

原文：
{seg}

重写后："""
        try:
            out = chat(messages=[{"role": "user", "content": prompt}], temperature=0.8,
                       max_tokens=max(1200, len(seg) * 2), fast=True)
            out = (out or "").strip()
        except Exception:
            out = ""
        # 守门：模型可能只回半段，也可能越改 AI 味越重（这个接口的目的就是去味，必须卡）
        from engine.guard import guard_revision
        rewritten.append(guard_revision(seg, out, "去AI味")["text"])

    new_content = "\n".join(rewritten)
    if not new_content.strip() or new_content.strip() == (content or "").strip():
        return {"before": len(content), "after": len(content), "changed": False}

    # 正文以 md + SQLite 双写为准：以前只写库不写 md，下一次 AI 修改读旧 md 会把去味结果覆盖掉
    from database.chapter_files import save_chapter_both
    saved = save_chapter_both(safe_project_name(req.project), req.chapter, row["title"], new_content, with_header=True)
    resp = {"before": len(content), "after": len(new_content), "segments": len(pieces),
            "changed": True}
    if saved.get("warning"):
        resp["warning"] = saved["warning"]
    return resp


# ===== 深度审稿 =====
class ReviewReq(BaseModel):
    project: str
    chapter: int


@app.post("/api/review")
def review_chapter(req: ReviewReq):
    """对已有章节做深度审稿：节奏/爽点/AI味/人物/伏笔"""
    from engine.llm import chat
    db_path = _require_existing_db(req.project)
    conn = crud.get_conn(db_path)
    row = crud.get_chapter(conn, req.chapter)
    if not row:
        conn.close()
        raise HTTPException(404, "章节不存在")
    content = row["content"]
    conn.close()

    prompt = f"""你是资深网文编辑。审下面这一章，输出 JSON：
{{
  "节奏": {"score": 1-10, "comment": "..."},
  "爽点": {"score": 1-10, "comment": "..."},
  "AI味": {"score": 1-10, "comment": "..."},
  "人物": {"score": 1-10, "comment": "..."},
  "钩子": {"score": 1-10, "comment": "..."},
  "总评": "200字",
  "修改建议": ["建议1", "建议2"]
}}

章节：{row["title"]}
{content[:3000]}

直接输出 JSON。"""
    result = chat(messages=[{"role": "user", "content": prompt}], temperature=0.3, max_tokens=1200, fast=True)
    if result.startswith("```"):
        result = result.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(result)
    except Exception:
        return {"raw": result[:500]}


# ===== 39 维审计（可回看 + 可按需重跑）=====
@app.get("/api/projects/{name}/chapters/{chapter}/audit")
async def get_chapter_audit(name: str, chapter: int):
    safe = safe_project_name(name)
    db_path = get_project_db(safe)
    if not Path(db_path).exists():
        raise HTTPException(404, "项目不存在")
    conn = crud.get_conn(db_path)
    row = crud.get_chapter(conn, chapter)
    saved = crud.get_audit(conn, chapter)
    conn.close()
    return {"chapter": chapter,
            "score": (row or {}).get("review_score"),
            "audit": saved,
            "has_audit": bool(saved)}


@app.post("/api/audit")
async def run_chapter_audit(req: ReviewReq):
    """对指定章节跑一次完整 39 维审计（写作台/优化台之外的手动入口）"""
    from engine import auditor
    db_path = _require_existing_db(req.project)
    conn = crud.get_conn(db_path)
    row = crud.get_chapter(conn, req.chapter)
    prev = crud.get_chapter(conn, req.chapter - 1) if req.chapter > 1 else None
    conn.close()
    if not row:
        raise HTTPException(404, "章节不存在")

    prev_hook = None
    if prev:
        prev_hook = auditor.code_metrics(prev.get("content") or "")["hook_score"]

    result = await asyncio.to_thread(
        auditor.run_audit, row.get("content") or "", "", "", {}, prev_hook, req.project)
    if result.get("ok"):
        conn = crud.get_conn(db_path)
        crud.save_audit(conn, req.chapter, result.get("detail", {}))
        crud.set_review_score(conn, req.chapter, result.get("score") or 0)
        conn.close()
    return {"ok": result.get("ok"), "error": result.get("error", ""),
            "score": result.get("score"), "detail": result.get("detail", {})}


# ===== 设定库（Story Bible 2.0）=====
class BibleExtractReq(BaseModel):
    chapter: int = 0


class BibleApplyReq(BaseModel):
    chapter: int
    delta: dict = {}
    accept: list = []


def _chapter_pairs(safe: str) -> list:
    try:
        conn = crud.get_conn(get_project_db(safe))
        rows = [(r.get("chapter") or 0, r.get("content") or "") for r in crud.list_chapters_full(conn)]
        conn.close()
        return rows
    except Exception:
        return []


# ===== LLM 监控 =====
@app.get("/api/llm/status")
async def llm_status():
    """返回当前 LLM key 池状态"""
    from engine import llm
    keys = crud.load_keys()
    from engine import providers as _provider_adapters
    providers_list = []
    for i in range(1, llm.MAX_SLOTS + 1):
        provider = llm.normalize_provider(keys.get(f"PROVIDER{i}"))
        preset = _provider_adapters.preset(provider)
        base_url = str(keys.get(f"BASE_URL{i}", "") or "").strip()
        if not base_url and provider != "openai":
            base_url = preset["base_url"]
        model = str(keys.get(f"MODEL{i}", "") or "").strip()
        api_key = str(keys.get(f"API_KEY{i}", "") or "").strip() or ("ollama" if provider == "ollama" else "")
        if base_url and model and api_key:
            providers_list.append({"idx": i-1, "active": True, "model": model, "provider": provider})
    return {
        "total_keys": len(providers_list),
        "model": providers_list[0]["model"] if providers_list else "未配置",
        "min_interval": llm.MIN_INTERVAL,
        "keys": providers_list,
        "disabled_count": 0,
    }


# ===== 对话改稿 =====
class ChatEditReq(BaseModel):
    project: str
    chapter: int
    instruction: str


def _sse_frame(text: str) -> str:
    """按标准 SSE 协议封装一段文本：内部换行拆成多条 data: 行，避免换行截断事件。"""
    return "".join(f"data: {line}\n" for line in str(text).split("\n")) + "\n"


@app.post("/api/chat-edit")
async def chat_edit(req: ChatEditReq):
    """流式对话改稿"""
    safe_proj = safe_project_name(req.project)
    db_path = _require_existing_db(safe_proj)
    conn = crud.get_conn(db_path)
    try:
        row = crud.get_chapter(conn, req.chapter)
    finally:
        conn.close()
    if not row:
        raise HTTPException(404, "章节不存在")

    _src = row['content'] or ''
    # 不截断原文：以前只喂前 6000 字却要求输出完整章节，长章节必被截断；
    # max_tokens 按原文长度估算（上限 16000），避免输出到一半被硬截。
    _max_tok = max(3500, min(16000, int(len(_src) * 1.8) + 600))
    prompt = f"""你是网文编辑。用户要求：{req.instruction}

请按要求修改下面这一章，输出完整修改后的章节正文：
{_src}

只输出修改后的正文，不要解释。"""

    async def gen():
        import queue, threading
        q = queue.Queue()

        def worker():
            from engine.llm import chat_stream
            try:
                chat_stream(messages=[{"role": "user", "content": prompt}],
                            temperature=0.7, max_tokens=_max_tok, fast=True,
                            on_delta=lambda x: q.put(("d", x)))
            except Exception as e:
                q.put(("err", str(e)[:200]))
            finally:
                # 无论正常结束还是异常退出，都必须发结束标记，绝不让前端流永久挂起
                q.put(("end", ""))

        threading.Thread(target=worker, daemon=True).start()
        full = []
        err_msg = ""
        loop = asyncio.get_running_loop()
        while True:
            kind, val = await loop.run_in_executor(None, q.get, True)
            if kind == "end":
                break
            if kind == "err":
                err_msg = val
                continue
            full.append(val)
            yield _sse_frame(val)
        new_content = "".join(full).strip()
        # 守门：模型异常中断、截断（只回半章）或 AI 味变多就不落库，避免把好章节改坏
        from engine.guard import guard_revision
        _g = guard_revision(row["content"], new_content, "对话改稿") if not err_msg else {"ok": False, "reason": f"模型流异常中断：{err_msg}"}
        if _g["ok"]:
            from database.chapter_files import save_chapter_both
            await asyncio.to_thread(
                save_chapter_both, safe_proj, req.chapter, row["title"], _g["text"], True
            )
        else:
            yield _sse_frame(f"\n\n（未保存：{_g['reason']}）")
        yield "data: [DONE]\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


# ===== 前端页面 =====
from fastapi.staticfiles import StaticFiles

# index.html/style.css/app.js 需要no-cache
def _asset_v(name: str) -> str:
    """按文件修改时间生成指纹，改完自动换版本号，不用手动 bump"""
    try:
        return str(int((HTML_DIR / name).stat().st_mtime))
    except OSError:
        return "0"


@app.get("/")
async def index():
    try:
        html = (HTML_DIR / "index.html").read_text(encoding="utf-8")
        html = re.sub(r"app\.js\?v=\d+", f"app.js?v={_asset_v('app.js')}", html)
        html = re.sub(r"style\.css\?v=\d+", f"style.css?v={_asset_v('style.css')}", html)
        r = Response(content=html, media_type="text/html")
    except Exception as _exc:
        _diag.swallow(__name__, _exc, "首页注入指纹失败，回退原文件")
        r = FileResponse(HTML_DIR / "index.html")
    r.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return r

@app.get("/style.css")
async def style():
    r = FileResponse(HTML_DIR / "style.css")
    r.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return r

@app.get("/app.js")
async def appjs():
    r = FileResponse(HTML_DIR / "app.js")
    r.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return r

@app.get("/sw.js")
async def swjs():
    """清道夫 Service Worker：清掉同源旧应用留下的缓存并注销自己。"""
    r = FileResponse(HTML_DIR / "sw.js", media_type="application/javascript")
    r.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    r.headers["Service-Worker-Allowed"] = "/"
    return r


# 挂载静态文件目录（logo/fonts/其他HTML）
# ===== 路由分片（从本文件拆出，必须放在 / 静态挂载之前）=====
from routes.quality import router as _r_quality
from routes.export import router as _r_export
from routes.misc import router as _r_misc
app.include_router(_r_quality)
app.include_router(_r_export)
app.include_router(_r_misc)
from routes.settings_outline import router as _r_settings_outline
from routes.keys_config import router as _r_keys_config
app.include_router(_r_settings_outline)
app.include_router(_r_keys_config)
from routes.author_tools import router as _r_author_tools
app.include_router(_r_author_tools)
from routes.plugins import router as _r_plugins
app.include_router(_r_plugins)

app.mount("/", StaticFiles(directory=str(HTML_DIR)), name="static")


if __name__ == "__main__":
    import sys
    import socket
    import uvicorn
    import webbrowser

    frozen = bool(getattr(sys, "frozen", False))
    import os as _os
    PORT = int(_os.environ.get("POMELO_PORT", "8000") or 8000)

    if frozen:
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("Pomelo文创 · 关闭本窗口即可停止服务")
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
        print("=" * 56)
        print("  Pomelo文创 正在启动，请稍等几秒，浏览器会自动打开...")
        print(f"  数据保存在：{Path(sys.executable).resolve().parent}")
        print("  关闭本窗口即可停止服务")
        print("=" * 56, flush=True)

    # 自动打开浏览器（POMELO_NO_BROWSER=1 可用于无界面测试/后台服务）
    def open_browser():
        try:
            webbrowser.open(f"http://127.0.0.1:{PORT}")
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

    if not _os.environ.get("POMELO_NO_BROWSER"):
        threading.Timer(1.5, open_browser).start()

    # 默认仅本机访问；确需手机/局域网连接时设 POMELO_HOST=0.0.0.0，并通过带令牌的地址访问
    HOST = _os.environ.get("POMELO_HOST", "127.0.0.1")
    if HOST == "0.0.0.0":
        try:
            _s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            _s.connect(("8.8.8.8", 80))
            print(f"[Pomelo] 局域网访问地址（需令牌）: http://{_s.getsockname()[0]}:{PORT}/?token={get_auth_token()}")
            _s.close()
        except Exception as _exc:
            _diag.swallow(__name__, _exc)

    # 打包成 exe 后 reload 会再拉起子进程（手机端会连到半启动的服务），必须关掉
    def _port_busy(port: int) -> bool:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(0.5)
        try:
            return s.connect_ex(("127.0.0.1", port)) == 0
        finally:
            s.close()

    if _port_busy(PORT):
        # 双击第二次时：如果占端口的就是 Pomelo文创 自己，直接打开页面，不报错吓新手
        _already_running = False
        try:
            import urllib.request
            with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/health", timeout=1.5) as _resp:
                _health = json.loads(_resp.read().decode("utf-8"))
            _already_running = isinstance(_health, dict) and _health.get("status") == "ok" and "version" in _health
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
        if _already_running:
            print(f"Pomelo文创 已在运行，直接为你打开页面：http://127.0.0.1:{PORT}")
            if not _os.environ.get("POMELO_NO_BROWSER"):
                open_browser()
            time.sleep(2)
            sys.exit(0)
        print("=" * 56)
        print(f"  {PORT} 端口已被其他程序占用，Pomelo文创 无法启动。")
        print(f"  常见原因：另一个程序（如旧实例、其他本地服务）占着 {PORT}。")
        print("  关掉那个程序后重新双击本程序即可。")
        print("=" * 56)
        try:
            input("按回车退出...")
        except Exception as _exc:
            _diag.swallow(__name__, _exc)
        sys.exit(1)

    # 单机桌面服务固定单进程运行：直接传 app 实例，关闭 reload 避免 Windows 下双进程/双弹浏览器
    uvicorn.run(app, host=HOST, port=PORT, reload=False)
