// 第 6 章：前端增量模块 —— 插件中心
// 遵循“增量治理”：新页面的渲染与交互独立放在本文件，通过 window.PomeloExt.pageHooks 挂载，
// 不再往 app.js 里堆逻辑；只复用 app.js 暴露的 api / esc / toast。
(function () {
  window.PomeloExt = window.PomeloExt || { pageHooks: {} };
  window.PomeloExt.pageHooks = window.PomeloExt.pageHooks || {};

  let _pluginsSeq = 0;
  let _pluginResultsSeq = 0;

  function _pluginStatusHtml(p) {
    if (p.valid === false) return '<span class="plugin-pill plugin-pill-err">配置有误</span>';
    if (p.enabled) return '<span class="plugin-pill plugin-pill-on">已启用</span>';
    return '<span class="plugin-pill">未启用</span>';
  }

  function _pluginHooksHtml(p) {
    return (p.hooks || []).map(function (h) { return '<code>' + esc(h) + '</code>'; }).join(' ');
  }

  function renderPlugins(data) {
    const box = document.getElementById('pluginListBox');
    const dirHint = document.getElementById('pluginDirHint');
    if (!box) return;
    const list = (data && data.plugins) || [];
    if (dirHint) {
      dirHint.innerHTML = '插件目录：<code>' + esc((data && data.dir) || 'plugins') + '</code>' +
        ' · 可用钩子：' + ((data && data.hooks) || []).map(function (h) { return '<code>' + esc(h) + '</code>'; }).join(' ');
    }
    if (!list.length) {
      box.innerHTML = '<div class="hint">还没有插件。可以点上方「安装示例插件」体验，或把自己的插件文件夹放进上面的插件目录后点「刷新」。</div>';
      return;
    }
    box.innerHTML = list.map(function (p) {
      const id = String(p.id || '');
      const valid = p.valid !== false;
      let actions = '';
      if (valid) {
        actions = '<button class="btn btn-ghost" onclick="togglePlugin(\'' + esc(id) + '\', ' + (p.enabled ? 'false' : 'true') + ', this)">' +
          (p.enabled ? '停用' : '启用') + '</button>';
      }
      const desc = p.description ? '<div class="plugin-desc">' + esc(p.description) + '</div>' : '';
      const err = p.error ? '<div class="plugin-meta" style="color:#ff8b8b">配置错误：' + esc(p.error) + '</div>' : '';
      const lastErr = p.last_error ? '<div class="plugin-meta" style="color:#ff8b8b">上次运行失败：' + esc(p.last_error) + '（已隔离，不影响写作）</div>' : '';
      const runInfo = p.last_run ? ('最近运行：' + esc(p.last_run) + ' · 累计 ' + Number(p.runs || 0) + ' 次') : '尚未运行';
      return '<div class="plugin-item" data-plugin-id="' + esc(id) + '">' +
        '<div class="plugin-head"><span class="plugin-name">' + esc(p.name || id) + '</span>' +
        (p.version ? '<span class="plugin-ver">v' + esc(p.version) + '</span>' : '') +
        _pluginStatusHtml(p) + '</div>' +
        desc + err + lastErr +
        '<div class="plugin-meta">钩子：' + (_pluginHooksHtml(p) || '—') +
        (p.author ? ' · 作者：' + esc(p.author) : '') +
        (p.permissions && p.permissions.length ? ' · 声明权限：' + esc(p.permissions.join('、')) : '') + '</div>' +
        '<div class="plugin-meta">' + runInfo + '</div>' +
        (actions ? '<div class="plugin-row-actions">' + actions + '</div>' : '') +
        '</div>';
    }).join('');
  }

  async function loadPlugins(showToast) {
    const box = document.getElementById('pluginListBox');
    const seq = ++_pluginsSeq;
    if (box) box.textContent = '加载中…';
    try {
      const data = await api('/api/plugins');
      if (seq !== _pluginsSeq) return;
      renderPlugins(data);
      if (showToast === true && typeof toast === 'function') toast('插件列表已刷新');
    } catch (e) {
      if (seq !== _pluginsSeq) return;
      if (box) box.innerHTML = '<div class="hint">加载插件列表失败：' + esc(e.message || e) + '</div>';
    }
  }

  async function installSamplePlugin(btn) {
    if (btn) btn.disabled = true;
    try {
      const r = await api('/api/plugins/install-example', { method: 'POST' });
      if (typeof toast === 'function') toast((r && r.created) ? '示例插件已安装，点「启用」后生效' : '示例插件已存在');
      await loadPlugins();
    } catch (e) {
      if (typeof toast === 'function') toast('安装示例失败：' + (e.message || e), 'err');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function reloadPlugins(btn) {
    if (btn) btn.disabled = true;
    try {
      await api('/api/plugins/reload', { method: 'POST' });
      if (typeof toast === 'function') toast('插件代码已重载');
      await loadPlugins();
    } catch (e) {
      if (typeof toast === 'function') toast('重载失败：' + (e.message || e), 'err');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function togglePlugin(pluginId, enabled, btn) {
    if (btn) btn.disabled = true;
    try {
      await api('/api/plugins/' + encodeURIComponent(pluginId) + '/' + (enabled ? 'enable' : 'disable'), { method: 'POST' });
      if (typeof toast === 'function') toast(enabled ? '插件已启用，下一章落库后生效' : '插件已停用');
      await loadPlugins();
    } catch (e) {
      if (typeof toast === 'function') toast((enabled ? '启用' : '停用') + '失败：' + (e.message || e), 'err');
      if (btn) btn.disabled = false;
    }
  }

  function _renderPluginResults(data) {
    const box = document.getElementById('pluginResultsBox');
    if (!box) return;
    const items = (data && data.items) || [];
    if (!items.length) {
      box.innerHTML = '<div class="hint">当前项目还没有插件结果。启用插件后，写完下一章（或重写本章）就会出现在这里。</div>';
      return;
    }
    box.innerHTML = items.map(function (r) {
      const where = r.hook === 'book.completed' || Number(r.chapter) === 0 ? '全书' : ('第 ' + Number(r.chapter) + ' 章');
      let metrics = '';
      const m = r.metrics || {};
      const keys = Object.keys(m);
      if (keys.length) {
        metrics = '<div class="plugin-metrics">' + keys.map(function (k) {
          const v = m[k];
          return '<span class="plugin-metric">' + esc(k) + '：' + esc(v === null || v === undefined ? '—' : v) + '</span>';
        }).join('') + '</div>';
      }
      let bullets = '';
      if (r.items && r.items.length) {
        bullets = '<div class="plugin-meta">' + r.items.map(function (t) { return '· ' + esc(t); }).join('<br>') + '</div>';
      }
      let raw = '';
      try { raw = JSON.stringify(r.data === undefined ? null : r.data, null, 2).slice(0, 6000); } catch (e) { raw = String(r.data); }
      return '<div class="plugin-result">' +
        '<div class="plugin-result-head"><b>' + esc(r.plugin_name || r.plugin_id) + '</b>' +
        '<span class="plugin-ver">' + esc(r.title || '') + '</span>' +
        '<span class="plugin-ver">' + esc(where) + '</span>' +
        '<span class="plugin-ver">' + esc(r.generated_at || '') + '</span></div>' +
        (r.summary ? '<div class="plugin-result-summary">' + esc(r.summary) + '</div>' : '') +
        metrics + bullets +
        '<details class="plugin-details"><summary>查看原始 JSON</summary><pre class="plugin-raw">' +
        esc(raw) + '</pre></details></div>';
    }).join('');
  }

  async function loadPluginResults() {
    const box = document.getElementById('pluginResultsBox');
    const seq = ++_pluginResultsSeq;
    if (!box) return;
    const proj = (typeof currentProject !== 'undefined' && currentProject) ? currentProject : '';
    if (!proj) {
      box.innerHTML = '<div class="hint">还没有选择项目：先从书架打开一本书，再回到插件页查看它的插件结果。</div>';
      return;
    }
    box.textContent = '加载中…';
    try {
      const data = await api('/api/projects/' + encodeURIComponent(proj) + '/plugin-results?limit=20');
      if (seq !== _pluginResultsSeq) return;
      _renderPluginResults(data);
    } catch (e) {
      if (seq !== _pluginResultsSeq) return;
      box.innerHTML = '<div class="hint">读取插件结果失败：' + esc(e.message || e) + '</div>';
    }
  }

  async function loadPluginsPage() {
    await Promise.all([loadPlugins(), loadPluginResults()]);
  }

  // 暴露给 HTML 内联事件（挂在 window 上，避免全局函数名冲突）
  window.loadPlugins = loadPlugins;
  window.installSamplePlugin = installSamplePlugin;
  window.reloadPlugins = reloadPlugins;
  window.togglePlugin = togglePlugin;
  window.loadPluginResults = loadPluginResults;
  window.loadPluginsPage = loadPluginsPage;

  window.PomeloExt.pageHooks.plugins = [loadPluginsPage];
})();
