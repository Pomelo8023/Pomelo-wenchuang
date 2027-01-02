# -*- coding: utf-8 -*-
"""灵云文创 · CRUD 封装（产品级）"""
import json
import re
import sqlite3
import sys
from pathlib import Path
import diagnostics as _diag


_migrated: set[str] = set()
_migrated_lock = _threading_lock = __import__("threading").RLock()
_wal_set: set[str] = set()


def _schema_path() -> Path:
    """schema.sql 位置：开发时在 database/，打包后在 PyInstaller 解包目录。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if getattr(sys, "frozen", False) and meipass:
        return Path(meipass) / "database" / "schema.sql"
    return Path(__file__).parent / "schema.sql"


def loads_obj(raw) -> dict:
    """宽松解析 JSON 字段：历史上有章节把 str(dict) 直接入库（单引号），
    json.loads 会炸，这里退回 ast.literal_eval。"""
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    try:
        import ast
        v = ast.literal_eval(raw)
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def get_conn(db_path: str | Path) -> sqlite3.Connection:
    # 用 TxConn：支持 begin_atomic/end_atomic 的整章原子提交（见 database/tx.py）
    from database.tx import connect as _connect_tx
    conn = _connect_tx(db_path, timeout=30)
    key = str(Path(db_path).resolve())
    if key not in _wal_set:
        conn.execute("PRAGMA journal_mode = WAL")
        _wal_set.add(key)
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    # 每个库只迁移一次，避免每次请求都重跑一遍建表脚本
    if key not in _migrated:
        with _migrated_lock:
            if key not in _migrated:
                migrate_schema(conn)
                _migrated.add(key)
    return conn


from contextlib import contextmanager


@contextmanager
def db_session(db_path):
    """安全数据库连接：无论成功/异常都关闭连接，避免 SQLite 连接泄漏。"""
    conn = get_conn(db_path)
    try:
        yield conn
    finally:
        conn.close()


def migrate_schema(conn: sqlite3.Connection):
    """轻量 schema 迁移：旧项目 DB 打开时自动补齐缺失表/列（幂等）。"""
    # 1) 执行 schema.sql 中全部 CREATE TABLE IF NOT EXISTS / 索引，旧库缺哪张补哪张，不破坏已有数据
    try:
        schema = _schema_path()
        if schema.exists():
            conn.executescript(schema.read_text(encoding="utf-8"))
            conn.commit()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 2) entities.archetype 列旧库可能缺失，单独补列
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(entities)").fetchall()}
        if cols and "archetype" not in cols:
            conn.execute("ALTER TABLE entities ADD COLUMN archetype TEXT DEFAULT 'npc'")
            conn.commit()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 2.1) logs.message：旧库缺这一列会让引擎每章写日志都失败
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(logs)").fetchall()}
        if cols and "message" not in cols:
            conn.execute("ALTER TABLE logs ADD COLUMN message TEXT")
            conn.commit()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 2.2) entities.entity_type：关系提取时会写入
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(entities)").fetchall()}
        if cols and "entity_type" not in cols:
            conn.execute("ALTER TABLE entities ADD COLUMN entity_type TEXT DEFAULT ''")
            conn.commit()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 2.3) chapters.audit_json：存 39 维审计明细，供界面回看
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(chapters)").fetchall()}
        if cols and "audit_json" not in cols:
            conn.execute("ALTER TABLE chapters ADD COLUMN audit_json TEXT")
            conn.commit()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    # 3) FTS5 全文索引（失败则回退 LIKE）
    _ensure_fts_tables(conn)


def _ensure_fts_tables(conn):
    """建立旧版 FTS 与中文二元组 FTS；旧库首次升级时自动回填二元组索引。"""
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts USING fts5(chapter, title, content)")
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS chapters_fts_bg USING fts5(chapter UNINDEXED, body_tok)")
    try:
        have = conn.execute("SELECT COUNT(*) FROM chapters_fts_bg").fetchone()[0]
        chapters = conn.execute("SELECT chapter, title, content FROM chapters").fetchall()
        if chapters and not have:
            from database.chinese_fts import bigram_text
            conn.executemany(
                "INSERT INTO chapters_fts_bg (chapter, body_tok) VALUES (?, ?)",
                [(r["chapter"], bigram_text((r["title"] or "") + "\n" + (r["content"] or ""))) for r in chapters],
            )
    except Exception as _exc:
        _diag.swallow(__name__, _exc)


def init_db(db_path: str | Path):
    schema = _schema_path()
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(schema.read_text(encoding="utf-8"))
    # FTS5 全文索引（失败则回退 LIKE）
    try:
        _ensure_fts_tables(conn)
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    conn.commit()
    conn.close()


# ===== progress =====
def get_progress(conn) -> dict:
    row = conn.execute("SELECT * FROM progress WHERE id=1").fetchone()
    if not row:
        conn.execute("INSERT INTO progress (id) VALUES (1)")
        conn.commit()
        return {"current_chapter": 0, "total_chapters": 100, "status": "idle", "current_step": "", "retry_count": 0, "last_error": ""}
    return dict(row)


def update_progress(conn, **kwargs):
    # 新库刚 init 完可能还没有 id=1 这一行：先补行再 UPDATE，避免静默更新 0 行
    if not conn.execute("SELECT 1 FROM progress WHERE id=1").fetchone():
        conn.execute("INSERT INTO progress (id) VALUES (1)")
    sets = ", ".join(f"{k}=?" for k in kwargs)
    conn.execute(f"UPDATE progress SET {sets} WHERE id=1", list(kwargs.values()))
    conn.commit()


# ===== chapters =====
def save_chapter(conn, chapter: int, title: str, content: str, summary: str = "", commit_json: str = "", review_score: float = None):
    # 用 UPSERT：重写正文时保留原有的评分/摘要，只有显式传入才覆盖
    conn.execute("""
        INSERT INTO chapters (chapter, title, content, summary, word_count, review_score, commit_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(chapter) DO UPDATE SET
            title = excluded.title,
            content = excluded.content,
            word_count = excluded.word_count,
            summary = COALESCE(NULLIF(excluded.summary, ''), chapters.summary),
            commit_json = COALESCE(NULLIF(excluded.commit_json, ''), chapters.commit_json),
            review_score = COALESCE(excluded.review_score, chapters.review_score)
    """, (chapter, title, content, summary,
          len(re.sub(r"\s", "", content or "")), review_score, commit_json))
    # 同步 FTS
    try:
        conn.execute("DELETE FROM chapters_fts WHERE chapter=?", (chapter,))
        conn.execute("INSERT INTO chapters_fts (chapter, title, content) VALUES (?, ?, ?)",
                     (chapter, title, content))
        conn.execute("DELETE FROM chapters_fts_bg WHERE chapter=?", (chapter,))
        from database.chinese_fts import bigram_text
        conn.execute("INSERT INTO chapters_fts_bg (chapter, body_tok) VALUES (?, ?)",
                     (chapter, bigram_text((title or "") + "\n" + (content or ""))))
    except Exception as _exc:
        _diag.swallow(__name__, _exc)
    conn.commit()


def get_chapter(conn, chapter: int) -> dict | None:
    row = conn.execute("SELECT * FROM chapters WHERE chapter=?", (chapter,)).fetchone()
    return dict(row) if row else None


def list_chapters(conn) -> list[dict]:
    rows = conn.execute("SELECT chapter, title, word_count, review_score FROM chapters ORDER BY chapter").fetchall()
    return [dict(r) for r in rows]
def list_chapters_full(conn) -> list[dict]:
    """带正文和摘要的全量章节（深扫、提及索引用）"""
    rows = conn.execute(
        "SELECT chapter, title, content, summary, word_count, review_score "
        "FROM chapters ORDER BY chapter").fetchall()
    return [dict(r) for r in rows]


def set_review_score(conn, chapter: int, score):
    try:
        conn.execute("UPDATE chapters SET review_score=? WHERE chapter=?", (score, chapter))
        conn.commit()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)


def save_audit(conn, chapter: int, detail: dict):
    """把 39 维审计明细落到章节上，供界面回看"""
    try:
        conn.execute("UPDATE chapters SET audit_json=? WHERE chapter=?",
                     (json.dumps(detail, ensure_ascii=False), chapter))
        conn.commit()
    except Exception as _exc:
        _diag.swallow(__name__, _exc)


def get_audit(conn, chapter: int, newest_content: str = "") -> dict | None:
    row = conn.execute("SELECT audit_json FROM chapters WHERE chapter=?", (chapter,)).fetchone()
    if not row or not row["audit_json"]:
        return None
    try:
        return json.loads(row["audit_json"])
    except Exception:
        return None


# ===== entities (人物) =====
def canonical_char_id(name: str) -> str:
    """人物唯一规范主键：统一为 char_<名字>，消除 char_protagonist / 纯姓名 多套并存。"""
    return "char_" + str(name or "").strip()


_CHAR_COLS = ("name", "aliases", "role_type", "entity_type", "realm", "personality", "abilities",
              "state", "first_chapter", "last_chapter", "notes", "arc_state", "archetype")


_PLACEHOLDER_CHAR_IDS = {"char_protagonist", "protagonist", "char_support", "support", "char_villain", "villain", "char"}


def upsert_character(conn, data: dict) -> str:
    """统一人物写入唯一入口，返回实际落库的 entities.id（字符串）。
    规则：
    1. 同一人（name 相同）永远只有一行：已有非空主键直接复用原行 id 更新；
    2. 新行默认主键为 canonical_char_id(name)；若调用方显式传了非占位自定义 id（如 char_lin）则保留；
       占位 id（如 char_protagonist）一律规范为 char_<name>；
    3. 历史遗留 id 为 NULL 的行顺手按 rowid 修复为规范主键。
    """
    data = dict(data)
    name_clean = str(data.get("name") or "").strip()
    cid_given = str(data.get("id") or "").strip()
    canonical = canonical_char_id(name_clean) if name_clean else cid_given
    use_given = bool(cid_given and cid_given not in _PLACEHOLDER_CHAR_IDS)
    cid = (cid_given if use_given else canonical) or cid_given

    existing = None
    if name_clean:
        by_name = conn.execute(
            "SELECT * FROM entities WHERE name = ? "
            "ORDER BY CASE WHEN id IS NULL OR id='' THEN 1 ELSE 0 END, id LIMIT 1", (name_clean,)
        ).fetchone()
        if by_name is not None:
            existing_id = by_name["id"]
            if existing_id:
                existing = by_name
                cid = existing_id  # 同名复用原行主键
            else:
                rid_row = conn.execute(
                    "SELECT rowid FROM entities WHERE name = ? AND (id IS NULL OR id='') LIMIT 1", (name_clean,)
                ).fetchone()
                repair_cid = cid or canonical
                if rid_row is not None:
                    conn.execute("UPDATE entities SET id=? WHERE rowid=?", (repair_cid, rid_row[0]))
                cid = repair_cid
                existing = by_name
    if existing is None and cid:
        by_id = conn.execute("SELECT * FROM entities WHERE id = ?", (cid,)).fetchone()
        if by_id is not None:
            if name_clean and by_id["name"] and by_id["name"] != name_clean:
                # 显式 id 已被另一个人名占用：改用规范 id，避免把别人覆盖掉
                cid = canonical
                by_id = conn.execute("SELECT * FROM entities WHERE id = ?", (cid,)).fetchone()
            existing = by_id

    defaults = {
        "name": name_clean, "aliases": "[]", "role_type": "", "entity_type": "", "realm": "",
        "personality": "", "abilities": "[]", "state": "", "first_chapter": 0,
        "last_chapter": 0, "notes": "", "arc_state": "starting", "archetype": "npc",
    }
    merged = dict(defaults)
    if existing is not None:
        old_map = {k: (existing[k] if hasattr(existing, "keys") else existing[i])
                   for i, k in enumerate(("id", *_CHAR_COLS))}
        for k in _CHAR_COLS:
            if old_map.get(k) is not None:
                merged[k] = old_map[k]
    for k in _CHAR_COLS:
        if k in data and data[k] is not None:
            if k == "name" and name_clean:
                merged[k] = name_clean
                continue
            # 首次出场章一旦是正数，不被后续“未知=0”重置
            if k == "first_chapter" and (merged.get(k) or 0) > 0 and not data[k]:
                continue
            merged[k] = data[k]
    placeholders = ", ".join("?" for _ in _CHAR_COLS)
    updates = ", ".join(f"{c} = excluded.{c}" for c in _CHAR_COLS)
    conn.execute(
        f"INSERT INTO entities (id, {', '.join(_CHAR_COLS)}) VALUES (?, {placeholders}) "
        f"ON CONFLICT(id) DO UPDATE SET {updates}",
        (cid, *[merged[c] for c in _CHAR_COLS]),
    )
    conn.commit()
    return cid


def list_characters(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM entities ORDER BY role_type, name").fetchall()
    return [dict(r) for r in rows]


def get_character(conn, eid: str) -> dict | None:
    """按 id 或姓名查人物（兼容历史不同 id 写法）。"""
    row = conn.execute("SELECT * FROM entities WHERE id=?", (eid,)).fetchone()
    if row is None and eid:
        row = conn.execute("SELECT * FROM entities WHERE name=? LIMIT 1", (eid,)).fetchone()
    return dict(row) if row else None


# ===== state_changes (状态变化) =====
def add_state_change(conn, entity_id: str, chapter: int, change_type: str, old_value: str, new_value: str):
    conn.execute("""
        INSERT INTO state_changes (entity_id, chapter, change_type, old_value, new_value)
        VALUES (?, ?, ?, ?, ?)
    """, (entity_id, chapter, change_type, old_value, new_value))
    conn.commit()


def list_state_changes(conn, entity_id: str = None, chapter: int = None) -> list[dict]:
    q = "SELECT * FROM state_changes WHERE 1=1"
    params = []
    if entity_id:
        q += " AND entity_id=?"
        params.append(entity_id)
    if chapter:
        q += " AND chapter=?"
        params.append(chapter)
    q += " ORDER BY chapter DESC, id DESC"
    rows = conn.execute(q, params).fetchall()
    return [dict(r) for r in rows]


# ===== relationships (人物关系) =====
def add_relationship(conn, e1: str, e2: str, rtype: str, strength: int, chapter: int):
    # 统一走人物 upsert 入口拿真实字符串主键（杜绝裸插 NULL id + last_insert_rowid() 整数行号错配）
    e1_clean, e2_clean = str(e1 or "").strip(), str(e2 or "").strip()
    if not e1_clean or not e2_clean:
        raise ValueError("人物关系双方姓名不能为空")
    row1_id = upsert_character(conn, {"name": e1_clean, "entity_type": "character"})
    row2_id = upsert_character(conn, {"name": e2_clean, "entity_type": "character"})
    
    # 去重：如果同两个人的同类型关系已存在，就更新 strength 和 last_chapter
    existing = conn.execute("""
        SELECT id FROM relationships 
        WHERE entity1_id = ? AND entity2_id = ? AND relation_type = ?
    """, (row1_id, row2_id, rtype)).fetchone()
    
    if existing:
        # 更新现有关系
        conn.execute("""
            UPDATE relationships 
            SET strength = strength + ?, last_chapter = ?
            WHERE id = ?
        """, (strength, chapter, existing["id"]))
        conn.commit()
        return int(existing["id"])
    else:
        # 新增关系
        cur = conn.execute("""
            INSERT INTO relationships (entity1_id, entity2_id, relation_type, strength, first_chapter, last_chapter)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (row1_id, row2_id, rtype, strength, chapter, chapter))
        conn.commit()
        return int(cur.lastrowid)


