# Pomelo文创 · 手机独立版 APK（原代码 / 原 UI 不动）

这个子项目只做一件事：把原项目 **原样** 装进一个 Android APK，在手机本地运行。

- **不改原项目**：`../backend`、`../backend/web`、`../projects`、`../run_server.py` 一行都不改。
- **不重写界面**：APK 内是 WebView 打开本机 `http://127.0.0.1:随机端口`，显示的就是原来的 `backend/web` 页面。
- **不依赖 Termux / 电脑**：用 Chaquopy 把 Python 3.13 解释器、FastAPI/Uvicorn 依赖和原项目文件一起打进 APK；首次启动解压到 App 私有目录后本地运行。

## 它是怎么跑的

1. APK 的 `assets/pomelo/` 只带原 `backend/` 与 `run_server.py`（构建时自动复制，排除 `api_keys.json`、`model_roles.json`、测试、日志、缓存和旧产物）；**不打包本机 `projects/` 书库**。
2. 首次启动时 `MainActivity` 把这些文件解压到 `filesDir/pomelo/` 并创建空书库；之后升级 APK 只刷新 `backend` / `run_server.py`，保留用户手机上的 `projects`、`backend/api_keys.json` 和 `backend/model_roles.json`。
3. 启动时自动挑一个空闲本机端口，通过环境变量传给原 `run_server.py`，避免 8000 被其他 App 占用。
4. 一个常驻前台服务 `PomeloService` 保证切到后台或锁屏时本地后端不被 Android 冻结，写作任务可以继续跑。
5. 原 FastAPI 后端在 APK 进程内监听 `127.0.0.1:端口`，WebView 加载原版页面。
6. 文件上传支持系统文件选择器；TXT/EPUB/PDF 导出支持下载到系统「下载」目录。
7. 启动失败会显示错误信息，点按屏幕可重试。

## 构建

在 Windows 上执行（脚本已处理 UTF-8 BOM、中文路径、Gradle 日志和 Python 3.13 路径）：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\build_apk.ps1
```

脚本会自动：

- 复制原项目到纯英文临时构建目录（避免 Windows 下 aapt2 中文路径问题）；
- 用 Gradle + Chaquopy 构建 `assembleDebug`；
- 将 APK 输出到 `dist\Pomelo文创.apk`。

依赖说明：原代码只需要 Pydantic 的基础 `BaseModel`，因此 APK 内使用纯 Python 的 `pydantic==1.10.27` + `fastapi==0.115.12`（Pydantic 2 依赖的 `pydantic-core` 目前没有 Android 平台轮子）。原项目代码无需改动。

## v1.1 / v1.2 / v1.3 优化点

- **v1.4**：清理 APK 夹带本机书库的问题；改用 release 构建与本机签名密钥；关闭系统备份；仅允许回环地址 HTTP；安卓端隐藏无意义的网页重启按钮。
- **v1.3**：密钥页优化（自动保存当前槽位、顶部保存按钮、保存失败提示）已合并到原项目 `backend/web/app.js` 与 `index.html`，APK 不再保留重复补丁，直接复用原项目修复。
- **v1.2**：APK 内密钥页「试一下这条线」会先自动保存当前槽位填写内容再测试，解决“字段已填但提示槽1没配齐”的问题；保存后自动清空密钥输入框并显示“已配置”。
- 新增前台保活服务：切后台/锁屏不再冻结生成任务。
- 动态本机端口：不再写死 8000，避免端口冲突。
- 升级更稳：后端先解压到 staging 目录再原子替换；保留手机上的 API Key 和模型角色配置；用 `versionCode + 安装时间` 判断是否需要刷新，重装同版本号也能更新。
- 启动自检更严格：只有 `/api/health` 返回 `{"status":"ok"}` 才加载界面；超时或失败可点屏重试。
- 收紧 WebView：关闭文件协议访问和混合内容；调试开关只在 debug 包生效。
- 构建脚本兼容无 BOM 的 UTF-8 脚本、自动寻找 Gradle/Python 3.13。

## 安装后注意

- **API Key 没有打进 APK**：为了安全，构建时排除了原 `backend/api_keys.json`。首次在手机上使用 AI 写书前，请在原版界面的「工具 / 设置 → 密钥」里填一次自己的 API Key；之后会一直保存在手机本机，升级 APK 也会保留。
- 首次安装为空书库；后续在手机上新建/续写的书都在 App 私有目录 `projects/` 中，升级 APK 不会覆盖。
- 首次启动需要解压文件并启动 Python 后端，模拟器上约 11–15 秒；之后再次打开会快很多。
- 卸载 App 会清掉手机本机书库；重要书稿请先在页面里导出备份。
- 单章预算沿用原项目默认（24 次调用 / 160000 token）。实测《伪人学院的陷阱》第 4 章可正常生成；《序列破晓》第 35 章因正文触发原项目 `final_gate` 的英文单词/作者腔硬挂而反复重写，属于原后端内容校验与模型表现问题，不是 APK 打包/运行问题。