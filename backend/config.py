"""灵云文创 · 配置加载"""
import re
import sys
from pathlib import Path
if getattr(sys, 'frozen', False):
    # 打包后：exe 同目录
    ROOT = Path(sys.executable).parent
else:
    # 开发时
    ROOT = Path(__file__).parent.parent

PROJECTS_DIR = ROOT / "projects"
# 本地插件目录：用户自行放入/启用；默认不随仓库提交私人插件
PLUGINS_DIR = ROOT / "plugins"

VERSION = "2.3.0"


def keys_path() -> Path:
    """api_keys.json 的唯一位置：开发时在 backend/，打包后在 exe 同目录"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "api_keys.json"
    return Path(__file__).resolve().parent / "api_keys.json"


KEYS_PATH = keys_path()

_RESERVED_WIN_NAMES = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])$", re.I)


def safe_project_name(name: str) -> str:
    """项目名安全校验：只允许字母数字下划线短横线中文，防路径遍历"""
    name = str(name or "").strip()
    if not name:
        raise ValueError("项目名不能为空")
    # Windows文件名非法字符：\ / : * ? " < > |
    if ".." in name or "/" in name or "\\" in name or name.startswith("."):
        raise ValueError("项目名非法")
    # 把Windows非法字符替换成安全字符
    for ch in [":", "：", "*", "?", '"', "<", ">", "|"]:
        name = name.replace(ch, "-")
    if not re.match(r'^[\w\u4e00-\u9fa5\-]+$', name):
        raise ValueError("项目名只能含中文/字母/数字/下划线/短横线")
    if _RESERVED_WIN_NAMES.match(name):
        raise ValueError(f"项目名不能使用系统保留名称：{name}")
    return name


def safe_filename(text: str, fallback: str = "未命名", max_len: int = 40) -> str:
    """把标题变成可安全用作文件名的字符串（不改变原文，只用于文件名）"""
    t = (text or "").replace("\r", " ").replace("\n", " ").strip()
    t = re.sub(r'[\\/:*?"<>|]', "", t)
    t = re.sub(r"\s+", " ", t).strip(" .")
    return (t or fallback)[:max_len]


def get_project_db(project_name: str) -> Path:
    pname = safe_project_name(project_name)
    p = PROJECTS_DIR / pname
    p.mkdir(parents=True, exist_ok=True)
    return p / "story.db"


def get_project_dir(project_name: str) -> Path:
    pname = safe_project_name(project_name)
    p = PROJECTS_DIR / pname
    p.mkdir(parents=True, exist_ok=True)
    (p / "正文").mkdir(exist_ok=True)
    (p / "设定集").mkdir(exist_ok=True)
    return p
