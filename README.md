<div align="center">
  <img src="docs/banner.svg" alt="Pomelo 文创 — AI 长篇小说创作工作台" width="100%">
</div>

<p align="center">
  <a href="https://afdian.com/a/PomeloZ"><b>💗 支持作者 · 爱发电主页：https://afdian.com/a/PomeloZ</b></a>
</p>

<p align="center">
  <a href="https://afdian.com/a/PomeloZ"><img alt="爱发电" src="https://img.shields.io/badge/%E7%88%B1%E5%8F%91%E7%94%B5-%E6%94%AF%E6%8C%81%E4%BD%9C%E8%80%85-ff6b6b?style=for-the-badge"></a>
</p>

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="SQLite" src="https://img.shields.io/badge/SQLite-WAL-003B57?style=flat-square&logo=sqlite&logoColor=white">
  <img alt="Vanilla JS" src="https://img.shields.io/badge/Frontend-Vanilla%20JS-F7DF1E?style=flat-square&logo=javascript&logoColor=black">
  <img alt="Tests" src="https://img.shields.io/badge/Tests-378%20passed-2e7d32?style=flat-square&logo=pytest&logoColor=white">
  <img alt="License" src="https://img.shields.io/badge/License-MIT-3da639?style=flat-square">
  <a href="https://github.com/Pomelo8023/Pomelo-wenchuang/releases/latest"><img alt="Windows EXE" src="https://img.shields.io/github/v/release/Pomelo8023/Pomelo-wenchuang?style=flat-square&logo=github&label=Windows%20EXE"></a>
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-0078D6?style=flat-square&logo=windows&logoColor=white">
</p>

<p align="center">
  <b>AI 全自动网文生成引擎</b> · FastAPI + 原生 HTML · 开箱即用，支持电脑与同一 Wi-Fi 下的手机访问
</p>

<div align="center">
  <img src="docs/home-demo.gif" alt="Pomelo 文创首页动态预览" width="92%">
</div>

<p align="center">
  <a href="https://github.com/Pomelo8023/Pomelo-wenchuang/releases/latest"><img alt="下载 Windows 版" src="https://img.shields.io/badge/%E4%B8%8B%E8%BD%BDWindows%E7%89%88-2ea043?style=for-the-badge&logo=windows&logoColor=white"></a>
  <a href="https://github.com/Pomelo8023/Pomelo-wenchuang"><img alt="Star 支持" src="https://img.shields.io/badge/Star%E6%94%AF%E6%8C%81-1f6feb?style=for-the-badge&logo=github&logoColor=white"></a>
  <a href="https://afdian.com/a/PomeloZ"><img alt="爱发电支持作者" src="https://img.shields.io/badge/%E7%88%B1%E5%8F%91%E7%94%B5-%E6%94%AF%E6%8C%81%E4%BD%9C%E8%80%85-ff6b6b?style=for-the-badge"></a>
</p>

<p align="center">
  <a href="#what">✨ 这是什么</a> · <a href="#features">🎯 功能亮点</a> · <a href="#preview">🖼️ 界面预览</a> · <a href="#architecture">🧠 架构</a> · <a href="#download">⬇️ 下载</a> · <a href="#start">🚀 快速开始</a> · <a href="#mobile">📱 手机访问</a> · <a href="#support">💗 支持作者</a>
</p>

---

<a name="what"></a>
## ✨ 这是什么

**Pomelo 文创** 是一套面向长篇小说创作者的本地 AI 写作工作台：输入一句灵感，它会帮你生成大纲、世界观、细纲与章节正文，并在写作过程中持续维护人物、伏笔、时间线、感情线、主观视角与故事圣经，让几十上百章的故事尽量“接得上、立得住”。

> 数据 100% 保存在你自己的电脑（SQLite + Markdown 正文文件），登录、收费、上传云端一概不需要。

<a name="features"></a>
## 🎯 功能亮点

| 模块 | 说明 |
| --- | --- |
| ✍️ **全自动创作流水线** | 大纲 → 细纲 → 正文 → 责编审稿 → 局部修复，多角色 Agent 协同完成 |
| 📚 **38 个题材模板** | 年代、重生、都市、玄幻、悬疑等题材模板 + 黄金三章特化 |
| 🧩 **故事资料自动投影** | 人物、伏笔、时间线、感情线、主观视角、大纲、世界观随正文自动同步入库 |
| 🔒 **单一事实源 truth.json** | 伏笔 / 设定 / 人物状态以 truth 为准，带交接便条与跨章一致性护栏 |
| 🎨 **文风与质量护栏** | 去 AI 味、去重、时代用词检查、字数区间自检、审稿评分与整章原子回滚 |
| 💬 **AI 对话改稿** | 单章重写、流式对话式改稿，保留已有章节锁定 |
| 📥 **导入导出** | 导入 TXT / EPUB（标准库兜底解析），导出 TXT / EPUB（PDF 需可选依赖） |
| 📱 **多端访问** | 电脑浏览器与同一局域网手机共用一套界面，手机也能写章、看书、改稿 |