def list_relationships(conn) -> list[dict]:
    # entity1_id 历史上既可能是 entities.id（char_沈砚），也可能直接是人名（沈砚），
    # 只按 id 内连接会让关系面板整片空白 —— 两种都认。
    rows = conn.execute("""
        SELECT r.*,
               COALESCE(e1.name, r.entity1_id) as entity1_name,
               COALESCE(e2.name, r.entity2_id) as entity2_name
        FROM relationships r
        LEFT JOIN entities e1 ON e1.id = r.entity1_id OR e1.name = r.entity1_id
        LEFT JOIN entities e2 ON e2.id = r.entity2_id OR e2.name = r.entity2_id
        ORDER BY r.strength DESC
    """).fetchall()
    return [dict(r) for r in rows]


# ===== foreshadow_contracts (伏笔契约) =====
def add_foreshadow(conn, data: dict) -> int:
    # 去重：检查是否已有相同的伏笔
    existing = conn.execute("""
        SELECT id FROM foreshadow_contracts 
        WHERE plant_summary = ? AND status = 'active'
    """, (data.get("plant_summary", ""),)).fetchone()
    if existing:
        return existing["id"]
    
    cur = conn.execute("""
        INSERT INTO foreshadow_contracts (plant_chapter, plant_summary, type, strength)
        VALUES (:plant_chapter, :plant_summary, :type, :strength)
    """, data)
    conn.commit()
    return cur.lastrowid


