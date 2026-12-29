$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$appDir = Split-Path -Parent $PSScriptRoot          # ...\Pomelo文创\android-app
$root   = Split-Path -Parent $appDir                # ...\Pomelo文创
$work   = Join-Path $env:TEMP 'pomelo_apk_build'
$gradle = Join-Path $env:USERPROFILE '.gradle\wrapper\dists\gradle-9.9.4-bin\cz5288b31tb0e8cpplasp7z5l\gradle-9.9.4\bin\gradle.bat'
if (-not (Test-Path -LiteralPath $gradle)) {
    $cand = Get-ChildItem -Path (Join-Path $env:USERPROFILE '.gradle\wrapper\dists') -Recurse -Filter gradle.bat -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match 'gradle-9\.' } | Select-Object -First 1
    if ($cand) { $gradle = $cand.FullName }
}
$jdk = $env:JAVA_HOME
if (-not $jdk -or -not (Test-Path -LiteralPath (Join-Path $jdk 'bin\java.exe'))) {
    $jdk = 'C:\Program Files\Eclipse Adoptium\jdk-21.0.12.101-hotspot'
}
if (-not (Test-Path -LiteralPath (Join-Path $jdk 'bin\java.exe'))) {
    $jdk = 'C:\Program Files\Android\Android Studio\jbr'
}
if (-not (Test-Path -LiteralPath (Join-Path $jdk 'bin\java.exe'))) {
    throw '找不到 JDK，请设置 JAVA_HOME'
}
$py = $env:POMELO_BUILD_PYTHON
if (-not $py) {
    $py = 'C:\Users\Pomelo\AppData\Local\Doubao\User Data\sandbox_runtime\bases\443d029cf52a32ab98529bf54f395ce1\python\python.exe'
}
if (-not (Test-Path -LiteralPath $py)) {
    $pyCmd = Get-Command py -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $candPy = & $pyCmd.Source -3.13 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $candPy -and (Test-Path -LiteralPath $candPy.Trim())) { $py = $candPy.Trim() }
    }
}
if (-not (Test-Path -LiteralPath $py)) {
    throw "找不到 Python 3.13: $py（可安装 Python 3.13 或传 -PbuildPython 指定路径）"
}

Write-Host "== 准备纯英文构建目录: $work"
if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
New-Item -ItemType Directory -Force -Path $work | Out-Null

Write-Host "== 复制原项目（只读复制，不改原目录）"
Copy-Item -LiteralPath (Join-Path $root 'run_server.py') -Destination (Join-Path $work 'run_server.py')

# backend：排除密钥、测试、日志、缓存、旧打包产物
$badBackendDirs = @('build','dist','logs','tests','.pytest_cache','__pycache__')
$badBackendFiles = @('api_keys.json','*.pyc','_live_out.log','_live_err.log','_build_exe.log')
& robocopy (Join-Path $root 'backend') (Join-Path $work 'backend') /E /XD @badBackendDirs /XF @badBackendFiles /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "复制 backend 失败，robocopy=$LASTEXITCODE" }

# 注意：绝不复制本机 projects/ 书库到构建目录或 APK（避免个人书稿泄露）

# Android 壳工程
$workApp = Join-Path $work 'android-app'
& robocopy $appDir $workApp /E /XD @('build','dist','.gradle','.idea') /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "复制 android-app 失败，robocopy=$LASTEXITCODE" }

Write-Host "== 开始 Gradle 构建（首次会下载/安装 Python 依赖，可能需要几分钟）"
$env:JAVA_HOME = $jdk
if (-not $env:ANDROID_HOME) {
    $sdkCandidates = @(
        $env:ANDROID_SDK_ROOT,
        (Join-Path $env:LOCALAPPDATA 'Android\Sdk')
    )
    $env:ANDROID_HOME = $sdkCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
}
if (-not $env:ANDROID_HOME) { throw '找不到 Android SDK，请设置 ANDROID_HOME' }
$env:ANDROID_SDK_ROOT = $env:ANDROID_HOME
# 清掉当前运行环境的 Python 沙箱变量，否则 Chaquopy 调 buildPython 时会把 .pyc 写到不存在的路径
foreach ($name in @('PYTHONPYCACHEPREFIX','PYTHONPATH','PYTHONHOME','PYTHONUSERBASE','PYTHONNOUSERSITE')) {
    Remove-Item "Env:$name" -ErrorAction SilentlyContinue
}
$buildLog = Join-Path $work 'gradle-build.log'
# 使用构建目录内的可写 Gradle Home，避免沙箱/杀软拦截对用户 .gradle 目录的写入；
# 依赖缓存只读复用已有 modules-2，避免重新下载。
$env:GRADLE_USER_HOME = Join-Path $work 'gradle-home'
New-Item -ItemType Directory -Force -Path $env:GRADLE_USER_HOME | Out-Null
$env:GRADLE_RO_DEP_CACHE = Join-Path $env:USERPROFILE '.gradle\caches'
# 生成并复用本机 release 签名密钥（保存在 android-app/keystore，已被 .gitignore 忽略）
$keystoreDir = Join-Path $appDir 'keystore'
$keystoreFile = Join-Path $keystoreDir 'pomelo-release.jks'
$propsFile = Join-Path $appDir 'keystore.properties'
if (-not (Test-Path -LiteralPath $keystoreFile)) {
    New-Item -ItemType Directory -Force -Path $keystoreDir | Out-Null
    $chars = (48..57) + (65..90) + (97..122)
    $pass = -join (1..24 | ForEach-Object { [char]($chars | Get-Random) })
    & (Join-Path $jdk 'bin\keytool.exe') -genkeypair -v -keystore $keystoreFile -storetype PKCS12 -alias pomelo -keyalg RSA -keysize 2048 -validity 10000 -storepass $pass -keypass $pass -dname 'CN=Pomelo Wenchuang, OU=Local, O=Pomelo, L=Local, ST=Local, C=CN' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw '生成 release 签名密钥失败' }
    @("storeFile=keystore/pomelo-release.jks", "storePassword=$pass", 'keyAlias=pomelo', "keyPassword=$pass") | Set-Content -LiteralPath $propsFile -Encoding ASCII
    Write-Host '== 已生成本机 release 签名密钥（android-app/keystore，已忽略入库）'
}
$gradleArgs = @('--no-daemon', '--console=plain', '--no-watch-fs', '-p', $workApp, "-PbuildPython=$py", 'assembleRelease')
$oldEap = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
& $gradle @gradleArgs 2>&1 | Tee-Object -FilePath $buildLog | ForEach-Object { $_ }
$gradleCode = $LASTEXITCODE
$ErrorActionPreference = $oldEap
if ($gradleCode -ne 0) {
    Write-Host "== 构建失败，日志：$buildLog"
    Get-Content -LiteralPath $buildLog -Tail 80
    exit $gradleCode
}

$apkSrc = Join-Path $workApp 'app\build\outputs\apk\release\app-release.apk'
if (-not (Test-Path -LiteralPath $apkSrc)) { throw "构建完成但没找到 release APK: $apkSrc" }
$distDir = Join-Path $appDir 'dist'
New-Item -ItemType Directory -Force -Path $distDir | Out-Null
$apkDst = Join-Path $distDir 'Pomelo文创.apk'
Copy-Item -LiteralPath $apkSrc -Destination $apkDst -Force
Write-Host "== 构建成功: $apkDst ($([math]::Round((Get-Item -LiteralPath $apkDst).Length / 1MB, 2)) MB, release 签名)"