<a name="preview"></a>
## 🖼️ 界面预览

<p align="center"><sub>真实界面截图 · 统一墨绿主题 · 电脑端与手机端共用同一套界面</sub></p>

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/shots/feature-characters.png" alt="人物关系图谱" width="100%">
      <br><sub><b>人物关系图谱</b> · 角色关系、阵营与成长阶段一目了然</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/shots/feature-foreshadows.png" alt="伏笔追踪" width="100%">
      <br><sub><b>伏笔追踪</b> · 埋在哪章、收没收回、隔了多少章</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <img src="docs/shots/feature-worldview.png" alt="世界观设定" width="100%">
      <br><sub><b>世界观设定</b> · 地点 / 势力 / 物品关系星图</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <img src="docs/shots/feature-read.png" alt="书架与章节阅读" width="100%">
      <br><sub><b>书架与阅读</b> · 章节阅读、AI 改稿、上下翻章一气呵成</sub>
    </td>
  </tr>
</table>

<a name="architecture"></a>
## 🧠 创作引擎架构

一句话看懂：**灵感 → 设定 → 多智能体接力写作 → 整章原子入库 → 记忆回流**。

<p align="center">
  <img src="docs/architecture.png" alt="Pomelo 文创创作引擎架构图：一句灵感经过题材模板与大纲，由导演、写手、文风护栏、责编审稿接力生成章节；审稿不通过自动退回重写，通过后整章原子入库到 SQLite、正文 Markdown 与 truth.json 故事圣经，并回流到导演和故事资料视图。" width="88%">
</p>

> 导演定分镜、写手写正文、护栏清文风、责编审稿打分；不通过自动打回重写，通过后整章一次性入库，`truth.json` 故事圣经与故事资料视图持续回流，让后面的章节人设不崩、伏笔不丢。

<a name="download"></a>
## ⬇️ 直接下载 Windows 版（新手推荐）

> **不用装 Python，不用敲命令，下载双击就能用。**

