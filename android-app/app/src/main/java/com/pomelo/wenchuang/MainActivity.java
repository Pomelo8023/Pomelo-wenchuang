package com.pomelo.wenchuang;

import android.Manifest;
import android.app.Activity;
import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Log;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.URL;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public class MainActivity extends Activity {

    private static final String TAG = "PomeloAPK";
    private static final String HOST = "127.0.0.1";
    private static final int REQ_FILE_CHOOSER = 1001;
    private static final int REQ_NOTIFICATION = 1002;

    private static final String[] PRESERVED_BACKEND_FILES = {
            "api_keys.json",
            "model_roles.json"
    };

    private WebView webView;
    private TextView loadingView;
    private ValueCallback<Uri[]> pendingFileCallback;

    // 同一个 App 进程里只允许启动一次解压与后端，避免 Activity 重建时重复解压/重复起服务。
    private static final Object START_LOCK = new Object();
    private static boolean sBackendTaskStarted = false;
    private static volatile int sServerPort = 0;
    private volatile boolean startFailed = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        CookieManager.getInstance().setAcceptCookie(true);

        startKeepAliveService();
        requestNotificationPermission();

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#0F0F1A"));

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#0F0F1A"));
        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        loadingView = new TextView(this);
        loadingView.setText("正在启动 Pomelo文创…\n首次启动会解压原项目文件，请稍候");
        loadingView.setTextColor(Color.parseColor("#F4F1EA"));
        loadingView.setTextSize(16f);
        loadingView.setGravity(Gravity.CENTER);
        loadingView.setPadding(dp(28), dp(28), dp(28), dp(28));
        loadingView.setBackgroundColor(Color.parseColor("#0F0F1A"));
        loadingView.setOnClickListener(v -> {
            if (startFailed && !isFinishing()) {
                startFailed = false;
                loadingView.setText("正在重试启动…");
                startPomelo();
            }
        });
        root.addView(loadingView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        setContentView(root);
        setupWebView();
        startPomelo();
    }

    private void startKeepAliveService() {
        try {
            PomeloService.start(this);
        } catch (Throwable t) {
            Log.w(TAG, "start foreground service failed", t);
        }
    }

    private void requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            try {
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIFICATION);
            } catch (Throwable t) {
                Log.w(TAG, "request notification permission failed", t);
            }
        }
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    private void setupWebView() {
        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setJavaScriptCanOpenWindowsAutomatically(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setSupportMultipleWindows(false);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
            s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        }
        boolean debuggable = (getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        WebView.setWebContentsDebuggingEnabled(debuggable);

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri == null) return false;
                String scheme = uri.getScheme();
                String host = uri.getHost();
                if ("http".equals(scheme) || "https".equals(scheme)) {
                    if (HOST.equals(host)) return false;
                    try {
                        view.getContext().startActivity(new Intent(Intent.ACTION_VIEW, uri));
                    } catch (Exception e) {
                        Log.w(TAG, "open external url failed", e);
                    }
                    return true;
                }
                // 非 http/https（file/content/intent/javascript 等）一律拦在 WebView 内，避免越权跳转
                return true;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                if (url != null && url.startsWith("http://" + HOST + ":")) {
                    loadingView.setVisibility(View.GONE);
                }
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request != null && request.isForMainFrame()) {
                    showError("页面加载失败：" + error.getDescription() + "\n" + request.getUrl());
                }
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> filePathCallback,
                                             FileChooserParams fileChooserParams) {
                if (pendingFileCallback != null) {
                    pendingFileCallback.onReceiveValue(null);
                }
                pendingFileCallback = filePathCallback;
                Intent intent;
                try {
                    intent = fileChooserParams.createIntent();
                } catch (Exception e) {
                    intent = new Intent(Intent.ACTION_GET_CONTENT);
                    intent.addCategory(Intent.CATEGORY_OPENABLE);
                    intent.setType("*/*");
                }
                try {
                    startActivityForResult(intent, REQ_FILE_CHOOSER);
                    return true;
                } catch (Exception e) {
                    pendingFileCallback = null;
                    Log.e(TAG, "file chooser failed", e);
                    return false;
                }
            }
        });

        webView.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String userAgent, String contentDisposition,
                                        String mimetype, long contentLength) {
                downloadFile(url, contentDisposition, mimetype);
            }
        });
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_FILE_CHOOSER) return;
        if (pendingFileCallback == null) return;
        Uri[] results = null;
        if (resultCode == RESULT_OK && data != null) {
            if (data.getClipData() != null) {
                int count = data.getClipData().getItemCount();
                results = new Uri[count];
                for (int i = 0; i < count; i++) {
                    results[i] = data.getClipData().getItemAt(i).getUri();
                }
            } else if (data.getData() != null) {
                results = new Uri[]{data.getData()};
            }
        }
        pendingFileCallback.onReceiveValue(results);
        pendingFileCallback = null;
    }

    private void startPomelo() {
        startFailed = false;
        new Thread(() -> {
            File base = new File(getFilesDir(), "pomelo");
            boolean owner = false;
            try {
                int port;
                synchronized (START_LOCK) {
                    if (!sBackendTaskStarted) {
                        if (sServerPort <= 0) sServerPort = pickFreePort();
                        sBackendTaskStarted = true;
                        owner = true;
                    }
                    port = sServerPort;
                }
                if (port <= 0) throw new IOException("无法分配本机端口");

                if (owner) {
                    showLoading("正在准备原项目文件…");
                    prepareBundle(base);
                    showLoading("正在启动原版后端与界面…");
                    if (!Python.isStarted()) {
                        Python.start(new AndroidPlatform(getApplicationContext()));
                    }
                    Python.getInstance().getModule("pomelo_boot").callAttr("start", base.getAbsolutePath(), port);
                } else {
                    showLoading("正在启动原版后端与界面…");
                }

                if (waitForServer(port, 90000)) {
                    final int readyPort = port;
                    Log.i(TAG, "server ready on 127.0.0.1:" + readyPort);
                    runOnUiThread(() -> {
                        if (!isFinishing() && !isDestroyed() && webView != null) {
                            webView.loadUrl("http://" + HOST + ":" + readyPort + "/");
                        }
                    });
                } else {
                    synchronized (START_LOCK) {
                        sBackendTaskStarted = false;
                        sServerPort = 0;
                    }
                    showError("后端启动超时。\n" + readErrorLog(base));
                }
            } catch (Throwable t) {
                Log.e(TAG, "startPomelo failed", t);
                if (owner) {
                    synchronized (START_LOCK) {
                        sBackendTaskStarted = false;
                        sServerPort = 0;
                    }
                }
                showError("启动失败：" + t + "\n" + readErrorLog(base));
            }
        }, "pomelo-start").start();
    }

    private int pickFreePort() throws IOException {
        try (ServerSocket socket = new ServerSocket(0, 1, InetAddress.getByName(HOST))) {
            socket.setReuseAddress(true);
            return socket.getLocalPort();
        }
    }

    private void showLoading(final String text) {
        runOnUiThread(() -> {
            if (isFinishing() || isDestroyed() || loadingView == null) return;
            loadingView.setVisibility(View.VISIBLE);
            loadingView.setText(text);
        });
    }

    private void showError(final String text) {
        Log.e(TAG, text);
        runOnUiThread(() -> {
            startFailed = true;
            if (isFinishing() || isDestroyed() || loadingView == null) return;
            loadingView.setVisibility(View.VISIBLE);
            loadingView.setText(text + "\n\n点按屏幕可重试；仍失败可查看日志：adb logcat -s PomeloAPK python.stdout python.stderr");
            Toast.makeText(getApplicationContext(), "Pomelo文创启动失败", Toast.LENGTH_LONG).show();
        });
    }

    private boolean waitForServer(int port, long timeoutMs) {
        long deadline = System.currentTimeMillis() + timeoutMs;
        String health = "http://" + HOST + ":" + port + "/api/health";
        while (System.currentTimeMillis() < deadline) {
            HttpURLConnection conn = null;
            try {
                URL u = new URL(health);
                conn = (HttpURLConnection) u.openConnection();
                conn.setConnectTimeout(1000);
                conn.setReadTimeout(1500);
                conn.setRequestMethod("GET");
                int code = conn.getResponseCode();
                if (code == 200) {
                    try (InputStream in = conn.getInputStream()) {
                        ByteArrayOutputStream bos = new ByteArrayOutputStream();
                        byte[] buf = new byte[512];
                        int n;
                        while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
                        String body = bos.toString("UTF-8");
                        if (body.contains("\"status\"") && body.contains("\"ok\"")) {
                            Log.i(TAG, "server is ready, http=" + code);
                            return true;
                        }
                    }
                }
            } catch (Exception e) {
                // 后端仍在启动
            } finally {
                if (conn != null) conn.disconnect();
            }
            try {
                Thread.sleep(500);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return false;
            }
        }
        return false;
    }

    private String bundleVersion() {
        try {
            android.content.pm.PackageInfo info = getPackageManager().getPackageInfo(getPackageName(), 0);
            return info.versionCode + "-" + info.lastUpdateTime;
        } catch (Exception e) {
            return "1";
        }
    }

    private void prepareBundle(File base) throws IOException {
        if (!base.exists() && !base.mkdirs()) {
            throw new IOException("无法创建目录：" + base);
        }

        String version = bundleVersion();
        File marker = new File(base, ".bundle_version");
        String oldVersion = readText(marker).trim();
        File backendDir = new File(base, "backend");
        File projectsDir = new File(base, "projects");
        File runServer = new File(base, "run_server.py");
        File mainPy = new File(backendDir, "main.py");

        boolean needBackend = !mainPy.isFile() || !version.equals(oldVersion);
        boolean needProjects = !projectsDir.isDirectory();
        boolean needRun = !runServer.isFile();

        if (needBackend) {
            Log.i(TAG, "extracting bundled backend (version=" + version + ")");
            File staging = new File(base, "backend.staging");
            deleteTree(staging);
            copyAssetDir("pomelo/backend", staging);

            // 保留用户在手机上已经配置过的 API Key 和模型角色，升级/重建后端文件时不覆盖。
            for (String name : PRESERVED_BACKEND_FILES) {
                File oldFile = new File(backendDir, name);
                if (oldFile.isFile()) {
                    writeBytes(new File(staging, name), readBytes(oldFile));
                    Log.i(TAG, "preserved " + name);
                }
            }

            File backup = new File(base, "backend.old");
            deleteTree(backup);
            if (backendDir.exists() && !backendDir.renameTo(backup)) {
                deleteTree(staging);
                throw new IOException("无法暂存旧后端目录");
            }
            if (!staging.renameTo(backendDir)) {
                if (backup.exists()) backup.renameTo(backendDir);
                deleteTree(staging);
                throw new IOException("无法替换后端目录");
            }
            deleteTree(backup);
        }
        if (needRun || needBackend) {
            copyAssetFile("pomelo/run_server.py", runServer);
        }
        if (needProjects) {
            Log.i(TAG, "extracting bundled projects");
            File staging = new File(base, "projects.staging");
            deleteTree(staging);
            copyAssetDir("pomelo/projects", staging);
            deleteTree(projectsDir);
            if (!staging.renameTo(projectsDir)) {
                deleteTree(staging);
                throw new IOException("无法替换书库目录");
            }
        }
        writeText(marker, version);
        Log.i(TAG, "bundle ready: " + base.getAbsolutePath() + " (version=" + version + ")");
    }

    private byte[] readBytes(File f) throws IOException {
        try (InputStream in = new FileInputStream(f)) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
            return bos.toByteArray();
        }
    }

    private void writeBytes(File f, byte[] data) throws IOException {
        File parent = f.getParentFile();
        if (parent != null && !parent.exists()) parent.mkdirs();
        try (OutputStream out = new FileOutputStream(f)) {
            out.write(data);
        }
    }

    private String readText(File f) {
        if (!f.isFile()) return "";
        try {
            return new String(readBytes(f), StandardCharsets.UTF_8);
        } catch (Exception e) {
            return "";
        }
    }

    private void writeText(File f, String text) throws IOException {
        if (text == null) return;
        writeBytes(f, text.getBytes(StandardCharsets.UTF_8));
    }

    private String readErrorLog(File base) {
        File log = new File(base, "server_error.log");
        String text = readText(log);
        if (text.length() > 4000) {
            text = text.substring(text.length() - 4000);
        }
        if (text.isEmpty()) return "未生成 server_error.log，请查看 logcat：adb logcat -s PomeloAPK python.stdout python.stderr";
        return text;
    }

    private void copyAssetDir(String assetPath, File dest) throws IOException {
        String[] children = getAssets().list(assetPath);
        if (children == null || children.length == 0) {
            try {
                copyAssetFile(assetPath, dest);
                return;
            } catch (IOException e) {
                if (!dest.exists() && !dest.mkdirs()) {
                    throw new IOException("无法创建目录：" + dest, e);
                }
                return;
            }
        }
        if (!dest.exists() && !dest.mkdirs()) {
            throw new IOException("无法创建目录：" + dest);
        }
        for (String child : children) {
            copyAssetDir(assetPath + "/" + child, new File(dest, child));
        }
    }

    private void copyAssetFile(String assetPath, File dest) throws IOException {
        File parent = dest.getParentFile();
        if (parent != null && !parent.exists() && !parent.mkdirs()) {
            throw new IOException("无法创建目录：" + parent);
        }
        try (InputStream in = getAssets().open(assetPath);
             OutputStream out = new FileOutputStream(dest)) {
            byte[] buf = new byte[16384];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        }
    }

    private void deleteTree(File f) {
        if (f == null || !f.exists()) return;
        if (f.isDirectory()) {
            File[] children = f.listFiles();
            if (children != null) {
                for (File c : children) deleteTree(c);
            }
        }
        if (!f.delete()) {
            Log.w(TAG, "delete failed: " + f);
        }
    }

    private void downloadFile(final String url, final String contentDisposition, final String mimeType) {
        if (url == null || url.startsWith("blob:")) {
            Toast.makeText(this, "暂不支持该下载链接", Toast.LENGTH_SHORT).show();
            return;
        }
        // 只允许下载本机后端（127.0.0.1:当前端口）生成的文件，拒绝页面把下载重定向到外部主机
        Uri parsed = Uri.parse(url);
        if (!"http".equals(parsed.getScheme()) || !HOST.equals(parsed.getHost())
                || (sServerPort > 0 && parsed.getPort() != sServerPort)) {
            Toast.makeText(this, "只允许下载本机生成的文件", Toast.LENGTH_SHORT).show();
            return;
        }
        final String fileName = guessFileName(url, contentDisposition);
        Toast.makeText(this, "开始下载：" + fileName, Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(url).openConnection();
                conn.setConnectTimeout(10000);
                conn.setReadTimeout(30000);
                conn.setInstanceFollowRedirects(true);
                conn.setRequestProperty("User-Agent", webView != null
                        ? webView.getSettings().getUserAgentString() : "PomeloAPK");
                int code = conn.getResponseCode();
                if (code < 200 || code >= 300) {
                    throw new IOException("HTTP " + code);
                }
                String mime = conn.getContentType();
                if (mime == null || mime.isEmpty()) mime = mimeType;
                if (mime == null || mime.isEmpty()) mime = "application/octet-stream";
                String savedTo;
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    ContentValues values = new ContentValues();
                    values.put(MediaStore.Downloads.DISPLAY_NAME, fileName);
                    values.put(MediaStore.Downloads.MIME_TYPE, mime);
                    values.put(MediaStore.Downloads.IS_PENDING, 1);
                    Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values);
                    if (uri == null) throw new IOException("MediaStore insert failed");
                    try (InputStream in = conn.getInputStream();
                         OutputStream out = getContentResolver().openOutputStream(uri)) {
                        if (out == null) throw new IOException("openOutputStream failed");
                        copyStream(in, out);
                    }
                    values.clear();
                    values.put(MediaStore.Downloads.IS_PENDING, 0);
                    getContentResolver().update(uri, values, null, null);
                    savedTo = "系统「下载」目录";
                } else {
                    File dir = getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS);
                    if (dir == null) dir = getFilesDir();
                    if (!dir.exists()) dir.mkdirs();
                    File outFile = new File(dir, fileName);
                    try (InputStream in = conn.getInputStream();
                         OutputStream out = new FileOutputStream(outFile)) {
                        copyStream(in, out);
                    }
                    savedTo = outFile.getAbsolutePath();
                }
                final String msg = "已下载：" + fileName + "\n保存位置：" + savedTo;
                runOnUiThread(() -> {
                    if (!isFinishing() && !isDestroyed()) {
                        Toast.makeText(getApplicationContext(), msg, Toast.LENGTH_LONG).show();
                    }
                });
            } catch (Exception e) {
                Log.e(TAG, "download failed", e);
                runOnUiThread(() -> {
                    if (!isFinishing() && !isDestroyed()) {
                        Toast.makeText(getApplicationContext(), "下载失败：" + e.getMessage(), Toast.LENGTH_LONG).show();
                    }
                });
            } finally {
                if (conn != null) conn.disconnect();
            }
        }, "pomelo-download").start();
    }

    private void copyStream(InputStream in, OutputStream out) throws IOException {
        byte[] buf = new byte[16384];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
    }

    private String guessFileName(String url, String contentDisposition) {
        String name = null;
        if (contentDisposition != null) {
            Matcher m = Pattern.compile("filename\\*\\s*=\\s*UTF-8''([^;]+)", Pattern.CASE_INSENSITIVE)
                    .matcher(contentDisposition);
            if (m.find()) {
                try {
                    name = URLDecoder.decode(m.group(1).trim(), "UTF-8");
                } catch (Exception ignored) {
                }
            }
            if (name == null || name.isEmpty()) {
                m = Pattern.compile("filename\\s*=\\s*\"?([^\";]+)\"?", Pattern.CASE_INSENSITIVE)
                        .matcher(contentDisposition);
                if (m.find()) {
                    try {
                        name = URLDecoder.decode(m.group(1).trim(), "UTF-8");
                    } catch (Exception ignored) {
                        name = m.group(1).trim();
                    }
                }
            }
        }
        if (name == null || name.isEmpty()) {
            String last = Uri.parse(url).getLastPathSegment();
            if (last != null && !last.isEmpty()) name = last;
        }
        if (name == null || name.isEmpty()) name = "pomelo_download_" + System.currentTimeMillis();
        name = name.replace('/', '_').replace('\\', '_').replace(':', '_');
        return name;
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (isFinishing()) {
            try {
                PomeloService.stop(this);
            } catch (Throwable ignored) {
            }
        }
        if (webView != null) {
            webView.destroy();
            webView = null;
        }
        super.onDestroy();
    }
}