def resolve_foreshadow(conn, fid: int, chapter: int, summary: str):
    conn.execute("""
        UPDATE foreshadow_contracts
        SET resolve_chapter=?, resolve_summary=?, status='resolved'
        WHERE id=?
    """, (chapter, summary, fid))
    conn.commit()


def list_active_foreshadows(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM foreshadow_contracts WHERE status='active' ORDER BY plant_chapter").fetchall()
    return [dict(r) for r in rows]


def list_all_foreshadows(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM foreshadow_contracts ORDER BY plant_chapter").fetchall()
    return [dict(r) for r in rows]


# ===== events (关键事件) =====
def add_event(conn, chapter: int, etype: str, summary: str, importance: int = 5):
    conn.execute("""
        INSERT INTO events (chapter, event_type, summary, importance)
        VALUES (?, ?, ?, ?)
    """, (chapter, etype, summary, importance))
    conn.commit()


def list_events(conn, chapter: int = None) -> list[dict]:
    q = "SELECT * FROM events"
    params = []
    if chapter:
        q += " WHERE chapter=?"
        params.append(chapter)
    q += " ORDER BY chapter, importance DESC"
    rows = conn.execute(q, params).fetchall()
    return [dict(r) for r in rows]


# ===== logs =====
def add_log(conn, chapter: int = None, stage: str = "", status: str = "info", latency_ms: int = 0, error: str = "", message: str = ""):
    conn.execute("""
        INSERT INTO logs (chapter, stage, status, latency_ms, error, message)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (chapter, stage, status, latency_ms, error, message))
    conn.commit()


def list_logs(conn, limit: int = 50) -> list[dict]:
    rows = conn.execute("SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


# ===== project_meta =====
def get_meta(conn) -> dict:
    rows = conn.execute("SELECT key, value FROM project_meta").fetchall()
    return {r["key"]: r["value"] for r in rows}


def update_meta(conn, **kwargs):
    for k, v in kwargs.items():
        conn.execute("INSERT OR REPLACE INTO project_meta (key, value) VALUES (?, ?)", (k, str(v)))
    conn.commit()


# ===== api_keys.json =====
from config import KEYS_PATH as KEYS_FILE


def load_keys() -> dict:
    from json_io import read_json
    return read_json(KEYS_FILE, default={})


def save_keys(keys: dict):
    # 自动把简单版 key（ZHIPU_KEY 等）转换成 llm.py 需要的 BASE_URL1/MODEL1/API_KEY1 格式
    converted = {}
    if keys.get("ZHIPU_KEY"):
        converted["BASE_URL1"] = "https://open.bigmodel.cn/api/paas/v4"
        converted["MODEL1"] = "glm-4-flash"
        converted["API_KEY1"] = keys["ZHIPU_KEY"]
    if keys.get("SILICONFLOW_KEY"):
        converted["BASE_URL2"] = "https://api.siliconflow.cn/v1"
        converted["MODEL2"] = "Qwen/Qwen2.5-7B-Instruct"
        converted["API_KEY2"] = keys["SILICONFLOW_KEY"]
    if keys.get("DEEPSEEK_KEY"):
        converted["BASE_URL3"] = "https://api.deepseek.com/v1"
        converted["MODEL3"] = "deepseek-chat"
        converted["API_KEY3"] = keys["DEEPSEEK_KEY"]
    # 如果用户直接填了 BASE_URL1 等高级字段，也保留（槽位数与 llm.MAX_SLOTS 保持一致）
    from security import validate_base_url
    current_before = load_keys()
    _providers_ok = ("openai", "anthropic", "gemini", "ollama")
    for i in range(1, 4):
        raw_provider = str(keys.get(f"PROVIDER{i}") or "").strip().lower()
        if raw_provider:
            converted[f"PROVIDER{i}"] = raw_provider if raw_provider in _providers_ok else "openai"
        # 地址变更且没有重新输入明文 Key 时拒绝，防止局域网攻击者改地址后窃取已存 Key
        raw_base = keys.get(f"BASE_URL{i}")
        raw_key = keys.get(f"API_KEY{i}")
        has_new_key = bool(raw_key) and not str(raw_key).startswith("****")
        if raw_base and not str(raw_base).startswith("****"):
            validated = validate_base_url(str(raw_base))
            old_base = str(current_before.get(f"BASE_URL{i}", "") or "").rstrip("/")
            if validated != old_base and current_before.get(f"API_KEY{i}") and not has_new_key:
                raise ValueError(f"槽{i}修改 API 地址时必须同时重新填写 API 密钥")
            if validated:
                converted[f"BASE_URL{i}"] = validated
        for k in (f"MODEL{i}", f"API_KEY{i}"):
            if keys.get(k) and not str(keys[k]).startswith("****"):
                converted[k] = keys[k]
    # 高级设置：最大 token 与温度。非法值忽略、空值不覆盖已有配置。
    raw_max = str(keys.get("MAX_TOKENS") or "").strip()
    if raw_max:
        try:
            max_tokens = int(float(raw_max))
            if max_tokens > 0:
                converted["MAX_TOKENS"] = str(max_tokens)
        except (TypeError, ValueError):
            pass
    # 缓存感知：费用估算单价（元 / 百万 token），留给作者自己填，不内置厂商价格
    for _pk in ("PRICE_INPUT", "PRICE_CACHED_INPUT", "PRICE_OUTPUT"):
        raw_p = str(keys.get(_pk) or "").strip()
        if raw_p:
            try:
                pv = float(raw_p)
                if pv >= 0:
                    converted[_pk] = str(pv)
            except (TypeError, ValueError):
                pass
    raw_temp = str(keys.get("TEMPERATURE") or "").strip()
    if raw_temp:
        try:
            temp = float(raw_temp)
            if 0.0 <= temp <= 2.0:
                converted["TEMPERATURE"] = str(temp)
        except (TypeError, ValueError):
            pass
    # 与已有配置合并：留空的字段不会被清掉
    current = load_keys()
    current.update(converted)
    from json_io import atomic_write_json
    atomic_write_json(KEYS_FILE, current, indent=2)
    # 密钥文件只给当前用户读写（Windows 上 chmod 能力有限，失败不影响保存）
    try:
        import os as _os
        _os.chmod(str(KEYS_FILE), 0o600)
    except OSError:
        pass