👉 **[下载 v1.4 `Pomelo-Wenchuang-Windows.exe`](https://github.com/Pomelo8023/Pomelo-wenchuang/releases/download/v1.4/Pomelo-Wenchuang-Windows.exe)**

1. 下载 `Pomelo-Wenchuang-Windows.exe`，放到一个自己找得到的文件夹（例如 `D:\Pomelo文创\`，不建议放 `C:\Program Files`；可自行改名为 `Pomelo文创.exe`）。
2. 双击运行，等几秒浏览器会自动打开 `http://127.0.0.1:8000`；重复双击不会重复启动，会直接打开页面。
3. 第一次使用在页面左侧 **「密钥」** 填入 API Key；`projects/` 书稿、`api_keys.json` 密钥、`logs/` 日志都自动保存在 exe 同目录，关掉黑色窗口即停止服务。
4. 如果 Windows 提示“已保护你的电脑”，点 **更多信息 → 仍要运行**（自打包程序可能被杀毒软件误报，也可添加信任）。
5. 手机访问：默认仅本机可访问；需要局域网访问时设置环境变量 `POMELO_HOST=0.0.0.0` 后启动，并打开窗口里打印的带 `?token=` 的地址（访问令牌自动生成，保存在 `runtime_token.txt`）。

> 仅支持 Windows 10/11 64 位；macOS / Linux 用户可按下方方式拉取源码运行。

### 📱 安卓 APK（手机本地独立运行）

👉 **[下载 `Pomelo-Wenchuang-Android-v1.4.apk`](https://github.com/Pomelo8023/Pomelo-wenchuang/releases/download/v1.4/Pomelo-Wenchuang-Android-v1.4.apk)**（release 签名）

- 手机本地自带 Python 后端与原版界面，**不用电脑、不用 Termux、不用连同一 Wi-Fi**；首次打开选择工作目录/完成初始化后即可写作。
- 支持覆盖升级并保留原有 `api_keys.json`、`model_roles.json` 和书稿；密钥页点「试一下这条线」会自动保存当前槽位后再测试。
- **v1.4 起不再打包本机 `projects/` 书库**；正式包使用 release 签名，默认禁止系统备份，只允许本机回环地址走 HTTP。
- 详细说明与源码见 [`android-app/README.md`](android-app/README.md)。

<a name="clone"></a>
## 📥 获取代码（终端 / 宝塔）

仓库是公开的，默认分支 `main`，**无需账号或令牌**即可拉取。仓库不包含任何书稿和 API 密钥（`projects/`、`*.db`、`api_keys.json` 等均在 `.gitignore` 中）。

<details>
<summary><b>展开查看终端 / 宝塔拉取步骤</b></summary>

### 终端拉取到自己的电脑

```bash
git clone https://github.com/Pomelo8023/Pomelo-wenchuang.git
cd Pomelo-wenchuang
```

- Windows：双击 **`启动服务.bat`** 即可。
- macOS / Linux：
  ```bash
  cd backend
  python3 -m venv .venv
  source .venv/bin/activate
  pip install -r requirements.txt
  python main.py
  ```
- 以后同步更新：进入项目目录执行 `git pull`。
- 也可以在 GitHub 页面点 **Code → Download ZIP** 直接下载压缩包。

### 宝塔面板拉取

1. 宝塔终端方式：
   ```bash
   cd /www/wwwroot
   git clone https://github.com/Pomelo8023/Pomelo-wenchuang.git
   cd Pomelo-wenchuang
   git pull
   ```
2. 面板方式：在宝塔「软件商店」安装 **Git 项目管理器 / Git 仓库**（不同版本名称略有差异）→ 添加项目 → 仓库地址填 `https://github.com/Pomelo8023/Pomelo-wenchuang.git` → 分支 `main` → 部署目录 `/www/wwwroot/Pomelo-wenchuang` → 直接拉取（公开仓库不需要填账号密码）。
3. 安装依赖并启动（在宝塔「Python项目」中添加，Python 选 3.10+）：
   ```bash
   cd /www/wwwroot/Pomelo-wenchuang
   python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```
   - 项目目录：`/www/wwwroot/Pomelo-wenchuang/backend`
   - 启动命令：`python main.py`（或 `uvicorn main:app --host 0.0.0.0 --port 8000`）
   - 宝塔安全组 / 防火墙放行 `8000` 端口；用 Nginx 反向代理到 `127.0.0.1:8000` 即可。
   - ⚠️ 当前版本没有登录保护，公网部署建议在宝塔给站点加访问密码或限制来源 IP。

</details>

<a name="start"></a>
## 🚀 快速开始

| 方式 | 适合谁 | 怎么做 |
| --- | --- | --- |
| **Windows exe 双击** | 不想装环境的新手 | 到 [Releases](https://github.com/Pomelo8023/Pomelo-wenchuang/releases/latest) 下载 `Pomelo-Wenchuang-Windows.exe`，双击即可（详细步骤见上） |
| **源码双击启动** | 已装 Python | 双击项目根目录 **`启动服务.bat`**，自动补依赖并启动 |
| **手动启动** | macOS / Linux / 开发者 | `cd backend && pip install -r requirements.txt && python main.py` |

<details>
<summary><b>查看源码启动 / 手动启动补充说明</b></summary>

### 源码双击启动（已装 Python）

直接双击项目根目录的 **`启动服务.bat`**：

- 自动挑选本机可用的 Python 环境（若都没有依赖，会自动创建 `.venv` 并执行 `pip install -r requirements.txt`）
- 启动后端并自动打开浏览器 `http://127.0.0.1:8000`
- 若服务已在运行，双击脚本会直接打开页面，不重复占用 8000 端口

### 手动启动

```bash
cd backend
pip install -r requirements.txt
python main.py
```

</details>

<a name="mobile"></a>
## 📱 手机访问

1. 默认只监听 `127.0.0.1`，最安全；如确需手机连接电脑：启动前设置 `POMELO_HOST=0.0.0.0`。
2. 启动窗口会打印带访问令牌的局域网地址，例如 `http://192.168.1.9:8000/?token=...`，手机浏览器第一页打开这个地址即可（令牌自动写入 HttpOnly Cookie）。
3. Windows 防火墙需放行 8000 端口（换电脑首次启动时请点击防火墙弹窗的“允许专用网络访问”）。

> ⚠️ **安全提示**：局域网访问已强制需要访问令牌；不要在公共 Wi-Fi 下使用。令牌保存在项目根目录 `runtime_token.txt`（已忽略入库），不要发给别人。

## 🔑 配置 API 密钥

推荐方式：启动后进入页面左侧 **「密钥」** 设置，填入接口地址、模型名和 API Key 保存（支持 1–3 号槽位轮换，Agnes 可配多 key）。

也可在项目目录新建 `backend/api_keys.json`（参考 `backend/api_keys.example.json`），支持 `BASE_URL1` / `MODEL1` / `API_KEY1` 或 `AGNES_KEYS` 多 key 列表。

> 密钥文件、`projects/` 书稿、`backups/` 备份、`*.db` 数据库均已加入 `.gitignore`，不会被提交到仓库。

## 🧪 自动化测试

```bash
pip install -r requirements.txt pytest
python -m pytest -q
```

当前共 **379 项** pytest 用例（1 项跳过），覆盖章节原子入库与回滚、进度终态、人物主键与关系一致性、文风与时代护栏、HTTP 状态码规范、前端关键接线等核心链路。

## 🗂 项目结构

<details>
<summary>展开查看项目结构</summary>

```text
Pomelo文创/
├── backend/
│   ├── main.py              # FastAPI 入口与路由挂载
│   ├── engine/              # 创作引擎（导演/写手/审稿/护栏/入库/故事圣经…）
│   ├── routes/              # 业务路由（项目/章节/导出/密钥/设置/质量…）
│   ├── database/            # SQLite 连接、事务、CRUD 与建表脚本
│   ├── web/                 # 前端静态页面（原生 HTML / CSS / JS）
│   └── tests/               # pytest 自动化测试
├── docs/                    # 仓库展示素材（README 横幅、首页动图、界面截图、架构图、社交预览图等）
├── scripts/                 # 辅助脚本（含 build_exe.ps1 一键打包 exe）
├── .github/workflows/       # CI：pylint 与打 tag 自动构建 Windows exe 发布 Release
├── 启动服务.bat              # 一键启动脚本（Windows 源码运行）
├── 使用说明.txt              # 使用说明
└── requirements.txt
```

运行时自动生成（不提交）：

- `projects/`：用户书籍数据（正文 `正文/*.md` + `story.db`）
- `backups/`：每日首次启动自动备份（保留最近 7 天）
- `backend/api_keys.json`：本地模型密钥

</details>

## 🛠 技术栈

- **后端**：FastAPI · SQLite（WAL + 章节原子事务）· Python
- **前端**：原生 HTML / CSS / JavaScript（无构建步骤，无 npm）
- **LLM**：默认适配 Agnes 免费模型，任何 OpenAI 兼容接口均可接入
- **测试**：pytest（379 项）

<a name="support"></a>
## 💗 支持作者

如果这个项目对你有帮助，欢迎通过爱发电支持作者，你的支持会用于持续更新和维护：

👉 **[https://afdian.com/a/PomeloZ](https://afdian.com/a/PomeloZ)**

<p align="center">
  <a href="https://afdian.com/a/PomeloZ"><img alt="爱发电支持作者" src="https://img.shields.io/badge/%E7%88%B1%E5%8F%91%E7%94%B5-%E6%94%AF%E6%8C%81%E4%BD%9C%E8%80%85-ff6b6b?style=for-the-badge"></a>
</p>

## 📄 开源协议（License）

[MIT](./LICENSE) © 2026 Pomelo8023

---

<p align="center">
  <a href="https://github.com/Pomelo8023/Pomelo-wenchuang/releases/latest"><img alt="下载最新版" src="https://img.shields.io/badge/%E4%B8%8B%E8%BD%BD%E6%9C%80%E6%96%B0%E7%89%88-2ea043?style=for-the-badge&logo=windows&logoColor=white"></a>
  <a href="https://github.com/Pomelo8023/Pomelo-wenchuang"><img alt="Star 支持" src="https://img.shields.io/badge/Star%E6%94%AF%E6%8C%81-1f6feb?style=for-the-badge&logo=github&logoColor=white"></a>
  <a href="https://github.com/Pomelo8023/Pomelo-wenchuang/issues"><img alt="问题反馈" src="https://img.shields.io/badge/%E9%97%AE%E9%A2%98%E5%8F%8D%E9%A6%88-6e7781?style=for-the-badge&logo=github&logoColor=white"></a>
  <a href="https://afdian.com/a/PomeloZ"><img alt="爱发电" src="https://img.shields.io/badge/%E7%88%B1%E5%8F%91%E7%94%B5-%E6%94%AF%E6%8C%81%E4%BD%9C%E8%80%85-ff6b6b?style=for-the-badge"></a>
</p>

<p align="center"><sub>如果这个项目对你有帮助，欢迎点一颗 ⭐ Star 支持一下</sub></p>
