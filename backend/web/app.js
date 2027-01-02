
// ===== 文风选择 =====
function onStyleChange() {
  const select = document.getElementById('sStyleSelect');
  const input = document.getElementById('sStyle');
  if (select.value === '自定义') {
    input.style.display = 'block';
    input.value = '';
    input.focus();
  } else {
    input.style.display = 'none';
    input.value = select.value;
  }

  // ===== 自动匹配：根据文风自动填充"必须包含"和"禁止出现" =====
  const mustIncludeInput = document.getElementById('sMustInclude');
  const forbiddenWordsInput = document.getElementById('sForbiddenWords');
  
  // 只有当用户没填过的时候才自动填充（避免覆盖用户自己填的内容）
  if (!mustIncludeInput.value && !forbiddenWordsInput.value) {
    const style = select.value;
    let mustInclude = '';
    let forbidden = '';

    switch (style) {
      case '番茄爽文':
        mustInclude = '打脸,升级,装逼,爽点';
        forbidden = '虐主,压抑,慢热,日常';
        break;
      case '起点文':
        mustInclude = '伏笔,人物成长,世界观';
        forbidden = '无脑,爽文套路';
        break;
      case '轻松搞笑':
        mustInclude = '吐槽,搞笑,轻松';
        forbidden = '虐心,沉重,悲伤';
        break;
      case '悬疑惊悚':
        mustInclude = '悬念,反转,紧张';
        forbidden = '轻松,搞笑,日常';
        break;
      case '热血战斗':
        mustInclude = '战斗,热血,升级';
        forbidden = '日常,言情';
        break;
      case '古风古典':
        mustInclude = '文言文,诗词,古典';
        forbidden = '现代,手机,电脑,汽车';
        break;
      case '现代都市':
        mustInclude = '职场,都市,现实';
        forbidden = '魔法,修仙,玄幻';
        break;
      case '冷峻简洁':
        mustInclude = '短句,动作,对话';
        forbidden = '心理描写,气氛描写,形容词';
        break;
    }

    if (mustInclude) mustIncludeInput.value = mustInclude;
    if (forbidden) forbiddenWordsInput.value = forbidden;
  }
}

// ===== 自定义弹窗 =====
let _modalResolve = null;
function _openModal({ title, body, input = false, placeholder = '', defaultValue = '', okText = '确定', cancelText = '取消' }) {
  return new Promise((resolve) => {
    _modalResolve = resolve;
    document.getElementById('modalTitle').textContent = title;
    document.getElementById('modalBody').textContent = body || '';
    const inp = document.getElementById('modalInput');
    if (input) {
      inp.style.display = 'block';
      inp.placeholder = placeholder;
      inp.value = defaultValue;
      setTimeout(() => inp.focus(), 50);
    } else {
      inp.style.display = 'none';
    }
    document.getElementById('modalOk').textContent = okText;
    document.getElementById('modalCancel').textContent = cancelText;
    document.getElementById('modalCancel').style.display = cancelText ? 'block' : 'none';
    document.getElementById('modalOverlay').style.display = 'flex';
  });
}
function modalOk() {
  const inp = document.getElementById('modalInput');
  const val = inp.style.display === 'none' ? true : inp.value;
  document.getElementById('modalOverlay').style.display = 'none';
  if (_modalResolve) { _modalResolve(val); _modalResolve = null; }
}
function modalCancel() {
  document.getElementById('modalOverlay').style.display = 'none';
  if (_modalResolve) { _modalResolve(false); _modalResolve = null; }
}
function myAlert(msg, title = '提示') {
  return _openModal({ title, body: msg, cancelText: '' });
}
function myConfirm(msg, title = '确认') {
  return _openModal({ title, body: msg });
}
function myPrompt(msg, title = '输入', placeholder = '', defaultValue = '') {
  return _openModal({ title, body: msg, input: true, placeholder, defaultValue });
}

let currentProject = localStorage.getItem('current_project') || '';

// 简单Markdown渲染
function renderMarkdown(text) {
  if (!text) return '';
  let html = text;
  // 转义HTML
  html = html.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  // 表格 - 更健壮的处理
  const lines = html.split('\n');
  let inTable = false;
  let result = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\|.+\|$/.test(line.trim())) {
      const cells = line.trim().split('|').filter((c, idx) => idx > 0 && idx < line.trim().split('|').length - 1);
      if (!inTable) {
        result.push('<table><thead><tr>');
        result.push(cells.map(c => '<th>' + c.trim() + '</th>').join(''));
        result.push('</tr></thead><tbody>');
        inTable = true;
      } else if (line.includes('---')) {
        // 分隔线，跳过
        continue;
      } else {
        result.push('<tr>' + cells.map(c => '<td>' + c.trim() + '</td>').join('') + '</tr>');
      }
    } else {
      if (inTable) {
        result.push('</tbody></table>');
        inTable = false;
      }
      result.push(line);
    }
  }
  if (inTable) result.push('</tbody></table>');
  html = result.join('\n');
  // 代码块
  html = html.replace(/```(\w*)\n([\s\S]*?)```/g, '<pre><code>$2</code></pre>');
  // 行内代码
  html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
  // 加粗
  html = html.replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>');
  // 斜体
  html = html.replace(/\*([^*]+)\*/g, '<i>$1</i>');
  // 标题
  html = html.replace(/^### (.+)$/gm, '<h3>$1</h3>');
  html = html.replace(/^## (.+)$/gm, '<h2>$1</h2>');
  html = html.replace(/^# (.+)$/gm, '<h1>$1</h1>');
  // 列表
  html = html.replace(/^- (.+)$/gm, '<li>$1</li>');
  html = html.replace(/(<li>.*<\/li>)/s, '<ul>$1</ul>');
  // 引用
  html = html.replace(/^&gt; (.+)$/gm, '<blockquote>$1</blockquote>');
  // 链接（只允许 http/https 等安全协议，避免 javascript: 伪协议）
  html = html.replace(/\[([^\]]+)\]\(([^)]+)\)/g, (m, t, u) => {
    const url = String(u).trim();
    const safeUrl = /^(https?:\/\/|mailto:|\/|#)/i.test(url) ? url : '#';
    // URL 已随正文转义 & < >，这里再转义引号，防止通过链接地址注入属性/脚本
    const href = safeUrl.replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    return '<a href="' + href + '" target="_blank" rel="noopener noreferrer">' + t + '</a>';
  });
  // 换行
  html = html.replace(/\n/g, '<br>');
  // 修复表格换行
  html = html.replace(/<\/tr><br>/g, '</tr>');
  html = html.replace(/<\/thead><br>/g, '</thead>');
  html = html.replace(/<\/tbody><br>/g, '</tbody>');
  return html;
}

// 统一转义：任何要拼进 innerHTML 的文本都先过这里
function esc(s) {
  return String(s === undefined || s === null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// 统一请求封装：非 2xx 会抛错，调用方统一 toast 提示
let _projectGoneHandled = false;
function stopProjectPolling() {
  if (window._feedbackInterval) { clearInterval(window._feedbackInterval); window._feedbackInterval = null; }
  if (window._es) { try { window._es.close(); } catch (e) {} window._es = null; }
}
// 旧页面/手机端可能还停在已被删除的书上：不要继续轮询，也不要反复弹框，
// 统一清掉当前项目并回书架（只提示一次）。
async function handleProjectGone(msg) {
  if (_projectGoneHandled) return;
  _projectGoneHandled = true;
  stopProjectPolling();
  currentProject = '';
  localStorage.removeItem('current_project');
  try {
    if (document.getElementById('page-projects')) showPage('projects');
    await loadProjects();
  } catch (e) {}
  toast(msg || '这本书已被删除，已返回书架', 'warn');
  setTimeout(() => { _projectGoneHandled = false; }, 800);
}
function _isCurrentProjectPath(path) {
  try {
    const decoded = decodeURIComponent(String(path || ''));
    const escName = String(currentProject).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return new RegExp('^/api/(?:projects|get_feedback|clear_feedback|get_modify_log)/' + escName + '(?:/|\\?|$)').test(decoded);
  } catch (e) { return false; }
}
async function api(path, options = {}) {
  const opts = Object.assign({}, options);
  opts.headers = Object.assign({ 'Content-Type': 'application/json' }, options.headers || {});
  const res = await fetch(path, opts);
  let data = null;
  try { data = await res.json(); } catch (e) { data = null; }
  if (!res.ok) {
    let msg = (data && (data.error || data.detail)) || ('请求失败（' + res.status + '）');
    if (typeof msg !== 'string') msg = JSON.stringify(msg);
    const err = new Error(msg);
    err.status = res.status;
    if ((res.status === 404 || res.status === 410) && currentProject && _isCurrentProjectPath(path) && /不存在|删除/.test(msg)) {
      err.projectGone = true;
      handleProjectGone('这本书已被删除，已返回书架');
    }
    throw err;
  }
  return data;
}

// 提示条：多条同时出现时上下堆叠，不会互相盖住
function toast(msg, type) {
  if (!msg) return;
  let box = document.getElementById('toastBox');
  if (!box) {
    box = document.createElement('div');
    box.id = 'toastBox';
    box.className = 'toast-box';
    document.body.appendChild(box);
  }
  const t = document.createElement('div');
  const kind = (type === 'err' || type === 'error') ? ' toast-err' : (type === 'warn' ? ' toast-warn' : '');
  t.className = 'toast' + kind;
  t.textContent = msg;
  box.appendChild(t);
  setTimeout(() => t.classList.add('out'), 2200);
  setTimeout(() => t.remove(), 2600);
}

// ===== 通用对话框：统一替代 alert / confirm / prompt =====
let _dlgSeq = 0;
function _uiDialog(opts) {
  const o = Object.assign({
    title: '', message: '', input: false, defaultValue: '', placeholder: '',
    multiline: false, okText: '确定', cancelText: '取消', danger: false, cancelable: true
  }, opts || {});
  return new Promise(resolve => {
    const prevFocus = document.activeElement;
    const mask = document.createElement('div');
    mask.className = 'dlg-mask';
    const iid = 'dlgIn' + (++_dlgSeq);
    mask.innerHTML = `
      <div class="dlg" role="dialog" aria-modal="true">
        ${o.title ? '<div class="dlg-title"></div>' : ''}
        ${o.message ? '<div class="dlg-msg"></div>' : ''}
        ${o.input ? (o.multiline
          ? `<textarea class="dlg-input" id="${iid}"></textarea>`
          : `<input class="dlg-input" id="${iid}" type="text">`) : ''}
        <div class="dlg-actions">
          ${o.cancelable ? `<button class="dlg-btn" data-cancel></button>` : ''}
          <button class="dlg-btn ${o.danger ? 'danger' : 'primary'}" data-ok></button>
        </div>
      </div>`;
    if (o.title) mask.querySelector('.dlg-title').textContent = o.title;
    if (o.message) mask.querySelector('.dlg-msg').textContent = o.message;
    const okBtn = mask.querySelector('[data-ok]');
    okBtn.textContent = o.okText;
    const cancelBtn = mask.querySelector('[data-cancel]');
    if (cancelBtn) cancelBtn.textContent = o.cancelText;
    document.body.appendChild(mask);
    const inp = mask.querySelector('.dlg-input');
    if (inp) {
      inp.value = o.defaultValue || '';
      if (o.placeholder) inp.placeholder = o.placeholder;
    }
    const close = (ok) => {
      document.removeEventListener('keydown', onKey, true);
      mask.classList.add('out');
      setTimeout(() => mask.remove(), 120);
      try { prevFocus && prevFocus.focus && prevFocus.focus(); } catch (e) {}
      resolve({ ok, value: inp ? inp.value : null });
    };
    const onKey = (e) => {
      if (e.key === 'Escape' && o.cancelable) { e.preventDefault(); e.stopPropagation(); close(false); }
      else if (e.key === 'Enter' && (!inp || !o.multiline)) { e.preventDefault(); e.stopPropagation(); close(true); }
    };
    document.addEventListener('keydown', onKey, true);
    okBtn.onclick = () => close(true);
    if (cancelBtn) cancelBtn.onclick = () => close(false);
    mask.addEventListener('mousedown', (e) => { if (e.target === mask && o.cancelable) close(false); });
    setTimeout(() => {
      if (inp) {
        inp.focus();
        if (!o.multiline) inp.select();
      } else if (!(window.matchMedia && window.matchMedia('(hover: none)').matches)) {
        okBtn.focus();
      }
    }, 30);
  });
}

async function uiAlert(message, title, opt) {
  await _uiDialog(Object.assign({ title: title || '提示', message: message, okText: '知道了', cancelable: false }, opt || {}));
}

async function uiConfirm(message, opt) {
  const r = await _uiDialog(Object.assign({ title: '确认', message: message, okText: '确定', cancelText: '取消' }, opt || {}));
  return r.ok;
}

async function uiPrompt(message, defaultValue, opt) {
  const r = await _uiDialog(Object.assign({ title: '请输入', message: message, input: true, defaultValue: defaultValue || '' }, opt || {}));
  return r.ok ? (r.value || '') : null;
}

// ===== 自定义下拉框：把所有原生 select 换成自家的 =====
function _csRender(sel) {
  const wrap = sel._csWrap;
  if (!wrap) return;
  const label = wrap.querySelector('.cs-label');
  const menu = wrap.querySelector('.cs-menu');
  const cur = sel.options[sel.selectedIndex];
  label.textContent = cur ? cur.text : (sel.dataset.placeholder || '请选择');
  label.classList.toggle('cs-empty', !cur || cur.value === '');
  menu.innerHTML = '';
  if (!sel.options.length) {
    const e = document.createElement('div');
    e.className = 'cs-none';
    e.textContent = '暂无选项';
    menu.appendChild(e);
    return;
  }
  Array.from(sel.options).forEach((opt, i) => {
    const it = document.createElement('button');
    it.type = 'button';
    it.className = 'cs-item' + (i === sel.selectedIndex ? ' on' : '');
    it.textContent = opt.text;
    it.onclick = (e) => {
      e.stopPropagation();
      if (sel.selectedIndex !== i) {
        sel.selectedIndex = i;
        sel.dispatchEvent(new Event('change', { bubbles: true }));
        _csRender(sel);
      }
      wrap.classList.remove('open');
    };
    menu.appendChild(it);
  });
}

function closeAllCustomSelects() {
  document.querySelectorAll('.cs-wrap.open').forEach(w => w.classList.remove('open'));
}

function customSelect(selectElOrId) {
  const sel = typeof selectElOrId === 'string' ? document.getElementById(selectElOrId) : selectElOrId;
  if (!sel || sel.tagName !== 'SELECT' || sel.dataset.cs) return;
  if (sel.multiple || sel.size > 1) return;
  sel.dataset.cs = '1';
  sel.style.display = 'none';
  const wrap = document.createElement('div');
  wrap.className = 'cs-wrap';
  wrap.innerHTML = '<button type="button" class="cs-trigger"><span class="cs-label"></span><span class="cs-arrow">▾</span></button><div class="cs-menu"></div>';
  sel.parentNode.insertBefore(wrap, sel);
  wrap.appendChild(sel);
  sel._csWrap = wrap;
  wrap.querySelector('.cs-trigger').onclick = (e) => {
    e.stopPropagation();
    const open = wrap.classList.contains('open');
    closeAllCustomSelects();
    if (!open) {
      _csRender(sel);
      wrap.classList.add('open');
      wrap._csOpenedAt = Date.now();
    }
  };
  wrap.querySelector('.cs-trigger').onkeydown = (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); wrap.querySelector('.cs-trigger').click(); }
    if (e.key === 'Escape') wrap.classList.remove('open');
  };
  // 选项被动态改（章节列表、模型列表）时自动刷新
  new MutationObserver(() => _csRender(sel)).observe(sel, { childList: true, subtree: true, characterData: true });
  _csRender(sel);
}

function initCustomSelect(sel) { customSelect(sel); }

// 代码里直接改 select.value / selectedIndex 时，让自定义框的显示跟着变
(function hookSelectSetters() {
  try {
    ['value', 'selectedIndex'].forEach(prop => {
      const d = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, prop);
      if (!d || !d.set) return;
      Object.defineProperty(HTMLSelectElement.prototype, prop, {
        configurable: true,
        enumerable: d.enumerable,
        get() { return d.get.call(this); },
        set(v) {
          d.set.call(this, v);
          if (this._csWrap) requestAnimationFrame(() => _csRender(this));
        }
      });
    });
  } catch (e) { /* 老浏览器就算了 */ }
})();

// 自动接管：页面里已有的 + 之后动态插进来的 select 全部换掉
function autoCustomSelects(root) {
  (root || document).querySelectorAll('select:not([data-cs])').forEach(s => customSelect(s));
}

function toggleSidebar() {
  document.querySelector('.sidebar').classList.toggle('open');
  document.getElementById('overlay').classList.toggle('show');
}

let _pageHistReady = false;
function showPage(name, opts) {
  const target = document.getElementById('page-' + name);
  if (!target) { console.warn('未知页面：' + name); return; }
  // 记录页面历史：Android 返回键/浏览器返回可以回到上一页，而不是直接退出 App
  if (window.history && history.pushState) {
    try {
      if (!(opts && opts.fromHistory)) {
        const st = {page: name};
        if (!_pageHistReady) { history.replaceState(st, '', '#' + name); _pageHistReady = true; }
        else if (!history.state || history.state.page !== name) history.pushState(st, '', '#' + name);
      }
    } catch (e) {}
  }
  document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
  target.classList.add('active');
  // 切页回到顶部：避免从「我的」底部点进子页时沿用上一页滚动位置，露出大片空白
  const _pageScroller = document.querySelector('.content');
  if (_pageScroller) _pageScroller.scrollTop = 0;
  if (typeof window.scrollTo === 'function') window.scrollTo(0, 0);
  autoCustomSelects(target);
  closeAllCustomSelects();
  
  // 切换页面时重新加载数据
  if (name === 'overview') loadOverview();
  if (name === 'optimize') { loadFeedback(); loadChapterList(); loadModifyLog(); }
  if (name === 'console') { loadConsole(); loadLlmStatus(); }
  if (name === 'read') loadRead();
  if (name === 'settings') { loadBible(); loadSweep(); loadLedger(); loadModelRoles(); loadVoice(); loadToggles(); loadStyle(); loadLibStatus(); const sc = document.getElementById('styleCh'); if (sc && !sc.value) sc.value = localStorage.getItem('read_pos_' + (currentReadBook || currentProject)) || ''; }
  if (name === 'characters') loadCharacters();
  if (name === 'foreshadows') loadForeshadows();
  if (name === 'setup') loadSettings();
  if (name === 'chat') loadChatHistory();
  if (name === 'me') loadMe();
  if (name === 'me-storage') loadMeStorage();
  if (name === 'me-read') applyReadSettings();
  // 前端增量扩展点：新模块（如 plugins.js）通过 window.PomeloExt.pageHooks[name] 挂载，
  // 不需要把新功能的逻辑继续堆进 app.js；单个扩展异常不影响页面切换。
  try {
    const _extHooks = (window.PomeloExt && window.PomeloExt.pageHooks && window.PomeloExt.pageHooks[name]) || [];
    _extHooks.forEach(fn => { try { fn(); } catch (e) { console.warn('[PomeloExt]', e); } });
  } catch (e) {}
  
  // 高亮当前导航：按 data-page 精确匹配，不依赖 event（从代码里跳转也能正确高亮）
  document.querySelectorAll('.nav-item, .bottom-nav-item').forEach(n => n.classList.remove('active'));
  document.querySelectorAll('[data-page="' + name + '"]').forEach(n => n.classList.add('active'));
  const meSub = name.startsWith('me-') || name === 'keys' || name === 'settings';
  if (meSub) document.querySelectorAll('.bottom-nav-item[data-page="me"]').forEach(n => n.classList.add('active'));
  if (name && name !== 'setup' && name !== 'overview') {
    // 我的子页刷新后回到「我的」主页，避免直接落到空详情页
    localStorage.setItem('last_page', name.startsWith('me-') ? 'me' : name);
  }
  const pageTitleEl = document.getElementById('pageTitle');
  if (pageTitleEl) {
    pageTitleEl.textContent = {
      chat: 'AI对话', projects: '项目列表', overview: '写作', console: '写作控制台', read: '书架',
      characters: '人物', foreshadows: '伏笔', settings: '工具', keys: '密钥', plugins: '插件',
      setup: '设定', optimize: '优化控制台',
      me: '我的', 'me-read': '阅读设置', 'me-storage': '存储与缓存',
      'me-feedback': '意见反馈', 'me-detail': '详情'
    }[name] || name;
  }
  if (currentProject) {
    const bookTitle = localStorage.getItem('title_' + currentProject) || currentProject;
    const projectNameEl = document.getElementById('projectName');
    if (projectNameEl) projectNameEl.textContent = '当前项目：' + bookTitle;
    const projectNameTopEl = document.getElementById('projectNameTopbar');
    if (projectNameTopEl) projectNameTopEl.textContent = bookTitle;
    const projectNameSidebarEl = document.getElementById('projectNameSidebar');
    if (projectNameSidebarEl) projectNameSidebarEl.textContent = bookTitle;
  }
  // 手机端点完导航自动关抽屉
  if (window.innerWidth <= 768) {
    document.querySelector('.sidebar').classList.remove('open');
    document.getElementById('overlay').classList.remove('show');
  }
  if (name === 'overview') loadOverview();
  if (name === 'console') { loadConsole(); loadLlmStatus(); }
  if (name === 'read') loadRead();
  if (name === 'settings') { loadBible(); loadSweep(); loadLedger(); loadModelRoles(); loadVoice(); loadToggles(); loadStyle(); loadLibStatus(); const sc = document.getElementById('styleCh'); if (sc && !sc.value) sc.value = localStorage.getItem('read_pos_' + (currentReadBook || currentProject)) || ''; }
  if (name === 'characters') loadCharacters();
  if (name === 'foreshadows') { loadForeshadows(); drawTimeline(); }
  if (name === 'home') { loadWritingCalendar(); }
  if (name === 'timeline') { drawTimeline(); }
  if (name === 'protagonist') { loadProtagonistView(); }
  if (name === 'outline') { loadOutline(); loadChapterOutline(); }
  if (name === 'worldview') { loadWorldview(); }
  if (name === 'settings') loadSettings();
  if (name === 'keys') loadKeys();
  if (name === 'chat') loadChatHistory();
  if (name === 'me') loadMe();
  if (name === 'me-storage') loadMeStorage();
  if (name === 'me-read') applyReadSettings();
}

function _bookChapters(p) {
  const n = (p && p.written_chapters != null) ? p.written_chapters : (p ? p.current_chapter : 0);
  return Number(n) || 0;
}

function _bookStatusText(p) {
  const st = (p && p.status) || 'idle';
  if (st === 'running') return '生成中';
  if (st === 'completed') return '已完成';
  if (st === 'error' || st === 'failed') return '出错';
  if (st === 'blocked') return '已熔断';
  if (st === 'paused') return '已暂停';
  if (st === 'stopped') return '已停止';
  return _bookChapters(p) > 0 ? '待续写' : '未开始';
}

async function loadProjects() {
  const r = await fetch('/api/projects');
  const projects = await r.json();
  if (!Array.isArray(projects)) return;
  // 上次选中的项目已经被删了：清掉旧指针并回书架，避免旧页面一直拿旧名字轮询 404
  if (currentProject && !projects.some(p => p.name === currentProject)) {
    await handleProjectGone('这本书已经不在书架里了，已返回书架');
    return;
  }
  // 把书名存到localStorage
  projects.forEach(p => {
    if (p.title) localStorage.setItem('title_' + p.name, p.title);
  });
  // 更新侧边栏和顶部的当前小说名
  if (currentProject) {
    const bookTitle = localStorage.getItem('title_' + currentProject) || currentProject;
    const sidebarEl = document.getElementById('projectNameSidebar');
    if (sidebarEl) sidebarEl.textContent = bookTitle;
    const topEl = document.getElementById('projectNameTop');
    if (topEl) topEl.textContent = bookTitle;
  }
  document.getElementById('projectList').innerHTML = projects.length
    ? projects.map(p => `
      <div class="project-item" onclick="openProject('${esc(p.name)}')">
        <div class="project-main">
          <div class="project-name">${esc(p.title || p.name)}</div>
          <div class="project-meta">第 ${p.current_chapter}/${p.total_chapters} 章</div>
          ${p.last_error ? `<div class="project-error" title="${esc(p.last_error)}">${esc(p.last_error)}</div>` : ''}
        </div>
        <div class="project-actions">
          <span class="badge ${p.status}" title="${esc(p.last_error || '')}">${_bookStatusText(p)}</span>
          ${p.status === 'running' ? `<span onclick="event.stopPropagation();stopProject('${esc(p.name)}')" style="cursor:pointer;padding:4px" title="暂停">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/></svg>
          </span>` : (p.status === 'stopped' || p.status === 'paused' || p.status === 'error' || p.status === 'failed' || p.status === 'blocked') ? `<span onclick="event.stopPropagation();startProject('${esc(p.name)}')" style="cursor:pointer;padding:4px" title="继续">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor"><polygon points="5,3 19,12 5,21"/></svg>
          </span>` : ''}
          <span onclick="event.stopPropagation();deleteProject('${esc(p.name)}')" style="color:var(--red);font-size:18px;cursor:pointer;padding:4px">×</span>
        </div>
      </div>
    `).join('')
    : '<div class="empty-state"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg><div>还没有项目</div><div class="hint">在上方输入项目名，点"创建"开始</div></div>';
}

async function openProject(name, navigate = true) {
  // 先停止之前项目的生成
  if (currentProject && currentProject !== name) {
    try {
      await api('/api/generate/stop', {
        method: 'POST',
        body: JSON.stringify({project_name: currentProject})
      });
    } catch (e) {}
    // 关闭旧的 EventSource
    if (window._es) {
      window._es.close();
      window._es = null;
    }
    // 清空日志
    const logBox = document.getElementById('logBox');
    if (logBox) logBox.innerHTML = '';
  }
  currentProject = name;
  localStorage.setItem('current_project', name);
  _projectGoneHandled = false;
  window._settingsLoadedFor = '';
  if (window._feedbackInterval) { clearInterval(window._feedbackInterval); window._feedbackInterval = null; }
  // 清空速度/时间相关变量
  window._chapterStart = null;
  window._lastChapter = null;
  window._chapterTimes = [];
  window._speedHistory = [];
  // 从localStorage读取书名
  const bookTitle = localStorage.getItem('title_' + name) || name;
  document.getElementById('setupTitle').textContent = '设定：' + bookTitle;
  if (document.getElementById('projectNameSidebar')) document.getElementById('projectNameSidebar').textContent = bookTitle;
  if (document.getElementById('projectNameTopbar')) document.getElementById('projectNameTopbar').textContent = bookTitle;
  // showPage('setup') 内部会调用 loadSettings()，不要再重复发一次请求
  if (navigate) showPage('setup');
  else loadSettings();
  
  // 加载所有数据
  loadChatHistory();
  loadRewriteChapterList();
  loadExportChapterList();
  loadRomance();
  
  // 异步加载其他数据
  setTimeout(() => {
    loadOverview();
    loadRecent();
    loadFeedback();
    loadModifyLog();
    loadLlmStatus();
    loadCharacters();
    loadForeshadows();
    loadWritingCalendar();
    loadProtagonistView();
    loadOutline();
    loadWorldview();
    loadEditHistory();
    loadChapterList();
  }, 100);
  
  // 创建新的 EventSource
  setTimeout(initEventSource, 200);
}

async function loadRewriteChapterList() {
  if (!currentProject) return;
  const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')).json();
  const sel = document.getElementById('rewriteChapterSelect');
  if (!sel) return;
  sel.innerHTML = '<option value=""></option>' + (r.chapters || []).map(c => '<option value="' + (Number(c.num) || 0) + '">第' + (Number(c.num) || 0) + '章 ' + esc(c.title || '') + '</option>').join('');
  // 重新初始化自定义下拉框
  if (sel.previousElementSibling && sel.previousElementSibling.classList.contains('custom-select-wrapper')) {
    sel.previousElementSibling.remove();
  }
  initCustomSelect(sel);
}

async function showConfirm(msg, onOk, opt) {
  if (await uiConfirm(msg, opt)) onOk();
}

async function deleteProject(name) {
  showConfirm('确认删除「' + name + '」？所有内容都会删掉', async () => {
    try {
      const res = await fetch('/api/projects/' + encodeURIComponent(name), {method: 'DELETE'});
      if (!res.ok) {
        const err = await res.text();
        uiAlert('删除失败：' + err, '删除失败');
        return;
      }
      // 清理localStorage里的缓存
      localStorage.removeItem('title_' + name);
      localStorage.removeItem('chat_history_' + name);
      if (currentProject === name) {
        currentProject = '';
        localStorage.removeItem('current_project');
        stopProjectPolling();
      }
      loadProjects();
      toast('已删除');
    } catch (e) {
      uiAlert('删除失败：' + e.message, '删除失败');
    }
  });
}

async function clearAllProjects() {
  showConfirm('确认清空书架里的全部作品？所有内容都会删除', async () => {
    try {
      const res = await fetch('/api/projects', {method: 'DELETE'});
      if (!res.ok) {
        const err = await res.text();
        uiAlert('清空失败：' + err, '清空失败');
        return;
      }
      const result = await res.json();
      if (result.failed && result.failed.length) {
        uiAlert('部分作品未能删除：' + result.failed.join('、'), '部分失败');
      }
      Object.keys(localStorage).forEach(k => {
        if (k === 'current_project' || k === 'last_book' || k.startsWith('title_') || k.startsWith('chat_history_') || k.startsWith('read_pos_')) {
          localStorage.removeItem(k);
        }
      });
      currentProject = '';
      currentReadBook = '';
      stopProjectPolling();
      await loadProjects();
      if (document.getElementById('page-read').classList.contains('active')) await loadRead();
      toast('书架已清空');
    } catch (e) {
      uiAlert('清空失败：' + e.message, '清空失败');
    }
  });
}

async function createProject() {
  const name = document.getElementById('newName').value.trim();
  if (!name) return toast('请输入项目名');
  let r = null;
  try {
    r = await api('/api/projects', { method: 'POST', body: JSON.stringify({ name, title: name }) });
  } catch (e) {
    toast(e.status === 409 ? '已经有同名项目了，换个名字' : ('创建失败：' + e.message), 'err');
    return;
  }
  document.getElementById('newName').value = '';
  toast('已新建《' + r.title + '》');
  await loadProjects();
  await openProject(r.name, true);
}

let chatHistory = [];
// 空态：以前这段写死在 index.html 里，会被 loadChatHistory 的 innerHTML='' 抹掉，首屏看着像白屏/黑屏
function chatEmptyHtml() {
  return `
  <div class="chat-empty">
    <div class="hero-orb">
      <span class="hero-halo halo-a"></span>
      <span class="hero-halo halo-b"></span>
      <span class="hero-ring"></span>
      <img class="hero-logo" src="/logo.png" alt="Pomelo文创">
      <span class="hero-spark spark-a"></span>
      <span class="hero-spark spark-b"></span>
      <span class="hero-spark spark-c"></span>
    </div>
    <div class="hero-kicker"><span class="hero-dot"></span>AI 长篇小说创作工作台</div>
    <h2 class="hero-title">把一句灵感，<span class="hero-gradient">写成一本好书</span></h2>
    <p class="hero-sub">世界观 · 人物关系 · 伏笔回收 · 感情线 · 章节生成<br>一句一句，陪你落笔成章</p>
    <div class="hero-chips">
      <button class="hero-chip" onclick="fillChat('帮我写本重生打铁的书，10章')"><span class="chip-ico">✦</span><span>重生年代文 · 10 章</span></button>
      <button class="hero-chip" onclick="fillChat('给这本书加一个反转伏笔，让第3章埋下的线索在第8章回收')"><span class="chip-ico">✧</span><span>埋一个反转伏笔</span></button>
      <button class="hero-chip" onclick="fillChat('帮我梳理一下主角的人物小传和成长弧线')"><span class="chip-ico">✺</span><span>梳理主角人物小传</span></button>
    </div>
    <div class="hero-hint"><span class="hero-key">Enter</span> 发送想法，或点击上方灵感直接填入</div>
  </div>`;
}

// 首页：灵感卡片一键填入输入框
function fillChat(text) {
  const inp = document.getElementById('chatInput');
  if (!inp) return;
  inp.value = text;
  try { inp.focus({ preventScroll: true }); } catch (e) { inp.focus(); }
  inp.dispatchEvent(new Event('input', { bubbles: true }));
  const wrap = inp.closest('.chat-input-wrap');
  if (wrap) {
    wrap.classList.remove('is-pulse');
    void wrap.offsetWidth;
    wrap.classList.add('is-pulse');
  }
}

// 首页输入框：静态提示，不再轮播占位文案，也不监听鼠标做视差
function initChatScene() {
  const inp = document.getElementById('chatInput');
  if (inp) inp.setAttribute('placeholder', '输入你的想法...');
}
// 按项目加载对话历史
function loadChatHistory() {
  const key = 'chat_history_' + (currentProject || 'default');
  chatHistory = JSON.parse(localStorage.getItem(key) || '[]');
  const box = document.getElementById('chatBox');
  if (box) {
    box.innerHTML = '';
    if (!chatHistory.length) { box.innerHTML = chatEmptyHtml(); return; }
    chatHistory.forEach(h => {
      if (h.role === 'user') {
        const div = document.createElement('div');
        div.style.cssText = 'display:flex;justify-content:flex-end;margin:24px 0';
        div.innerHTML = '<div style="background:var(--accent);color:#000;padding:10px 16px;border-radius:18px 18px 6px 18px;max-width:85%;word-wrap:break-word;font-size:15px;line-height:1.6">'+esc(h.content)+'</div>';
        box.appendChild(div);
      } else {
        const div = document.createElement('div');
        div.style.cssText = 'margin:24px 0;color:var(--text);font-size:15px;line-height:1.7;word-wrap:break-word';
        div.className = 'markdown-body';
        
        // 检测有没有修改章节的标记
        const modifyMatch = h.content.match(/<<<MODIFY_CHAPTER:(\d+)>>>/);
        if (modifyMatch) {
          const chNum = parseInt(modifyMatch[1]);
          const cleanReply = h.content.replace(/<<<MODIFY_CHAPTER:\d+>>>/, '');
          const typingId = 'chatTyping_' + Date.now() + '_' + Math.random();
          div.innerHTML = renderMarkdown(cleanReply);
          // 加上修改卡片
          const cardDiv = document.createElement('div');
          cardDiv.style.cssText = 'background:var(--bg-card);border:1px solid var(--border);border-radius:12px;padding:16px;margin-top:12px';
          cardDiv.innerHTML = `
            <div style="font-size:14px;color:var(--accent);font-weight:bold;margin-bottom:8px">确认修改第${chNum}章</div>
            <textarea id="modifyInput_${typingId}" style="width:100%;min-height:100px;background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:8px;color:var(--text);font-size:13px;line-height:1.5;resize:vertical">${esc(cleanReply)}</textarea>
            <div style="display:flex;gap:8px;margin-top:8px">
              <button onclick="modifyChapterWithInput(${chNum}, '${typingId}')" style="background:var(--accent);color:#000;border:none;border-radius:8px;padding:6px 12px;cursor:pointer;font-size:12px;flex:1">确认修改</button>
              <button onclick="showPage('optimize')" style="background:none;border:1px solid var(--border);color:var(--text-dim);border-radius:8px;padding:6px 12px;cursor:pointer;font-size:12px">去优化控制台</button>
            </div>
          `;
          div.appendChild(cardDiv);
        } else {
          div.innerHTML = renderMarkdown(h.content);
        }
        
        box.appendChild(div);
      }
    });
    box.scrollTop = box.scrollHeight;
  }
}
async function sendChat() {
  const inp = document.getElementById('chatInput');
  const msg = inp.value.trim();
  if (!msg) return;
  inp.value = '';
  const box = document.getElementById('chatBox');
  const empty = box.querySelector('.chat-empty');
  if (empty) empty.remove();
  const typingId = 'chatTyping_' + Date.now();
  
  // 添加用户消息气泡
  const userMsgDiv = document.createElement('div');
  userMsgDiv.style.cssText = 'display:flex;justify-content:flex-end;margin:24px 0';
  userMsgDiv.innerHTML = '<div style="background:var(--accent);color:#000;padding:10px 16px;border-radius:18px 18px 6px 18px;max-width:85%;word-wrap:break-word;font-size:15px;line-height:1.6">'+esc(msg)+'</div>';
  box.appendChild(userMsgDiv);
  
  // 根据消息内容显示不同状态
  let initStatus = '正在思考中';
  if (/修改|重写|润色|改/.test(msg)) initStatus = '正在修改中';
  else if (/分析|评价|诊断|挑毛病/.test(msg)) initStatus = '正在分析中';
  else if (/生成大纲|写设定|生成设定/.test(msg)) initStatus = '正在生成大纲';
  else if (/第\d+章|第[一二三四五六七八九十]+章/.test(msg)) initStatus = '正在读取章节';
  else if (/看看|读|检查/.test(msg)) initStatus = '正在查看文章';
  
  // 添加正在输入状态
  const typingDiv = document.createElement('div');
  typingDiv.id = typingId;
  typingDiv.style.cssText = 'margin:24px 0';
  typingDiv.innerHTML = '<div style="color:var(--text-dim);font-size:14px;display:flex;align-items:center;gap:8px"><span class="chatStatusText">'+initStatus+'</span><span class="thinking-dot"></span><span class="thinking-dot"></span><span class="thinking-dot"></span></div>';
  box.appendChild(typingDiv);
  
  box.scrollTop = box.scrollHeight;
  // 状态切换：查看文章后→思考；修改状态保持不变
  if (!/修改|重写|润色|改/.test(msg)) {
    setTimeout(() => {
      const st = document.querySelector('#'+typingId+' .chatStatusText');
      if (st) st.textContent = '正在思考中';
    }, 1000);
  }
  // 先把历史对话传给后端（不包含刚发的这条，后端会自己加）
  const historyToSend = [...chatHistory];
  chatHistory.push({role: "user", content: msg});
  localStorage.setItem('chat_history_' + (currentProject || 'default'), JSON.stringify(chatHistory.slice(-30)));
  try {
    const r = await (await fetch('/api/chat', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:msg, project:currentProject, history:historyToSend})})).json();
    let reply = r.reply || r.error;
    const originalReply = reply;  // 保存原始回复（带标记），方便后面存到chatHistory里
    // 检测是否是章节内容
    const chMatch = reply.match(/^第(\d+)章\s+(.+)/);
    let saveBtnHtml = '';
    if (chMatch) {
      const chNum = chMatch[1];
      const chTitle = chMatch[2].split('\n')[0];
      saveBtnHtml = `<button data-title="${esc(chTitle)}" onclick="saveChapter(${chNum}, this.dataset.title, '${typingId}')" style="background:var(--accent);color:#000;border:none;border-radius:8px;padding:6px 12px;cursor:pointer;font-size:12px;margin-left:8px">保存到第${chNum}章</button>`;
    }
    
    // 检测AI回复里有没有修改章节的标记：<<<MODIFY_CHAPTER:章节号>>>
    const modifyMatch = reply.match(/<<<MODIFY_CHAPTER:(\d+)>>>/);
    let modifyCardHtml = '';
    if (modifyMatch) {
      const chNum = parseInt(modifyMatch[1]);
      // 从回复里去掉这个标记，只显示给用户看的内容
      const cleanReply = reply.replace(/<<<MODIFY_CHAPTER:\d+>>>/, '');
      // 渲染修改卡片：里面有AI给出的修改建议，用户可以编辑
      modifyCardHtml = `<div style="background:var(--bg-card);border:1px solid var(--border);border-radius:12px;padding:16px;margin-top:12px">
        <div style="font-size:14px;color:var(--accent);font-weight:bold;margin-bottom:8px">确认修改第${chNum}章</div>
        <textarea id="modifyInput_${typingId}" style="width:100%;min-height:100px;background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:8px;color:var(--text);font-size:13px;line-height:1.5;resize:vertical">${esc(cleanReply)}</textarea>
        <div style="display:flex;gap:8px;margin-top:8px">
          <button onclick="modifyChapterWithInput(${chNum}, '${typingId}')" style="background:var(--accent);color:#000;border:none;border-radius:8px;padding:6px 12px;cursor:pointer;font-size:12px;flex:1">确认修改</button>
          <button onclick="showPage('optimize')" style="background:none;border:1px solid var(--border);color:var(--text-dim);border-radius:8px;padding:6px 12px;cursor:pointer;font-size:12px">去优化控制台</button>
        </div>
      </div>`;
      // 更新回复内容（去掉标记）
      reply = cleanReply;
    }
    
    document.getElementById(typingId).innerHTML = '<div style="color:var(--text);font-size:15px;line-height:1.7;word-wrap:break-word;animation:fadeInUp 0.25s ease" class="markdown-body">'+renderMarkdown(reply)+'</div>'+(modifyCardHtml||'')+(saveBtnHtml?'<div style="display:flex;gap:8px;margin-top:8px;align-items:center;flex-wrap:wrap">'+saveBtnHtml+'</div>':'');
    // 保存回复内容到data属性，方便复制
    document.getElementById(typingId).dataset.reply = reply;
    // 保存原始回复（带标记）到chatHistory里，这样刷新后还能渲染修改卡片
    chatHistory.push({role: "assistant", content: originalReply});
    localStorage.setItem('chat_history_' + (currentProject || 'default'), JSON.stringify(chatHistory.slice(-30)));
  } catch(e) {
    console.error('Chat error:', e);
    document.getElementById(typingId).innerHTML = '<span style="color:var(--red)">网络错误：' + esc(e.message) + '</span>';
  }
  box.scrollTop = box.scrollHeight;
}

async function saveChapter(chNum, chTitle, typingId) {
  const reply = document.getElementById(typingId).dataset.reply;
  try {
    const r = await (await fetch('/api/save_chapter', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project:currentProject, chapter_num:chNum, title:chTitle, content:reply})})).json();
    if (r.ok) toast('已保存到第'+chNum+'章');
    else toast('保存失败', 'err');
  } catch(e) {
    toast('保存失败', 'err');
  }
}

async function modifyChapter(chNum, modifyRequest, typingId) {
  // 获取AI之前给出的修改建议（最近一条AI回复）
  const aiSuggestion = document.getElementById(typingId).dataset.reply || '';
  try {
    const r = await (await fetch('/api/modify_chapter', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project:currentProject, chapter_num:chNum, modify_request:modifyRequest, modify_suggestion:aiSuggestion})})).json();
    if (r.ok) toast('已修改第'+chNum+'章');
    else toast('修改失败：' + (r.error || ''), 'err');
  } catch(e) {
    toast('修改失败', 'err');
  }
}

async function modifyChapterWithInput(chNum, typingId) {
  // 从textarea里读取用户编辑后的修改建议
  const modifyInput = document.getElementById('modifyInput_' + typingId);
  const userEdit = modifyInput ? modifyInput.value : '';
  try {
    // 把修改建议加到"待处理修改建议"池子里！不直接修改章节！
    const r = await (await fetch('/api/add_feedback', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project: currentProject, chapter_num: chNum, feedback: userEdit})
    })).json();
    if (r.ok) {
      toast('已加到待处理修改建议！请去优化控制台处理！');
      // 跳转到优化控制台
      showPage('optimize');
    } else {
      toast('添加失败：' + (r.error || ''), 'err');
    }
  } catch(e) {
    toast('添加失败', 'err');
  }
}

const TOKEN_STAGE_LABELS = {
  plan: '大纲规划', simplify: '任务单简化', audit: '任务单自检', roleplay: '对话排演',
  scene_write: '逐场景写作', writing: '整章写作', scene_compress: '单场压缩',
  postprocess: '后处理/审稿', postprocess_retry: '后处理补提取', json_fix: 'JSON修复', title: '标题生成',
  clerk: '场记/连贯性', continuity: '连贯性检查', state_ledger: '状态账本', repair: '局部修复',
  length_trim: '字数精简', length_expand: '字数扩写', reader: '读者打分', rewrite: '定向改写',
};

function renderCacheCostHtml(tu) {
  if (!tu) return '<span class="hint">暂无缓存数据：写完一章后这里会显示缓存命中与费用估算。</span>';
  const cache = tu.cache || {};
  const cost = tu.cost || cache.cost || {};
  const inp = Number(tu.input_tokens || 0);
  const cached = Number(tu.cached_tokens != null ? tu.cached_tokens : (cache.cached_tokens || 0));
  const write = Number(tu.cache_write_tokens != null ? tu.cache_write_tokens : (cache.cache_write_tokens || 0));
  const hit = (cache.hit_rate_pct != null) ? Number(cache.hit_rate_pct) : (inp > 0 ? Math.round(cached / inp * 1000) / 10 : 0);
  const fmt = (n) => Number(n || 0).toLocaleString('zh-CN');
  let html = '<div>缓存读取：<b style="color:var(--accent-light)">' + fmt(cached) + '</b> token · 缓存写入：<b>' + fmt(write) + '</b> token · 命中率 <b>' + esc(hit) + '%</b></div>';
  const providers = tu.by_provider || {};
  const pEntries = Object.entries(providers).filter(([k, v]) => v && Number(v.calls || 0) > 0);
  if (pEntries.length) {
    html += '<div class="hint" style="margin-top:3px">按通道：' + pEntries.map(([k, v]) =>
      esc(k) + ' ' + fmt(v.calls) + ' 次 / 读 ' + fmt(v.cached_tokens) + ' / 写 ' + fmt(v.cache_write_tokens)).join(' · ') + '</div>';
  }
  if (cost && cost.configured) {
    const saved = Number(cost.saved || 0);
    const savedTxt = saved >= 0 ? ('净省约 ' + saved.toFixed(4) + ' ' + (cost.currency || '元')) : ('缓存写入反而多花约 ' + Math.abs(saved).toFixed(4) + ' ' + (cost.currency || '元'));
    html += '<div style="margin-top:4px">估算费用：<b>' + Number(cost.actual_cost || 0).toFixed(4) + ' ' + esc(cost.currency || '元') + '</b>' +
      '（不缓存约 ' + Number(cost.base_cost || 0).toFixed(4) + ' ' + esc(cost.currency || '元') + ' · <b style="color:' + (saved >= 0 ? 'var(--accent-light)' : 'var(--orange)') + '">' + savedTxt + '</b>）</div>';
    html += '<div class="hint" style="margin-top:2px">' + esc(cost.note || '') + '</div>';
  } else {
    html += '<div class="hint" style="margin-top:4px">' + esc((cost && cost.note) || '在 API 配置 → 缓存与费用估算单价里填写单价后，可估算费用与净节省。') + '</div>';
  }
  return html;
}

function renderTokenUsage(tu) {
  const box = document.getElementById('tokenBreakdown');
  if (!box) return;
  if (!tu) { box.innerHTML = ''; return; }
  const fmt = (n) => Number(n || 0).toLocaleString('zh-CN');
  const ccBox = document.getElementById('cacheCostBox');
  if (ccBox) ccBox.innerHTML = renderCacheCostHtml(tu);
  const budget = tu.budget || {};
  const live = tu.live || null;
  const maxT = Number(budget.max_tokens || 0);
  const maxC = Number(budget.max_calls || 0);
  let html = '';
  if (live) {
    const b = live.budget || budget;
    const lim = Number(b.max_tokens || maxT || 0);
    const pct = lim ? Math.min(100, Math.round((Number(live.total_tokens || 0) / lim) * 100)) : 0;
    html += `<div>本章实时（第${live.chapter}章）：<b style="color:${pct >= 85 ? 'var(--orange)' : 'var(--accent-light)'}">${fmt(live.total_tokens)}</b> Token · ${fmt(live.calls)} 次调用${lim ? ` · 单章上限 ${fmt(lim)}（${pct}%）` : ''}</div>`;
    if (lim) {
      html += `<div style="height:6px;background:var(--border);border-radius:3px;overflow:hidden;margin:4px 0 6px"><div style="width:${pct}%;height:100%;background:${pct >= 85 ? 'var(--orange)' : 'var(--accent)'};transition:width .3s"></div></div>`;
    }
  } else if (maxT) {
    html += `<div>单章预算上限：${fmt(maxT)} Token · ${fmt(maxC)} 次调用（超限会自动暂停，不继续烧）</div>`;
  }
  html += `<div>全书累计：<b style="color:var(--accent-light)">${fmt(tu.total_tokens)}</b> Token · ${fmt(tu.calls)} 次调用${tu.chapters ? ` · ${tu.chapters} 章` : ''}${tu.estimated_calls ? `（含估算 ${tu.estimated_calls} 次）` : ''}</div>`;
  const stages = (live && live.by_stage && Object.keys(live.by_stage).length) ? live.by_stage : (tu.by_stage || {});
  const entries = Object.entries(stages).sort((a, b) => Number((b[1] || {}).total_tokens || 0) - Number((a[1] || {}).total_tokens || 0)).slice(0, 6);
  if (entries.length) {
    html += `<div style="margin-top:6px;color:var(--text-dim)">阶段消耗（${live && live.by_stage && Object.keys(live.by_stage).length ? '本章实时' : '全书汇总'}）：</div>`;
    entries.forEach(([k, v]) => {
      const name = TOKEN_STAGE_LABELS[k] || k;
      html += `<div style="display:flex;justify-content:space-between;gap:8px"><span>${esc(name)}</span><span>${fmt((v || {}).total_tokens)} Token / ${fmt((v || {}).calls)} 次</span></div>`;
    });
  }
  const recent = tu.recent_chapters || [];
  if (recent.length) {
    html += `<div style="margin-top:6px;color:var(--text-dim)">最近章节：</div>`;
    recent.slice(0, 5).forEach(ch => {
      html += `<div style="display:flex;justify-content:space-between;gap:8px"><span>第${esc(ch.chapter)}章</span><span>${fmt(ch.total_tokens)} Token / ${fmt(ch.calls)} 次</span></div>`;
    });
  }
  box.innerHTML = html;
}

async function loadOverview() {
  if (!currentProject) return;
  const p = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/progress')).json();
  document.getElementById('ovCur').textContent = p.current_chapter || 0;
  document.getElementById('ovTotal').textContent = p.total_chapters || 0;
  document.getElementById('ovStatus').textContent = p.status === 'running' ? '生成中' : p.status === 'completed' ? '已完成' : '已停止';
  const pct = p.total_chapters ? Math.round(p.current_chapter / p.total_chapters * 100) : 0;
  document.getElementById('ovBar').style.width = pct + '%';
  document.getElementById('ovPct').textContent = pct + '%';
  const fs = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/foreshadows')).json();
  document.getElementById('ovFs').textContent = fs.filter(f => f.status === 'active').length;
  // 加载角色和hooks
  try {
    const s = await (await fetch(`/api/projects/${encodeURIComponent(currentProject)}/characters`)).json();
    const ch = document.getElementById('ovChars');
    if (ch) {
      ch.innerHTML = s.length ? s.map(c => `
        <div style="padding:10px;background:var(--bg);border-radius:6px;margin-bottom:8px;border-left:3px solid var(--accent)">
          <div style="font-weight:600;color:var(--accent-light)">${esc(c.name || c)}</div>
          ${c.description ? `<div style="margin-top:4px;font-size:12px;color:var(--text-dim)">${esc(String(c.description).substring(0, 50))}...</div>` : ''}
        </div>
      `).join('') : '暂无';
    }
  } catch(e) {}
  drawEmotionChart();
  drawWordChart();
  loadRecent();
}

async function exportTxt() {
  window.open('/api/projects/' + encodeURIComponent(currentProject) + '/export', '_blank');
}

async function loadRecent() {
  if (!currentProject) return;
  const data = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')).json();
  const chs = data.chapters || data;
  const recent = chs.slice(-5).reverse();
  document.getElementById('recentChapters').innerHTML = recent.length
    ? recent.map(c => `<div style="padding:8px 0;border-bottom:1px solid var(--border);cursor:pointer" onclick="showPage('read');loadChapter(${Number(c.num || c.chapter) || 1})">
        <span style="color:var(--accent-light)">第${Number(c.num || c.chapter) || 1}章</span> ${esc(c.title || '')}
        <span style="float:right;color:var(--text-dim);font-size:12px">${Number(c.word_count) || 0}字</span>
      </div>`).join('')
    : '<p style="color:var(--text-dim)">还没有章节</p>';
}

document.addEventListener('keydown', e => {
  const tag = (e.target.tagName || '').toUpperCase();
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || e.target.isContentEditable) return;
  const pageRead = document.getElementById('page-read');
  // 只在「阅读」页真正激活时翻章，避免在设定页/控制台误触
  if (!pageRead || !pageRead.classList.contains('active')) return;
  if (e.key === 'ArrowLeft') { e.preventDefault(); prevChapter(); }
  if (e.key === 'ArrowRight') { e.preventDefault(); nextChapter(); }
});

async function startProject(name) {
  // 先停止其他正在运行的项目（不是要开始的这个）
  try {
    await fetch('/api/generate/stop', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project_name: currentProject})
    });
  } catch(e) { toast('停止旧项目失败', 'err'); }
  // 立即刷新项目列表，让旧项目显示"已停止"
  await loadProjects();
  // 等 1 秒让旧的真正停下来
  await new Promise(r => setTimeout(r, 1000));
  // 再切换当前项目
  currentProject = name;
  localStorage.setItem('current_project', name);
  try {
    await startGen();
  } catch(e) { toast('开始失败：' + e.message, 'err'); }
  // 自动刷新项目列表
  setTimeout(loadProjects, 2000);
}

function stopProject(name) {
  fetch('/api/generate/stop', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({project_name: name})
  });
  toast('已暂停');
  // 自动刷新项目列表
  setTimeout(loadProjects, 1500);
}

async function startGen() {
  if (!currentProject) {
    toast('先在书架选一本书', 'err');
    if (document.getElementById('page-projects')) showPage('projects');
    return;
  }
  // 从项目列表直接点“继续”时，当前项目的设定还没加载到表单里；
  // 先加载一次再保存，避免误报“设定还没加载出来”而其实后端设定已经保存好。
  if (window._settingsLoadedFor !== currentProject) {
    try { await loadSettings(); } catch (e) {}
  }
  // 开写前先把页面上的设定（包括 AI 一键生成自动填好的“主角名”）落盘，
  // 否则后端校验读到的还是旧的/空的 canon.json，就会出现“明明填了主角名，却说没填”。
  try {
    const saved = await saveSettings({ silent: true, throwOnError: true });
    if (!saved) return;
  } catch (e) {
    if (e && e.projectGone) return;
    await myAlert('设定还没保存成功：' + (e.message || e) + '\n\n还没开始生成，请重试一次。', '没能开始');
    return;
  }
  // 优先从后端读真实 total_chapters，输入框只是 fallback
  let total = 100;
  try {
    const pr = await api('/api/projects/' + encodeURIComponent(currentProject) + '/progress');
    if (pr.total_chapters) total = pr.total_chapters;
  } catch(e) { if (e && e.projectGone) return; }
  const wordsFixed = parseInt(document.getElementById('sWords')?.value) || 2000;
  // 起始章完全交给后端按“已落库章节”自动判断：从第一处缺章/未写完的章接着写，
  // 已有章节由引擎跳过保留，不再弹续写确认框、也不再按进度指针+1跳章。
  let sr;
  try {
    sr = await fetch('/api/generate/start', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project_name: currentProject, total_chapters: total, words_per: wordsFixed, start_chapter: 0})
    });
  } catch (e) {
    toast('开始失败：' + e.message, 'err');
    return;
  }
  if (sr.status === 404 || sr.status === 410) {
    await handleProjectGone('这本书已被删除，已返回书架');
    return;
  }
  let j = {};
  try { j = await sr.json(); } catch (e) {}
  if (!sr.ok) {
    const d = typeof j.detail === 'string' ? j.detail : (j.error || '');
    if (sr.status === 409) {
      await myAlert(d || '这本书当前还不能生成，请检查设定。', '停一下');
    } else {
      toast(d || ('开始失败（' + sr.status + '）'), 'err');
    }
    return;
  }
  if (j.status === 'already_completed') {
    await myAlert(j.message || '全书章节已经齐全，不需要继续生成。', '已经写完');
    return;
  }
  if (j.status === 'already_running') {
    toast('当前任务还在运行中，请稍候再试', 'err');
    return;
  }
  if (j.start_chapter) toast('自动接着第' + j.start_chapter + '章继续写，已写章节会自动跳过');
  showPage('console');
}

function stopGen() {
  fetch('/api/generate/stop', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({project_name: currentProject})
  });
  toast('已暂停');
  setTimeout(loadProjects, 1000);
}

function viewCurrent() {
  showPage('read');
  if (typeof loadChapters === 'function') loadChapters();
}

async function rewriteSelectedChapter() {
  const chNum = parseInt(document.getElementById('rewriteChapterSelect').value);
  if (!chNum || !currentProject) {
    await myAlert('请先选择要重写的章节！', '提示');
    return;
  }
  const noteEl = document.getElementById('rewriteNote');
  const note = noteEl ? noteEl.value.trim() : '';
  const ok = await myConfirm('确定重写第' + chNum + '章吗？\n\n⚠️ 会重新规划本章任务单并用新内容覆盖已有章节' + (note ? '\n重写要求：' + note : ''), '确认重写');
  if (!ok) return;
  // 先停止可能正在运行的任务，等它真正退出后再启动，避免撞上 already_running
  try {
    await fetch('/api/generate/stop', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project_name: currentProject})
    });
  } catch (e) {}
  let stopped = false;
  for (let i = 0; i < 30; i++) {
    await new Promise(r => setTimeout(r, 500));
    try {
      const pr = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/progress')).json();
      if (!pr || !pr.status || !['running', 'writing', 'generating', 'queued', 'pending'].includes(String(pr.status))) { stopped = true; break; }
    } catch (e) {}
  }
  if (!stopped) { toast('上一任务还没停稳，请稍后再点重写', 'err'); return; }
  // 从后端读真实 total_chapters
  let total = 100;
  try {
    const pr = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/progress')).json();
    if (pr.total_chapters) total = pr.total_chapters;
  } catch(e) {}
  const wordsFixed = parseInt(document.getElementById('sWords')?.value) || 2000;
  sessionStorage.setItem('gen_project', currentProject);
  let sr, rj = {};
  try {
    sr = await fetch('/api/generate/start', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project_name: currentProject, total_chapters: total, words_per: wordsFixed, start_chapter: chNum, end_chapter: chNum, force_replan: true, rewrite_note: note})
    });
    try { rj = await sr.json(); } catch (e) {}
  } catch (e) {
    toast('重写启动失败：' + e.message, 'err');
    return;
  }
  if (sr.status === 404 || sr.status === 410) { await handleProjectGone('这本书已被删除，已返回书架'); return; }
  if (!sr.ok) {
    const d = typeof rj.detail === 'string' ? rj.detail : (rj.error || '启动失败');
    toast(d, 'err');
    return;
  }
  if (rj.status === 'already_running') { toast('当前任务还在运行中，请稍候再试', 'err'); return; }
  toast('已开始重写第' + chNum + '章（将重新规划本章）');
  showPage('console');
  setTimeout(() => { loadProjects(); }, 1000);
}

async function viewRejectedDraft() {
  if (!currentProject) { toast('请先选择一本书', 'err'); return; }
  try {
    const r = await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/drafts/rejected/latest');
    let j = {};
    try { j = await r.json(); } catch (e) {}
    if (r.status === 404) { toast(j.detail || '暂无被拒收的草稿'); return; }
    if (!r.ok) { toast(j.detail || '加载失败', 'err'); return; }
    const reasons = (j.reasons || []).map(x => '· ' + x).join('\n') || '· 未记录';
    const body = document.getElementById('modalBody');
    if (body) { body.style.whiteSpace = 'pre-wrap'; body.style.maxHeight = '55vh'; body.style.overflowY = 'auto'; body.style.wordBreak = 'break-word'; }
    await myAlert('第' + j.chapter + '章 · ' + (j.created_at || '') + ' · ' + (j.chars || 0) + '字\n拒收原因：\n' + reasons + '\n\n' + (j.content || ''), '拒收草稿');
  } catch (e) {
    toast('加载失败：' + e.message, 'err');
  }
}

async function drawWordChart() {
  const canvas = document.getElementById('wordChart');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  const chs = (await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')).json()).chapters || [];
  if (!chs.length) return;
  const maxW = Math.max(...chs.map(c => c.word_count || 0), 1);
  const barW = (W - 60) / chs.length;
  chs.forEach((c, i) => {
    const h = (c.word_count || 0) / maxW * (H - 40);
    ctx.fillStyle = c.word_count > 2800 ? '#6abf69' : c.word_count < 1500 ? '#ff6b6b' : '#8aae3c';
    ctx.fillRect(40 + i * barW + 2, H - 20 - h, barW - 4, h);
  });
}

async function loadFeedback() {
  if (!currentProject) return;
  let r;
  try {
    const resp = await fetch('/api/get_feedback/' + encodeURIComponent(currentProject));
    if (resp.status === 404 || resp.status === 410) {
      handleProjectGone('这本书已被删除，已返回书架');
      return;
    }
    if (!resp.ok) return;
    r = await resp.json();
  } catch (e) { return; }
  const box = document.getElementById('feedbackBox');
  if (!box) return;
  // 把feedback存到全局变量里，方便按钮调用
  window._feedbackList = r.feedback || [];
  if (window._feedbackList.length === 0) {
    box.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-dim);font-size:12px">暂无修改建议<br><span style="font-size:11px">在AI对话里讨论修改建议，会自动同步到这里</span></div>';
    return;
  }
  box.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
    <span style="font-size:12px;color:var(--text-dim)">共 ${window._feedbackList.length} 条建议</span>
    <button onclick="clearFeedback()" style="background:none;border:1px solid var(--border);border-radius:6px;padding:2px 8px;cursor:pointer;font-size:11px;color:var(--text-dim)">清空</button>
  </div>` + window._feedbackList.map((f, i) => `
    <div style="background:linear-gradient(135deg, rgba(138,174,60,0.1) 0%, rgba(138,174,60,0.05) 100%);border:1px solid rgba(138,174,60,0.3);border-radius:12px;padding:14px;margin-bottom:10px;box-shadow:0 2px 8px rgba(0,0,0,0.1)">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
        <span style="font-size:14px;color:var(--accent);font-weight:bold;display:flex;align-items:center;gap:4px">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none">
            <path d="M18 2H6c-1.1 0-2 .9-2 2v16c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zM6 4h5v8l-2.5-1.5L6 12V4z" fill="var(--accent)"/>
          </svg>
          第${Number(f.chapter_num) || 0}章
        </span>
        <span style="font-size:11px;color:var(--text-dim)">${esc(f.time ? String(f.time).substring(11, 16) : '')}</span>
      </div>
      <div style="font-size:13px;color:var(--text);margin-bottom:12px;line-height:1.5">
        <textarea id="feedback_${i}" style="width:100%;min-height:60px;background:var(--bg);border:1px solid var(--border);border-radius:6px;padding:6px;color:var(--text);font-size:13px;line-height:1.5;resize:vertical">${esc(f.feedback || '')}</textarea>
      </div>
      <div style="display:flex;gap:8px">
        <button onclick="quickModifyByIndex(${i})" style="flex:1;background:var(--accent);color:#000;border:none;border-radius:8px;padding:8px 16px;cursor:pointer;font-size:13px;font-weight:bold;display:flex;align-items:center;justify-content:center;gap:4px">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none">
            <path d="M13 2L3 14h7l-1 8 10-12h-7l1-8z" fill="#000"/>
          </svg>
          立马优化
        </button>
        <button onclick="deleteFeedback(${i})" style="background:none;border:1px solid var(--border);border-radius:8px;padding:8px 12px;cursor:pointer;font-size:13px;color:var(--text-dim);display:flex;align-items:center;justify-content:center">
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none">
            <path d="M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12 19 6.41z" fill="currentColor"/>
          </svg>
        </button>
      </div>
    </div>
  `).join('');
  // 同时加载修改日志
  loadModifyLog();
}

async function loadModifyLog() {
  if (!currentProject) return;
  const box = document.getElementById('optimizeLogBox');
  if (!box) return;
  let r = {};
  try {
    const resp = await fetch('/api/get_modify_log/' + encodeURIComponent(currentProject));
    if (resp.status === 404 || resp.status === 410) {
      box.innerHTML = '<span class="hint">这本书已被删除</span>';
      return;
    }
    r = await resp.json().catch(() => ({}));
  } catch (e) {
    box.innerHTML = '<span class="hint">暂时读取不到修改记录</span>';
    return;
  }
  const log = r.log || [];
  box.classList.toggle('empty', log.length === 0);
  if (log.length === 0) {
    box.innerHTML = '<span class="hint">暂无修改记录</span>';
    return;
  }
  box.innerHTML = log.map(l => {
    let color = 'var(--text-dim)';
    const msg = l.message || '';
    // 根据消息内容判断颜色！
    if (l.status === 'error' || msg.includes('失败') || msg.includes('错误')) {
      color = '#f87171';  // 红色
    } else if (msg.includes('完成') || msg.includes('成功') || msg.includes('已读取')) {
      color = '#4ade80';  // 绿色
    } else if (msg.includes('正在') || msg.includes('处理中')) {
      color = '#fbbf24';  // 黄色
    } else {
      color = 'var(--text-dim)';  // 灰色
    }
    return `<div style="color:${color}">[${esc(l.time ? l.time.substring(11, 19) : '')}] ${esc(msg)}</div>`;
  }).join('');
  box.scrollTop = box.scrollHeight;
}

async function quickModifyByIndex(index) {
  if (!window._feedbackList || !window._feedbackList[index]) {
    toast('错误：修改建议不存在', 'err');
    return;
  }
  const f = window._feedbackList[index];
  // 从textarea里读取用户编辑后的内容
  const feedbackInput = document.getElementById('feedback_' + index);
  const userEdit = feedbackInput ? feedbackInput.value : f.feedback;
  toast('正在优化第'+f.chapter_num+'章...');
  try {
    const r = await (await fetch('/api/modify_chapter', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        project: currentProject,
        chapter_num: f.chapter_num,
        modify_request: userEdit,
        modify_suggestion: userEdit,
        save: false  // 不直接保存！先显示在"修改后"框里！
      })
    })).json();
    if (r.ok && r.new_content) {
      // 自动选择对应的章节
      document.getElementById('editChapterSelect').value = f.chapter_num;
      // 自动加载章节内容
      await loadChapterForEdit();
      // 把AI优化的结果显示在"修改后"框里
      document.getElementById('modifiedChapterText').value = r.new_content;
      toast('AI优化完成，请检查后点击保存章节');
      // 滚动到章节修改区域
      document.getElementById('editChapterSelect').scrollIntoView({behavior: 'smooth'});
    } else {
      toast('优化失败：' + (r.error || ''), 'err');
    }
  } catch(e) {
    toast('优化失败', 'err');
  }
  // 立即刷新修改日志
  loadModifyLog();
}

async function clearFeedback() {
  if (!currentProject) return;
  if (!await myConfirm('确定清空所有修改建议吗？', '清空确认')) return;
  try {
    const resp = await fetch('/api/clear_feedback/' + encodeURIComponent(currentProject), {method:'DELETE'});
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    loadFeedback();
    toast('已清空');
  } catch (e) {
    toast('清空失败：' + (e.message || e), 'err');
  }
}

async function deleteFeedback(index) {
  if (!currentProject) return;
  try {
    // 后端原子删除单条，不再“清空全部再逐条重加”，中断也不会把其余建议弄丢
    const resp = await fetch('/api/feedback/' + encodeURIComponent(currentProject) + '/' + Number(index), {method:'DELETE'});
    const r = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(r.detail || r.error || ('HTTP ' + resp.status));
    loadFeedback();
    toast('已删除');
  } catch (e) {
    toast('删除失败：' + (e.message || e), 'err');
    loadFeedback();
  }
}

async function quickModify(chNum, feedback) {
  try {
    const r = await (await fetch('/api/modify_chapter', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({project:currentProject, chapter_num:chNum, modify_request:feedback, modify_suggestion:feedback})})).json();
    if (r.ok) toast('已优化第'+chNum+'章');
    else toast('优化失败：' + (r.error || ''), 'err');
  } catch(e) {
    toast('优化失败', 'err');
  }
}

async function loadLlmStatus() {
  const s = await (await fetch('/api/llm/status')).json();
  let html = `模型: ${s.model} | 间隔: ${s.min_interval}s<br>`;
  html += `Keys: ${s.total_keys}个，可用: ${s.keys.filter(k=>k.active).length}个，熔断: ${s.disabled_count}个<br>`;
  html += s.keys.map(k => `<span style="display:inline-block;padding:2px 8px;border-radius:4px;margin:2px;background:${k.active?'rgba(0,217,163,0.2)':'rgba(255,107,107,0.2)'};color:${k.active?'var(--green)':'var(--red)'}">#${k.idx+1} ${k.active?'在用':'熔断'}${k.provider ? ' · ' + k.provider : ''}</span>`).join('');
  document.getElementById('llmStatus').innerHTML = html;
}

function loadConsole() {
  if (!currentProject) return;
  loadFeedback();
  loadTruthDiff();
  loadChapterReport();
  // 切换项目时清空“章号/时点”这类数值输入，避免把上一本书的章号带过来
  ['reportChapter', 'branchChapter', 'knowledgeBefore'].forEach(function(id) {
    const el = document.getElementById(id);
    if (el && el.dataset.project !== currentProject) {
      el.value = '';
      el.dataset.project = currentProject;
    }
  });
  loadKnowledgeLedger();
  loadBranches();
  if (window._feedbackInterval) clearInterval(window._feedbackInterval);
  window._feedbackInterval = setInterval(loadFeedback, 15000);
  const logBox = document.getElementById('logBox');
  logBox.innerHTML = '加载中...';
  // 先读历史日志（存档），但过滤掉"已写 XXX 字"这种没用的
  fetch('/api/projects/' + encodeURIComponent(currentProject) + '/logs?limit=100')
    .then(r => r.json())
    .then(logs => {
      if (logs && logs.length) {
        // 过滤掉"已写 XXX 字"这种没用的日志
        const filtered = logs.filter(log => {
          const msg = log.message || '';
          return !(msg.includes('已写') && msg.includes('字'));
        });
        // 接口按时间倒序返回：取最新 20 条后反转成正序（旧→新），避免日志倒着排、新旧混在一起
        const recent = filtered.slice(0, 20).reverse();
        let html = '';
        let prevKey = '';
        recent.forEach(log => {
          const msg = log.message || '';
          const key = String(msg).replace(/\s+/g, '');
          if (key && key === prevKey) return;
          prevKey = key;
          const type = log.stage || 'step';
          const icons = {
            step: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><circle cx="12" cy="12" r="3"/></svg>',
            processing: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#e4883f" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg>',
            warning: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#e4883f" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/></svg>',
            error: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#e74c3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>',
            writing: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><path d="M12 20h9M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>',
            status: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><polygon points="5,3 19,12 5,21"/></svg>',
          };
          const icon = icons[type] || icons.step;
          html += `<div class="log-line log-step" data-msg="${esc(msg)}">${icon}${esc(msg)}</div>`;
        });
        logBox.innerHTML = html;
      } else {
        logBox.innerHTML = '<p style="color:var(--text-dim);font-size:13px">暂无日志</p>';
      }
    })
    .catch(() => { logBox.innerHTML = '连接中...'; });
  // 同时读最近章节记录
  fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')
    .then(r => r.json())
    .then(data => {
      const chapters = data.chapters || data || [];
      if (chapters.length) {
        drawEmotionChart(chapters);
      }
    })
    .catch(() => {});
  // 连接进度事件流（后台常驻；已连接时会自动跳过）
  initEventSource();
}

// ===== 作者信任包：提示词检查器 =====
async function inspectPrompt() {
  if (!currentProject) { toast('先在书架选一本书', 'err'); return; }
  const inp = document.getElementById('promptPreviewChapter');
  const box = document.getElementById('promptPreviewBox');
  if (!box) return;
  let ch = 0;
  try { ch = parseInt((inp && inp.value) || '0', 10) || 0; } catch (e) { ch = 0; }
  box.style.display = 'block';
  box.innerHTML = '<div class="hint">正在装配这一章的提示词（不调用模型）…</div>';
  try {
    const d = await api('/api/projects/' + encodeURIComponent(currentProject) + '/prompt-preview?chapter=' + ch);
    renderPromptPreview(d);
  } catch (e) {
    box.innerHTML = '<div class="hint" style="color:var(--red)">预览失败：' + esc(e.message || e) + '</div>';
  }
}

function renderPromptPreview(d) {
  const box = document.getElementById('promptPreviewBox');
  if (!box) return;
  const tk = d.tokens || {};
  const total = Math.max(1, Number(tk.total) || 0);
  const blocks = (d.blocks || []).map(b => {
    const pct = Math.max(2, Math.round((Number(b.tokens) || 0) / total * 100));
    return '<div style="margin:6px 0">' +
      '<div style="display:flex;justify-content:space-between;gap:8px;font-size:12px"><span>' + esc(b.name) + '</span>' +
      '<span style="color:var(--text-dim)">' + (Number(b.chars) || 0) + ' 字 · 约 ' + (Number(b.tokens) || 0) + ' token</span></div>' +
      '<div style="height:5px;background:var(--border);border-radius:3px;overflow:hidden;margin-top:3px"><div style="height:100%;width:' + pct + '%;background:var(--accent)"></div></div>' +
      '</div>';
  }).join('');
  const warns = (d.warnings || []).map(w => '<div class="hint" style="color:var(--orange);margin-top:6px">· ' + esc(w) + '</div>').join('');
  const preStyle = 'white-space:pre-wrap;word-break:break-word;background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:10px;font-size:12px;line-height:1.6;max-height:280px;overflow:auto;color:var(--text2);margin:6px 0 0';
  box.innerHTML =
    '<div style="padding:10px 12px;background:var(--bg);border:1px solid var(--border);border-radius:10px">' +
      '<div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;font-size:13px">' +
        '<b>第 ' + esc(d.chapter) + ' 章 · ' + (d.has_plan ? '已有任务单' : '尚无任务单') + '</b>' +
        '<span style="color:var(--text-dim);font-size:12px">' + (d.model ? ('主力模型 ' + esc(d.model) + ' · ') : '') + '输入约 ' + total + ' token</span>' +
      '</div>' +
      '<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:10px;font-size:12px">' +
        '<div style="padding:8px;background:var(--card);border-radius:8px"><div style="color:var(--text-dim)">系统提示词</div><b>' + (Number(tk.system) || 0) + ' token</b></div>' +
        '<div style="padding:8px;background:var(--card);border-radius:8px"><div style="color:var(--text-dim)">任务单+上下文</div><b>' + (Number(tk.user) || 0) + ' token</b></div>' +
        '<div style="padding:8px;background:var(--card);border-radius:8px"><div style="color:var(--text-dim)">输出上限</div><b>' + (Number(tk.max_output) || 0) + ' token</b></div>' +
      '</div>' +
      '<div class="hint" style="margin-top:8px">' + esc(d.token_note || 'token 为估算值，实际以接口返回为准') + '</div>' +
      (d.cache ? ('<div style="margin-top:8px;padding:8px 10px;background:var(--bg);border:1px solid var(--border);border-radius:8px;font-size:12px">' +
        '<b>缓存感知</b> · ' + esc(d.cache.provider || 'openai') + ' · ' +
        (d.cache.mode === 'explicit_breakpoint' ? '显式缓存断点' : (d.cache.mode === 'automatic_prefix' ? '自动前缀缓存' : '无缓存计费')) +
        ' · 静态前缀约 ' + esc((d.cache.static_prefix || {}).tokens || 0) + ' token / 动态尾部约 ' + esc((d.cache.dynamic_tail || {}).tokens || 0) + ' token' +
        '<div class="hint" style="margin-top:3px">' + esc(d.cache.note || '') + '</div></div>') : '') +
      warns +
      '<div style="margin-top:12px"><div style="font-size:12px;color:var(--text-dim);margin-bottom:4px">任务单 + 上下文分块（共 ' + (d.blocks || []).length + ' 块）</div>' + (blocks || '<div class="hint">没有上下文块</div>') + '</div>' +
      '<details style="margin-top:10px"><summary style="cursor:pointer;font-size:13px">查看完整系统提示词（' + (Number(tk.system) || 0) + ' token）</summary><pre style="' + preStyle + '">' + esc(d.system || '') + '</pre></details>' +
      '<details style="margin-top:8px"><summary style="cursor:pointer;font-size:13px">查看完整用户消息 / 任务单（' + (Number(tk.user) || 0) + ' token）</summary><pre style="' + preStyle + '">' + esc(d.user || '') + '</pre></details>' +
    '</div>';
}

// ===== 作者信任包：设定变更回执 =====
async function loadTruthDiff() {
  if (!currentProject) return;
  const box = document.getElementById('truthDiffBox');
  if (!box) return;
  try {
    const r = await api('/api/projects/' + encodeURIComponent(currentProject) + '/truth/diff');
    renderTruthDiff(r);
  } catch (e) {
    box.innerHTML = '<span class="hint">读取设定变更回执失败：' + esc(e.message || e) + '</span>';
  }
}

function renderTruthDiff(r) {
  const box = document.getElementById('truthDiffBox');
  if (!box) return;
  const d = r && r.diff;
  const awaiting = !!(r && r.awaiting);
  if (!d) {
    box.innerHTML = '<div class="hint">还没有设定变更回执。写完一章后，这里会逐条列出本章让设定事实源新增、改写或回收了什么。</div>';
    return;
  }
  const kindNames = {chapter: '章节', character: '人物', knowledge: '认知', fact: '事实', event: '事件', hook: '伏笔'};
  const actNames = {added: '新增', changed: '变更', removed: '移除', resolved: '回收'};
  const c = d.counts || {};
  const items = (d.items || []).map(it => {
    const isRemove = it.action === 'removed';
    const isAdd = it.action === 'added' || it.action === 'resolved';
    const color = isRemove ? 'var(--red)' : (isAdd ? 'var(--accent-light)' : 'var(--orange)');
    const tag = (kindNames[it.type] || it.type) + '·' + (actNames[it.action] || it.action);
    let detail = '';
    if (it.before && it.after) detail = '<div class="hint" style="margin-top:2px">前：' + esc(it.before) + '<br>后：' + esc(it.after) + '</div>';
    else if (it.after) detail = '<div class="hint" style="margin-top:2px">' + esc(it.after) + '</div>';
    else if (it.before) detail = '<div class="hint" style="margin-top:2px">原：' + esc(it.before) + '</div>';
    return '<div style="padding:7px 0;border-bottom:1px solid var(--border)">' +
      '<div style="font-size:13px"><span style="font-size:11px;padding:1px 6px;border-radius:4px;border:1px solid ' + color + ';color:' + color + ';margin-right:6px">' + esc(tag) + '</span>' + esc(it.title) + '</div>' + detail + '</div>';
  }).join('');
  box.innerHTML =
    '<div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;font-size:13px">' +
      '<b>第 ' + esc(d.chapter) + ' 章 · 共 ' + (Number(c.total) || 0) + ' 项变化</b>' +
      '<span class="hint">' + esc(d.created_at || '') + (d.confirmed ? (' · 已确认 ' + esc(d.confirmed_at || '')) : '') + '</span>' +
    '</div>' +
    '<div class="hint" style="margin-top:6px">章节 ' + (Number(c.chapters) || 0) + ' · 人物 ' + (Number(c.characters) || 0) + ' · 认知 ' + (Number(c.knowledge) || 0) + ' · 事实 ' + (Number(c.facts) || 0) + ' · 事件 ' + (Number(c.events) || 0) + ' · 伏笔 ' + (Number(c.hooks) || 0) + '</div>' +
    (items ? '<div style="margin-top:8px">' + items + '</div>' : '<div class="hint" style="margin-top:8px">这一章没有改变设定事实源（可能是纯过渡章）。</div>') +
    (d.truncated ? '<div class="hint" style="margin-top:6px">变化较多，界面只显示前 80 条。</div>' : '') +
    '<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px">' +
      (awaiting ? '<button type="button" class="btn btn-primary" onclick="confirmTruthDiff(true)">确认无误，继续下一章</button>' : '') +
      (!d.confirmed ? '<button type="button" class="btn btn-ghost" onclick="confirmTruthDiff(false)">标记已阅</button>' : '<span class="hint">已核对，可放心继续</span>') +
    '</div>';
}

async function confirmTruthDiff(continueAfter) {
  if (!currentProject) { toast('先在书架选一本书', 'err'); return; }
  try {
    const r = await api('/api/projects/' + encodeURIComponent(currentProject) + '/truth/confirm', {
      method: 'POST', body: JSON.stringify({ chapter: 0, note: '' })
    });
    if (r && r.diff) renderTruthDiff({ diff: r.diff, awaiting: false, progress: r.progress || {} });
    if (continueAfter) {
      toast('已确认本章设定，继续写下一章', 'ok');
      await startGen();
    } else {
      toast('已标记已阅', 'ok');
    }
  } catch (e) {
    toast('确认失败：' + (e.message || e), 'err');
  }
}

// ===== 每章生产报告 =====
let _reportSeq = 0;
async function loadChapterReport(chapter) {
  if (!currentProject) return;
  const box = document.getElementById('chapterReportBox');
  if (!box) return;
  const seq = ++_reportSeq;
  const book = currentProject;
  try {
    let ch = Number(chapter || 0);
    if (!ch) {
      const cs = await api('/api/projects/' + encodeURIComponent(book) + '/chapters');
      if (seq !== _reportSeq) return;
      const list = (cs && cs.chapters) || [];
      if (list.length) ch = Math.max.apply(null, list.map(c => Number(c.num) || 0));
    }
    if (!ch) {
      if (seq === _reportSeq) box.innerHTML = '<div class="hint">还没有已落库章节，写完一章后这里会生成报告。</div>';
      return;
    }
    const inp = document.getElementById('reportChapter');
    if (inp && !inp.value) inp.value = ch;
    box.innerHTML = '正在汇总第 ' + esc(ch) + ' 章生产数据…';
    const r = await api('/api/projects/' + encodeURIComponent(book) + '/chapters/' + ch + '/report');
    if (seq !== _reportSeq) return;
    renderChapterReport(r);
  } catch (e) {
    if (seq === _reportSeq) box.innerHTML = '<span class="hint">读取生产报告失败：' + esc(e.message || e) + '</span>';
  }
}

function renderChapterReport(r) {
  const box = document.getElementById('chapterReportBox');
  if (!box || !r) return;
  const stMap = {ok: ['通过', 'var(--accent-light)'], warn: ['有提示', 'var(--orange)'], blocked: ['曾拦下', 'var(--red)']};
  const st = stMap[r.status] || [r.status || '未知', 'var(--text2)'];
  const meta = r.meta || {};
  const sc = r.scores || {};
  const acc = r.acceptance || {};
  const tk = r.tokens || {};
  const tr = r.truth || {};
  const counts = tr.counts || {};
  const diff = tr.diff;
  const dims = (acc.dims || []).map(d =>
    '<span style="display:inline-block;padding:2px 7px;border-radius:5px;margin:2px;border:1px solid ' +
    (d.ok ? 'var(--accent)' : 'var(--orange)') + ';color:' + (d.ok ? 'var(--accent-light)' : 'var(--orange)') +
    ';font-size:12px">' + (d.ok ? '✓ ' : '! ') + esc(d.label) + '：' + esc(d.value) + '</span>'
  ).join('');
  const stages = (tk.by_stage || []).slice(0, 6).map(x =>
    '<span class="hint" style="margin-right:10px">' + esc(x.stage) + ' ' + (Number(x.total_tokens) || 0) + ' tok / ' + (Number(x.calls) || 0) + ' 次</span>'
  ).join('');
  const warns = (r.warnings || []).map(w => '<div style="padding:4px 0;color:var(--orange)">· ' + esc(w) + '</div>').join('');
  const notes = (r.notes || []).map(w => '<div style="padding:2px 0;color:var(--text-dim)">· ' + esc(w) + '</div>').join('');
  const truthLine = diff
    ? ('章节 ' + (Number((diff.counts || {}).chapters) || 0) + ' · 人物 ' + (Number((diff.counts || {}).characters) || 0) +
       ' · 认知 ' + (Number((diff.counts || {}).knowledge) || 0) + ' · 事实 ' + (Number((diff.counts || {}).facts) || 0) + ' · 事件 ' + (Number((diff.counts || {}).events) || 0) +
       ' · 伏笔 ' + (Number((diff.counts || {}).hooks) || 0) + (diff.confirmed ? ' · 已确认' : ' · 待确认'))
    : ('写入记录：人物 ' + (Number(counts.characters) || 0) + ' · 事件 ' + (Number(counts.events) || 0) + ' · 丢弃无证据 ' + (Number(counts.dropped) || 0) + ' 项');
  box.innerHTML =
    '<div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px">' +
      '<b>第 ' + esc(r.chapter) + ' 章《' + esc(meta.title || '未命名') + '》</b>' +
      '<span style="font-size:12px;padding:1px 7px;border-radius:5px;border:1px solid ' + st[1] + ';color:' + st[1] + '">' + esc(st[0]) + '</span>' +
    '</div>' +
    '<div class="hint" style="margin-top:4px">' + (Number(meta.words) || 0) + ' 字 · 审稿 ' + (sc.review == null ? '—' : esc(sc.review)) +
      ' · 验收 ' + (Number(sc.acceptance_score) || 0) + '/' + (Number(sc.acceptance_total) || 0) +
      (acc.pass ? '（通过）' : '（有未过项）') +
      (sc.style == null ? '' : ' · 风格 ' + esc(sc.style)) +
      (sc.audit == null ? '' : ' · 审计 ' + esc(sc.audit)) + '</div>' +
    '<div style="margin-top:8px">' + (dims || '<span class="hint">没有验收分项数据</span>') + '</div>' +
    '<div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border)">' +
      '<b>Token：</b>输入 ' + (Number(tk.input) || 0) + ' / 输出 ' + (Number(tk.output) || 0) + ' / 合计 ' + (Number(tk.total) || 0) +
      '（' + (Number(tk.calls) || 0) + ' 次调用' + (Number(tk.estimated_calls) ? '，含估算 ' + Number(tk.estimated_calls) + ' 次' : '') + '）' +
      ((Number(tk.cached_tokens) || Number(tk.cache_write_tokens)) ? ('<div class="hint" style="margin-top:3px">缓存读 ' + (Number(tk.cached_tokens) || 0) + ' · 缓存写 ' + (Number(tk.cache_write_tokens) || 0) + ' token · 命中率 ' + esc(((tk.cache || {}).hit_rate_pct != null) ? tk.cache.hit_rate_pct : 0) + '%' +
        ((tk.cost && tk.cost.configured) ? (' · 估算费用 ' + Number(tk.cost.actual_cost || 0).toFixed(4) + ' ' + esc(tk.cost.currency || '元') + ' · 净省 ' + Number(tk.cost.saved || 0).toFixed(4) + ' ' + esc(tk.cost.currency || '元')) : '') + '</div>') : '') +
      '<div style="margin-top:4px">' + (stages || '<span class="hint">没有阶段明细</span>') + '</div>' +
    '</div>' +
    '<div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border)">' +
      '<b>设定变更：</b>' + esc(truthLine) +
      '<div class="hint" style="margin-top:3px">备份：' + (r.backup && r.backup.has_latest_bundle ? '已有最新进度包' : '暂无最新进度包') +
      (r.backup && r.backup.story_latest_at ? (' · 数据库快照 ' + esc(r.backup.story_latest_at)) : '') + '</div>' +
    '</div>' +
    (warns ? '<div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border)"><b>需要留意</b>' + warns + '</div>' : '') +
    (notes ? '<div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--border)"><b>说明</b>' + notes + '</div>' : '') +
    '<div class="hint" style="margin-top:8px">报告生成于 ' + esc(r.generated_at || '') + '，只读汇总，不影响正文。</div>';
}

// ===== 角色认知账本 =====
let _knSeq = 0;
async function loadKnowledgeLedger() {
  if (!currentProject) return;
  const box = document.getElementById('knowledgeBox');
  if (!box) return;
  const seq = ++_knSeq;
  const beforeInp = document.getElementById('knowledgeBefore');
  const before = Number((beforeInp && beforeInp.value) || 0);
  box.innerHTML = '加载角色认知账本…';
  try {
    const url = '/api/projects/' + encodeURIComponent(currentProject) + '/knowledge' + (before > 0 ? ('?before_chapter=' + before) : '');
    const r = await api(url);
    if (seq !== _knSeq) return;
    renderKnowledgeLedger(r);
  } catch (e) {
    if (seq === _knSeq) box.innerHTML = '<span class="hint">读取认知账本失败：' + esc(e.message || e) + '</span>';
  }
}

function renderKnowledgeLedger(r) {
  const box = document.getElementById('knowledgeBox');
  if (!box) return;
  const groups = (r && r.grouped) || [];
  if (!groups.length) {
    box.innerHTML = '<div class="hint">' + ((r && r.before_chapter) ? ('截至第 ' + esc(r.before_chapter) + ' 章开始前，还没有角色认知记录。') : '还没有角色认知记录；写完一章会自动从人物状态派生，也可以在下面手动补充。') + '</div>';
    return;
  }
  const head = (r && r.before_chapter)
    ? '<div class="hint" style="margin-bottom:8px">只显示截至第 ' + esc(r.before_chapter) + ' 章开始前角色已知的信息（共 ' + (Number(r.total) || 0) + ' 条）。</div>'
    : '<div class="hint" style="margin-bottom:8px">共 ' + (Number(r.total) || 0) + ' 条：自动条目来自每章人物状态 + 原文证据；手动条目从标注章号之后（下一章）起生效，章号留空则记在最新已写章末。</div>';
  let html = head;
  groups.forEach(g => {
    html += '<div style="margin-top:10px"><b>' + esc(g.character) + '</b> <span class="hint">(' + (g.items || []).length + ')</span>';
    (g.items || []).forEach(it => {
      const src = it.source === 'manual' ? '手动' : '自动';
      const kidEnc = encodeURIComponent(String(it.id || ''));
      html += '<div style="margin-top:5px;padding:7px 8px;background:var(--bg);border:1px solid var(--border);border-radius:8px">' +
        '<div style="color:var(--text);line-height:1.55">' + esc(it.fact || '') + '</div>' +
        '<div class="hint" style="margin-top:3px">第 ' + esc(it.chapter) + ' 章末起已知 · ' + src +
          (it.quote ? (' · 原文：' + esc(it.quote)) : '') +
          (it.id ? (' <button type="button" class="btn btn-ghost" style="padding:2px 8px;font-size:12px;margin-left:6px" onclick="deleteKnowledgeEntry(\'' + kidEnc + '\')">删除</button>') : '') +
        '</div></div>';
    });
    html += '</div>';
  });
  box.innerHTML = html;
}

async function addKnowledgeEntry() {
  if (!currentProject) return;
  const charInp = document.getElementById('knowledgeCharacter');
  const factInp = document.getElementById('knowledgeFact');
  const chInp = document.getElementById('knowledgeChapter');
  const character = (charInp && charInp.value || '').trim();
  const fact = (factInp && factInp.value || '').trim();
  const chapter = Number((chInp && chInp.value) || 0);
  if (!character) { toast('先填角色名', 'err'); return; }
  if (!fact) { toast('先填这个角色知道了什么', 'err'); return; }
  try {
    await api('/api/projects/' + encodeURIComponent(currentProject) + '/knowledge', {
      method: 'POST',
      body: JSON.stringify({ character: character, fact: fact, chapter: chapter || 0 })
    });
    if (charInp) charInp.value = '';
    if (factInp) factInp.value = '';
    if (chInp) chInp.value = '';
    toast('已加入角色认知账本', 'ok');
    await loadKnowledgeLedger();
  } catch (e) {
    toast('添加失败：' + (e.message || e), 'err');
  }
}

async function deleteKnowledgeEntry(kidEnc) {
  if (!currentProject) return;
  const kid = decodeURIComponent(String(kidEnc || ''));
  if (!kid) return;
  const ok = await myConfirm('删除后，之后写的章节不会再看到这条角色认知；重写该章时自动条目可能再次被识别。确定删除？', '删除角色认知');
  if (!ok) return;
  try {
    await api('/api/projects/' + encodeURIComponent(currentProject) + '/knowledge/' + encodeURIComponent(kid), { method: 'DELETE' });
    toast('已删除这条角色认知', 'ok');
    await loadKnowledgeLedger();
  } catch (e) {
    toast('删除失败：' + (e.message || e), 'err');
  }
}

// ===== 章节分支 What-if =====
let _branchSeq = 0;
async function loadBranches() {
  if (!currentProject) return;
  const box = document.getElementById('branchBox');
  if (!box) return;
  const seq = ++_branchSeq;
  const inp = document.getElementById('branchChapter');
  let ch = Number((inp && inp.value) || 0);
  box.innerHTML = '加载分支版本…';
  try {
    if (!ch) {
      const cs = await api('/api/projects/' + encodeURIComponent(currentProject) + '/chapters');
      if (seq !== _branchSeq) return;
      const list = (cs && cs.chapters) || [];
      if (list.length) ch = Math.max.apply(null, list.map(c => Number(c.num) || 0));
      if (inp && ch && !inp.value) inp.value = ch;
    }
    const r = await api('/api/projects/' + encodeURIComponent(currentProject) + '/branches?chapter=' + (ch || 0));
    if (seq !== _branchSeq) return;
    renderBranches(r, ch);
  } catch (e) {
    if (seq === _branchSeq) box.innerHTML = '<span class="hint">读取分支版本失败：' + esc(e.message || e) + '</span>';
  }
}

function renderBranches(r, ch) {
  const box = document.getElementById('branchBox');
  if (!box) return;
  const list = (r && r.branches) || [];
  if (!list.length) {
    box.innerHTML = '<div class="hint">' + (ch ? ('第 ' + esc(ch) + ' 章还没有分支版本。') : '还没有分支版本。') + '写一个 What-if 假设，生成一版对照思路吧。</div>';
    return;
  }
  let html = '<div class="hint" style="margin-bottom:8px">共 ' + list.length + ' 个分支版本（只读对照，不改主线）。</div>';
  list.forEach(b => {
    const id = String(b.id || '');
    const idEnc = encodeURIComponent(id);
    const acc = b.acceptance;
    const accTxt = acc ? (' · 验收 ' + (Number(acc.score) || 0) + '/' + (Number(acc.total) || 0) + (acc.pass ? '（通过）' : '（有未过项）')) : '';
    html += '<div style="margin-top:8px;padding:9px 10px;background:var(--bg);border:1px solid var(--border);border-radius:8px" data-branch="' + esc(id) + '">' +
      '<div style="display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap">' +
        '<b style="color:var(--text)">' + esc(b.title || '未命名分支') + '</b>' +
        (b.outdated ? '<span class="hint" style="color:var(--orange)">主线原文已变化</span>' : '') +
      '</div>' +
      '<div class="hint" style="margin-top:3px">分支假设：' + esc(b.instruction || '') + '</div>' +
      '<div class="hint" style="margin-top:3px">' + (Number(b.words) || 0) + ' 字 · 基于第 ' + esc(b.chapter) + ' 章主线 · ' + esc(String(b.created_at || '').replace('T', ' ')) + accTxt + '</div>' +
      '<div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap">' +
        '<button type="button" class="btn btn-ghost" style="padding:4px 9px;font-size:12px" onclick="viewBranch(\'' + idEnc + '\',\'content\')">查看全文</button>' +
        '<button type="button" class="btn btn-ghost" style="padding:4px 9px;font-size:12px" onclick="viewBranch(\'' + idEnc + '\',\'compare\')">与主线对照</button>' +
        '<button type="button" class="btn btn-ghost" style="padding:4px 9px;font-size:12px" onclick="deleteBranch(\'' + idEnc + '\')">删除分支</button>' +
      '</div>' +
      '<div id="branchDetail_' + esc(id) + '" style="margin-top:7px"></div>' +
    '</div>';
  });
  box.innerHTML = html;
}

async function generateBranch() {
  if (!currentProject) return;
  const ideaInp = document.getElementById('branchIdea');
  const chInp = document.getElementById('branchChapter');
  const box = document.getElementById('branchBox');
  const instruction = (ideaInp && ideaInp.value || '').trim();
  if (!instruction) { toast('先写清楚 What-if 假设', 'err'); return; }
  try {
    let ch = Number((chInp && chInp.value) || 0);
    if (!ch) {
      const cs = await api('/api/projects/' + encodeURIComponent(currentProject) + '/chapters');
      const list = (cs && cs.chapters) || [];
      ch = list.length ? Math.max.apply(null, list.map(c => Number(c.num) || 0)) : 0;
      if (ch && chInp) chInp.value = ch;
    }
    if (!ch) { toast('还没有已落库章节，先写完一章再试分支', 'err'); return; }
    if (box) box.innerHTML = '正在按假设写第 ' + esc(ch) + ' 章的分支版本（只写分支，不改主线）…';
    const r = await api('/api/projects/' + encodeURIComponent(currentProject) + '/branches', {
      method: 'POST',
      body: JSON.stringify({ chapter: ch, instruction: instruction })
    });
    if (r && r.ok) {
      if (ideaInp) ideaInp.value = '';
      toast('分支版本已生成，主线正文和设定未改动', 'ok');
    }
  } catch (e) {
    toast('生成分支失败：' + (e.message || e), 'err');
  }
  await loadBranches();
}

async function viewBranch(idEnc, mode) {
  if (!currentProject) return;
  const bid = decodeURIComponent(String(idEnc || ''));
  const box = document.getElementById('branchDetail_' + bid);
  if (!box) return;
  const m = mode === 'compare' ? 'compare' : 'content';
  if (box.dataset.open === m) { box.innerHTML = ''; box.dataset.open = ''; return; }
  box.dataset.open = m;
  box.innerHTML = '加载分支全文…';
  try {
    const r = await api('/api/projects/' + encodeURIComponent(currentProject) + '/branches/' + encodeURIComponent(bid));
    const b = r.branch || {};
    const main = r.mainline || {};
    const contentHtml = '<div style="white-space:pre-wrap;line-height:1.75;color:var(--text);max-height:300px;overflow:auto;padding:8px;border:1px solid var(--border);border-radius:8px;background:var(--card)">' + esc(b.content || '') + '</div>';
    if (m === 'compare') {
      box.innerHTML =
        '<div class="hint" style="margin-bottom:4px">分支版本 · ' + (Number(b.words) || 0) + ' 字' + (b.outdated ? '（主线原文在本分支创建后已改动，对照仅供参考）' : '') + '</div>' + contentHtml +
        '<div class="hint" style="margin:10px 0 4px">当前主线第 ' + esc(main.chapter || b.chapter) + ' 章《' + esc(main.title || '') + '》· ' + (Number(main.words) || 0) + ' 字 · 分支未改动它</div>' +
        '<div style="white-space:pre-wrap;line-height:1.75;color:var(--text2);max-height:260px;overflow:auto;padding:8px;border:1px solid var(--border);border-radius:8px;background:var(--card)">' + esc(main.content || '') + '</div>';
    } else {
      const acc = b.acceptance;
      box.innerHTML =
        '<div class="hint" style="margin-bottom:4px">' + (Number(b.words) || 0) + ' 字' + (acc ? (' · 验收 ' + (Number(acc.score) || 0) + '/' + (Number(acc.total) || 0)) : '') + ' · 只存在于分支目录</div>' +
        contentHtml;
    }
  } catch (e) {
    box.innerHTML = '<span class="hint">读取失败：' + esc(e.message || e) + '</span>';
    box.dataset.open = '';
  }
}

async function deleteBranch(idEnc) {
  if (!currentProject) return;
  const bid = decodeURIComponent(String(idEnc || ''));
  if (!bid) return;
  const ok = await myConfirm('确定删除这个分支版本？主线正文、设定事实源和备份都不会受任何影响。', '删除分支版本');
  if (!ok) return;
  try {
    await api('/api/projects/' + encodeURIComponent(currentProject) + '/branches/' + encodeURIComponent(bid), { method: 'DELETE' });
    toast('分支版本已删除', 'ok');
    await loadBranches();
  } catch (e) {
    toast('删除失败：' + (e.message || e), 'err');
  }
}

// 进度 EventSource：进入项目/打开控制台时确保已连接，后台常驻，切换页面不关闭
function initEventSource() {
  if (!currentProject || window._es) return;
  // 如果还没有 EventSource，就创建一个（一直在后台运行，切换页面不关闭）
  if (!window._es) {
    const es = new EventSource('/api/projects/' + encodeURIComponent(currentProject) + '/stream');
    window._es = es;
    es.onerror = function() {
      const statusIcon = document.getElementById('statusIcon');
      if (statusIcon) statusIcon.innerHTML = '<span style="color:var(--orange);font-size:12px">连接断开，正在自动重连…</span>';
    };
    es.onopen = function() {
      // 不要清空！保留历史日志
    };

    // 刷新页面后，显示当前进度
    fetch('/api/projects/' + encodeURIComponent(currentProject) + '/progress')
      .then(r => r.json())
      .then(p => {
        const progressText = document.getElementById('progressText');
        const progressBar = document.getElementById('progressBar');
        const doneN = Number(p.written_chapters || 0);
        const totalN = Number(p.total_chapters || 100);
        if (progressBar) progressBar.style.width = Math.round(doneN / Math.max(1, totalN) * 100) + '%';
        if (progressText) {
          progressText.textContent = (p.status === 'running')
            ? `正在写第 ${p.current_chapter || 1} 章 · 已落库 ${doneN} / ${totalN} 章`
            : `已落库 ${doneN} 章 / 共 ${totalN} 章`;
        }
        renderTokenUsage(p.token_usage);
      })
      .catch(() => {});
    es.onmessage = function(e) {
      const data = JSON.parse(e.data);
      if (data.done) {
        es.close(); window._es = null;
        // 流结束时把最终状态同步到控制台，避免暂停/报错/完成后界面还停在“正在写入”
        const _proj = currentProject;
        fetch('/api/projects/' + encodeURIComponent(_proj) + '/progress').then(r => r.ok ? r.json() : null).then(pr => {
          if (!pr || _proj !== currentProject) return;
          const doneN = Number(pr.written_chapters || 0), totalN = Number(pr.total_chapters || 0) || 100;
          const bar = document.getElementById('progressBar');
          if (bar) bar.style.width = Math.min(100, Math.round(doneN / Math.max(1, totalN) * 100)) + '%';
          const txt = document.getElementById('progressText');
          if (txt) {
            const _awaiting = String(pr.current_step || '') === 'awaiting_truth_confirm';
            const label = _awaiting ? '等你确认设定' : (pr.status === 'completed' ? '全书已完成' : (pr.status === 'paused' || pr.status === 'stopped' ? '已暂停' : (pr.status === 'error' ? '生成中断' : '任务已结束')));
            txt.textContent = `${label} · 已落库 ${doneN} / ${totalN} 章`;
          }
          const si = document.getElementById('statusIcon');
          if (si) si.innerHTML = pr.status === 'completed' ? '已完成' : (pr.status === 'error' ? '<span style="color:var(--red);font-size:12px">生成中断</span>' : '<span style="font-size:12px;color:var(--text-dim)">已暂停</span>');
          renderTokenUsage(pr.token_usage);
          if (typeof loadTruthDiff === 'function') loadTruthDiff();
          if (typeof loadProjects === 'function') loadProjects();
        }).catch(() => {});
        return;
      }
      
      // 获取 DOM 元素（先判断是否存在）
      const logBox = document.getElementById('logBox');
      const statusIcon = document.getElementById('statusIcon');
      const progressBar = document.getElementById('progressBar');
      const progressText = document.getElementById('progressText');
      const etaInfo = document.getElementById('etaInfo');
      const wordCount = document.getElementById('wordCount');
      const speedInfo = document.getElementById('speedInfo');
      
      // 状态图标
      const icons = {
        writing: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2"><path d="M12 20h9M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg> 正在写入',
        step: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2"><circle cx="12" cy="12" r="3"/><path d="M12 1v6m0 10v6m11-11h-6m-10 0H1"/></svg> 处理中',
        warning: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#e4883f" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/></svg> 警告',
        error: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#e74c3c" stroke-width="2"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg> 错误',
        completed: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg> 完成',
      };
      const icon = icons[data.type] || icons.step;
      if (statusIcon) statusIcon.innerHTML = icon;
      
      // 进度条
      if (data.chapter) {
        // 从后端拿最新total_chapters
        fetch(`/api/projects/${currentProject}/progress`).then(r=>r.json()).then(pr=>{
          const total = pr.total_chapters || 100;
          const savedN = Number(pr.written_chapters || 0);
          const pct = Math.round(savedN / Math.max(1, total) * 100);
          if (progressBar) progressBar.style.width = pct + '%';
          const _tk = pr.token_usage && pr.token_usage.total_tokens ? ` · 累计 Token ${pr.token_usage.total_tokens}` : '';
          if (progressText) progressText.textContent = `正在写第 ${data.chapter} 章 · 已落库 ${savedN} / ${total} 章${_tk}`;
          renderTokenUsage(pr.token_usage);
          // 计算预计剩余时间（用已完成章节的平均时间）
          if (window._chapterTimes && window._chapterTimes.length >= 2) {
            const avgTime = window._chapterTimes.reduce((a,b)=>a+b, 0) / window._chapterTimes.length;
            const remaining = total - data.chapter;
            if (remaining > 0 && avgTime > 0) {
              const eta = remaining * avgTime;
              let etaText;
              if (eta < 60) etaText = `${Math.round(eta)} 分钟`;
              else if (eta < 1440) etaText = `${(eta/60).toFixed(1)} 小时`;
              else etaText = `${(eta/1440).toFixed(1)} 天`;
              if (etaInfo) etaInfo.textContent = `预计剩余：${remaining} 章 ≈ ${etaText}`;
            }
          }
        });
      }
      if (data.type === 'writing') {
        if (wordCount) wordCount.textContent = `本章已写 ${data.chars} 字`;
        // 记录章节开始时间
        if (!window._chapterStart || window._lastChapter != data.chapter) {
          window._chapterStart = Date.now();
          window._lastChapter = data.chapter;
        }
        // 计算实时速度（最近30秒的平均速度）
        const now = Date.now();
        if (!window._speedHistory) window._speedHistory = [];
        window._speedHistory.push({time: now, chars: data.chars});
        // 只保留最近30秒的数据
        window._speedHistory = window._speedHistory.filter(p => now - p.time < 30000);
        if (window._speedHistory.length >= 2) {
          const first = window._speedHistory[0];
          const lastPoint = window._speedHistory[window._speedHistory.length - 1];
          const dt = (lastPoint.time - first.time) / 1000 / 60; // 分钟
          const dc = lastPoint.chars - first.chars;
          if (dt > 0.1 && dc > 0) {
            const speed = Math.round(dc / dt);
            if (speedInfo) speedInfo.textContent = `速度：${speed} 字/分钟`;
          }
        }
        
        // 如果最后一条日志是本章的"已写 XXX 字"，就更新它，不要新增
        if (logBox) {
          const lastLog = logBox.lastChild;
          if (lastLog && lastLog.classList && lastLog.classList.contains('log-writing')) {
            const writingIcon = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><path d="M12 20h9M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>';
            lastLog.innerHTML = writingIcon + `[${esc(data.ts || '')}] 已写 ${Number(data.chars) || 0} 字`;
            return;
          }
        }
      }
      // 章节完成时，记录章节用时
      if (data.type === 'done' && window._chapterStart) {
        const elapsed = (Date.now() - window._chapterStart) / 1000 / 60; // 分钟
        if (elapsed > 0.1) {
          if (!window._chapterTimes) window._chapterTimes = [];
          window._chapterTimes.push(elapsed);
          // 只保留最近10章的数据
          if (window._chapterTimes.length > 10) window._chapterTimes.shift();
        }
        // 清空速度显示
        if (speedInfo) speedInfo.textContent = '';
        window._speedHistory = [];
      }
      if (logBox) {
        // 实时消息与上一条完全相同（例如历史里刚加载过）就跳过，避免重复刷屏
        const liveMsg = data.msg || data.message || data.error || '';
        if (data.type !== 'writing' && liveMsg) {
          const last = logBox.lastElementChild;
          const lastMsg = last && last.dataset ? (last.dataset.msg || '') : '';
          if (lastMsg && lastMsg.trim() === liveMsg.trim()) return;
        }
        const div = document.createElement('div');
        div.className = 'log-line log-' + (data.type || data.stage || 'step');
        if (data.chapter) div.dataset.ch = data.chapter;
        if (liveMsg) div.dataset.msg = liveMsg;
        
        // 根据 type 自动显示 SVG 图标
        const icons = {
          step: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><circle cx="12" cy="12" r="3"/></svg>',
          processing: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#e4883f" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg>',
          warning: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#e4883f" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/></svg>',
          error: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#e74c3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>',
          writing: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><path d="M12 20h9M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>',
          status: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#8aae3c" stroke-width="2" style="display:inline;vertical-align:middle;margin-right:4px"><polygon points="5,3 19,12 5,21"/></svg>',
        };
        const icon = icons[data.type || data.stage] || icons.step;
        
        // 读取 message 字段（不是 msg）
        const msg = data.msg || data.message || data.error || '';
        
        // 加上时间：优先用 data.ts（实时事件），否则用 data.created_at（历史日志）
        let time = data.ts || '';
        if (!time && data.created_at) {
          time = data.created_at.substring(11, 19);
        }
        
        div.innerHTML = icon + `[${esc(time)}] ${esc(msg)}`;
        if (data.type === 'writing') div.innerHTML = icons.writing + `已写 ${Number(data.chars) || 0} 字`;
        logBox.appendChild(div);
        // 只保留最近 100 条日志，避免 DOM 太多导致卡死
        while (logBox.children.length > 100) {
          logBox.removeChild(logBox.firstChild);
        }
        logBox.scrollTop = logBox.scrollHeight;
      }
    };
  }
}

/* ==================== 阅读 ==================== */
let currentChapter = 0;
let currentReadBook = '';   // 书架里正在读的书
let _chapterMax = 0;        // 当前书最大章号
let _chapterNums = [];      // 章号序列（可能有缺号，翻页按序列走）

function _readerShell() { return document.getElementById('readerShell'); }
function _setReaderFull(on) { document.body.classList.toggle('reader-full', !!on); }
function _isPhone() { return window.matchMedia('(max-width: 768px)').matches; }

let _readSeq = 0;

async function loadRead() {
  const list = document.getElementById('readList');
  const shell = _readerShell();
  if (!list) return;
  const clearBtn = document.getElementById('btnClearShelf');
  if (clearBtn) clearBtn.classList.remove('has-books');
  const seq = ++_readSeq;
  if (shell) { shell.dataset.view = 'shelf'; shell.classList.remove('toc-open'); }
  _setReaderFull(false);
  document.getElementById('tocBook').textContent = '书架';
  document.getElementById('tocSub').textContent = '';
  list.innerHTML = '<div class="toc-loading">加载中…</div>';
  let projects = [];
  try {
    projects = await api('/api/projects');
  } catch (e) {
    if (seq === _readSeq) list.innerHTML = `<div class="toc-err">书架加载失败：${esc(e.message)}</div>`;
    return;
  }
  // 期间用户已经点进某本书，别把目录盖回书架
  if (seq !== _readSeq || (shell && shell.dataset.view !== 'shelf')) return;
  if (clearBtn) clearBtn.classList.toggle('has-books', !!(projects && projects.length));
  if (!projects || !projects.length) {
    list.innerHTML = `<div class="shelf-empty">
        <div class="se-title">还没有书</div>
        <div class="se-tip">去「项目」里新建一本，写完第一章就会出现在这里</div>
      </div>`;
    return;
  }
  const lastBook = localStorage.getItem('last_book');
  const last = projects.find(p => p.name === lastBook);
  let html = '';
  if (last) {
    const pos = Number(localStorage.getItem('read_pos_' + last.name)) || 1;
    const total = _bookChapters(last);
    const pct = total ? Math.min(100, Math.round(pos / total * 100)) : 0;
    html += `<div class="read-continue" onclick="selectBook('${esc(last.name)}')">
        <div class="rc-label">继续阅读</div>
        <div class="rc-title">${esc(last.title || last.name)}</div>
        <div class="rc-meta">第 ${pos} 章 · 共 ${total} 章</div>
        <div class="rc-bar"><i style="width:${pct}%"></i></div>
      </div>`;
  }
  html += '<div class="read-shelf-label">全部作品</div>';
  html += projects.map(p => {
    const total = _bookChapters(p);
    const posed = Number(localStorage.getItem('read_pos_' + p.name)) || 0;
    const pct = total && posed ? Math.min(100, Math.round(posed / total * 100)) : 0;
    return `<div class="shelf-book" onclick="selectBook('${esc(p.name)}')">
        <div class="sb-main">
          <div class="sb-title">${esc(p.title || p.name)}</div>
          <div class="sb-meta">${total} 章 · ${_bookStatusText(p)}</div>
        </div>
        <div class="sb-progress"><i style="width:${pct}%"></i></div>
      </div>`;
  }).join('');
  list.innerHTML = html;
}

async function selectBook(name) {
  currentReadBook = name;
  const seq = ++_readSeq;
  const list = document.getElementById('readList');
  const shell = _readerShell();
  list.innerHTML = '<div class="toc-loading">读目录…</div>';
  let chs = [];
  try {
    const data = await api('/api/projects/' + encodeURIComponent(name) + '/chapters');
    chs = data.chapters || [];
  } catch (e) {
    toast('读取目录失败：' + e.message, 'err');
    if (seq === _readSeq) list.innerHTML = '<div class="toc-err">目录加载失败，点左上角返回重试</div>';
    return;
  }
  if (seq !== _readSeq) return;
  _chapterNums = chs.map(c => Number(c.num)).filter(n => n > 0).sort((a, b) => a - b);
  _chapterMax = _chapterNums.length ? _chapterNums[_chapterNums.length - 1] : 0;
  localStorage.setItem('last_book', name);
  const title = (chs.length && chs[0].book_title) || localStorage.getItem('title_' + name) || name;
  document.getElementById('tocBook').textContent = title;
  document.getElementById('tocSub').textContent = _chapterNums.length + ' 章';
  if (!_chapterNums.length) {
    list.innerHTML = '<div class="shelf-empty"><div class="se-title">这本还没有章节</div><div class="se-tip">写几章再回来读</div></div>';
    if (shell) shell.dataset.view = 'toc';
    return;
  }
  list.innerHTML = chs.map(c => {
    const n = Number(c.num) || 0;
    const words = Number(c.word_count) || 0;
    const title = c.title || '第' + n + '章';
    return `<div class="read-item" id="readItem${n}" data-num="${n}" data-title="${esc(title)}" onclick="loadChapter(${n})">
        <span class="ri-no">${n}</span>
        <span class="ri-title">${esc(title)}</span>
        <span class="ri-wc">${words ? words : '空'}</span>
      </div>`;
  }).join('');
  const si = document.getElementById('tocSearch');
  if (si) si.value = '';
  if (shell) shell.dataset.view = 'toc';
  // 接着上次读到的地方，直接进正文
  const last = parseInt(localStorage.getItem('read_pos_' + name) || '0', 10);
  const target = _chapterNums.indexOf(last) >= 0 ? last : _chapterNums[0];
  await loadChapter(target);
}

// 正文排版：按空行/换行切段落，段首缩进交给 CSS
function renderReadContent(text) {
  const box = document.getElementById('chContent');
  if (!box) return;
  const paras = String(text || '').split(/\n+/).map(s => s.trim()).filter(Boolean);
  box.innerHTML = paras.length
    ? paras.map(p => `<p>${esc(p)}</p>`).join('')
    : '<p class="reading-empty">（这一章还是空的）</p>';
}

async function loadChapter(ch) {
  if (!ch) return;
  const book = currentReadBook || currentProject;
  if (!book) return;
  const scroll = document.getElementById('readerScroll');
  const content = document.getElementById('chContent');
  content.style.opacity = '0.35';
  let c = {};
  try {
    c = await api('/api/projects/' + encodeURIComponent(book) + '/chapters/' + ch);
  } catch (e) {
    content.style.opacity = '1';
    toast('读取章节失败：' + e.message, 'err');
    return;
  }
  currentChapter = ch;
  const idx = _chapterNums.indexOf(ch);
  document.getElementById('chTitle').textContent = c.title || '第' + ch + '章';
  document.getElementById('chSub').textContent = (_chapterNums.length ? (idx + 1) + '/' + _chapterNums.length + ' · ' : '') + (Number(c.word_count) || 0) + ' 字';
  renderReadContent(c.content);
  document.getElementById('chEditArea').value = c.content || '';
  content.style.opacity = '1';
  content.style.display = 'block';
  document.getElementById('chEditArea').style.display = 'none';
  document.getElementById('editActions').style.display = 'none';
  document.getElementById('readerEnd').style.display = 'block';
  // 翻页边界
  const atFirst = idx <= 0, atLast = idx >= _chapterNums.length - 1;
  const prevBtn = document.getElementById('prevCh'), nextBtn = document.getElementById('nextCh');
  if (prevBtn) prevBtn.disabled = atFirst;
  if (nextBtn) nextBtn.disabled = atLast;
  document.getElementById('readerEnd').style.display = atLast ? 'none' : 'block';
  applyReadSettings();
  // 手机端直接进正文；桌面端目录常驻
  const shell = _readerShell();
  if (shell) { shell.classList.remove('toc-open'); if (_isPhone()) { shell.dataset.view = 'read'; _setReaderFull(true); } }
  document.getElementById('readProgress').style.width = '0%';
  if (scroll) scroll.scrollTop = 0;
  document.querySelectorAll('.read-item').forEach(el => el.classList.remove('active'));
  const item = document.getElementById('readItem' + ch);
  if (item) {
    item.classList.add('active');
    if (item.scrollIntoView) item.scrollIntoView({ block: 'center' });
  }
  localStorage.setItem('read_pos_' + book, String(ch));
  if (_isPhone() && navigator.vibrate) { try { navigator.vibrate(6); } catch (e) {} }
}

function filterToc(q) {
  q = (q || '').trim().toLowerCase();
  document.querySelectorAll('#readList .read-item').forEach(el => {
    const hit = !q || el.dataset.num === q || (el.dataset.title || '').toLowerCase().includes(q);
    el.style.display = hit ? '' : 'none';
  });
}

function readerStep(dir) {
  if (!_chapterNums.length) return;
  const i = _chapterNums.indexOf(currentChapter);
  const j = i + dir;
  if (j < 0) { toast('已经是第一章'); return; }
  if (j >= _chapterNums.length) { toast('已经是最后一章'); return; }
  loadChapter(_chapterNums[j]);
}
function prevChapter() { readerStep(-1); }
function nextChapter() { readerStep(1); }

function readerToggleToc() {
  const shell = _readerShell();
  if (!shell) return;
  if (_isPhone()) {
    if (shell.dataset.view === 'read') {
      shell.classList.toggle('toc-open');
    } else if (shell.dataset.view === 'toc') {
      shell.dataset.view = currentChapter ? 'read' : 'toc';
    }
  }
}

function readerBack() {
  const shell = _readerShell();
  if (!shell) return;
  if (shell.classList.contains('toc-open')) { shell.classList.remove('toc-open'); return; }
  if (shell.dataset.view === 'read') { shell.dataset.view = 'toc'; return; }
  if (shell.dataset.view === 'toc') { _setReaderFull(false); loadRead(); return; }
  _setReaderFull(false);
  loadRead();
}

// 手机端阅读页左上角 ←：直接回书架（电脑端该按钮隐藏，仍用目录栏返回）
function readerBackToShelf() {
  const shell = _readerShell();
  if (shell) shell.classList.remove('toc-open');
  _setReaderFull(false);
  currentChapter = 0;
  loadRead();
}

// 阅读进度：滚动到哪算到哪
(function bindReaderProgress() {
  const tick = () => {
    const el = document.getElementById('readerScroll');
    const bar = document.getElementById('readProgress');
    if (!el || !bar) return;
    const max = el.scrollHeight - el.clientHeight;
    const pct = max > 12 ? Math.min(100, Math.max(0, el.scrollTop / max * 100)) : 0;
    bar.style.width = pct.toFixed(1) + '%';
  };
  window.addEventListener('scroll', () => {
    if (document.getElementById('readerScroll')) tick();
  }, { passive: true });
  document.addEventListener('DOMContentLoaded', () => {
    const el = document.getElementById('readerScroll');
    if (el) el.addEventListener('scroll', tick, { passive: true });
  });
  if (document.readyState !== 'loading') {
    const el = document.getElementById('readerScroll');
    if (el) el.addEventListener('scroll', tick, { passive: true });
  }
})();

function exportAll() {
  const book = currentReadBook || currentProject;
  window.location.href = '/api/projects/' + encodeURIComponent(book) + '/export';
}
function exportCurrentChapter() {
  const book = currentReadBook || currentProject;
  if (!currentChapter) return;
  window.location.href = '/api/projects/' + encodeURIComponent(book) + '/export/' + currentChapter;
}
function exportEPUB() { window.location.href = '/api/projects/' + encodeURIComponent(currentReadBook || currentProject) + '/export/epub'; }
async function exportPDF() {
  try {
    const cap = await (await fetch('/api/capabilities')).json();
    if (!cap.pdf_export) {
      toast('当前环境未安装 PDF 组件，请先使用 TXT / EPUB 导出');
      return;
    }
  } catch (e) {}
  window.location.href = '/api/projects/' + encodeURIComponent(currentReadBook || currentProject) + '/export/pdf';
}

// 阅读设置：字号 / 行距 / 主题全部记住
let _readFontSize = parseInt(localStorage.getItem('read_font_size') || (_isPhone() ? '17' : '18'), 10) || 17;
let _readLineHeight = parseFloat(localStorage.getItem('read_line_height') || '1.95') || 1.95;
let _readMode = localStorage.getItem('read_mode') || 'dark';

function applyReadSettings() {
  const card = document.getElementById('chapterCard');
  const content = document.getElementById('chContent');
  const label = document.getElementById('fontSizeLabel');
  if (!content) return;
  content.style.fontSize = _readFontSize + 'px';
  content.style.lineHeight = _readLineHeight;
  if (label) label.textContent = _readFontSize + 'px';
  if (card) card.dataset.mode = _readMode;
  document.querySelectorAll('[data-read-mode]').forEach(b => b.classList.toggle('active', b.dataset.readMode === _readMode));
  document.querySelectorAll('[data-lh]').forEach(b => b.classList.toggle('active', parseFloat(b.dataset.lh) === _readLineHeight));
  const meSize = document.getElementById('meReadFontSizeLabel');
  if (meSize) meSize.textContent = _readFontSize + 'px';
  const meSub = document.getElementById('meReadSub');
  if (meSub) {
    const modeTxt = { light: '日间', sepia: '护眼', dark: '夜间' }[_readMode] || '夜间';
    const lhTxt = Math.abs(_readLineHeight - 1.7) < 0.01 ? '紧凑' : (Math.abs(_readLineHeight - 2.2) < 0.01 ? '宽松' : '标准');
    meSub.textContent = modeTxt + ' · 字号 ' + _readFontSize + ' · ' + lhTxt + '行距';
  }
}

function toggleReadSettings() {
  const panel = document.getElementById('readSettings');
  const more = document.getElementById('readMore');
  if (more) more.classList.remove('open');
  if (panel) panel.classList.toggle('open');
}
function toggleReadMore() {
  const panel = document.getElementById('readMore');
  const set = document.getElementById('readSettings');
  if (set) set.classList.remove('open');
  if (panel) panel.classList.toggle('open');
}

function changeFontSize(delta) {
  _readFontSize = Math.max(14, Math.min(26, _readFontSize + delta));
  localStorage.setItem('read_font_size', String(_readFontSize));
  applyReadSettings();
}

function setLineHeight(v) {
  _readLineHeight = v;
  localStorage.setItem('read_line_height', String(v));
  applyReadSettings();
}

function setReadMode(mode) {
  _readMode = mode;
  localStorage.setItem('read_mode', mode);
  applyReadSettings();
}

function toggleEdit() {
  const ed = document.getElementById('chEditArea');
  const content = document.getElementById('chContent');
  const actions = document.getElementById('editActions');
  const end = document.getElementById('readerEnd');
  const editing = ed.style.display !== 'none';
  if (editing) {
    ed.style.display = 'none';
    content.style.display = 'block';
    actions.style.display = 'none';
    if (end) end.style.display = 'block';
    renderReadContent(ed.value);
  } else {
    ed.style.display = 'block';
    content.style.display = 'none';
    actions.style.display = 'flex';
    if (end) end.style.display = 'none';
    ed.focus();
  }
}
async function saveChapterEdit() {
  // 注意：显示用的是「书架里正在读的书」，保存也必须写回同一本
  const book = currentReadBook || currentProject;
  const title = document.getElementById('chTitle').textContent;
  const content = document.getElementById('chEditArea').value;
  const btns = document.querySelectorAll('#editActions .btn');
  btns.forEach(b => { b.disabled = true; });
  try {
    const r = await api('/api/projects/' + encodeURIComponent(book) + '/chapters/' + currentChapter, {
      method: 'PUT',
      body: JSON.stringify({title, content})
    });
    if (r && r.error) throw new Error(r.error);
    renderReadContent(content);
    toggleEdit();
    toast('已保存');
  } catch (e) {
    toast('保存失败：' + e.message, 'err');
  } finally {
    btns.forEach(b => { b.disabled = false; });
  }
}

// archetype → 图标 + 配色（全局，renderCharGraph 要用）
// 图标来自 Lucide Icons 官方 SVG
const CHAR_STYLE = {
  protagonist:  { color: '#ffd700', bg: '#ffd700', label: '主角',
    icon: '<path d="M11.562 3.266a.5.5 0 0 1 .876 0L15.39 8.87a1 1 0 0 0 1.516.294L21.183 5.5a.5.5 0 0 1 .798.519l-2.834 10.246a1 1 0 0 1-.956.734H5.81a1 1 0 0 1-.957-.734L2.02 6.02a.5.5 0 0 1 .798-.519l4.276 3.664a1 1 0 0 0 1.516-.294z"/><path d="M5 21h14"/>' },
  antagonist:   { color: '#ff5252', bg: '#ff5252', label: '反派',
    icon: '<path d="m12.5 17-.5-1-.5 1h1z"/><path d="M15 22a1 1 0 0 0 1-1v-1a2 2 0 0 0 1.56-3.25 8 8 0 1 0-11.12 0A2 2 0 0 0 8 20v1a1 1 0 0 0 1 1z"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="12" r="1"/>' },
  family:       { color: '#4fc3f7', bg: '#4fc3f7', label: '家人',
    icon: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>' },
  warrior:      { color: '#ff7043', bg: '#ff7043', label: '武将',
    icon: '<polyline points="14.5 17.5 3 6 3 3 6 3 17.5 14.5"/><line x1="13" x2="19" y1="19" y2="13"/><line x1="16" x2="20" y1="16" y2="20"/><line x1="19" x2="21" y1="21" y2="19"/>' },
  sage:         { color: '#ce93d8', bg: '#ce93d8', label: '谋士/法师',
    icon: '<path d="m21.64 3.64-1.28-1.28a1.21 1.21 0 0 0-1.72 0L2.36 18.64a1.21 1.21 0 0 0 0 1.72l1.28 1.28a1.2 1.2 0 0 0 1.72 0L21.64 5.36a1.2 1.2 0 0 0 0-1.72"/><path d="m14 7 3 3"/><path d="M5 6v4"/><path d="M19 14v4"/><path d="M10 2v2"/><path d="M7 8H3"/><path d="M21 16h-4"/><path d="M11 3H9"/>' },
  noble:        { color: '#ffb74d', bg: '#ffb74d', label: '权贵',
    icon: '<line x1="3" x2="21" y1="22" y2="22"/><line x1="6" x2="6" y1="18" y2="11"/><line x1="10" x2="10" y1="18" y2="11"/><line x1="14" x2="14" y1="18" y2="11"/><line x1="18" x2="18" y1="18" y2="11"/><polygon points="12 2 20 7 4 7"/>' },
  creature:     { color: '#81c784', bg: '#81c784', label: '动物/灵兽',
    icon: '<circle cx="11" cy="4" r="2"/><circle cx="18" cy="8" r="2"/><circle cx="20" cy="16" r="2"/><path d="M9 10a5 5 0 0 1 5 5v3.5a3.5 3.5 0 0 1-6.84 1.045Q6.52 17.48 4.46 16.84A3.5 3.5 0 0 1 5.5 10Z"/>' },
  divine:       { color: '#fff176', bg: '#fff176', label: '神仙',
    icon: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>' },
  demon:        { color: '#9c27b0', bg: '#9c27b0', label: '鬼怪妖魔',
    icon: '<path d="M9 10h.01"/><path d="M15 10h.01"/><path d="M12 2a8 8 0 0 0-8 8v12l3-3 2.5 2.5L12 19l2.5 2.5L17 19l3 3V10a8 8 0 0 0-8-8z"/>' },
  female:       { color: '#f48fb1', bg: '#f48fb1', label: '女性',
    icon: '<path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>' },
  mysterious:   { color: '#b0bec5', bg: '#b0bec5', label: '神秘/危险',
    icon: '<path d="M2.062 12.348a1 1 0 0 1 0-.696 10.75 10.75 0 0 1 19.876 0 1 1 0 0 1 0 .696 10.75 10.75 0 0 1-19.876 0"/><circle cx="12" cy="12" r="3"/>' },
  faction:      { color: '#a5d6a7', bg: '#a5d6a7', label: '势力/组织',
    icon: '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><line x1="4" x2="4" y1="22" y2="15"/>' },
  npc:          { color: '#90a4ae', bg: '#90a4ae', label: '配角',
    icon: '<circle cx="12" cy="8" r="5"/><path d="M20 21a8 8 0 0 0-16 0"/>' },
  plant:        { color: '#66bb6a', bg: '#66bb6a', label: '植物精怪',
    icon: '<path d="M12 5a3 3 0 1 1 3 3m-3-3a3 3 0 1 0-3 3m3-3v1M9 8a3 3 0 1 0 3 3M9 8h1m5 0a3 3 0 1 1-3 3m3-3h-1m-2 3v-1"/><circle cx="12" cy="8" r="2"/><path d="M12 10v12"/><path d="M12 22c4.2 0 7-1.667 7-5-4.2 0-7 1.667-7 5Z"/><path d="M12 22c-4.2 0-7-1.667-7-5 4.2 0 7 1.667 7 5Z"/>' },
  robot:        { color: '#78909c', bg: '#78909c', label: '机械/机器人',
    icon: '<path d="M12 8V4H8"/><rect width="16" height="12" x="4" y="8" rx="2"/><path d="M2 14h2"/><path d="M20 14h2"/><path d="M15 13v2"/><path d="M9 13v2"/>' },
  assassin:     { color: '#546e7a', bg: '#546e7a', label: '刺客',
    icon: '<path d="M10.733 5.076a10.744 10.744 0 0 1 11.205 6.575 1 1 0 0 1 0 .696 10.747 10.747 0 0 1-1.444 2.49"/><path d="M14.084 14.158a3 3 0 0 1-4.242-4.242"/><path d="M17.479 17.499a10.75 10.75 0 0 1-15.417-5.151 1 1 0 0 1 0-.696 10.75 10.75 0 0 1 4.446-5.143"/><path d="m2 2 20 20"/>' },
  merchant:     { color: '#ffca28', bg: '#ffca28', label: '商人',
    icon: '<path d="M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4Z"/><path d="M3 6h18"/><path d="M16 10a4 4 0 0 1-8 0"/>' },
  healer:       { color: '#f06292', bg: '#f06292', label: '医生/治疗',
    icon: '<path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.3 1.5 4.05 3 5.5l7 7Z"/><path d="M3.22 12H9.5l.5-1 2 4.5 2-7 1.5 3.5h5.27"/>' },
  artisan:      { color: '#a1887f', bg: '#a1887f', label: '工匠/炼器',
    icon: '<path d="m15 12-8.373 8.373a1 1 0 1 1-3-3L12 9"/><path d="m18 15 4-4"/><path d="m21.5 11.5-1.914-1.914A2 2 0 0 1 19 8.172V7l-2.26-2.26a6 6 0 0 0-4.202-1.756L9 2.96l.92.82A6.18 6.18 0 0 1 12 8.4V10l2 2h1.172a2 2 0 0 1 1.414.586L18.5 14.5"/>' },
  elf:          { color: '#b9f6ca', bg: '#b9f6ca', label: '精灵',
    icon: '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/><path d="M20 3v4"/><path d="M22 5h-4"/><path d="M4 17v2"/><path d="M5 18H3"/>' },
  dragon:       { color: '#ef5350', bg: '#ef5350', label: '龙族',
    icon: '<path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/>' },
  elemental:    { color: '#4dd0e1', bg: '#4dd0e1', label: '元素生物',
    icon: '<path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z"/>' },
  undead:       { color: '#9e9e9e', bg: '#9e9e9e', label: '亡灵/僵尸',
    icon: '<circle cx="12" cy="12" r="10"/><path d="M12 8v4l2 2"/>' },
  vampire:      { color: '#880e4f', bg: '#880e4f', label: '吸血鬼',
    icon: '<path d="M12 2L4 7v6c0 5 3.5 9.5 8 11 4.5-1.5 8-6 8-11V7l-8-5z"/>' },
  orc:          { color: '#558b2f', bg: '#558b2f', label: '兽人',
    icon: '<path d="M3 21h18M5 21V7l7-4 7 4v14"/><path d="M9 21v-6h6v6"/>' },
  giant:        { color: '#6d4c41', bg: '#6d4c41', label: '巨人',
    icon: '<circle cx="12" cy="4" r="2"/><path d="M12 6v10"/><path d="M8 10h8"/><path d="M6 21l2-5h8l2 5"/>' },
  fairy:        { color: '#f8bbd0', bg: '#f8bbd0', label: '精灵/仙子',
    icon: '<path d="M12 2C8 6 6 10 6 14a6 6 0 0 0 12 0c0-4-2-8-6-12z"/>' },
};

async function loadCharacters() {
  if (!currentProject) return;
  const chars = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/characters')).json();
  // 从 canon 读主角/反派名
  let protagName = '', villainName = '';
  try {
    const canon = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/settings')).json();
    protagName = (canon.protagonist_name || '').trim();
    const villainDesc = (canon.villain || '').trim();
    const kin = villainDesc.match(/之[侄孙子徒][——\s]*([一-龥]{2,3})/);
    if (kin) villainName = kin[1];
    else {
      const dash = villainDesc.split(/[——\-]/).pop() || '';
      const m = dash.match(/^([一-龥]{2,3})/);
      if (m) villainName = m[0];
    }
  } catch (e) {}
  const tagged = chars.map(c => {
    let role = c.role_type || 'support';
    if (protagName && c.name.includes(protagName)) role = 'protagonist';
    else if (villainName && c.name.includes(villainName)) role = 'antagonist';
    return { ...c, _role: role };
  });

  // archetype → 图标 + 配色已提到全局 CHAR_STYLE
  window._allChars = tagged;
  
  // 加载所有关系
  try {
    const relData = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/all-relationships')).json();
    window._allRelationships = relData.relationships || [];
  } catch(e) {
    window._allRelationships = [];
  }
  
  renderCharGraph();
  drawCharRelationGraph();
}

let _charGraphScale = 1;
let _charGraphOffsetX = 0;
let _charGraphOffsetY = 0;

function drawCharRelationGraph() {
  const canvas = document.getElementById('charRelationCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  
  const render = () => {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0a0a14';
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
    
    ctx.save();
    ctx.translate(_charGraphOffsetX, _charGraphOffsetY);
    ctx.scale(_charGraphScale, _charGraphScale);
    
    const chars = window._allChars || [];
    if (!chars.length) {
      ctx.fillStyle = '#888';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('还没有人物数据', W/2, H/2);
      ctx.restore();
      return;
    }
    
    // 主角在中间
    const protagonist = chars.find(c => c._role === 'protagonist') || chars[0];
    const cx = W / 2, cy = H / 2;
    
    // 其他角色在周围
    const others = chars.filter(c => c !== protagonist);
    const radius = Math.min(W, H) / 3;
    
    const positions = {};
    positions[protagonist.name] = {x: cx, y: cy};
    others.forEach((c, i) => {
      const angle = (i / others.length) * Math.PI * 2 - Math.PI / 2;
      positions[c.name] = {
        x: cx + radius * Math.cos(angle),
        y: cy + radius * Math.sin(angle)
      };
    });
    
    // 画连线
    others.forEach(c => {
      const p1 = positions[protagonist.name];
      const p2 = positions[c.name];
      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.strokeStyle = c._role === 'antagonist' ? '#ff6b6b' : '#4a9eff';
      ctx.lineWidth = 2;
      ctx.stroke();
    });
    
    // 画节点
    chars.forEach(c => {
      const p = positions[c.name];
      ctx.beginPath();
      ctx.arc(p.x, p.y, 20, 0, Math.PI * 2);
      ctx.fillStyle = c._role === 'protagonist' ? '#8a9e3c' : c._role === 'antagonist' ? '#ff6b6b' : '#4a9eff';
      ctx.fill();
      ctx.strokeStyle = '#fff';
      ctx.lineWidth = 2;
      ctx.stroke();
      
      // 画名字（根据角度调整位置）
      ctx.fillStyle = '#fff';
      ctx.font = '10px sans-serif';
      ctx.textAlign = 'center';
      
      const angle = Math.atan2(p.y - cy, p.x - cx);
      const nameX = p.x + Math.cos(angle) * 40;
      const nameY = p.y + Math.sin(angle) * 40;
      ctx.fillText(c.name, nameX, nameY);
    });
    
    // 保存节点位置用于点击检测
    window._charNodes = chars.map(c => ({ char: c, x: positions[c.name].x, y: positions[c.name].y, r: 20 }));
    
    ctx.restore();
  };
  
  render();
  
  // 缩放（滚轮）
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    _charGraphScale = Math.max(0.5, Math.min(3, _charGraphScale * delta));
    render();
  };
  // 拖拽平移
  let dragging = false, lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => { dragging = true; lastX = e.offsetX; lastY = e.offsetY; };
  canvas.onmousemove = (e) => {
    if (!dragging) return;
    _charGraphOffsetX += e.offsetX - lastX;
    _charGraphOffsetY += e.offsetY - lastY;
    lastX = e.offsetX; lastY = e.offsetY;
    render();
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  // 手机双指捏合缩放
  let lastTouchDist = 0;
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      lastTouchDist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    if (e.touches.length === 2) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      const delta = dist / lastTouchDist;
      _charGraphScale = Math.max(0.5, Math.min(3, _charGraphScale * delta));
      lastTouchDist = dist;
      render();
    } else if (e.touches.length === 1 && dragging) {
      _charGraphOffsetX += e.touches[0].clientX - lastX;
      _charGraphOffsetY += e.touches[0].clientY - lastY;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
      render();
    }
  };
  canvas.ontouchend = () => { dragging = false; };
  
  // 点击节点显示详情
  canvas.onclick = (e) => {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const x = (e.clientX - rect.left) * scaleX;
    const y = (e.clientY - rect.top) * scaleY;
    
    // 转换回世界坐标
    const worldX = (x - _charGraphOffsetX) / _charGraphScale;
    const worldY = (y - _charGraphOffsetY) / _charGraphScale;
    
    // 检测点击了哪个节点
    const nodes = window._charNodes || [];
    const clicked = nodes.find(n => {
      const dx = worldX - n.x;
      const dy = worldY - n.y;
      return Math.sqrt(dx*dx + dy*dy) < n.r;
    });
    
    const detailCard = document.getElementById('charDetailCard');
    const detailContent = document.getElementById('charDetailContent');
    
    if (clicked) {
      const c = clicked.char;
      detailCard.style.display = 'block';
      
      // 找主角
      const protagonist = (window._allChars || []).find(ch => ch._role === 'protagonist');
      
      // 找这个人物和主角的关系
      let relationHtml = '';
      if (protagonist && c.name !== protagonist.name) {
        const rels = window._allRelationships || [];
        const rel = rels.find(r => 
          (r.entity1 === c.name && r.entity2 === protagonist.name) ||
          (r.entity2 === c.name && r.entity1 === protagonist.name)
        );
        if (rel) {
          const relText = {
            'lover': '情侣/恋人',
            'friend': '朋友',
            'enemy': '敌人',
            'family': '家人',
            'mentor': '师徒',
            'ally': '盟友',
          }[rel.relation_type] || rel.relation_type;
          const strength = rel.strength > 0 ? `好感度 +${rel.strength}` : `好感度 ${rel.strength}`;
          relationHtml = `<div style="font-size:12px;margin-top:8px;color:#ff6b6b">和主角关系：${relText}（${strength}）</div>`;
        } else {
          relationHtml = `<div style="font-size:12px;margin-top:8px;color:var(--text-dim)">和主角关系：暂无记录</div>`;
        }
      }
      
      detailContent.innerHTML = `
        <div style="font-size:16px;font-weight:600;color:var(--text)">${c.name}</div>
        <div style="font-size:12px;color:var(--text-dim);margin-top:4px">
          ${c._role === 'protagonist' ? '主角' : c._role === 'antagonist' ? '反派' : '配角'} · 第${c.first_chapter || 0}章出场
        </div>
        ${relationHtml}
        ${c.description ? `<div style="font-size:13px;margin-top:8px;line-height:1.6;color:var(--text)">${c.description}</div>` : ''}
        ${c.status ? `<div style="font-size:12px;margin-top:8px;color:var(--text-dim)">状态：${c.status}</div>` : ''}
      `;
    } else {
      detailCard.style.display = 'none';
    }
  };
}

function renderCharGraph() {
  const all = window._allChars || [];
  const q = (document.getElementById('charSearch')?.value || '').toLowerCase();
  const filter = document.getElementById('charFilter')?.value || 'all';
  const filtered = all.filter(c => {
    if (q && !c.name.toLowerCase().includes(q)) return false;
    if (filter === 'all') return true;
    if (filter === 'main') return c._role === 'protagonist' || c._role === 'antagonist';
    return (c.archetype || 'npc') === filter;
  });

  // 排序：主角在最上面，然后是反派，然后是其他人
  const sorted = filtered.sort((a, b) => {
    const roleOrder = { protagonist: 0, antagonist: 1 };
    const aOrder = roleOrder[a._role] || 2;
    const bOrder = roleOrder[b._role] || 2;
    if (aOrder !== bOrder) return aOrder - bOrder;
    // 同角色类型按 first_chapter 升序
    return (a.first_chapter || 0) - (b.first_chapter || 0);
  });

  const isDead = (c) => {
    const t = (c.state || '') + (c.notes || '');
    return /死|尸|消散|静止|击杀|陨落|寂灭|陨落|殒|亡/.test(t);
  };
  const card = (c) => {
    const s = c._role === 'protagonist' || c._role === 'antagonist' ? CHAR_STYLE[c._role] : (CHAR_STYLE[c.archetype] || CHAR_STYLE.npc);
    const dead = isDead(c);
    return `<div style="background:rgba(0,0,0,0.2);border:1px solid var(--border);border-left:3px solid ${s.color};border-radius:12px;padding:12px;transition:all 0.2s;${dead?'opacity:0.6;':''}" onmouseover="this.style.borderColor='var(--accent)'" onmouseout="this.style.borderColor='var(--border)'">
      <div style="display:flex;align-items:center;gap:10px">
        <div style="width:36px;height:36px;border-radius:50%;background:${s.bg};display:flex;align-items:center;justify-content:center;color:white;flex-shrink:0">
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${s.icon}</svg>
        </div>
        <div style="flex:1;min-width:0">
          <div style="font-weight:600;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${c.name}</div>
          <div style="font-size:11px;color:${s.color};margin-top:2px">${s.label} · 第${c.first_chapter||0}章出场</div>
        </div>
      </div>
      <div style="margin-top:6px;display:flex;align-items:center;gap:8px">
        <span style="font-size:10px;padding:2px 8px;border-radius:10px;${dead?'background:rgba(255,107,107,0.15);color:#ff6b6b;':'background:rgba(106,191,105,0.15);color:#6abf69;'}">${dead?'死亡':'存活'}</span>
        ${!dead ? `<button onclick="editCharacter('${c.id}')" style="padding:2px 8px;font-size:11px;background:var(--bg);border:1px solid var(--border);border-radius:6px;color:var(--text);cursor:pointer">编辑</button>` : ''}
      </div>
      ${c.state ? `<div style="font-size:11px;color:var(--text-dim);margin-top:6px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${c.state}</div>` : ''}
    </div>`;
  };

  document.getElementById('charGraph').innerHTML = sorted.length
    ? sorted.map(card).join('')
    : '<p style="color:var(--text-dim);grid-column:1/-1">没有匹配的人物</p>';
}

async function editCharacter(cid) {
  // 找到这个人物
  const c = (window._allChars || []).find(x => x.id === cid);
  if (!c) return;
  
  // 直接用原来的 modal
  const modalOverlay = document.getElementById('modalOverlay');
  const modalBox = modalOverlay.querySelector('div');
  
  modalBox.innerHTML = `
    <div id="modalTitle" style="font-size:16px;font-weight:600;margin-bottom:12px">编辑人物：${c.name}</div>
    
    <label style="display:block;margin-bottom:12px">
      <div style="font-size:12px;color:var(--text-dim);margin-bottom:4px">状态（state）</div>
      <input id="editState" type="text" value="${c.state || ''}" style="width:100%;padding:8px;background:rgba(0,0,0,0.2);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:13px;box-sizing:border-box">
    </label>
    
    <label style="display:block;margin-bottom:12px">
      <div style="font-size:12px;color:var(--text-dim);margin-bottom:4px">备注（notes）</div>
      <textarea id="editNotes" style="width:100%;padding:8px;background:rgba(0,0,0,0.2);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:13px;min-height:60px;box-sizing:border-box">${c.notes || ''}</textarea>
    </label>
    
    <label style="display:block;margin-bottom:16px">
      <div style="font-size:12px;color:var(--text-dim);margin-bottom:4px">最后出场章节（last_chapter）</div>
      <input id="editLastChapter" type="number" value="${c.last_chapter || 0}" style="width:100%;padding:8px;background:rgba(0,0,0,0.2);border:1px solid var(--border);border-radius:8px;color:var(--text);font-size:13px;box-sizing:border-box">
    </label>
    
    <div style="display:flex;gap:8px;justify-content:flex-end">
      <button id="editCancel" style="padding:8px 16px;background:transparent;border:1px solid var(--border);border-radius:8px;color:var(--text-dim);cursor:pointer;font-size:13px">取消</button>
      <button id="editSave" style="padding:8px 16px;background:var(--accent);border:none;border-radius:8px;color:#0b1008;cursor:pointer;font-size:13px">保存</button>
    </div>
  `;
  
  modalOverlay.style.display = 'flex';
  
  // 取消按钮
  modalBox.querySelector('#editCancel').onclick = () => {
    modalOverlay.style.display = 'none';
  };
  
  // 保存按钮
  modalBox.querySelector('#editSave').onclick = async () => {
    const newState = modalBox.querySelector('#editState').value;
    const newNotes = modalBox.querySelector('#editNotes').value;
    const newLastChapter = parseInt(modalBox.querySelector('#editLastChapter').value) || 0;
    
    try {
      await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/characters/' + cid, {
        method: 'PUT',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({state: newState, notes: newNotes, last_chapter: newLastChapter})
      });
      modalOverlay.style.display = 'none';
      loadCharacters();
    } catch (e) {
      uiAlert('保存失败：' + e.message, '保存失败');
    }
  };
}

let _timelineScale = 1;
let _timelineOffsetX = 0;
let _timelineOffsetY = 0;

async function drawTimeline() {
  const canvas = document.getElementById('timelineCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  
  const data = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')).json();
  const chs = data.chapters || [];
  if (!chs.length) return;
  // 获取时间线事件
  const timeline = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/timeline')).json();
  
  // 根据章节数量动态计算画布宽度
  const step = 80; // 每章之间的距离
  const W = 40 + chs.length * step; // 画布宽度
  const H = 300; // 画布高度
  
  // 设置画布宽度
  canvas.width = W;
  canvas.height = H;
  // 设置 canvas 的 CSS 宽度，让它填满容器
  canvas.style.width = '100%';
  canvas.style.height = 'auto';
  
  const render = () => {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0a0a14';
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
    
    ctx.save();
    ctx.translate(_timelineOffsetX, _timelineOffsetY);
    ctx.scale(_timelineScale, _timelineScale);
    
    // 画主线（上面）
    ctx.strokeStyle = '#8aae3c'; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(20, H/3); ctx.lineTo(W-20, H/3); ctx.stroke();
    // 画伏笔线（下面）
    ctx.strokeStyle = '#4a9eff'; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.moveTo(20, H*2/3); ctx.lineTo(W-20, H*2/3); ctx.stroke();
    // 记录每个点的位置和章节号
    window.timelinePoints = [];
    chs.forEach((c, i) => {
      const x = 30 + i * step;
      window.timelinePoints.push({ x: x, chapter: c.num });
      // 重要性分级：如果有fight事件，用红点
      const events = timeline.filter(e => e.chapter === c.num);
      const hasFight = events.some(e => e.type === 'fight');
      const hasDiscovery = events.some(e => e.type === 'discovery');
      // 主线的点在上面
      if (hasFight) {
        ctx.fillStyle = '#ff6b6b'; // 红点 = 战斗
      } else if (hasDiscovery) {
        ctx.fillStyle = '#ffd93d'; // 黄点 = 发现
      } else {
        ctx.fillStyle = '#b5d96a'; // 绿点 = 普通
      }
      ctx.beginPath(); ctx.arc(x, H/3, 5, 0, Math.PI*2); ctx.fill();
      // 伏笔线的点在下面（蓝色）
      ctx.fillStyle = '#4a9eff';
      ctx.beginPath(); ctx.arc(x, H*2/3, 4, 0, Math.PI*2); ctx.fill();
      // 显示章节号
      ctx.fillStyle = '#888'; ctx.font = '10px sans-serif';
      ctx.fillText(String(c.num), x-4, H/3 + 20);
    });
    
    ctx.restore();
  };
  
  render();
  
  // 缩放（滚轮）
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    _timelineScale = Math.max(0.5, Math.min(5, _timelineScale * delta));
    render();
  };
  // 拖拽平移
  let dragging = false, lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => { dragging = true; lastX = e.offsetX; lastY = e.offsetY; };
  canvas.onmousemove = (e) => {
    if (!dragging) return;
    _timelineOffsetX += e.offsetX - lastX;
    _timelineOffsetY += e.offsetY - lastY;
    lastX = e.offsetX; lastY = e.offsetY;
    render();
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  // 手机双指捏合缩放
  let lastTouchDist = 0;
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      lastTouchDist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    if (e.touches.length === 2) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      const delta = dist / lastTouchDist;
      _timelineScale = Math.max(0.5, Math.min(5, _timelineScale * delta));
      lastTouchDist = dist;
      render();
    } else if (e.touches.length === 1 && dragging) {
      _timelineOffsetX += e.touches[0].clientX - lastX;
      _timelineOffsetY += e.touches[0].clientY - lastY;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
      render();
    }
  };
  canvas.ontouchend = () => { dragging = false; };
  
  // 点击事件
  canvas.onclick = function(e) {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const x = (e.clientX - rect.left) * scaleX;
    const y = (e.clientY - rect.top) * scaleY;
    
    // 转换回世界坐标
    const worldX = (x - _timelineOffsetX) / _timelineScale;
    const worldY = (y - _timelineOffsetY) / _timelineScale;
    
    // 找最近的点
    let nearest = null, minDist = 999;
    window.timelinePoints.forEach(p => {
      const dist = Math.abs(p.x - worldX);
      if (dist < minDist) { minDist = dist; nearest = p; }
    });
    if (nearest) {
      // 显示该章的事件
      const events = timeline.filter(e => e.chapter === nearest.chapter);
      const detailDiv = document.getElementById('timelineDetail');
      if (events.length > 0) {
        let html = '<div style="color:#b5d96a;font-weight:bold;margin-bottom:8px">第' + nearest.chapter + '章</div>';
        events.forEach(ev => {
          // 类型翻译成中文
          const typeMap = {
            'discovery': '发现',
            'transition': '过渡',
            'dialogue': '对话',
            'fight': '战斗'
          };
          const typeName = typeMap[ev.type] || ev.type || '事件';
          html += '<div style="margin-bottom:8px;padding:8px;background:#0a0a14;border-radius:4px">';
          html += '<div style="color:#8aae3c;font-size:11px;margin-bottom:4px">' + typeName + '</div>';
          html += '<div style="margin-bottom:4px">' + (ev.summary || '') + '</div>';
          if (ev.location) html += '<div style="color:#888;font-size:11px">地点：' + ev.location + '</div>';
          if (ev.elapsed) html += '<div style="color:#ffd93d;font-size:11px">时间流逝：' + ev.elapsed + '</div>';
          if (ev.characters && ev.characters.length > 0) html += '<div style="color:#b5d96a;font-size:11px">出场人物：' + ev.characters.join('、') + '</div>';
          html += '</div>';
        });
        detailDiv.innerHTML = html;
      } else {
        detailDiv.innerHTML = '<div style="color:#b5d96a;font-weight:bold">第' + nearest.chapter + '章</div><div>暂无事件数据</div>';
      }
    }
  };
}

async function loadForeshadows() {
  if (!currentProject) { document.getElementById('fsList').innerHTML = '<p style="color:var(--text-dim);padding:20px">请先选择项目</p>'; return; }
  const fs = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/foreshadows')).json();
  const active = fs.filter(f => f.status === 'active');
  const resolved = fs.filter(f => f.status === 'resolved');
  const currentCh = parseInt(document.getElementById('ovCur').textContent) || 0;
  // overdue: 埋了15章以上还没回收
  const overdue = active.filter(f => currentCh - f.plant_chapter > 15);
  const healthy = active.filter(f => currentCh - f.plant_chapter <= 15);

  const render = (list, color, canResolve) => list.length ? list.map(f => `
    <div style="padding:10px;background:var(--bg);border-radius:6px;margin-bottom:8px;font-size:13px;border-left:3px solid ${color}">
      <div>第${f.plant_chapter}章埋${f.resolve_chapter ? ' → 第' + f.resolve_chapter + '章收' : ''}</div>
      <div style="margin-top:4px;color:var(--text)">${f.plant_summary}</div>
      ${f.resolve_summary ? `<div style="margin-top:4px;color:var(--text-dim);font-size:12px">回收：${f.resolve_summary}</div>` : ''}
      ${canResolve ? `<button onclick="resolveForeshadow(${f.id})" style="margin-top:6px;padding:4px 8px;font-size:11px;background:var(--accent);border:none;border-radius:4px;color:#0b1008;cursor:pointer">手动回收</button>` : ''}
    </div>
  `).join('') : '<p style="color:var(--text-dim);font-size:13px">无</p>';

  document.getElementById('fsOverdueList').innerHTML = overdue.length ? overdue.map(f => `
    <div style="padding:10px;background:var(--bg);border-radius:6px;margin-bottom:8px;font-size:13px;border-left:3px solid #ff6b6b">
      <div>第${f.plant_chapter}章埋，已过 ${currentCh - f.plant_chapter} 章还没回收</div>
      <div style="margin-top:4px;color:var(--text)">${f.plant_summary}</div>
    </div>
  `).join('') : '<p style="color:var(--text-dim);font-size:13px">没有即将到期的伏笔，很棒！</p>';

  document.getElementById('fsList').innerHTML = `
    <div style="margin-bottom:12px">
      <button onclick="addForeshadow()" style="padding:8px 16px;background:var(--accent);border:none;border-radius:6px;color:#0b1008;cursor:pointer;font-size:13px">+ 手动加伏笔</button>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:16px">
      <div>
        <div style="font-size:13px;font-weight:600;color:var(--red);margin-bottom:8px"><svg style="width:14px;height:14px;vertical-align:middle" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg> 超期未收（${overdue.length}）</div>
        ${render(overdue, '#ff6b6b', true)}
      </div>
      <div>
        <div style="font-size:13px;font-weight:600;color:var(--orange);margin-bottom:8px"><svg style="width:14px;height:14px;vertical-align:middle" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg> 进行中（${healthy.length}）</div>
        ${render(healthy, '#fdcb6e', true)}
      </div>
      <div>
        <div style="font-size:13px;font-weight:600;color:var(--green);margin-bottom:8px"><svg style="width:14px;height:14px;vertical-align:middle" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> 已回收（${resolved.length}）</div>
        ${render(resolved, '#00b894', false)}
      </div>
    </div>`;
}

async function addForeshadow() {
  const plantChapter = await uiPrompt('从第几章埋这个伏笔？', '1', { title: '埋设伏笔', placeholder: '填章号，例如 12' });
  if (plantChapter === null) return;
  const plantSummary = await uiPrompt('这个伏笔埋的是什么？', '', { title: '埋设伏笔 · 内容', placeholder: '一句话说清，后面回收就照它写', multiline: true });
  if (plantSummary === null) return;
  
  try {
    await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/foreshadow', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({plant_chapter: parseInt(plantChapter), plant_summary: plantSummary})
    });
    loadForeshadows();
    toast('伏笔已记下');
  } catch (e) {
    uiAlert('添加失败：' + e.message, '添加失败');
  }
}

async function resolveForeshadow(fid) {
  const resolveChapter = await uiPrompt('在第几章回收这个伏笔？', '10', { title: '回收伏笔', placeholder: '填章号，例如 18' });
  if (resolveChapter === null) return;
  const resolveSummary = await uiPrompt('打算怎么回收？', '', { title: '回收伏笔 · 方式', placeholder: '一句话说清，别写空', multiline: true });
  if (resolveSummary === null) return;
  
  try {
    await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/foreshadow/' + fid + '/resolve', {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({resolve_chapter: parseInt(resolveChapter), resolve_summary: resolveSummary})
    });
    loadForeshadows();
    toast('已标为回收');
  } catch (e) {
    uiAlert('回收失败：' + e.message, '回收失败');
  }
}

async function loadWritingCalendar() {
  const r = await (await fetch('/api/writing_calendar')).json();
  const calendar = r.calendar || [];
  
  if (calendar.length === 0) {
    document.getElementById('writingCalendar').innerText = '还没有写作记录';
    return;
  }
  
  // 计算总字数和连续打卡天数
  const totalWords = calendar.reduce((sum, d) => sum + d.words, 0);
  
  // 最近7天的写作记录
  const recent7 = calendar.slice(-7);
  let html = `总字数：${(totalWords / 10000).toFixed(1)}万字\n\n`;
  html += `最近7天：\n`;
  recent7.forEach(d => {
    const bar = '█'.repeat(Math.min(20, Math.floor(d.words / 200)));
    html += `${d.date.slice(5)}: ${bar} ${(d.words / 1000).toFixed(1)}k字\n`;
  });
  
  document.getElementById('writingCalendar').innerText = html;
}

async function loadProtagonistView() {
  if (!currentProject) return;
  const container = document.getElementById('protagonistViewList');
  if (!container) return;
  container.innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-dim);font-size:13px">加载中...</div>';
  try {
    const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/settings')).json();
    const history = r.protagonist_view_history || [];
    
    // 画主角视角图
    drawProtagonistChart(history);
    
    if (!history.length) {
      container.innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-dim);font-size:13px">还没有主角视角记录，写几章后就会自动生成</div>';
      return;
    }
    // 倒序显示，最新的在上面
    const reversed = [...history].reverse();
    container.innerHTML = reversed.map(item => `
      <div style="padding:16px;background:var(--bg);border-radius:8px;border-left:3px solid #ff6b6b">
        <div style="font-size:14px;font-weight:600;color:var(--text)">第${item.chapter}章</div>
        ${item.saw ? `<div style="margin-top:10px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#4a9eff;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>看到：</span>${item.saw}</div>` : ''}
        ${item.heard ? `<div style="margin-top:6px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#8a9e3c;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/></svg>听到：</span>${item.heard}</div>` : ''}
        ${item.thoughts ? `<div style="margin-top:6px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#ffd93d;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>所想：</span>${item.thoughts}</div>` : ''}
        ${item.feelings ? `<div style="margin-top:6px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#ff6b6b;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>感受：</span>${item.feelings}</div>` : ''}
        ${item.new_knowledge ? `<div style="margin-top:6px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#6abf69;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>新知道：</span>${item.new_knowledge}</div>` : ''}
      </div>
    `).join('');
  } catch(e) {
    container.innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-dim);font-size:13px">加载失败</div>';
  }
}

function drawProtagonistChart(history) {
  const canvas = document.getElementById('protagonistCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  
  const render = () => {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0a0a14';
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
    
    ctx.save();
    ctx.translate(_protagonistOffsetX, _protagonistOffsetY);
    ctx.scale(_protagonistScale, _protagonistScale);
    
    if (!history || !history.length) {
      ctx.fillStyle = '#888';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('还没有数据', W/2, H/2);
      ctx.restore();
      return;
    }
    
    // 只取最近 20 章
    const recent = history.slice(-20);
    const padding = 40;
    const chartW = W - padding * 2;
    const chartH = H - padding * 2;
    
    // 画坐标轴
    ctx.strokeStyle = '#444';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padding, padding);
    ctx.lineTo(padding, H - padding);
    ctx.lineTo(W - padding, H - padding);
    ctx.stroke();
    
    // 画情绪曲线（用 feelings 的长度模拟情绪强度）
    ctx.beginPath();
    ctx.strokeStyle = '#ff6b6b';
    ctx.lineWidth = 2;
    
    recent.forEach((pv, i) => {
      const x = padding + (i / (recent.length - 1)) * chartW;
      // 用 feelings 的长度模拟情绪强度
      const intensity = Math.min(10, (pv.feelings || '').length / 10 + 5);
      const y = H - padding - (intensity / 10) * chartH;
      
      if (i === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
      
      // 画节点
      ctx.beginPath();
      ctx.arc(x, y, 4, 0, Math.PI * 2);
      ctx.fillStyle = '#ff6b6b';
      ctx.fill();
      
      // 画章节号
      ctx.fillStyle = '#888';
      ctx.font = '10px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(pv.chapter, x, H - padding + 15);
    });
    
    ctx.stroke();
    
    // 保存节点位置用于点击检测
    window._protagonistNodes = recent.map((pv, i) => {
      const x = padding + (i / (recent.length - 1)) * chartW;
      const intensity = Math.min(10, (pv.feelings || '').length / 10 + 5);
      const y = H - padding - (intensity / 10) * chartH;
      return { pv: pv, x: x, y: y, r: 8 };
    });
    
    ctx.restore();
  };
  
  render();
  
  // 缩放（滚轮）
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    _protagonistScale = Math.max(0.5, Math.min(3, _protagonistScale * delta));
    render();
  };
  
  // 鼠标拖拽
  let dragging = false;
  let lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => {
    dragging = true;
    lastX = e.clientX;
    lastY = e.clientY;
  };
  canvas.onmousemove = (e) => {
    if (dragging) {
      _protagonistOffsetX += e.clientX - lastX;
      _protagonistOffsetY += e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      render();
    }
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  
  // 手机双指捏合 + 单指拖拽
  let lastTouchDist = 0;
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      lastTouchDist = Math.sqrt(dx*dx + dy*dy);
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      const dist = Math.sqrt(dx*dx + dy*dy);
      const delta = dist / lastTouchDist;
      _protagonistScale = Math.max(0.5, Math.min(3, _protagonistScale * delta));
      lastTouchDist = dist;
      render();
    } else if (e.touches.length === 1 && dragging) {
      _protagonistOffsetX += e.touches[0].clientX - lastX;
      _protagonistOffsetY += e.touches[0].clientY - lastY;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
      render();
    }
  };
  canvas.ontouchend = () => { dragging = false; };
  
  // 点击节点显示详情
  canvas.onclick = (e) => {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const x = (e.clientX - rect.left) * scaleX;
    const y = (e.clientY - rect.top) * scaleY;
    
    // 转换回世界坐标
    const worldX = (x - _protagonistOffsetX) / _protagonistScale;
    const worldY = (y - _protagonistOffsetY) / _protagonistScale;
    
    // 检测点击了哪个节点
    const nodes = window._protagonistNodes || [];
    const clicked = nodes.find(n => {
      const dx = worldX - n.x;
      const dy = worldY - n.y;
      return Math.sqrt(dx*dx + dy*dy) < n.r;
    });
    
    const detailCard = document.getElementById('protagonistDetailCard');
    const detailContent = document.getElementById('protagonistDetailContent');
    
    if (clicked) {
      const pv = clicked.pv;
      detailCard.style.display = 'block';
      detailContent.innerHTML = `
        <div style="font-size:16px;font-weight:600;color:var(--text)">第${pv.chapter}章 · 主角视角</div>
        ${pv.saw ? `<div style="margin-top:8px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#4a9eff;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>看到：</span>${pv.saw}</div>` : ''}
        ${pv.heard ? `<div style="margin-top:6px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#8a9e3c;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 18v-6a9 9 0 0 1 18 0v6"/><path d="M21 19a2 2 0 0 1-2 2h-1a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2h3zM3 19a2 2 0 0 0 2 2h1a2 2 0 0 0 2-2v-3a2 2 0 0 0-2-2H3z"/></svg>听到：</span>${pv.heard}</div>` : ''}
        ${pv.thoughts ? `<div style="margin-top:6px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#ffd93d;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>所想：</span>${pv.thoughts}</div>` : ''}
        ${pv.feelings ? `<div style="margin-top:6px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#ff6b6b;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>感受：</span>${pv.feelings}</div>` : ''}
        ${pv.new_knowledge ? `<div style="margin-top:6px;font-size:13px;line-height:1.6;color:var(--text)"><span style="color:#6abf69;display:inline-flex;align-items:center;gap:4px"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></svg>新知道：</span>${pv.new_knowledge}</div>` : ''}
      `;
    } else {
      detailCard.style.display = 'none';
    }
  };
}

async function loadOutline() {
  if (!currentProject) return;
  // 显示加载动画
  document.getElementById('outlineContent').innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-dim)"><div style="display:inline-block;width:20px;height:20px;border:3px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin 1s linear infinite"></div><div style="margin-top:12px;font-size:13px">正在加载大纲...</div></div>';
  try {
    // 从settings里读取完整的大纲
    const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/settings')).json();
    let html = '<div style="display:grid;grid-template-columns:1fr;gap:12px">';
    if (r.title) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">书名</div><div style="font-size:15px;font-weight:600;margin-top:4px">${esc(r.title)}</div></div>`;
    if (r.genre) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">题材</div><div style="font-size:15px;font-weight:600;margin-top:4px">${esc(r.genre)}</div></div>`;
    if (r.style) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">文风</div><div style="font-size:15px;font-weight:600;margin-top:4px">${esc(r.style)}</div></div>`;
    if (r.protagonist_name) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">主角</div><div style="font-size:15px;font-weight:600;margin-top:4px">${esc(r.protagonist_name)}</div></div>`;
    if (r.gold_finger) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">金手指</div><div style="font-size:13px;margin-top:4px;line-height:1.6">${esc(r.gold_finger)}</div></div>`;
    if (r.villain) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">主要反派</div><div style="font-size:13px;margin-top:4px;line-height:1.6">${esc(r.villain)}</div></div>`;
    if (r.outline) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">总大纲</div><div style="font-size:13px;margin-top:4px;line-height:1.6">${esc(r.outline)}</div></div>`;
    html += '</div>';
    // 分卷大纲：从 canon.json 的 volume_outline 字段读取
    const _volText = typeof r.volume_outline === 'string' ? r.volume_outline : (r.volume_outline ? String(r.volume_outline) : '');
    if (_volText) {
      html += `<div style="margin-top:16px;font-size:14px;font-weight:600">分卷大纲</div>`;
      html += `<div style="margin-top:10px;padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent);white-space:pre-wrap;line-height:1.6;font-size:13px">${esc(r.volume_outline)}</div>`;
      
      // 从 volume_outline 文本解析出卷，用于可视化
      const volumeLines = _volText.split('\n').filter(l => l.trim());
      const chaptersFromVolumes = volumeLines.map((line, i) => ({
        chapter: i + 1,
        title: line.substring(0, 20),
      }));
      drawOutlineGraph(chaptersFromVolumes);
    } else {
      html += `<div style="margin-top:16px;text-align:center;padding:20px;background:var(--bg);border-radius:8px">
        <div style="font-size:13px;color:var(--text-dim)">分卷大纲会在设定页生成总大纲时自动生成</div>
      </div>`;
    }
    document.getElementById('outlineContent').innerHTML = html || '还没有设定';
  } catch(e) {
    document.getElementById('outlineContent').innerText = '加载失败：' + e.message;
  }
}

async function loadChapterOutline() {
  if (!currentProject) return;
  const box = document.getElementById('chapterOutlineContent');
  if (!box) return;
  box.innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-dim)"><div style="display:inline-block;width:20px;height:20px;border:3px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin 1s linear infinite"></div><div style="margin-top:12px;font-size:13px">正在加载每章大纲...</div></div>';
  try {
    const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/settings')).json();
    // 获取已写章节数
    const chs = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')).json();
    const writtenCount = chs.chapters ? chs.chapters.length : 0;
    
    // 兼容历史数据/异常模型输出：非字符串的大纲先转成可读文本，绝不直接 .split 崩掉页面
    const _co = r.chapter_outline;
    let coText = '';
    if (typeof _co === 'string') coText = _co;
    else if (Array.isArray(_co)) coText = _co.map(x => (x && typeof x === 'object') ? (x.summary || x.title || x.content || '') : String(x || '')).filter(Boolean).join('\n');
    else if (_co && typeof _co === 'object') coText = String(_co.summary || _co.text || '');
    if (!coText.trim()) {
      box.innerHTML = '<div style="text-align:center;padding:20px;color:var(--text-dim)">还没有每章大纲，去设定页生成吧</div>';
      return;
    }
    
    const lines = coText.split('\n').filter(l => l.trim());
    let html = '';
    lines.forEach((line, i) => {
      const chNum = i + 1;
      const isWritten = chNum <= writtenCount;
      const color = isWritten ? 'var(--text-dim)' : 'var(--text)';
      const bg = isWritten ? 'rgba(0,0,0,0.1)' : 'var(--bg)';
      const lockIcon = isWritten ? '🔒' : '✏️';
      html += `<div style="padding:10px;background:${bg};border-radius:8px;margin-bottom:6px;border-left:3px solid ${isWritten ? 'var(--text-dim)' : 'var(--accent)'}">
        <div style="font-size:12px;color:var(--text-dim)">${lockIcon} 第${chNum}章 ${isWritten ? '(已写·锁定)' : '(未写·可编辑)'}</div>
        <div style="font-size:13px;margin-top:4px;color:${color};line-height:1.5">${esc(line.replace(/^第\d+章[：:]\s*/, ''))}</div>
      </div>`;
    });
    box.innerHTML = html;
  } catch(e) {
    box.innerText = '加载失败：' + e.message;
  }
}

async function editChapterOutline() {
  if (!currentProject) return;
  // 跳转到设定页编辑
  showPage('setup');
  setTimeout(() => {
    document.getElementById('sChapterOutline').scrollIntoView({behavior: 'smooth'});
    toast('在设定页编辑每章大纲，保存后自动同步');
  }, 300);
}

let _outlineGraphScale = 1;
let _outlineGraphOffsetX = 0;
let _outlineGraphOffsetY = 0;

function drawOutlineGraph(chapters) {
  const canvas = document.getElementById('outlineCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  
  const render = () => {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0a0a14';
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
    
    ctx.save();
    ctx.translate(_outlineGraphOffsetX, _outlineGraphOffsetY);
    ctx.scale(_outlineGraphScale, _outlineGraphScale);
    
    if (!chapters || !chapters.length) {
      ctx.fillStyle = '#888';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('还没有大纲数据', W/2, H/2);
      ctx.restore();
      return;
    }
    
    // 画时间线
    const padding = 60;
    const startY = H / 2;
    const lineY = startY;
    
    // 画横线
    ctx.beginPath();
    ctx.moveTo(padding, lineY);
    ctx.lineTo(W - padding, lineY);
    ctx.strokeStyle = '#4a9eff';
    ctx.lineWidth = 2;
    ctx.stroke();
    
    // 每章一个节点
    const stepX = (W - padding * 2) / Math.max(1, chapters.length - 1);
    
    chapters.forEach((ch, i) => {
      const x = padding + i * stepX;
      
      // 上下交替放文字，避免重叠
      const isTop = i % 2 === 0;
      const textY = isTop ? lineY - 30 : lineY + 30;
      
      // 画连线
      ctx.beginPath();
      ctx.moveTo(x, lineY);
      ctx.lineTo(x, textY);
      ctx.strokeStyle = '#444';
      ctx.lineWidth = 1;
      ctx.stroke();
      
      // 画节点
      ctx.beginPath();
      ctx.arc(x, lineY, 6, 0, Math.PI * 2);
      ctx.fillStyle = '#4a9eff';
      ctx.fill();
      ctx.strokeStyle = '#fff';
      ctx.lineWidth = 2;
      ctx.stroke();
      
      // 画章节号
      ctx.fillStyle = '#fff';
      ctx.font = '11px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(`第${ch.chapter}章`, x, textY - 15);
      
      // 画标题（截断）
      ctx.fillStyle = '#aaa';
      ctx.font = '10px sans-serif';
      const title = (ch.title || '').substring(0, 8);
      ctx.fillText(title, x, textY);
    });
    
    // 保存节点位置用于点击检测
    window._outlineNodes = chapters.map((ch, i) => {
      const x = padding + i * stepX;
      return { chapter: ch, x: x, y: lineY, r: 10 };
    });
    
    ctx.restore();
  };
  
  render();
  
  // 缩放（滚轮）
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    _outlineGraphScale = Math.max(0.5, Math.min(3, _outlineGraphScale * delta));
    render();
  };
  
  // 鼠标拖拽
  let dragging = false;
  let lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => {
    dragging = true;
    lastX = e.clientX;
    lastY = e.clientY;
  };
  canvas.onmousemove = (e) => {
    if (dragging) {
      _outlineGraphOffsetX += e.clientX - lastX;
      _outlineGraphOffsetY += e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      render();
    }
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  
  // 手机双指捏合 + 单指拖拽
  let lastTouchDist = 0;
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      lastTouchDist = Math.sqrt(dx*dx + dy*dy);
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    if (e.touches.length === 2) {
      const dx = e.touches[0].clientX - e.touches[1].clientX;
      const dy = e.touches[0].clientY - e.touches[1].clientY;
      const dist = Math.sqrt(dx*dx + dy*dy);
      const delta = dist / lastTouchDist;
      _outlineGraphScale = Math.max(0.5, Math.min(3, _outlineGraphScale * delta));
      lastTouchDist = dist;
      render();
    } else if (e.touches.length === 1 && dragging) {
      _outlineGraphOffsetX += e.touches[0].clientX - lastX;
      _outlineGraphOffsetY += e.touches[0].clientY - lastY;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
      render();
    }
  };
  canvas.ontouchend = () => { dragging = false; };
  
  // 点击节点显示详情
  canvas.onclick = (e) => {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const x = (e.clientX - rect.left) * scaleX;
    const y = (e.clientY - rect.top) * scaleY;
    
    // 转换回世界坐标
    const worldX = (x - _outlineGraphOffsetX) / _outlineGraphScale;
    const worldY = (y - _outlineGraphOffsetY) / _outlineGraphScale;
    
    // 检测点击了哪个节点
    const nodes = window._outlineNodes || [];
    const clicked = nodes.find(n => {
      const dx = worldX - n.x;
      const dy = worldY - n.y;
      return Math.sqrt(dx*dx + dy*dy) < n.r;
    });
    
    const detailCard = document.getElementById('outlineDetailCard');
    const detailContent = document.getElementById('outlineDetailContent');
    
    if (clicked) {
      const ch = clicked.chapter;
      detailCard.style.display = 'block';
      detailContent.innerHTML = `
        <div style="font-size:16px;font-weight:600;color:var(--text)">第${ch.chapter}章 · ${ch.title || ''}</div>
        ${ch.summary ? `<div style="margin-top:8px;font-size:13px;line-height:1.6;color:var(--text)">${ch.summary}</div>` : ''}
      `;
    } else {
      detailCard.style.display = 'none';
    }
  };
}

async function genChapterOutline() {
  if (!currentProject) return;
  const btn = event.target;
  btn.textContent = '生成中...';
  btn.disabled = true;
  try {
    const r = await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapter-outline', { method: 'POST' });
    const data = await r.json();
    if (data.error) { toast('生成失败: ' + data.error, 'err'); return; }
    loadOutline();
  } catch(e) { toast('生成失败: ' + e, 'err'); }
  finally { btn.textContent = '重新生成'; btn.disabled = false; }
}

async function loadWorldview() {
  if (!currentProject) return;
  // 先加载已保存的地图
  try {
    const mapData = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/world-map')).json();
    if (mapData.regions && mapData.regions.length) {
      drawWorldMap(mapData);
    }
  } catch(e) {}
  // 显示加载动画
  document.getElementById('worldviewContent').innerHTML = '<div style="text-align:center;padding:40px;color:var(--text-dim)"><div style="display:inline-block;width:20px;height:20px;border:3px solid var(--border);border-top-color:var(--accent);border-radius:50%;animation:spin 1s linear infinite"></div><div style="margin-top:12px;font-size:13px">正在加载世界观...</div></div>';
  try {
    const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/settings')).json();
    let html = '<div style="display:grid;grid-template-columns:1fr;gap:12px">';
    if (r.world_setting) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">世界观</div><div style="font-size:13px;margin-top:4px;line-height:1.6">${r.world_setting}</div></div>`;
    if (r.power_system) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">力量体系</div><div style="font-size:13px;margin-top:4px;line-height:1.6">${r.power_system}</div></div>`;
    if (r.gold_finger) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">金手指</div><div style="font-size:13px;margin-top:4px;line-height:1.6">${r.gold_finger}</div></div>`;
    if (r.villain) html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid var(--accent)"><div style="font-size:12px;color:var(--text-dim)">主要反派</div><div style="font-size:13px;margin-top:4px;line-height:1.6">${r.villain}</div></div>`;
    
    // 世界观扩展（AI 自动提取的）
    const worldExt = r.world_extension || {};
    const extKeys = [
      ['locations', '地点', '#4a9eff'],
      ['factions', '势力', '#ff6b6b'],
      ['races', '种族', '#6abf69'],
      ['items', '重要物品', '#ffd93d'],
    ];
    let hasExt = false;
    extKeys.forEach(([key, label, color]) => {
      const list = worldExt[key] || [];
      if (list.length) {
        hasExt = true;
        html += `<div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid ${color}"><div style="font-size:12px;color:var(--text-dim)">${label}（AI 自动提取）</div><div style="margin-top:8px;display:flex;flex-wrap:wrap;gap:6px">${list.map(item => `<span style="padding:4px 8px;background:rgba(255,255,255,0.05);border-radius:4px;font-size:12px;color:var(--text)">${item}</span>`).join('')}</div></div>`;
      }
    });
    
    html += '</div>';
    document.getElementById('worldviewContent').innerHTML = html || '还没有世界观设定';
    drawPowerSystemGraph(r.power_system || '');
  } catch(e) {
    document.getElementById('worldviewContent').innerText = '还没有世界观设定';
  }
}

let _powerSystemScale = 1;
let _powerSystemOffsetX = 0;
let _powerSystemOffsetY = 0;

function drawPowerSystemGraph(powerSystem) {
  const canvas = document.getElementById('powerSystemCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  
  const render = () => {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0a0a14';
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
    
    ctx.save();
    ctx.translate(_powerSystemOffsetX, _powerSystemOffsetY);
    ctx.scale(_powerSystemScale, _powerSystemScale);
    
    if (!powerSystem) {
      ctx.fillStyle = '#888';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('还没有力量体系设定', W/2, H/2);
      ctx.restore();
      return;
    }
    
    // 简单画一个等级条
    const levels = ['入门', '进阶', '高阶', '巅峰', '传说'];
    const startY = H / 2 - 100;
    const barHeight = 40;
    const gap = 20;
    
    levels.forEach((level, i) => {
      const y = startY + i * (barHeight + gap);
      const width = (i + 1) / levels.length * (W - 200);
      
      // 画背景条
      ctx.fillStyle = '#1a1a2e';
      ctx.fillRect(100, y, W - 200, barHeight);
      
      // 画进度条
      const gradient = ctx.createLinearGradient(100, y, 100 + width, y);
      gradient.addColorStop(0, '#4a9eff');
      gradient.addColorStop(1, '#8a9e3c');
      ctx.fillStyle = gradient;
      ctx.fillRect(100, y, width, barHeight);
      
      // 画文字
      ctx.fillStyle = '#fff';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'left';
      ctx.fillText(level, 20, y + barHeight / 2 + 5);
    });
    
    // 保存节点位置用于点击检测
    window._powerNodes = levels.map((level, i) => {
      const y = startY + i * (barHeight + gap);
      return { level: level, y: y, h: barHeight };
    });
    
    ctx.restore();
  };
  
  render();
  
  // 缩放（滚轮）
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    _powerSystemScale = Math.max(0.5, Math.min(3, _powerSystemScale * delta));
    render();
  };
  // 拖拽平移
  let dragging = false, lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => { dragging = true; lastX = e.offsetX; lastY = e.offsetY; };
  canvas.onmousemove = (e) => {
    if (!dragging) return;
    _powerSystemOffsetX += e.offsetX - lastX;
    _powerSystemOffsetY += e.offsetY - lastY;
    lastX = e.offsetX; lastY = e.offsetY;
    render();
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  // 手机双指捏合缩放
  let lastTouchDist = 0;
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      lastTouchDist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    if (e.touches.length === 2) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      const delta = dist / lastTouchDist;
      _powerSystemScale = Math.max(0.5, Math.min(3, _powerSystemScale * delta));
      lastTouchDist = dist;
      render();
    } else if (e.touches.length === 1 && dragging) {
      _powerSystemOffsetX += e.touches[0].clientX - lastX;
      _powerSystemOffsetY += e.touches[0].clientY - lastY;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
      render();
    }
  };
  canvas.ontouchend = () => { dragging = false; };
  
  // 点击等级条显示详情
  canvas.onclick = (e) => {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const x = (e.clientX - rect.left) * scaleX;
    const y = (e.clientY - rect.top) * scaleY;
    
    // 转换回世界坐标
    const worldX = (x - _powerSystemOffsetX) / _powerSystemScale;
    const worldY = (y - _powerSystemOffsetY) / _powerSystemScale;
    
    // 检测点击了哪个等级条
    const nodes = window._powerNodes || [];
    const clicked = nodes.find(n => {
      return worldY >= n.y && worldY <= n.y + n.h;
    });
    
    const detailCard = document.getElementById('powerDetailCard');
    const detailContent = document.getElementById('powerDetailContent');
    
    if (clicked) {
      detailCard.style.display = 'block';
      detailContent.innerHTML = `
        <div style="font-size:16px;font-weight:600;color:var(--text)">${clicked.level} 等级</div>
        <div style="font-size:13px;margin-top:8px;line-height:1.6;color:var(--text)">
          ${powerSystem || '暂无详细说明'}
        </div>
      `;
    } else {
      detailCard.style.display = 'none';
    }
  };
}

async function genWorldMap() {
  if (!currentProject) return;
  const btn = event.target;
  btn.textContent = '生成中...';
  btn.disabled = true;
  try {
    const r = await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/world-map', { method: 'POST' });
    const data = await r.json();
    if (data.error) { toast('生成失败: ' + data.error, 'err'); return; }
    drawWorldMap(data);
  } catch(e) { toast('生成失败: ' + e, 'err'); }
  finally { btn.textContent = '生成世界地图'; btn.disabled = false; }
}

let _worldMapData = null;
let _worldMapScale = 1;
let _worldMapOffsetX = 0;
let _worldMapOffsetY = 0;
let _lastTouchDist = 0;
let _fsScale = 1;
let _fsOffsetX = 0;
let _fsOffsetY = 0;
let _fsDragging = false;
let _fsLastX = 0;
let _fsLastY = 0;
let _fsTouchDist = 0;

function toggleMapZoomHint() {
  const h = document.getElementById('mapZoomHint');
  h.style.display = h.style.display === 'none' ? 'block' : 'none';
  if (h.style.display === 'block') setTimeout(() => { h.style.display = 'none'; }, 3000);
}

function toggleMapFullscreen() {
  const fs = document.getElementById('mapFullscreen');
  if (fs.style.display === 'none' || !fs.style.display) {
    fs.style.display = 'flex';
    _fsScale = 1; _fsOffsetX = 0; _fsOffsetY = 0;
    renderFsMap();
    // 绑定全屏 canvas 事件
    const fc = document.getElementById('mapFullscreenCanvas');
    fc.onwheel = (e) => {
      e.preventDefault();
      const delta = e.deltaY > 0 ? 0.9 : 1.1;
      _fsScale = Math.max(0.5, Math.min(3, _fsScale * delta));
      renderFsMap();
    };
    fc.onmousedown = (e) => { _fsDragging = true; _fsLastX = e.offsetX; _fsLastY = e.offsetY; };
    fc.onmousemove = (e) => {
      if (!_fsDragging) return;
      _fsOffsetX += e.offsetX - _fsLastX;
      _fsOffsetY += e.offsetY - _fsLastY;
      _fsLastX = e.offsetX; _fsLastY = e.offsetY;
      renderFsMap();
    };
    fc.onmouseup = () => { _fsDragging = false; };
    fc.onmouseleave = () => { _fsDragging = false; };
    fc.ontouchstart = (e) => {
      if (e.touches.length === 2) {
        _fsTouchDist = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
      } else if (e.touches.length === 1) {
        _fsDragging = true;
        _fsLastX = e.touches[0].clientX;
        _fsLastY = e.touches[0].clientY;
      }
    };
    fc.ontouchmove = (e) => {
      e.preventDefault();
      const rect = fc.getBoundingClientRect();
      const scaleX = fc.width / rect.width;
      const scaleY = fc.height / rect.height;
      if (e.touches.length === 2) {
        const dist = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
        if (_fsTouchDist > 0) {
          _fsScale = Math.max(0.5, Math.min(3, _fsScale * dist / _fsTouchDist));
          renderFsMap();
        }
        _fsTouchDist = dist;
      } else if (e.touches.length === 1 && _fsDragging) {
        const tx = e.touches[0].clientX;
        const ty = e.touches[0].clientY;
        _fsOffsetX += (tx - _fsLastX) * scaleX;
        _fsOffsetY += (ty - _fsLastY) * scaleY;
        _fsLastX = tx; _fsLastY = ty;
        renderFsMap();
      }
    };
    fc.ontouchend = () => { _fsTouchDist = 0; _fsDragging = false; };
  } else {
    fs.style.display = 'none';
  }
}

function renderFsMap() {
  if (!_worldMapData) return;
  const fc = document.getElementById('mapFullscreenCanvas');
  const fctx = fc.getContext('2d');
  const W = fc.width, H = fc.height;
  fctx.save();
  fctx.setTransform(1, 0, 0, 1, 0, 0);
  fctx.clearRect(0, 0, W, H);
  fctx.fillStyle = '#0a0a14';
  fctx.fillRect(0, 0, W, H);
  fctx.restore();
  fctx.save();
  fctx.translate(_fsOffsetX, _fsOffsetY);
  fctx.scale(_fsScale, _fsScale);
  // 网格
  fctx.strokeStyle = 'rgba(138,174,60,0.05)';
  fctx.lineWidth = 1;
  for (let x = 0; x < W; x += 40) { fctx.beginPath(); fctx.moveTo(x, 0); fctx.lineTo(x, H); fctx.stroke(); }
  for (let y = 0; y < H; y += 40) { fctx.beginPath(); fctx.moveTo(0, y); fctx.lineTo(W, y); fctx.stroke(); }
  const regions = _worldMapData.regions || [];
  // 连线
  fctx.strokeStyle = 'rgba(138,174,60,0.2)';
  fctx.lineWidth = 1.5;
  fctx.setLineDash([5, 5]);
  regions.forEach((r, i) => {
    const cx1 = (r.x / 100) * W;
    const cy1 = (r.y / 100) * H;
    const dists = regions.map((other, j) => {
      if (i === j) return { j: -1, d: 999 };
      const dx = (r.x - other.x) / 100 * W;
      const dy = (r.y - other.y) / 100 * H;
      return { j, d: Math.sqrt(dx*dx + dy*dy) };
    }).filter(x => x.j >= 0).sort((a,b) => a.d - b.d);
    for (let k = 0; k < Math.min(2, dists.length); k++) {
      const other = regions[dists[k].j];
      fctx.beginPath();
      fctx.moveTo(cx1, cy1);
      fctx.lineTo((other.x / 100) * W, (other.y / 100) * H);
      fctx.stroke();
    }
  });
  fctx.setLineDash([]);
  // 区域
  regions.forEach((r, idx) => {
    const cx = (r.x / 100) * W;
    const cy = (r.y / 100) * H;
    const color = r.color || '#8aae3c';
    const rand = _seededRandom(idx * 1000 + 42);
    const points = [];
    const n = 8;
    for (let i = 0; i < n; i++) {
      const angle = (i / n) * Math.PI * 2;
      const radius = 50 + rand() * 20;
      points.push({ x: cx + Math.cos(angle) * radius, y: cy + Math.sin(angle) * radius });
    }
    fctx.beginPath();
    fctx.moveTo(points[0].x, points[0].y);
    for (let i = 1; i < points.length; i++) fctx.lineTo(points[i].x, points[i].y);
    fctx.closePath();
    fctx.fillStyle = color + '33';
    fctx.fill();
    fctx.strokeStyle = color;
    fctx.lineWidth = 2;
    fctx.stroke();
    // 地形符号
    _drawTerrain(fctx, cx, cy, r.desc, rand);
    fctx.fillStyle = '#e8f0e8';
    fctx.font = 'bold 16px sans-serif';
    fctx.textAlign = 'center';
    fctx.fillText(r.name, cx, cy - 65);
    fctx.fillStyle = color;
    fctx.font = '13px sans-serif';
    fctx.fillText(r.power || '', cx, cy + 70);
    if (r.desc) {
      fctx.fillStyle = '#8a9a8a';
      fctx.font = '11px sans-serif';
      fctx.fillText(r.desc, cx, cy + 88);
    }
  });
  fctx.restore();
}

// 简单的伪随机（固定 seed，每次渲染形状一致）
function _seededRandom(seed) {
  let s = seed;
  return () => { s = (s * 9301 + 49297) % 233280; return s / 233280; };
}

// 画地形符号
function _drawTerrain(ctx, cx, cy, desc, rand) {
  const d = desc || '';
  const hasMountain = /山|峰|岩|崖|岭/.test(d);
  const hasForest = /林|树|森|木/.test(d);
  const hasWater = /水|河|湖|海|江|溪/.test(d);
  const hasCity = /城|堡|镇|都|关/.test(d);
  const hasCave = /巢|穴|窟|洞/.test(d);
  const hasDesert = /沙|漠|戈壁|荒漠/.test(d);
  const hasVolcano = /火山|岩浆|熔岩/.test(d);
  const hasIce = /冰|雪|冻|寒/.test(d);
  const hasSwamp = /沼|沼泽|湿|泥泞/.test(d);
  ctx.strokeStyle = 'rgba(255,255,255,0.7)';
  ctx.fillStyle = 'rgba(255,255,255,0.5)';
  ctx.lineWidth = 1;
  // 山
  if (hasMountain) {
    for (let i = 0; i < 2; i++) {
      const x = cx + (rand() - 0.5) * 30;
      const y = cy + (rand() - 0.5) * 20;
      ctx.beginPath();
      ctx.moveTo(x - 6, y + 4);
      ctx.lineTo(x, y - 6);
      ctx.lineTo(x + 6, y + 4);
      ctx.stroke();
      // 雪顶
      ctx.beginPath();
      ctx.moveTo(x - 2, y - 3);
      ctx.lineTo(x, y - 6);
      ctx.lineTo(x + 2, y - 3);
      ctx.stroke();
    }
  }
  // 树
  if (hasForest) {
    for (let i = 0; i < 2; i++) {
      const x = cx + (rand() - 0.5) * 30;
      const y = cy + (rand() - 0.5) * 20;
      ctx.beginPath();
      ctx.moveTo(x, y - 5);
      ctx.lineTo(x - 4, y + 2);
      ctx.lineTo(x + 4, y + 2);
      ctx.closePath();
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(x, y + 2);
      ctx.lineTo(x, y + 5);
      ctx.stroke();
    }
  }
  // 水
  if (hasWater) {
    const x = cx + (rand() - 0.5) * 30;
    const y = cy + (rand() - 0.5) * 20;
    ctx.beginPath();
    ctx.moveTo(x - 6, y);
    ctx.quadraticCurveTo(x - 3, y - 3, x, y);
    ctx.quadraticCurveTo(x + 3, y + 3, x + 6, y);
    ctx.stroke();
  }
  // 城市
  if (hasCity) {
    const x = cx + (rand() - 0.5) * 20;
    const y = cy + (rand() - 0.5) * 20;
    ctx.strokeRect(x - 4, y - 4, 8, 8);
    ctx.beginPath();
    ctx.moveTo(x - 4, y - 4);
    ctx.lineTo(x, y - 7);
    ctx.lineTo(x + 4, y - 4);
    ctx.stroke();
  }
  // 洞穴
  if (hasCave) {
    const x = cx + (rand() - 0.5) * 20;
    const y = cy + (rand() - 0.5) * 20;
    ctx.beginPath();
    ctx.arc(x, y, 4, Math.PI, 0);
    ctx.stroke();
  }
  // 沙漠（沙丘线）
  if (hasDesert) {
    const x = cx + (rand() - 0.5) * 25;
    const y = cy + (rand() - 0.5) * 15;
    ctx.beginPath();
    ctx.moveTo(x - 6, y);
    ctx.quadraticCurveTo(x - 3, y - 3, x, y);
    ctx.quadraticCurveTo(x + 3, y - 3, x + 6, y);
    ctx.stroke();
  }
  // 火山
  if (hasVolcano) {
    const x = cx + (rand() - 0.5) * 20;
    const y = cy + (rand() - 0.5) * 15;
    ctx.beginPath();
    ctx.moveTo(x - 5, y + 4);
    ctx.lineTo(x, y - 6);
    ctx.lineTo(x + 5, y + 4);
    ctx.stroke();
    // 火山口
    ctx.beginPath();
    ctx.moveTo(x - 2, y - 5);
    ctx.lineTo(x + 2, y - 5);
    ctx.stroke();
  }
  // 冰原
  if (hasIce) {
    const x = cx + (rand() - 0.5) * 25;
    const y = cy + (rand() - 0.5) * 15;
    ctx.beginPath();
    ctx.moveTo(x - 5, y);
    ctx.lineTo(x, y - 5);
    ctx.lineTo(x + 5, y);
    ctx.stroke();
  }
  // 沼泽
  if (hasSwamp) {
    const x = cx + (rand() - 0.5) * 25;
    const y = cy + (rand() - 0.5) * 15;
    ctx.beginPath();
    ctx.ellipse(x, y, 6, 3, 0, 0, Math.PI * 2);
    ctx.stroke();
  }
}

function drawWorldMap(data) {
  _worldMapData = data;
  const container = document.getElementById('worldMapContainer');
  const canvas = document.getElementById('worldMapCanvas');
  const legend = document.getElementById('worldMapLegend');
  container.style.display = 'block';
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;

  const render = () => {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0a0a14';
    ctx.fillRect(0, 0, W, H);
    ctx.restore();

    ctx.save();
    ctx.translate(_worldMapOffsetX, _worldMapOffsetY);
    ctx.scale(_worldMapScale, _worldMapScale);

    // 网格
    ctx.strokeStyle = 'rgba(138,174,60,0.05)';
    ctx.lineWidth = 1;
    for (let x = 0; x < W; x += 40) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H); ctx.stroke(); }
    for (let y = 0; y < H; y += 40) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(W, y); ctx.stroke(); }

    const regions = data.regions || [];
    // 连线
    ctx.strokeStyle = 'rgba(138,174,60,0.2)';
    ctx.lineWidth = 1.5;
    ctx.setLineDash([5, 5]);
    regions.forEach((r, i) => {
      const cx1 = (r.x / 100) * W;
      const cy1 = (r.y / 100) * H;
      const dists = regions.map((other, j) => {
        if (i === j) return { j: -1, d: 999 };
        const dx = (r.x - other.x) / 100 * W;
        const dy = (r.y - other.y) / 100 * H;
        return { j, d: Math.sqrt(dx*dx + dy*dy) };
      }).filter(x => x.j >= 0).sort((a,b) => a.d - b.d);
      for (let k = 0; k < Math.min(2, dists.length); k++) {
        const other = regions[dists[k].j];
        ctx.beginPath();
        ctx.moveTo(cx1, cy1);
        ctx.lineTo((other.x / 100) * W, (other.y / 100) * H);
        ctx.stroke();
      }
    });
    ctx.setLineDash([]);

    // 不规则多边形区域
    regions.forEach((r, idx) => {
      const cx = (r.x / 100) * W;
      const cy = (r.y / 100) * H;
      const color = r.color || '#8aae3c';
      const rand = _seededRandom(idx * 1000 + 42);
      // 生成不规则多边形（8 个点）
      const points = [];
      const n = 8;
      for (let i = 0; i < n; i++) {
        const angle = (i / n) * Math.PI * 2;
        const radius = 35 + rand() * 15;
        points.push({ x: cx + Math.cos(angle) * radius, y: cy + Math.sin(angle) * radius });
      }
      // 画多边形
      ctx.beginPath();
      ctx.moveTo(points[0].x, points[0].y);
      for (let i = 1; i < points.length; i++) ctx.lineTo(points[i].x, points[i].y);
      ctx.closePath();
      ctx.fillStyle = color + '33';
      ctx.fill();
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.stroke();
      // 地形纹理（山/树/水/城）
      _drawTerrain(ctx, cx, cy, r.desc, rand);
      // 名字
      ctx.fillStyle = '#e8f0e8';
      ctx.font = 'bold 13px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(r.name, cx, cy - 50);
      // 势力
      ctx.fillStyle = color;
      ctx.font = '11px sans-serif';
      ctx.fillText(r.power || '', cx, cy + 55);
      // 存位置用于点击检测
      r._cx = cx; r._cy = cy; r._radius = 45;
    });

    // 事件标记（最近发生的事件）
    if (data.events && data.events.length > 0) {
      data.events.forEach((ev, i) => {
        const ex = ((ev.x || 50) / 100) * W;
        const ey = ((ev.y || 50) / 100) * H;
        // 五角星标记
        ctx.fillStyle = '#ffd700';
        ctx.beginPath();
        const spikes = 5;
        const outerR = 8;
        const innerR = 4;
        for (let j = 0; j < spikes * 2; j++) {
          const r = j % 2 === 0 ? outerR : innerR;
          const angle = (j / (spikes * 2)) * Math.PI * 2 - Math.PI / 2;
          const x = ex + Math.cos(angle) * r;
          const y = ey + Math.sin(angle) * r;
          if (j === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.closePath();
        ctx.fill();
        // 事件名
        ctx.fillStyle = '#ffd700';
        ctx.font = '10px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText(ev.title || '', ex, ey - 12);
      });
    }

    // 主角位置标记（最后一个区域或当前章节位置）
    if (data.protagonist_pos) {
      const px = ((data.protagonist_pos.x || 50) / 100) * W;
      const py = ((data.protagonist_pos.y || 50) / 100) * H;
      ctx.fillStyle = '#ff4444';
      ctx.beginPath();
      ctx.arc(px, py, 6, 0, Math.PI * 2);
      ctx.fill();
      // 脉动圈
      ctx.strokeStyle = 'rgba(255,68,68,0.5)';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(px, py, 12, 0, Math.PI * 2);
      ctx.stroke();
      ctx.fillStyle = '#ff4444';
      ctx.font = 'bold 11px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('主角', px, py - 18);
    }

    ctx.restore();
  };

  render();

  // 缩放（滚轮）
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    _worldMapScale = Math.max(0.5, Math.min(3, _worldMapScale * delta));
    render();
  };
  // 拖拽平移
  let dragging = false, lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => { dragging = true; lastX = e.offsetX; lastY = e.offsetY; };
  canvas.onmousemove = (e) => {
    if (!dragging) return;
    _worldMapOffsetX += e.offsetX - lastX;
    _worldMapOffsetY += e.offsetY - lastY;
    lastX = e.offsetX; lastY = e.offsetY;
    render();
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  // 手机双指捏合缩放
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      _lastTouchDist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    if (e.touches.length === 2) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      if (_lastTouchDist > 0) {
        const delta = dist / _lastTouchDist;
        _worldMapScale = Math.max(0.5, Math.min(3, _worldMapScale * delta));
        render();
      }
      _lastTouchDist = dist;
    } else if (e.touches.length === 1 && dragging) {
      const tx = e.touches[0].clientX;
      const ty = e.touches[0].clientY;
      _worldMapOffsetX += (tx - lastX) * scaleX;
      _worldMapOffsetY += (ty - lastY) * scaleY;
      lastX = tx; lastY = ty;
      render();
    }
  };
  canvas.ontouchend = () => { _lastTouchDist = 0; dragging = false; };
  // 点击区域
  canvas.onclick = (e) => {
    if (!_worldMapData) return;
    const rect = canvas.getBoundingClientRect();
    const scaleX = W / rect.width;
    const x = (e.offsetX * scaleX - _worldMapOffsetX) / _worldMapScale;
    const y = (e.offsetY * scaleX - _worldMapOffsetY) / _worldMapScale;
    const regions = _worldMapData.regions || [];
    for (const r of regions) {
      const dx = x - r._cx, dy = y - r._cy;
      if (Math.sqrt(dx*dx + dy*dy) < r._radius) {
        // 自定义弹窗
        let modal = document.getElementById('customModal');
        if (!modal) {
          modal = document.createElement('div');
          modal.id = 'customModal';
          modal.style.cssText = 'position:fixed;top:0;left:0;width:100%;height:100%;background:rgba(0,0,0,0.7);z-index:9999;display:flex;align-items:center;justify-content:center;';
          modal.onclick = () => modal.remove();
          document.body.appendChild(modal);
        }
        modal.innerHTML = `
          <div style="background:var(--card);padding:24px;border-radius:16px;max-width:80%;max-height:80%;overflow-y:auto;border:1px solid var(--border)" onclick="event.stopPropagation()">
            <h3 style="margin:0 0 12px 0;color:var(--accent)">${esc(r.name)}</h3>
            <p style="margin:0 0 8px 0;font-size:14px;color:var(--text)">势力：${esc(r.power || '未知')}</p>
            <p style="margin:0;font-size:13px;color:var(--text-dim);line-height:1.6">${esc(r.desc || '暂无描述')}</p>
            <button onclick="document.getElementById('customModal').remove()" style="margin-top:16px;padding:8px 16px;border:none;border-radius:8px;background:var(--accent);color:var(--bg);cursor:pointer">关闭</button>
          </div>`;
        return;
      }
    }
  };

  // 图例
  legend.innerHTML = '';
  const regs = data.regions || [];
  const powers = {};
  regs.forEach(r => { powers[r.color] = r.power || ''; });
  Object.entries(powers).forEach(([color, power]) => {
    legend.innerHTML += `<span style="display:flex;align-items:center;gap:4px"><span style="width:10px;height:10px;border-radius:50%;background:${esc(color)}"></span>${esc(power)}</span>`;
  });
}

// 设定页顶部常驻提示：这本书到底写了几章、点了开始会写第几章
async function refreshBookHint() {
  const el = document.getElementById('bookMetaHint');
  if (!el) return;
  if (!currentProject) { el.textContent = ''; return; }
  el.textContent = '读取中…';
  try {
    const d = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')).json();
    const list = d.chapters || [];
    const nums = list.map(c => Number(c.num || c.chapter) || 0).filter(n => n > 0).sort((a, b) => a - b);
    if (!nums.length) {
      el.innerHTML = '这是新书，还没有正文。点「开始生成」会从第 1 章开始写。';
    } else {
      // 按实际落库章节算缺章：已有 2、5、6 时不能骗你说“最新第6章，从第7章续写”
      const set = new Set(nums);
      let firstMissing = 1;
      while (set.has(firstMissing)) firstMissing++;
      const shown = nums.length > 8 ? nums.slice(0, 8).join('、') + '…' : nums.join('、');
      const contiguous = firstMissing > nums[nums.length - 1];
      el.innerHTML = '这本书已落库 <b>' + nums.length + '</b> 章（第 ' + shown + ' 章）。' +
        (contiguous
          ? '点「开始生成」会自动从第 ' + firstMissing + ' 章继续写，前面的章节不会被改动。'
          : '点「开始生成」会自动补写第 ' + firstMissing + ' 章（按缺章顺序补齐），已有章节不会被改动。');
    }
  } catch (e) { el.textContent = ''; }
}

async function loadSettings() {
  if (!currentProject) return;
  const proj = currentProject;
  const task = _loadSettingsFor(proj);
  window._settingsLoadPromise = task;
  try { await task; }
  finally { if (window._settingsLoadPromise === task) window._settingsLoadPromise = null; }
}

async function _loadSettingsFor(proj) {
  refreshBookHint();
  // 加载题材列表
  try {
    const g = await (await fetch('/api/genres')).json();
    const gsel = document.getElementById('sGenre');
    if (gsel && g && g.genres) gsel.innerHTML = '<option>自动</option>' + g.genres.map(x => `<option>${esc(x)}</option>`).join('');
  } catch(e) {}
  let s = null;
  try {
    const r = await fetch('/api/projects/' + encodeURIComponent(proj) + '/settings');
    if (r.status === 404 || r.status === 410) {
      if (proj === currentProject) handleProjectGone('这本书已被删除，已返回书架');
      return;
    }
    if (!r.ok) return;
    s = await r.json();
  } catch (e) { return; }
  if (!s || proj !== currentProject) return;
  window._settingsLoadedFor = proj;
  document.getElementById('sTitle').value = s.title || '';
  if (document.getElementById('sTags')) document.getElementById('sTags').value = s.tags || '';
  if (document.getElementById('sIntro')) document.getElementById('sIntro').value = s.intro || '';
  if (document.getElementById('sStyle')) document.getElementById('sStyle').value = s.style || '';
  document.getElementById('sGenre').value = s.genre || '自动';
  // 总章数只有一个数：优先后端算好的固定值，老数据取 max（历史上真正生效的就是它）
  if (document.getElementById('sTotalChapters')) {
    const tc = s.total_chapters_fixed || s.chapters || s.total_ch_max || s.total_ch_min || '100';
    document.getElementById('sTotalChapters').value = tc;
  }
  // 每章字数也只有一个数
  if (document.getElementById('sWords')) {
    const wd = s.words_fixed || s.words_max || s.words_min || '2000';
    document.getElementById('sWords').value = wd;
  }
  document.getElementById('sName').value = s.protagonist_name || '';
  document.getElementById('sRealm').value = s.protagonist_realm || '';
  document.getElementById('sPersonality').value = s.protagonist_personality || '';
  if (document.getElementById('sTag')) document.getElementById('sTag').value = s.character_tag || '';
  if (document.getElementById('sShortGoal')) document.getElementById('sShortGoal').value = s.short_goal || '';
  if (document.getElementById('sEmotionHook')) document.getElementById('sEmotionHook').value = s.emotion_hook || '';
  document.getElementById('sGold').value = s.gold_finger || '';
  document.getElementById('sPower').value = s.power_system || '';
  document.getElementById('sVillain').value = s.villain || '';
  document.getElementById('sWorld').value = s.world_setting || '';
  document.getElementById('sOutline').value = s.outline || '';
  if (document.getElementById('sPhases')) document.getElementById('sPhases').value = s.phases || '';
  if (document.getElementById('sMustInclude')) document.getElementById('sMustInclude').value = s.must_include || '';
  if (document.getElementById('sForbiddenWords')) document.getElementById('sForbiddenWords').value = s.forbidden_words || '';
  if (document.getElementById('sEra')) document.getElementById('sEra').value = s.era || '';
  if (document.getElementById('sEraYear')) document.getElementById('sEraYear').value = s.era_year || '';
  if (document.getElementById('sTechLevel')) document.getElementById('sTechLevel').value = s.tech_level || '';
  if (document.getElementById('sStyleAnchors')) document.getElementById('sStyleAnchors').value = s.style_anchors || '';
  if (document.getElementById('sTaboos')) document.getElementById('sTaboos').value = s.taboos || '';
  // 分卷大纲：直接从 canon 读取
  const sVo = document.getElementById('sVolumeOutline');
  if (sVo) {
    sVo.value = s.volume_outline || '';
  }
  // 每章大纲：直接从 canon 读取
  const sCo = document.getElementById('sChapterOutline');
  if (sCo) {
    sCo.value = typeof s.chapter_outline === 'string' ? s.chapter_outline : (s.chapter_outline ? String(s.chapter_outline) : '');
  }
  // 参考小说状态与当前参考方式
  renderReference(s.reference || { exists: false, mode: s.reference_mode || 'style' });
  // 加载版本历史
  loadEditHistory();
}

// ===== 参考小说（上传 TXT/MD，按方式参考写作）=====
window._refInfo = { exists: false, mode: 'style' };

function renderReference(ref) {
  const info = Object.assign({ exists: false, mode: 'style' }, ref || {});
  if (!info.exists) info.mode = info.mode || 'style';
  window._refInfo = info;
  const status = document.getElementById('sRefStatus');
  const btn = document.getElementById('sRefUploadBtn');
  const del = document.getElementById('sRefDelBtn');
  const sel = document.getElementById('sRefMode');
  if (sel && info.mode) {
    const hasOpt = [...sel.options].some(o => o.value === info.mode);
    if (hasOpt) sel.value = info.mode;
    else if (!info.exists) sel.value = 'style';
  }
  if (btn) btn.textContent = info.exists ? '更换参考' : '上传参考小说';
  if (del) del.style.display = info.exists ? '' : 'none';
  if (status) {
    if (info.exists) {
      const chars = Number(info.chars || 0);
      const cText = chars >= 10000 ? (chars / 10000).toFixed(1) + '万字' : chars + '字';
      status.textContent = `已上传：${info.filename || '参考小说'} · ${cText} · ${Number(info.chapters || 0)} 章`;
      status.classList.add('ok');
    } else {
      status.textContent = '未上传参考小说（支持 TXT / MD，最多 20MB）';
      status.classList.remove('ok');
    }
  }
}

async function uploadReference(input) {
  const f = input && input.files && input.files[0];
  if (!f) return;
  const proj = currentProject || window._settingsLoadedFor || '';
  if (!proj) { input.value = ''; toast('先选一本书', 'err'); return; }
  if (!/\.(txt|md|markdown)$/i.test(f.name || '')) {
    input.value = '';
    toast('只支持 TXT 或 MD 文件', 'err');
    return;
  }
  if (f.size > 20 * 1024 * 1024) {
    input.value = '';
    toast('文件超过 20MB，请分卷后再传', 'err');
    return;
  }
  const keyBefore = document.getElementById('sRefMode')?.value || 'style';
  const status = document.getElementById('sRefStatus');
  const btn = document.getElementById('sRefUploadBtn');
  const oldText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.textContent = '上传解析中…'; }
  if (status) { status.textContent = '上传解析中…'; status.classList.remove('ok'); }
  try {
    const fd = new FormData();
    fd.append('file', f);
    const resp = await fetch('/api/projects/' + encodeURIComponent(proj) + '/reference', { method: 'POST', body: fd, cache: 'no-store' });
    const r = await resp.json().catch(() => ({}));
    if (resp.status === 404 || resp.status === 410) {
      const msg = r.detail || r.error || '';
      if (/不存在|删除|已被/.test(msg)) {
        if (proj === (currentProject || window._settingsLoadedFor || '')) await handleProjectGone(msg || '这本书已被删除，已返回书架');
        return;
      }
      throw new Error('后端还没加载参考小说功能，请先到「工具 → 重启后端」再试');
    }
    if (resp.status === 405) {
      throw new Error('后端还是旧版本，请先到「工具 → 重启后端」再上传');
    }
    if (!resp.ok) throw new Error(r.detail || r.error || ('HTTP ' + resp.status));
    if (proj !== (currentProject || window._settingsLoadedFor || '')) return;
    const ref = Object.assign({ exists: true }, r.reference || {});
    // 刚选好的参考方式别被上传接口的默认值冲掉
    if (keyBefore) ref.mode = keyBefore;
    renderReference(ref);
    toast('参考小说已解析：' + Number(ref.chapters || 1) + ' 章');
  } catch (e) {
    if (status) status.textContent = '上传失败：' + (e.message || e);
    toast('上传失败：' + (e.message || e), 'err');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = oldText || '上传参考小说'; }
    if (input) input.value = '';
  }
}

async function deleteReference() {
  if (!currentProject) return;
  const proj = currentProject;
  const ok = await uiConfirm('删除已上传的参考小说？已经生成的大纲和章节不会受影响。', {
    title: '删除参考小说', okText: '删除', cancelText: '取消', danger: true
  });
  if (!ok) return;
  const keyBefore = document.getElementById('sRefMode')?.value || 'style';
  try {
    const resp = await fetch('/api/projects/' + encodeURIComponent(proj) + '/reference', { method: 'DELETE' });
    const r = await resp.json().catch(() => ({}));
    if (resp.status === 404 || resp.status === 410) {
      const msg = r.detail || r.error || '';
      if (/不存在|删除|已被/.test(msg)) {
        if (proj === currentProject) await handleProjectGone(msg || '这本书已被删除，已返回书架');
        return;
      }
      throw new Error('后端还没加载参考小说功能，请先到「工具 → 重启后端」再试');
    }
    if (!resp.ok) throw new Error(r.detail || r.error || ('HTTP ' + resp.status));
    if (proj !== currentProject) return;
    renderReference({ exists: false, mode: keyBefore });
    toast('参考小说已删除');
  } catch (e) {
    toast('删除失败：' + (e.message || e), 'err');
  }
}

async function loadEditHistory() {
  if (!currentProject) return;
  const box = document.getElementById('editHistoryList');
  if (!box) return;
  try {
    const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/edit-history')).json();
    const list = r.history || [];
    if (list.length === 0) {
      box.innerHTML = '<div style="color:var(--text-dim);font-size:12px">暂无编辑历史</div>';
      return;
    }
    box.innerHTML = list.map(h => {
      const time = h.edited_at ? h.edited_at.substring(0, 19).replace('T', ' ') : '';
      return `<div style="padding:8px;background:rgba(0,0,0,0.2);border-radius:6px;margin-bottom:6px">
        <div style="font-size:11px;color:var(--text-dim)">${time}</div>
        <div style="font-size:13px;margin-top:4px">
          ${h.table_name} · 记录#${h.record_id} · 字段：${h.field_name}
        </div>
        <div style="font-size:12px;color:var(--text-dim);margin-top:4px">
          旧：${h.old_value ? h.old_value.substring(0, 50) : ''} → 新：${h.new_value ? h.new_value.substring(0, 50) : ''}
        </div>
      </div>`;
    }).join('');
  } catch(e) {
    box.innerHTML = '<div style="color:var(--text-dim);font-size:12px">加载失败</div>';
  }
}

// 统一的小任务执行器：按钮进入 loading、失败一定给可见提示，不会静默卡死
async function runTask(btnKey, label, fn) {
  const btn = document.querySelector('[onclick="' + btnKey + '"]');
  const oldText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.classList.add('loading'); if (label) btn.textContent = label; }
  try {
    return await fn();
  } catch (e) {
    toast('操作失败：' + (e.message || e), 'err');
    return null;
  } finally {
    if (btn) { btn.disabled = false; btn.classList.remove('loading'); btn.textContent = oldText; }
  }
}

function _importDoneText(r, n) {
  let msg = `已导入 ${n} 章`;
  const rec = String((r && r.reconstruct) || '');
  if (rec.indexOf('未配置模型密钥') === 0) msg += '；未配置模型密钥，AI 角色/设定重建暂未执行，正文可直接阅读。';
  else if (rec.indexOf('失败') === 0) msg += '（设定自动重建未完成，不影响阅读；可稍后在设定页重试）';
  return msg;
}

async function runImport() {
  const text = document.getElementById('importText').value.trim();
  if (!text) return toast('先粘贴内容');
  const out = document.getElementById('importResult');
  out.textContent = '导入中…';
  let cancelled = false;
  const r = await runTask('runImport()', '导入中…', async () => {
    const payload = {project: currentProject, title: document.getElementById('sTitle').value, content: text};
    try {
      return await api('/api/import', { method: 'POST', body: JSON.stringify(payload) });
    } catch (e) {
      if (e && e.status === 409) {
        const ok = await uiConfirm(e.message + '\n\n确认后会按章节号覆盖同名旧章节，其余章节保留。', {
          title: '这本书已经有正文', okText: '覆盖导入', cancelText: '取消', danger: true
        });
        if (!ok) { cancelled = true; return null; }
        return await api('/api/import', { method: 'POST', body: JSON.stringify(Object.assign({}, payload, {force: true})) });
      }
      throw e;
    }
  });
  if (cancelled) { out.textContent = '已取消导入'; return; }
  if (!r) { out.textContent = '导入失败，请重试'; return; }
  const n = r.imported_chapters || 0;
  out.textContent = n ? _importDoneText(r, n) : '没识别到章节，确认正文里有「第1章」这样的标题';
  if (n) {
    toast('导入完成：' + n + ' 章');
    document.getElementById('importText').value = '';
    loadProjects();
    if (r.project === currentProject && typeof loadSettings === 'function') loadSettings();
  }
}
async function uploadFile() {
  const f = document.getElementById('importFile').files[0];
  if (!f) return;
  const out = document.getElementById('importResult');
  const MAX = 30 * 1024 * 1024;
  if (f.size > MAX) { out.textContent = '文件超过 30MB，先切成几份再传'; return; }
  out.textContent = `上传中…（${(f.size / 1024 / 1024).toFixed(1)}MB）`;
  const fd = new FormData();
  fd.append('file', f);
  const url = '/api/import-file?project=' + encodeURIComponent(currentProject || '');
  const send = async (force) => {
    const resp = await fetch(url + (force ? '&force=true' : ''), {method: 'POST', body: fd});
    const data = await resp.json().catch(() => ({}));
    return {resp, data};
  };
  try {
    let {resp, data} = await send(false);
    if (resp.status === 409) {
      const ok = await uiConfirm((data.detail || data.error || '这本书已经有正文。') + '\n\n确认后会按章节号覆盖同名旧章节，其余章节保留。', {
        title: '这本书已经有正文', okText: '覆盖导入', cancelText: '取消', danger: true
      });
      if (!ok) { out.textContent = '已取消导入'; return; }
      ({resp, data} = await send(true));
    }
    if (!resp.ok) throw new Error(data.detail || data.error || ('HTTP ' + resp.status));
    out.textContent = data.error ? ('导入失败：' + data.error) : _importDoneText(data, data.imported_chapters || 0);
    if (!data.error) {
      toast('文件导入完成');
      document.getElementById('importFile').value = '';
      loadProjects();
      if (data.project === currentProject && typeof loadSettings === 'function') loadSettings();
    }
  } catch (e) {
    out.textContent = '上传失败：' + e.message;
  }
}
async function extractStyle() {
  const text = document.getElementById('styleText').value.trim();
  if (!text) return toast('先粘贴参考文本');
  const out = document.getElementById('styleResult');
  out.textContent = '提取中…';
  const r = await runTask('extractStyle()', '提取中…', () => api('/api/extract-style', {
    method: 'POST',
    body: JSON.stringify({project: currentProject, reference_text: text})
  }));
  if (!r) { out.textContent = '提取失败，请重试'; return; }
  if (r.style) {
    out.textContent = '风格指纹已保存：' + (r.style.style_guide || '');
    toast('风格指纹已保存');
  } else {
    out.textContent = r.error || '没提取到有效结果';
  }
}
async function runDeslop() {
  const ch = parseInt(document.getElementById('deslopCh').value);
  if (!ch) return toast('先填章节号');
  const out = document.getElementById('deslopResult');
  out.textContent = '去 AI 味重写中…';
  const r = await runTask('runDeslop()', '处理中…', () => api('/api/deslop', {
    method: 'POST', body: JSON.stringify({project: currentProject, chapter: ch})
  }));
  if (!r) { out.textContent = '处理失败'; return; }
  if (r.error) { out.textContent = '失败：' + r.error; return; }
  out.textContent = `第${ch}章完成：${r.before || '?'}字 → ${r.after || '?'}字`;
}
async function runRadar() {
  document.getElementById('radarResult').innerHTML = '<div style="text-align:center;color:var(--text-dim);padding:40px">分析中（首次约10秒，之后直接读缓存）...</div>';
  const r = await (await fetch('/api/radar')).json();
  if (r.cached) {
    const tip = document.createElement('div');
    tip.style.cssText = 'font-size:11px;color:var(--text-dim);text-align:right;margin:4px 0';
    tip.textContent = '缓存结果 · ' + Math.round((r.age_seconds || 0) / 60) + ' 分钟前生成';
    document.getElementById('radarResult').appendChild(tip);
  }
  const icons = {
    '都市': '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M9 21V9"/>',
    '修仙': '<path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5"/>',
    '系统': '<circle cx="12" cy="12" r="3"/><path d="M12 1v6m0 10v6M4.22 4.22l4.24 4.24m7.08 7.08l4.24 4.24M1 12h6m10 0h6"/>',
    '历史': '<circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 4"/>',
    '游戏': '<line x1="6" y1="12" x2="10" y2="12"/><line x1="8" y1="10" x2="8" y2="14"/><rect x="2" y="6" width="20" height="12" rx="2"/>',
    '科幻': '<circle cx="12" cy="12" r="3"/><circle cx="12" cy="12" r="10"/>',
    '悬疑': '<path d="M9 12l2 2 4-4"/><circle cx="12" cy="12" r="10"/>',
    '言情': '<path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/>',
    '默认': '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>'
  };
  function getIcon(genre) {
    for (const k in icons) if (genre.includes(k)) return icons[k];
    return icons['默认'];
  }
  let html = '';
  if (r.rising && r.rising.length) {
    html += '<div style="margin:16px 0 8px;font-size:14px;color:var(--accent-light)">正在上升</div>';
    r.rising.forEach(t => {
      html += '<div style="display:flex;gap:12px;background:rgba(138,174,60,0.08);border-radius:14px;padding:14px;margin:10px 0">'
        + '<div style="flex-shrink:0;width:44px;height:44px;background:rgba(138,174,60,0.15);border-radius:12px;display:flex;align-items:center;justify-content:center;color:var(--accent-light)">'
        + '<svg style="width:22px;height:22px" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">' + getIcon(t.genre) + '</svg></div>'
        + '<div style="flex:1;min-width:0">'
        + '<div style="font-size:16px;font-weight:600;color:var(--accent-light)">' + t.genre + '</div>'
        + '<div style="font-size:12px;color:var(--text-dim);margin:4px 0">' + t.why + '</div>'
        + '<div style="font-size:13px;color:var(--orange);padding:6px 8px;background:rgba(228,136,63,0.1);border-radius:6px;margin:6px 0">钩子：' + t.hook + '</div>'
        + '</div></div>';
    });
  }
  if (r.avoid && r.avoid.length) {
    html += '<div style="margin:16px 0 8px;font-size:14px;color:var(--red)">别碰</div><div style="display:flex;flex-wrap:wrap;gap:8px">';
    r.avoid.forEach(a => html += '<span style="padding:6px 12px;background:rgba(255,107,107,0.15);border-radius:20px;font-size:13px;color:var(--red)">' + a + '</span>');
    html += '</div>';
  }
  if (r.golden_ideas && r.golden_ideas.length) {
    html += '<div style="margin:16px 0 8px;font-size:14px;color:var(--accent-light)">黄金开篇建议</div>';
    r.golden_ideas.forEach((g,i) => html += '<div style="background:linear-gradient(135deg,rgba(138,174,60,0.15),rgba(228,136,63,0.1));padding:14px;border-radius:12px;margin:8px 0;font-size:14px"><b>#'+(i+1)+'</b> '+g+'</div>');
  }
  document.getElementById('radarResult').innerHTML = html || '分析失败，请重试';
}

async function runReview() {
  const ch = parseInt(document.getElementById('reviewCh').value);
  if (!ch) return toast('先填章节号');
  const out = document.getElementById('reviewResult');
  out.textContent = '审稿中…';
  const r = await runTask('runReview()', '审稿中…', () => api('/api/review', {
    method: 'POST', body: JSON.stringify({project: currentProject, chapter: ch})
  }));
  if (!r) { out.textContent = '审稿失败'; return; }
  if (r.error) { out.textContent = '失败：' + r.error; return; }
  if (r.raw) { out.textContent = 'AI 返回的不是标准 JSON，原文如下：\n\n' + r.raw; return; }
  const lines = [];
  Object.keys(r).forEach(k => {
    if (k === '修改建议' || k === 'suggestions') return;
    const v = r[k];
    if (v && typeof v === 'object' && v.score != null) {
      const stars = '★'.repeat(Math.max(0, Math.min(10, Math.round(v.score)))) ;
      lines.push(`${k}　${v.score}/10　${stars}${v.comment ? '\n　　' + v.comment : ''}`);
    } else if (typeof v === 'string') {
      lines.push(`${k}：${v}`);
    } else if (v != null) {
      lines.push(`${k}：${JSON.stringify(v)}`);
    }
  });
  const sugg = r['修改建议'] || r.suggestions || [];
  if (Array.isArray(sugg) && sugg.length) {
    lines.push('', '修改建议：');
    sugg.forEach((s, i) => lines.push(`${i + 1}. ${typeof s === 'string' ? s : JSON.stringify(s)}`));
  }
  out.textContent = lines.length ? lines.join('\n') : '没有解析出内容';
}

// ===== 故事档案（设定库）=====
let _bibleMentions = {};
function renderBible(s, bible, mentions) {
  const box = document.getElementById('bibleStats');
  const out = document.getElementById('bibleOut');
  if (!s) { if (box) box.innerHTML = '<span class="hint">还没有设定库</span>'; return; }
  _bibleMentions = {};
  (mentions || []).forEach(m => { _bibleMentions[m.name] = m; });
  const items = [
    ['人物', s.chars], ['物品', s.items], ['地点', s.places],
    ['规则', s.rules], ['时间线', s.timeline], ['伏笔待收', s.hooks_open + '/' + s.hooks_total]
  ];
  box.innerHTML = items.map(([k, v]) => `<div class="bible-stat"><b>${v ?? 0}</b><span>${k}</span></div>`).join('');
  const lines = [];
  (bible && bible.chars || []).slice(0, 12).forEach(c => {
    const m = _bibleMentions[c.name];
    const seen = m ? `｜出现 ${m.count} 次（第${m.first}–${m.last}章）` : '';
    lines.push(`${c.name}${c.aliases && c.aliases.length ? '（' + c.aliases.join('/') + '）' : ''}` +
      `${c.realm ? '｜' + c.realm : ''}${c.state && c.state !== '主角' ? '｜' + c.state : ''}${seen}`);
    const pr = (c.progressions || []).slice(-2);
    pr.forEach(x => lines.push(`　└ 第${x.ch}章 ${x.note}`));
  });
  if ((bible && bible.hooks || []).length) {
    const open = bible.hooks.filter(h => !h.paid).slice(0, 6).map(h => `第${h.planted}章 ${h.desc}`);
    if (open.length) lines.push('', '未回收伏笔：', ...open.map(x => '· ' + x));
  }
  out.textContent = lines.join('\n');
}

async function loadBible() {
  const book = currentReadBook || currentProject;
  if (!book) return;
  try {
    const r = await api(`/api/projects/${encodeURIComponent(book)}/bible`);
    renderBible(r.summary, r.bible, r.mentions);
  } catch (e) {
    const box = document.getElementById('bibleStats');
    if (box) box.innerHTML = `<span class="hint">读取失败：${esc(e.message)}</span>`;
  }
}

let _lastDelta = null, _lastDeltaCh = 0;
async function extractBible() {
  const book = currentReadBook || currentProject;
  const ch = parseInt(document.getElementById('bibleCh').value) ||
             parseInt(localStorage.getItem('read_pos_' + book) || '0', 10) || 0;
  if (!book || !ch) return toast('先填章节号');
  const out = document.getElementById('bibleOut');
  out.textContent = '抽取中，约 5–15 秒…';
  const r = await runTask('extractBible()', '抽取设定…', () => api(
    `/api/projects/${encodeURIComponent(book)}/bible/extract`,
    { method: 'POST', body: JSON.stringify({ chapter: ch }) }
  ));
  if (!r) { out.textContent = '抽取失败'; return; }
  if (!r.ok) { out.textContent = '抽取失败：' + (r.error || '模型没有返回可用设定'); return; }
  _lastDelta = r.delta; _lastDeltaCh = r.chapter || ch;
  const pend = r.pending || [];
  if (!pend.length) { out.textContent = '本章没抽到新设定'; return; }
  out.innerHTML = `<div class="hint">抽出 ${pend.length} 条，取消勾选不要的，再入库：</div>` +
    pend.map(p => `<label class="bible-pend"><input type="checkbox" class="bible-ck" value="${p.id}" checked>` +
      `<span class="bible-kind">${esc(p.kind)}</span>${esc(p.label)}</label>`).join('') +
    `<div class="bible-pend-actions"><button class="btn" onclick="applyBible()">确认入库</button>` +
    `<button class="btn btn-ghost" onclick="document.getElementById('bibleOut').textContent='已放弃这次抽取'">全部丢弃</button></div>`;
}

async function applyBible() {
  const book = currentReadBook || currentProject;
  const ids = [...document.querySelectorAll('.bible-ck')].filter(c => c.checked).map(c => c.value);
  if (!ids.length) return toast('一条都没勾');
  const out = document.getElementById('bibleOut');
  const r = await runTask('applyBible()', '写入设定库…', () => api(
    `/api/projects/${encodeURIComponent(book)}/bible/apply`,
    { method: 'POST', body: JSON.stringify({ chapter: _lastDeltaCh, delta: _lastDelta, accept: ids }) }
  ));
  if (!r || !r.ok) { out.textContent = '入库失败'; return; }
  const st = r.stats || {};
  toast(`已入库：人物${st.chars || 0} 物品${st.items || 0} 伏笔${st.hooks || 0}`);
  const b = await api(`/api/projects/${encodeURIComponent(book)}/bible`);
  renderBible(b.summary, b.bible, b.mentions);
}

// ===== 图纸体检 =====
async function runBlueprint() {
  const book = currentReadBook || currentProject;
  const out = document.getElementById('bpOut');
  if (!book) { out.textContent = '先选一本书'; return; }
  out.textContent = '检查中…';
  try {
    const d = await api(`/api/projects/${encodeURIComponent(book)}/blueprint`);
    let html = `<div class="audit-head"><span class="audit-score ${d.ok ? '' : 'bad'}">${d.ok ? '可开写' : '缺图纸'}</span>
      <span class="audit-sub">大纲 ${d.stats.real}/${d.stats.events} 条有效</span></div>`;
    html += (d.blockers || []).map(x =>
      `<div class="ledger-row warn"><span class="ledger-dot">✕</span><span class="ledger-desc">${esc(x)}</span></div>`).join('');
    html += (d.warnings || []).map(x =>
      `<div class="ledger-row"><span class="ledger-dot">▲</span><span class="ledger-desc">${esc(x)}</span></div>`).join('');
    if (d.ok && !(d.warnings || []).length) html += '<div class="hint">图纸齐全，可以直接开写</div>';
    out.innerHTML = html;
  } catch (e) { out.textContent = '检查失败：' + e.message; }
}

// ===== 成品验收（读者线）=====
function renderAcceptance(d) {
  const out = document.getElementById('accOut');
  if (!out) return;
  if (!d || d.error) { out.textContent = (d && d.error) || '验收失败'; return; }
  const ok = d.pass;
  let html = `<div class="audit-head"><span class="audit-score ${ok ? '' : 'bad'}">${d.score}/${d.total}</span>
    <span class="audit-sub">${ok ? '过读者线' : '没过读者线'}${d.words ? '　' + d.words + ' 字' : ''}${d.model_note ? '　读者：' + esc(d.model_note) : ''}</span></div>`;
  html += (d.dims || []).map(x => {
    if (x.key === 'note') return '';
    const v = typeof x.value === 'number' ? x.value : esc(x.value);
    return `<div class="ledger-row ${x.ok ? '' : 'warn'}"><span class="ledger-dot">${x.ok ? '✓' : '✕'}</span>` +
      `<span class="ledger-desc">${esc(x.label)}</span><span class="ledger-note">${v}</span></div>`;
  }).join('');
  const fixes = (d.fixes || []).filter(Boolean);
  if (fixes.length) {
    html += `<div class="hint" style="margin-top:8px">要补的：</div>` +
      fixes.map(f => `<div class="sweep-item warn"><div class="sweep-text">${esc(f)}</div></div>`).join('');
  }
  if (!ok && d.fix_prompt) {
    html += `<button class="btn btn-ghost" style="margin-top:8px" onclick="copyAccFix()">复制定向返修指令</button>`;
    out.dataset.fix = d.fix_prompt;
  }
  out.innerHTML = html;
}

async function runAcceptance() {
  const book = currentReadBook || currentProject;
  const ch = parseInt(document.getElementById('accCh').value) ||
             parseInt(localStorage.getItem('read_pos_' + book) || '0', 10) || 0;
  if (!book || !ch) return toast('先填章节号');
  const out = document.getElementById('accOut');
  const useModel = document.getElementById('accModel').checked ? 1 : 0;
  out.textContent = useModel ? '统计 + 叫模型当读者…' : '统计中…';
  try {
    const r = await api(`/api/projects/${encodeURIComponent(book)}/acceptance/${ch}?model=${useModel}`);
    renderAcceptance(r);
  } catch (e) { out.textContent = '验收失败：' + e.message; }
}

// 字数补齐：偏短接着往下写，偏长精简；只动这一章
async function fixLength() {
  const book = currentReadBook || currentProject;
  const ch = parseInt(document.getElementById('lenCh').value) ||
             parseInt(localStorage.getItem('read_pos_' + book) || '0', 10) || 0;
  if (!book || !ch) return toast('先填章节号');
  const out = document.getElementById('lenOut');
  const msg = document.getElementById('lenMsg');
  out.textContent = '正在补…（免费的线可能要等十几秒，最长会跑两轮）';
  if (msg) msg.textContent = '';
  try {
    const r = await api(`/api/projects/${encodeURIComponent(book)}/chapters/${ch}/fix-length`, {
      method: 'POST', body: JSON.stringify({})
    });
    if (r.error) { out.textContent = r.error; return; }
    const logs = (r.log || []).map(l => `<div class="ledger-row"><span class="ledger-dot">·</span><span class="ledger-desc">${esc(l)}</span></div>`).join('');
    let prose = '';
    if (r.prose) {
      const p = r.prose;
      const bad = (p.issues || []);
      const color = bad.length ? '#e8b25a' : '#7bc47f';
      prose = `<div class="hint" style="margin-top:6px;color:${color}">文风体检：句均 ${p.avg_sent} 字 · 碎句 ${Math.round(p.staccato_rate * 100)}% · 生活细节 ${p.life_per_k}/千字${bad.length ? '　·　' + bad.map(i => esc(i.msg)).join('；') : '　·　通过'}</div>`;
    }
    out.innerHTML = `<div class="audit-head"><span class="audit-score">${esc(r.before)} → ${esc(r.after)}</span>
      <span class="audit-sub">第 ${ch} 章${r.range ? '　目标 ' + r.range[0] + '–' + r.range[1] + ' 字' : ''}</span></div>${logs}${prose}`;
    if (typeof r.after === 'number') toast(`第 ${ch} 章：${r.before} → ${r.after} 字`);
    loadChapterList && loadChapterList();
  } catch (e) {
    out.textContent = '补齐失败：' + e.message;
  }
}

async function runAcceptanceBook() {  const book = currentReadBook || currentProject;
  if (!book) return;
  const out = document.getElementById('accOut');
  out.textContent = '全书统计中…';
  try {
    const r = await api(`/api/projects/${encodeURIComponent(book)}/acceptance`);
    const s = r.summary || {}, rows = r.chapters || [];
    if (!s.chapters) { out.textContent = '这本书还没有章节'; return; }
    let html = `<div class="audit-head"><span class="audit-score">${s.pass_rate}%</span>
      <span class="audit-sub">${s.pass}/${s.chapters} 章过读者线　均分 ${s.avg_score}/${rows[0] ? rows[0].total : 10}</span></div>`;
    html += (s.top_issues || []).map(i =>
      `<div class="ledger-row warn"><span class="ledger-dot">▲</span><span class="ledger-desc">${esc(i.label)}</span><span class="ledger-note">${i.count} 章</span></div>`).join('');
    html += `<div class="hint" style="margin-top:8px">没过的章：</div>`;
    const bad = rows.filter(x => !x.pass);
    html += bad.length ? bad.map(x =>
      `<div class="ledger-row warn"><span class="ledger-dot">✕</span><span class="ledger-desc">第${x.chapter}章 ${x.score}/${x.total}</span>` +
      `<span class="ledger-note">${esc((x.fails || []).slice(0, 3).join('、'))}</span></div>`).join('')
      : '<div class="hint">全部过关</div>';
    out.innerHTML = html;
  } catch (e) { out.textContent = '体检失败：' + e.message; }
}

function copyAccFix() {
  const txt = document.getElementById('accOut').dataset.fix || '';
  if (!txt) return;
  navigator.clipboard.writeText(txt).then(() => toast('指令已复制，贴给模型即可'), () => toast('复制失败'));
}

// ===== 句式体检 =====
function renderStyle(d) {
  const out = document.getElementById('styleOut');
  if (!out) return;
  if (!d || !d.ok) { out.textContent = (d && d.error) || '体检失败'; return; }
  const m = d.metrics || {}, c = d.components || {};
  const bar = (label, v) => {
    const w = Math.max(4, Math.round((v || 0) * 10));
    return `<div class="style-bar"><span>${label}</span><i style="width:${w}%"></i><b>${v}</b></div>`;
  };
  const maxLen = Math.max(...(d.curve || [10]), 20);
  const curve = (d.curve || []).map((n, i) =>
    `<i style="height:${Math.max(3, Math.round(n / maxLen * 46))}px" title="第${i + 1}句 ${n}字"></i>`).join('');
  let html = `<div class="audit-head"><span class="audit-score">${d.score}</span>
    <span class="audit-sub">句式分 / 10　${m.sents} 句　均长 ${m.avg_len}　标准差 ${m.std}　对话 ${m.dialogue}%</span></div>`;
  html += `<div class="style-bars">${bar('节奏', c.rhythm)}${bar('用词', c.words)}${bar('结构', c.structure)}</div>`;
  html += `<div class="style-curve">${curve}</div>`;
  html += (d.issues || []).length
    ? d.issues.map(i => `<div class="sweep-item ${i.level === 'warn' ? 'warn' : ''}">` +
        `<div class="sweep-head"><span class="sweep-kind">${esc(i.kind)}</span>${esc(i.where || '')}</div>` +
        `<div class="sweep-text">${esc(i.text)}</div><div class="sweep-hint">${esc(i.hint || '')}</div></div>`).join('')
    : '<div class="hint">没发现明显问题</div>';
  out.innerHTML = html;
}

async function runStyle() {
  const book = currentReadBook || currentProject;
  const ch = parseInt(document.getElementById('styleCh').value) ||
             parseInt(localStorage.getItem('read_pos_' + book) || '0', 10) || 0;
  if (!book || !ch) return toast('先填章节号');
  const out = document.getElementById('styleOut');
  out.textContent = '体检中…';
  try {
    const r = await api(`/api/projects/${encodeURIComponent(book)}/chapters/${ch}/style`);
    renderStyle(r);
  } catch (e) { out.textContent = '体检失败：' + e.message; }
}

// ===== 伏笔台账 =====
function renderLedger(d) {
  const out = document.getElementById('ledgerOut');
  if (!out) return;
  if (!d || !d.ok) { out.innerHTML = '<span class="hint">还没有伏笔记录，先从章节抽取设定</span>'; return; }
  const s = d.stats || {};
  let html = `<div class="sweep-meta">共 ${s.total || 0} 条 · 未回收 ${s.open || 0} · 已回收 ${s.closed || 0} · 需处理 ${s.stale || 0}</div>`;
  html += (d.items || []).map(i => {
    const dot = i.level === 'fail' ? '✕' : (i.level === 'warn' ? '▲' : (i.level === 'info' ? '·' : '✓'));
    return `<div class="ledger-row ${i.level}"><span class="ledger-dot">${dot}</span>` +
      `<span class="ledger-desc">${esc(i.desc)}</span>` +
      `<span class="ledger-note">${esc(i.note)}</span></div>`;
  }).join('') || '<div class="hint">还没有伏笔记录</div>';
  out.innerHTML = html;
}

async function loadLedger() {
  const book = currentReadBook || currentProject;
  if (!book) return;
  try {
    const r = await api(`/api/projects/${encodeURIComponent(book)}/ledger`);
    renderLedger(r);
  } catch (e) { /* 忽略 */ }
}

// ===== 全书深扫 =====
function renderSweep(d) {
  const out = document.getElementById('sweepOut');
  if (!out) return;
  if (!d || !d.issues) { out.innerHTML = '<span class="hint">还没扫过</span>'; return; }
  const st = d.stats || {};
  let html = `<div class="sweep-meta">第${d.range[0]}–${d.range[1]}章 · ${d.chapters} 章 · ${esc(d.generated_at)} · 用时 ${d.cost_seconds}s · 硬伤 ${st.fail || 0} / 提醒 ${st.warn || 0}`;
  if (st.dropped) html += ` · 丢弃无证据 ${st.dropped} 条`;
  html += '</div>';
  if (d.error) html += `<div class="sweep-err">${esc(d.error)}</div>`;
  html += (d.issues || []).map(i => `<div class="sweep-item ${i.level}">` +
    `<div class="sweep-head"><span class="sweep-kind">${esc(i.kind)}</span>${esc(i.where || '')}</div>` +
    `<div class="sweep-text">${esc(i.text || '')}</div>` +
    `<div class="sweep-hint">${esc(i.hint || '')}</div></div>`).join('');
  if (!(d.issues || []).length) html += '<div class="hint">没扫出跨章矛盾</div>';
  out.innerHTML = html;
}

async function loadSweep() {
  const book = currentReadBook || currentProject;
  if (!book) return;
  try {
    const r = await api(`/api/projects/${encodeURIComponent(book)}/booksweep`);
    renderSweep(r.data);
  } catch (e) { /* 没有历史结果就算了 */ }
}

async function runSweep() {
  const book = currentReadBook || currentProject;
  if (!book) return toast('先选一本书');
  const from = parseInt(document.getElementById('sweepFrom').value) || 0;
  const to = parseInt(document.getElementById('sweepTo').value) || 0;
  const out = document.getElementById('sweepOut');
  out.textContent = '深扫中，全书大约 20–60 秒…';
  const r = await runTask('runSweep()', '全书深扫…', () => api(
    `/api/projects/${encodeURIComponent(book)}/booksweep`,
    { method: 'POST', body: JSON.stringify({ start: from, end: to }) }
  ));
  if (!r) { out.textContent = '深扫失败'; return; }
  if (!r.ok) { out.textContent = '深扫失败：' + (r.error || ''); return; }
  renderSweep(r);
}
function toggleDimEv(el) {
  el.classList.toggle('open');
}

function filterAudit(btn, mode) {
  document.querySelectorAll('.af-btn').forEach(b => b.classList.remove('active'));
  if (btn) btn.classList.add('active');
  document.querySelectorAll('#auditDims .audit-dim').forEach(el => {
    const st = el.dataset.st;
    const show = mode === 'all' || (mode === 'bad' && (st === 'fail' || st === 'warn')) || (mode === 'fail' && st === 'fail');
    el.style.display = show ? '' : 'none';
  });
  document.querySelectorAll('#auditDims .audit-group').forEach(g => {
    const any = Array.from(g.querySelectorAll('.audit-dim')).some(d => d.style.display !== 'none');
    g.style.display = any ? '' : 'none';
  });
}

function renderAudit39(d) {
  const box = document.getElementById('auditResult');
  if (!d || !d.overall) { box.innerHTML = '<div class="hint">没有审计结果</div>'; return; }
  const catName = {consistency:'设定一致性',timeline:'时间线',coherence:'叙事连贯',ooc:'角色一致性',
                   pacing:'爽点与节奏',ai_tone:'AI味',reader_contract:'读者契约'};
  const dots = {pass:'●',warn:'▲',fail:'✕',unsure:'○'};
  let html = `<div class="audit-head"><span class="audit-score">${d.overall}</span>
    <span class="audit-sub">综合分 / 10　模型 ${d.llm_avg ?? '—'}　硬指标 ${d.code_score ?? '—'}</span></div>`;
  const vText = d.verdict === 'fix'
    ? `需修正 ${(d.fails || []).length} 处`
    : (d.verdict === 'review' ? `无硬伤，${d.warn_count || 0} 维待复核` : '全部通过');
  html += `<div class="audit-verdict ${d.verdict || ''}">${vText}</div>`;
  if (d.summary) html += `<div class="audit-summary">${esc(d.summary)}</div>`;
  if ((d.fails || []).length) {
    html += '<div class="audit-issues"><div class="audit-group-t">必须修正</div>' +
      d.fails.map(f => `<div class="audit-issue">✕ 第${f.id}维 ${esc(f.name)}：${esc(f.note)}</div>`).join('') + '</div>';
  }

  html += '<div class="audit-cats">';
  Object.keys(catName).forEach(k => {
    const v = (d.categories || {})[k];
    const w = v ? v * 10 : 0;
    html += `<div class="audit-cat"><span>${catName[k]}</span>
      <div class="audit-bar"><i style="width:${w}%"></i></div>
      <b>${v ?? '—'}</b></div>`;
  });
  html += '</div>';

  const groups = {};
  (d.dims || []).forEach(x => { (groups[x.group] = groups[x.group] || []).push(x); });
  const badN = (d.dims || []).filter(x => x.status === 'fail' || x.status === 'warn').length;
  html += `<div class="audit-filter">
      <button class="af-btn active" onclick="filterAudit(this,'all')">全部 ${(d.dims || []).length}</button>
      <button class="af-btn" onclick="filterAudit(this,'bad')">只看问题 ${badN}</button>
      <button class="af-btn" onclick="filterAudit(this,'fail')">只看硬伤 ${(d.dims || []).filter(x => x.status === 'fail').length}</button>
    </div>`;
  html += '<div class="audit-dims" id="auditDims">';
  Object.keys(groups).forEach(g => {
    html += `<div class="audit-group"><div class="audit-group-t">${g}</div>`;
    groups[g].forEach(x => {
      const ev = (x.evidence || '').trim();
      const conf = (x.confidence === 0 || x.confidence) ? x.confidence : null;
      html += `<div class="audit-dim ${x.status}" data-st="${x.status}" onclick="toggleDimEv(this)">
        <span class="audit-dot">${dots[x.status] || '●'}</span>
        <span class="audit-dim-n">${x.id}. ${esc(x.name)}</span>
        <span class="audit-dim-v">${esc(x.note || '')}</span>
        ${(ev || conf !== null) ? `<div class="audit-ev">${ev ? esc(ev) : '模型没有给出原文依据'}<i>${conf !== null ? '置信度 ' + conf : ''}</i></div>` : ''}</div>`;
    });
    html += '</div>';
  });
  html += '</div>';

  const c = d.compare;
  if (c && c.deltas && c.deltas.length) {
    html += `<div class="audit-compare"><div class="audit-group-t">对比原文（${c.verdict}）</div>`;
    c.deltas.forEach(x => {
      const cls = x.better === true ? 'good' : (x.better === false ? 'bad' : 'same');
      html += `<div class="audit-delta"><span>${x.label}</span>
        <b>${x.old}${x.unit} → ${x.new}${x.unit}</b>
        <span class="${cls}">${cls === 'good' ? '改善' : cls === 'bad' ? '变差' : '持平'}</span></div>`;
    });
    html += '</div>';
  }

  if ((d.critical || []).length) {
    html += '<div class="audit-issues"><div class="audit-group-t">严重问题</div>' +
      d.critical.map(x => `<div class="audit-issue">✕ ${esc(x)}</div>`).join('') + '</div>';
  }
  if ((d.warnings || []).length) {
    html += '<div class="audit-issues"><div class="audit-group-t">改进建议</div>' +
      d.warnings.map(x => `<div class="audit-issue">· ${esc(x)}</div>`).join('') + '</div>';
  }
  box.innerHTML = html;
}

async function runAudit39() {
  const book = currentReadBook || currentProject;
  const ch = parseInt(document.getElementById('auditCh').value) || parseInt(localStorage.getItem('read_pos_' + book) || '0', 10) || 0;
  if (!ch) return toast('先填章节号');
  const box = document.getElementById('auditResult');
  box.innerHTML = '<div class="hint">体检中，约 10–30 秒…</div>';
  const r = await runTask('runAudit39()', '体检中…', () => api('/api/audit', {
    method: 'POST', body: JSON.stringify({project: book, chapter: ch})
  }));
  if (!r) { box.innerHTML = '<div class="hint">体检失败</div>'; return; }
  if (!r.ok) { box.innerHTML = `<div class="hint">体检未完成：${esc(r.error || '模型输出异常')}，可再点一次重试</div>`; return; }
  renderAudit39(r.detail);
}

async function loadAudit39() {
  const book = currentReadBook || currentProject;
  const ch = parseInt(document.getElementById('auditCh').value) || parseInt(localStorage.getItem('read_pos_' + book) || '0', 10) || 0;
  if (!ch) return toast('先填章节号');
  const box = document.getElementById('auditResult');
  box.innerHTML = '<div class="hint">读取中…</div>';
  try {
    const r = await api(`/api/projects/${encodeURIComponent(currentReadBook || currentProject)}/chapters/${ch}/audit`);
    if (!r.has_audit) { box.innerHTML = '<div class="hint">这一章还没做过体检</div>'; return; }
    renderAudit39(r.audit);
  } catch (e) {
    box.innerHTML = `<div class="hint">读取失败：${esc(e.message)}</div>`;
  }
}

async function runCover() {
  const out = document.getElementById('coverResult');
  out.textContent = '生成中（约 10–20 秒）…';
  const r = await runTask('runCover()', '生成中…', () => api('/api/cover/generate', {
    method: 'POST',
    body: JSON.stringify({
      title: document.getElementById('sTitle').value,
      genre: document.getElementById('sGenre').value,
      protagonist: document.getElementById('sName').value,
      extra_prompt: document.getElementById('coverExtra').value,
    })
  }));
  if (!r) { out.textContent = '生成失败，请重试'; return; }
  if (r.url) {
    out.innerHTML = `<img src="${esc(r.url)}" style="max-width:200px;border-radius:10px;display:block" onerror="this.style.display='none'">`
      + `<a href="${esc(r.url)}" target="_blank" rel="noopener" style="font-size:12px;margin-top:6px;display:inline-block">打开大图</a>`;
  } else {
    out.textContent = '失败：' + (r.detail || r.error || '接口没有返回图片地址');
  }
}
async function runStyleExtract() {
  const el = document.getElementById('styleText2');
  const text = el ? el.value.trim() : '';
  if (!text) return toast('先粘贴文字');
  const out = document.getElementById('styleResult2');
  out.textContent = '分析中…';
  const r = await runTask('runStyleExtract()', '分析中…', () => api('/api/styleguide/extract', {
    method: 'POST', body: JSON.stringify({text: text, project: currentProject})
  }));
  if (!r) { out.textContent = '分析失败'; return; }
  if (r.error) { out.textContent = '失败：' + r.error; return; }
  out.textContent = '已学到文风：\n' + (r.guide || '（空）');
}
async function runDoctor() {
  const box = document.getElementById('doctorResult');
  if (box) box.innerHTML = '<div style="color:var(--text-dim)">检查中…</div>';
  const r = await runTask('runDoctor()', '检查中…', () => api('/api/projects/' + encodeURIComponent(currentProject) + '/doctor'));
  if (!r) { if (box) box.innerHTML = '<div style="color:var(--red)">检查失败</div>'; return; }
  let html = '';
  if (r.ok) html += '<div style="color:#4caf50"><svg style="width:14px;height:14px;vertical-align:middle" viewBox="0 0 24 24" fill="none" stroke="#4caf50" stroke-width="2"><polyline points="20 6 9 17 4 12"/></svg> 体检通过</div>';
  (r.issues || []).forEach(i => html += `<div style="color:#f44336;margin-top:4px">· ${esc(i)}</div>`);
  (r.warnings || []).forEach(w => html += `<div style="color:#ff9800;margin-top:4px">· ${esc(w)}</div>`);
  (r.info || []).forEach(i => html += `<div style="color:var(--text-dim);margin-top:4px">· ${esc(i)}</div>`);
  box.innerHTML = html || '<div style="color:var(--text-dim)">没有可显示的结果</div>';
}
async function runDeconstruct() {
  const text = document.getElementById('deconstructText').value.trim();
  if (!text) return toast('先粘贴对标文本');
  const out = document.getElementById('deconstructResult');
  out.textContent = '拆解中…';
  const r = await runTask('runDeconstruct()', '拆解中…', () => api('/api/deconstruct', {
    method: 'POST', body: JSON.stringify({text: text, genre: document.getElementById('sGenre').value})
  }));
  if (!r) { out.textContent = '拆解失败'; return; }
  if (r.error) { out.textContent = '失败：' + (r.raw || r.error); return; }
  const rows = [
    ['钩子类型', r.hook_type], ['开篇分析', r.opening_analysis], ['爽点节奏', r.cool_point_pattern],
    ['章末钩子', r.chapter_hook], ['主角印象', r.protagonist_impression]
  ].filter(x => x[1]);
  let txt = rows.map(x => x[0] + '：' + x[1]).join('\n');
  const rules = r.transferable_rules || [];
  if (rules.length) txt += '\n\n可迁移规则：\n' + rules.map(x => '· ' + x).join('\n');
  out.textContent = txt || '没解析出内容';
}
async function runTypoCheck() {
  const ch = document.getElementById('typoCh').value;
  if (!ch) return toast('请输入章节号');
  const out = document.getElementById('typoResult');
  out.textContent = '检查中…';
  const r = await runTask('runTypoCheck()', '检查中…', () => api('/api/typo_check', {
    method: 'POST', body: JSON.stringify({project: currentProject, chapter: parseInt(ch)})
  }));
  if (!r) { out.textContent = '检查失败'; return; }
  if (r.error) { out.textContent = '失败：' + r.error; return; }
  const list = r.typos || [];
  if (!list.length) { out.textContent = '通过：没有发现错别字'; return; }
  out.textContent = `发现 ${list.length} 处：\n` + list.map(t => `· 「${t.wrong}」→「${t.right}」（第${t.line}行）`).join('\n');
}
async function runSensitiveCheck() {
  const ch = document.getElementById('sensitiveCh').value;
  if (!ch) return toast('请输入章节号');
  const out = document.getElementById('sensitiveResult');
  out.textContent = '检查中…';
  const r = await runTask('runSensitiveCheck()', '检查中…', () => api('/api/sensitive_check', {
    method: 'POST', body: JSON.stringify({project: currentProject, chapter: parseInt(ch)})
  }));
  if (!r) { out.textContent = '检查失败'; return; }
  if (r.error) { out.textContent = '失败：' + r.error; return; }
  const list = r.words || [];
  if (!list.length) { out.textContent = '通过：没有发现敏感词'; return; }
  out.textContent = `发现 ${list.length} 个：\n` + list.map(w => `· 「${w.word}」出现 ${w.count} 次`).join('\n');
}
async function saveSettings(opt = {}) {
  const silent = !!opt.silent;
  if (!currentProject) {
    if (!silent) toast('先选一本书');
    if (opt.throwOnError) throw new Error('还没选书');
    return false;
  }
  // 等设定加载完再读输入框：刚打开页面就点“开始生成/保存”时，避免把还没加载的空表单写回后端
  if (window._settingsLoadPromise) { try { await window._settingsLoadPromise; } catch (e) {} }
  if (!currentProject) return false;
  // 设定还没成功加载过就不要提交：否则空输入框会把后端已有设定（主角名/世界观等）冲掉
  if (window._settingsLoadedFor !== currentProject) {
    const msg = '设定还没加载出来，先刷新页面再试';
    if (!silent) toast(msg, 'err');
    if (opt.throwOnError) throw new Error(msg);
    return false;
  }
  const v = id => { const el = document.getElementById(id); return el ? el.value : undefined; };
  const fields = {
    title: 'sTitle', tags: 'sTags', intro: 'sIntro', style: 'sStyle', genre: 'sGenre',
    protagonist_name: 'sName', protagonist_realm: 'sRealm', protagonist_personality: 'sPersonality',
    character_tag: 'sTag', short_goal: 'sShortGoal', emotion_hook: 'sEmotionHook',
    gold_finger: 'sGold', power_system: 'sPower', villain: 'sVillain',
    world_setting: 'sWorld', outline: 'sOutline', volume_outline: 'sVolumeOutline',
    chapter_outline: 'sChapterOutline', phases: 'sPhases',
    must_include: 'sMustInclude', forbidden_words: 'sForbiddenWords',
    era: 'sEra', era_year: 'sEraYear', tech_level: 'sTechLevel',
    style_anchors: 'sStyleAnchors', taboos: 'sTaboos', reference_mode: 'sRefMode'
  };
  const payload = {};
  Object.keys(fields).forEach(k => { const x = v(fields[k]); if (x !== undefined) payload[k] = x; });
  // 总章数是单值：min 和 max 同时写同一个数，老代码/老数据都跟着它走
  const tcFixed = v('sTotalChapters');
  if (tcFixed !== undefined) { payload.total_ch_min = tcFixed; payload.total_ch_max = tcFixed; }
  // 每章字数也是单值
  const wdFixed = v('sWords');
  if (wdFixed !== undefined) { payload.words_min = wdFixed; payload.words_max = wdFixed; }
  const url = '/api/projects/' + encodeURIComponent(currentProject) + '/settings';
  const btn = document.querySelector('[onclick="saveSettings()"]');
  const oldText = btn ? btn.textContent : '';
  if (btn) { btn.disabled = true; btn.classList.add('loading'); btn.textContent = '保存中…'; }
  let r = null, lastErr = null;
  try {
    try {
      r = await api(url, { method: 'POST', body: JSON.stringify(payload) });
    } catch (e) {
      lastErr = e;
      if (e && e.projectGone) return false;
      if (e.status === 409 && payload.title) {
        const ok = await uiConfirm(e.message + '\n\n这不是在新建书，是给同一本书改名。改完设定会和旧正文对不上，你想怎么处理？', {
          title: '改名还是另存新书？', okText: '只改这本书', cancelText: '另存为新书'
        });
        if (ok) {
          try {
            r = await api(url, { method: 'POST', body: JSON.stringify(Object.assign({}, payload, { force: true })) });
          } catch (e2) {
            lastErr = e2;
            if (!silent) toast('保存失败：' + e2.message, 'err');
          }
        } else {
          const nn = await uiPrompt('给这本新书起个项目名（字母 / 数字 / 中文）', '', {
            title: '另存为新书', placeholder: '例如：上古-弑神者'
          });
          if (nn) {
            try {
              const np = await api('/api/projects', { method: 'POST', body: JSON.stringify({ name: nn, title: payload.title }) });
              await api('/api/projects/' + encodeURIComponent(np.name) + '/settings', { method: 'POST', body: JSON.stringify(payload) });
              if (!silent) toast('已另存为新书《' + np.title + '》');
              await loadProjects();
              await openProject(np.name, true);
              return true;
            } catch (e3) {
              lastErr = e3;
              if (!silent) toast('另存失败：' + e3.message, 'err');
            }
          } else {
            lastErr = new Error('已取消保存');
          }
        }
      } else {
        if (!silent) toast('保存失败：' + e.message, 'err');
      }
    }
  } finally {
    if (btn) { btn.disabled = false; btn.classList.remove('loading'); btn.textContent = oldText; }
  }
  if (!r) {
    if (opt.throwOnError) throw lastErr || new Error('保存失败');
    return false;
  }
  if (r.warning) toast(r.warning, 'err');
  else if (!silent) toast('设定已保存');
  const st = document.getElementById('setupTitle');
  if (st && payload.title) st.textContent = '设定：' + payload.title;
  if (payload.title) localStorage.setItem('title_' + currentProject, payload.title);
  if (window._refInfo && payload.reference_mode) window._refInfo.mode = payload.reference_mode;
  return true;
}
async function genOutline() {
  const topic = document.getElementById('topic').value.trim();
  const refModeEl = document.getElementById('sRefMode');
  const refMode = refModeEl ? refModeEl.value : '';
  const hasRef = !!(window._refInfo && window._refInfo.exists);
  if (!topic && !hasRef) return toast('请输入题材，或先上传参考小说');
  const btn = document.querySelector('button[onclick="genOutline()"]');
  btn.disabled = true;
  btn.classList.add('loading');
  
  // 分步显示生成状态，让用户知道在做什么
  const steps = hasRef ? [
    '正在读取参考小说并分析...',
    '正在按参考方式生成书名和设定...',
    '正在生成总大纲和分卷大纲...',
    '正在生成每章大纲（这步最慢，请耐心等待）...',
  ] : [
    '正在分析题材...',
    '正在生成书名和主角设定...',
    '正在生成总大纲和分卷大纲...',
    '正在生成每章大纲（这步最慢，请耐心等待）...',
  ];
  let stepIdx = 0;
  btn.textContent = steps[0];
  const stepTimer = setInterval(() => {
    stepIdx++;
    if (stepIdx < steps.length) {
      btn.textContent = steps[stepIdx];
    }
  }, 2500);
  
  try {
    const total = parseInt(document.getElementById('sTotalChapters')?.value) || 100;
    const mkBody = (force) => JSON.stringify({topic, style: document.getElementById('sGenre').value, chapters: total, project_name: currentProject, reference_mode: refMode || '', force: !!force});
    const url = '/api/generate/outline';
    let r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: mkBody(false)});
    if (r.status === 404 || r.status === 410) {
      await handleProjectGone('这本书已被删除，已返回书架');
      return;
    }
    if (r.status === 409) {
      const jj = await r.json().catch(() => ({}));
      const ok = await uiConfirm((jj.detail || '这本书已经有正文了。') + '\n\n确定的话，新设定会盖到这本书上（正文不动，可能对不上）。', {
        title: '这本书已经有正文了', okText: '覆盖设定', cancelText: '取消', danger: true
      });
      if (!ok) return;
      r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: mkBody(true)});
      if (r.status === 404 || r.status === 410) {
        await handleProjectGone('这本书已被删除，已返回书架');
        return;
      }
    }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) return toast(data.detail || data.error || ('生成失败（' + r.status + '）'), 'err');
    if (data.error) return toast(data.error, 'err');
    if (data.detail) return toast(data.detail, 'err');
    document.getElementById('sTitle').value = data.title || '';
    if (data.genre) {
      const gsel = document.getElementById('sGenre');
      if (gsel) {
        if (![...gsel.options].some(o => o.value === data.genre)) {
          gsel.insertAdjacentHTML('beforeend', `<option>${data.genre}</option>`);
        }
        gsel.value = data.genre;
      }
    }
    if (document.getElementById('sTags')) document.getElementById('sTags').value = data.tags || '';
    if (document.getElementById('sIntro')) document.getElementById('sIntro').value = data.intro || '';
    if (document.getElementById('sStyle')) document.getElementById('sStyle').value = data.style || '';
    if (document.getElementById('sMustInclude')) document.getElementById('sMustInclude').value = data.must_include || '';
    if (document.getElementById('sForbiddenWords')) document.getElementById('sForbiddenWords').value = data.forbidden_words || '';
    if (document.getElementById('sEra')) document.getElementById('sEra').value = data.era || '';
    if (document.getElementById('sEraYear')) document.getElementById('sEraYear').value = data.era_year || '';
    if (document.getElementById('sTechLevel')) document.getElementById('sTechLevel').value = data.tech_level || '';
    if (document.getElementById('sStyleAnchors')) document.getElementById('sStyleAnchors').value = data.style_anchors || '';
    if (document.getElementById('sTaboos')) document.getElementById('sTaboos').value = data.taboos || '';
    document.getElementById('sName').value = data.protagonist_name || '';
    document.getElementById('sRealm').value = data.protagonist_realm || '';
    document.getElementById('sPersonality').value = data.protagonist_personality || '';
    if (document.getElementById('sTag')) document.getElementById('sTag').value = data.character_tag || '';
    if (document.getElementById('sShortGoal')) document.getElementById('sShortGoal').value = data.short_goal || '';
    if (document.getElementById('sEmotionHook')) document.getElementById('sEmotionHook').value = data.emotion_hook || '';
    document.getElementById('sGold').value = data.gold_finger || '';
    document.getElementById('sPower').value = data.power_system || '';
    if (document.getElementById('sVillain')) document.getElementById('sVillain').value = data.villain || '';
    if (document.getElementById('sWorld')) document.getElementById('sWorld').value = data.world_setting || '';
    // 总大纲
    if (document.getElementById('sOutline')) document.getElementById('sOutline').value = data.outline || '';
    // 分卷大纲（从同一个 API 读取）
    const sVo = document.getElementById('sVolumeOutline');
    if (sVo) {
      if (data.volumes && data.volumes.length) {
        sVo.value = data.volumes.map(v => 
          `第${v.volume}卷【${v.title || ''}】（${v.chapters || ''}）：${v.conflict || ''}`
        ).join('\n');
      } else {
        sVo.value = '';
      }
    }
    // 每章大纲（从同一个 API 读取）
    const sCo = document.getElementById('sChapterOutline');
    if (sCo) {
      sCo.value = data.chapter_outline || '';
    }
    // 剧情大框架
    let phasesText = '';
    if (data.phases && Array.isArray(data.phases)) {
      data.phases.forEach((p, i) => {
        phasesText += `第${i+1}阶段（${p.chapters}）：${p.summary}\n`;
      });
    }
    if (document.getElementById('sPhases')) document.getElementById('sPhases').value = phasesText;
    // 所有字段填完后统一落盘一次，确保页面看到的设定（尤其主角名）和后端 canon 完全一致，
    // 同时把后端保存失败/警告显式显示出来，不再静默丢掉。
    let saved = false;
    try {
      saved = await saveSettings({ silent: true, throwOnError: true });
    } catch (e) {
      saved = false;
      if (e && e.projectGone) return;
    }
    if (data.warn) toast(String(data.warn), 'warn');
    if (data.reference_mode) {
      if (window._refInfo) window._refInfo.mode = data.reference_mode;
      if (refModeEl && [...refModeEl.options].some(o => o.value === data.reference_mode)) refModeEl.value = data.reference_mode;
    }
    if (saved) toast('大纲已生成，设定已保存');
    else toast('大纲已生成，但设定还没保存成功，请点一次「保存设定」', 'err');
  } catch (e) {
    if (!(e && e.projectGone)) toast('生成失败：' + (e.message || e), 'err');
  } finally {
    clearInterval(stepTimer);
    btn.disabled = false;
    btn.classList.remove('loading');
    btn.textContent = 'AI 生成大纲';
  }
}

const KEY_SLOTS = 3;
const PROVIDER_PRESETS = {
  openai: { label: 'OpenAI 兼容', base: 'https://api.openai.com/v1', model: 'gpt-4o', keyRequired: true,
    hint: '任何 OpenAI 兼容接口：DeepSeek、智谱、硅基流动、Kimi、通义等；地址 + 模型 + 密钥三样。' },
  anthropic: { label: 'Anthropic Claude 原生', base: 'https://api.anthropic.com', model: 'claude-sonnet-4-5', keyRequired: true,
    hint: '原生 /v1/messages；system 自动加缓存断点，缓存读/写 token 真实入账；原生失败会回落该线 OpenAI 兼容通道。' },
  gemini: { label: 'Google Gemini 原生', base: 'https://generativelanguage.googleapis.com/v1beta', model: 'gemini-2.5-flash', keyRequired: true,
    hint: '原生 generateContent；自动前缀缓存由服务端处理，返回 cachedContentTokenCount；原生失败会回落 OpenAI 兼容通道。' },
  ollama: { label: 'Ollama 本地', base: 'http://127.0.0.1:11434/v1', model: 'qwen2.5:7b', keyRequired: false,
    hint: '本机 / 局域网 Ollama；密钥可留空（默认用占位密钥）；OpenAI 兼容 /v1/chat/completions。' },
};

function providerPresetOf(n) {
  const sel = document.getElementById('kProvider' + n);
  const id = sel ? sel.value : 'openai';
  return PROVIDER_PRESETS[id] || PROVIDER_PRESETS.openai;
}

function applyProviderPreset(n, fill) {
  const p = providerPresetOf(n);
  const b = document.getElementById('kBaseUrl' + n);
  const m = document.getElementById('kModel' + n);
  const a = document.getElementById('kApiKey' + n);
  const hint = document.getElementById('kProviderHint' + n);
  if (hint) hint.textContent = p.hint;
  if (fill) {
    if (b && !b.value.trim()) b.value = p.base;
    if (m && !m.value.trim()) m.value = p.model;
    if (b) b.placeholder = p.base;
    if (m) m.placeholder = p.model;
    if (a) a.placeholder = p.keyRequired ? 'sk-...' : '本地 Ollama 可留空';
  }
}

async function loadKeys() {
  const k = await (await fetch('/api/keys')).json();
  for (let i = 1; i <= KEY_SLOTS; i++) {
    const sel = document.getElementById('kProvider' + i);
    const b = document.getElementById('kBaseUrl' + i);
    const m = document.getElementById('kModel' + i);
    const a = document.getElementById('kApiKey' + i);
    if (!b) continue;
    const prov = k['PROVIDER' + i] || 'openai';
    if (sel) sel.value = PROVIDER_PRESETS[prov] ? prov : 'openai';
    applyProviderPreset(i, false);
    const preset = providerPresetOf(i);
    b.placeholder = k['BASE_URL' + i] ? '已配置' : preset.base;
    m.placeholder = k['MODEL' + i] ? '已配置' : preset.model;
    a.placeholder = k['API_KEY' + i] ? '已配置' : (preset.keyRequired ? 'sk-...' : '本地 Ollama 可留空');
    paintSavedProbe(i, k['BEHAVIOR' + i]);
  }
  if (k.MAX_TOKENS) document.getElementById('kMaxTokens').value = k.MAX_TOKENS;
  if (k.TEMPERATURE) document.getElementById('kTemperature').value = k.TEMPERATURE;
  ['PRICE_INPUT', 'PRICE_CACHED_INPUT', 'PRICE_OUTPUT'].forEach(function(kk) {
    const map = { PRICE_INPUT: 'kPriceInput', PRICE_CACHED_INPUT: 'kPriceCachedInput', PRICE_OUTPUT: 'kPriceOutput' };
    const el = document.getElementById(map[kk]);
    if (el && k[kk] != null && k[kk] !== '') el.value = k[kk];
  });
  loadKeyRoles();
}

function collectSlotPayload(n) {
  const sel = document.getElementById('kProvider' + n);
  const b = document.getElementById('kBaseUrl' + n);
  const m = document.getElementById('kModel' + n);
  const a = document.getElementById('kApiKey' + n);
  const payload = {};
  if (sel) payload['PROVIDER' + n] = sel.value;
  if (b && b.value.trim()) payload['BASE_URL' + n] = b.value.trim();
  if (m && m.value.trim()) payload['MODEL' + n] = m.value.trim();
  if (a && a.value.trim()) payload['API_KEY' + n] = a.value.trim();
  return payload;
}

async function postKeys(payload) {
  const r = await fetch('/api/keys', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload)
  });
  let d = {};
  try { d = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error(d.detail || d.error || ('保存失败 HTTP ' + r.status));
  return d;
}

async function saveKeys() {
  const payload = {};
  for (let i = 1; i <= KEY_SLOTS; i++) {
    Object.assign(payload, collectSlotPayload(i));
  }
  payload.MAX_TOKENS = document.getElementById('kMaxTokens').value;
  payload.TEMPERATURE = document.getElementById('kTemperature').value;
  const pi = document.getElementById('kPriceInput');
  const pc = document.getElementById('kPriceCachedInput');
  const po = document.getElementById('kPriceOutput');
  if (pi) payload.PRICE_INPUT = pi.value;
  if (pc) payload.PRICE_CACHED_INPUT = pc.value;
  if (po) payload.PRICE_OUTPUT = po.value;
  try {
    await postKeys(payload);
  } catch (e) {
    toast('保存失败：' + (e.message || e), 'error');
    return false;
  }
  for (let i = 1; i <= KEY_SLOTS; i++) {
    const a = document.getElementById('kApiKey' + i);
    if (a) a.value = '';
  }
  toast('已保存');
  loadKeys();
  if (typeof loadFunding === 'function') loadFunding();
  return true;
}

// 试一下某条线：先保存当前槽位输入（已填的地址/模型/密钥），再真发一次小请求
async function testSlot(n, btn) {
  const box = document.getElementById('tRes' + n);
  const payload = collectSlotPayload(n);
  if (btn) btn.disabled = true;
  if (box) { box.className = 'hint'; box.textContent = Object.keys(payload).length ? '正在保存配置并连接…' : '正在连…（免费的线可能要排队十几秒）'; }
  try {
    if (Object.keys(payload).length) {
      await postKeys(payload);
      const a = document.getElementById('kApiKey' + n);
      if (a) a.value = '';
      loadKeys();
      if (box) { box.className = 'hint'; box.textContent = '正在连…（免费的线可能要排队十几秒）'; }
    }
  } catch (e) {
    if (box) { box.className = 'hint slot-bad'; box.textContent = '保存失败：' + (e.message || e); }
    if (btn) btn.disabled = false;
    toast('保存失败：' + (e.message || e), 'error');
    return;
  }
  const t0 = Date.now();
  try {
    const r = await fetch('/api/keys/test', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ slot: n })
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || ('HTTP ' + r.status));
    const secs = ((d.ms || (Date.now() - t0)) / 1000).toFixed(1);
    if (box) {
      box.className = 'hint slot-ok';
      box.textContent = `能用 · ${d.model} · ${secs}s · “${d.sample || ''}”`;
    }
    toast('这条线能用');
  } catch (e) {
    if (box) {
      box.className = 'hint slot-bad';
      box.textContent = '用不了：' + (e.message || e);
    }
    toast('这条线没通：' + (e.message || e), 'error');
  } finally {
    if (btn) btn.disabled = false;
  }
}

// 入职考试：让这条线写一段固定作文，看它交出来的作业什么样（思考外泄/围栏/废话/字数/节奏）
async function probeSlot(n, btn) {
  const box = document.getElementById('pRes' + n);
  if (btn) { btn.disabled = true; btn.textContent = '考试中…'; }
  if (box) box.innerHTML = '<div class="hint">正在出题…写 350 字的作文，免费线可能要等十几秒</div>';
  try {
    const r = await fetch('/api/keys/probe', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ slot: n })
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || ('HTTP ' + r.status));
    if (d.error) throw new Error(d.error);
    if (box) box.innerHTML = renderProbeCard(d);
    toast(d.issues && d.issues.length ? `第 ${n} 条：${d.issues.length} 项要洗` : `第 ${n} 条：合格`);
  } catch (e) {
    if (box) box.innerHTML = `<div class="probe-row bad">考试没考成：${esc(e.message || e)}</div>`;
    toast('考试失败：' + (e.message || e), 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '入职考试（测脾气）'; }
  }
}

function renderProbeCard(d) {
  const secs = ((d.ms || 0) / 1000).toFixed(1);
  const f = d.flags || {};
  const chips = [
    ['思考外泄', !f.thinking_leak],
    ['正文不被吃', !f.thinking_eats_output],
    ['无代码块', !f.code_fence],
    ['无开场废话', !f.preamble],
    ['无结尾说明', !f.tail_note],
    ['字数听话', !(f.overrun || f.too_short)],
  ].map(([label, ok]) =>
    `<span class="probe-chip ${ok ? 'ok' : 'bad'}">${ok ? '✓' : '✗'} ${label}</span>`).join('');
  const issues = (d.issues || []).map(i => `<div class="probe-row bad">· ${esc(i)}</div>`).join('');
  const rhythm = d.rhythm || {};
  const line = (rhythm.avg_sent != null)
    ? `<div class="probe-row">句均 ${rhythm.avg_sent} 字 · 碎句 ${Math.round((rhythm.staccato_rate || 0) * 100)}% · 生活细节 ${rhythm.life_per_k}/千字</div>`
    : '';
  return `<div class="probe-head">${d.ok ? '✅ 考完了' : '⚠️ 交了白卷'}　${esc(d.model || '')}　${secs}s　${d.chars || 0} 字
      ${d.saved ? '<span class="probe-tag">已记住这条线的脾气</span>' : ''}</div>
    <div class="probe-chips">${chips}</div>
    ${issues}${line}
    ${d.sample ? `<div class="probe-sample">${esc(d.sample)}…</div>` : ''}`;
}

// 加载时把上次考试结论显示出来
function paintSavedProbe(n, b) {
  const box = document.getElementById('pRes' + n);
  if (!box || !b || !b.probed_at) return;
  box.innerHTML = `<div class="probe-row">上次考试：${esc(b.model || '')}　${esc(b.verdict || '')}　${esc(b.probed_at)}
    ${b.disable_thinking ? '<span class="probe-chip warn">已设为关闭思考</span>' : ''}</div>`;
}

// 密钥页的岗位分工：只列已配置的线；每条线右侧可以「测脾气」
async function loadKeyRoles() {
  const box = document.getElementById('keyRoleRows');
  if (!box) return;
  try {
    const d = await api('/api/models');
    const slots = d.slots || [];
    if (!slots.length) { box.innerHTML = '<div class="hint">还没有可用的线，先把上面至少一条填齐（地址+模型+密钥）。</div>'; return; }
    const labels = { writer: '写正文', reviser: '改稿', reviewer: '责编', judge: '打分', planner: '拆大纲' };
    let html = Object.keys(labels).map(k => {
      const cur = (d.roles || {})[k] || 1;
      const opts = slots.map(s =>
        `<option value="${s.slot}" ${s.slot === cur ? 'selected' : ''}>第${s.slot}条 · ${s.model || s.name}</option>`).join('');
      return `<div class="role-row"><span class="role-name">${labels[k]}</span><select data-role="${k}">${opts}</select></div>`;
    }).join('');

    html += `<div class="probe-block"><div class="probe-block-title">线路体检 · 让它写一段作文，看它交出来的作业</div>
      <div class="hint" style="margin-bottom:8px">不用提前知道这是哪家的模型。点一下，它写 350 字，系统判它有没有：思考外泄、代码块、开场废话、结尾备注、字数失控。结论自动记住，之后清洗和参数按这个来。</div>`;
    slots.forEach(s => {
      html += `<div class="probe-line">
        <span class="probe-line-name">第${s.slot}条 · ${esc(s.model || s.name)}</span>
        <button class="btn btn-ghost" onclick="probeSlot(${s.slot},this)">测脾气</button>
        <div id="pRes${s.slot}" class="probe-card"></div>
      </div>`;
    });
    html += `</div>`;
    box.innerHTML = html;
    slots.forEach(s => paintSavedProbe(s.slot, s.behavior));
  } catch (e) {
    box.innerHTML = '<div class="hint">读取失败：' + esc(e.message) + '</div>';
  }
}

async function saveKeyRoles() {
  const payload = {};
  document.querySelectorAll('#keyRoleRows select[data-role]').forEach(s => { payload[s.dataset.role] = Number(s.value); });
  const msg = document.getElementById('keyRoleMsg');
  try {
    await api('/api/model_roles', { method: 'POST', body: JSON.stringify(payload) });
    if (msg) { msg.textContent = '已保存，下一章生效'; setTimeout(() => msg.textContent = '', 2500); }
    toast('分工已保存');
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

async function loadChatProjects() {
  const dropdown = document.getElementById('projectDropdown');
  if (!dropdown) return;
  dropdown.innerHTML = '<div class="dd-empty">加载中…</div>';
  let projects = [];
  try {
    projects = await api('/api/projects');
  } catch (e) {
    dropdown.innerHTML = '<div class="dd-empty">加载失败</div>';
    return;
  }
  if (!projects || !projects.length) {
    dropdown.innerHTML = '<div class="dd-empty">还没有作品</div>';
    return;
  }
  dropdown.innerHTML = projects.map(p =>
    `<div class="dd-item${p.name === currentProject ? ' active' : ''}" onclick="switchChatProject('${p.name}')">${esc(p.title || p.name)}</div>`
  ).join('');
  dropdown.style.maxHeight = '240px';
  dropdown.style.overflowY = 'auto';
}

function toggleProjectDropdown() {
  const dropdown = document.getElementById('projectDropdown');
  if (!dropdown) return;
  const open = dropdown.style.display === 'block';
  if (open) { dropdown.style.display = 'none'; return; }
  dropdown.style.display = 'block';
  loadChatProjects();
  // 点空白处收起
  setTimeout(() => {
    const close = (e) => {
      if (!dropdown.contains(e.target) && !e.target.closest('button[onclick="toggleProjectDropdown()"]')) {
        dropdown.style.display = 'none';
        document.removeEventListener('click', close);
      }
    };
    document.addEventListener('click', close);
  }, 0);
}

function switchChatProject(name) {
  currentProject = name;
  localStorage.setItem('current_project', name);
  const title = localStorage.getItem('title_' + name) || name;
  const sb = document.getElementById('projectNameSidebar');
  const tb = document.getElementById('projectNameTopbar');
  if (sb) sb.textContent = title;
  if (tb) tb.textContent = title;
  const dd = document.getElementById('projectDropdown');
  if (dd) dd.style.display = 'none';
  loadChatHistory();
  toast('已切换到「' + title + '」');
}

async function loadGenres() {
  const r = await (await fetch('/api/genres')).json();
  const sel = document.getElementById('sGenre');
  if (!sel) return;
  sel.innerHTML = '<option>自动</option>' + r.genres.map(g => `<option>${esc(g)}</option>`).join('');
  // 重新初始化自定义下拉框
  if (sel.previousElementSibling && sel.previousElementSibling.classList.contains('custom-select-wrapper')) {
    sel.previousElementSibling.remove();
  }
  initCustomSelect(sel);
}

// ===== 章节修改功能 =====
async function loadChapterList() {
  if (!currentProject) return;
  const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')).json();
  const sel = document.getElementById('editChapterSelect');
  if (!sel) return;
  sel.innerHTML = '<option value=""></option>' + (r.chapters || []).map(c => '<option value="' + (Number(c.num) || 0) + '">第' + (Number(c.num) || 0) + '章 ' + esc(c.title || '') + '</option>').join('');
  // 重新初始化自定义下拉框
  if (sel.previousElementSibling && sel.previousElementSibling.classList.contains('custom-select-wrapper')) {
    sel.previousElementSibling.remove();
  }
  initCustomSelect(sel);
}

async function loadChapterForEdit() {
  const chNum = document.getElementById('editChapterSelect').value;
  if (!chNum) return;
  const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters/' + chNum)).json();
  document.getElementById('originalChapterText').value = r.content || '';
  document.getElementById('modifiedChapterText').value = r.content || '';
}

async function saveModifiedChapter() {
  const chNum = document.getElementById('editChapterSelect').value;
  if (!chNum) return;
  const newContent = document.getElementById('modifiedChapterText').value;
  if (!newContent) return;
  toast('正在保存...');
  try {
    const r = await (await fetch('/api/save_chapter', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project: currentProject, chapter_num: chNum, title: '', content: newContent})
    })).json();
    if (r.ok) {
      toast(r.warning ? ('第' + chNum + '章已存文件，但写库失败：' + r.warning) : ('已保存第' + chNum + '章'), r.warning ? 'warn' : 'ok');
      loadProjects();
    } else toast('保存失败', 'err');
  } catch(e) {
    toast('保存失败', 'err');
  }
}

let _protagonistScale = 1;
let _protagonistOffsetX = 0;
let _protagonistOffsetY = 0;

let _emotionChartScale = 1;
let _emotionChartOffsetX = 0;
let _emotionChartOffsetY = 0;

function drawEmotionChart(chapters) {
  const canvas = document.getElementById('emotionChartCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  
  const render = () => {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0a0a14';
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
    
    ctx.save();
    ctx.translate(_emotionChartOffsetX, _emotionChartOffsetY);
    ctx.scale(_emotionChartScale, _emotionChartScale);
    
    if (!chapters || !chapters.length) {
      ctx.fillStyle = '#888';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('还没有章节数据', W/2, H/2);
      ctx.restore();
      return;
    }
    
    // 只取最近 20 章
    const recent = chapters.slice(-20);
    const padding = 40;
    const chartW = W - padding * 2;
    const chartH = H - padding * 2;
    
    // 画坐标轴
    ctx.strokeStyle = '#444';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padding, padding);
    ctx.lineTo(padding, H - padding);
    ctx.lineTo(W - padding, H - padding);
    ctx.stroke();
    
    // 画折线
    ctx.beginPath();
    ctx.strokeStyle = '#8a9e3c';
    ctx.lineWidth = 2;
    
    recent.forEach((ch, i) => {
      const x = padding + (i / (recent.length - 1)) * chartW;
      const score = ch.review_score || 5;
      const y = H - padding - (score / 10) * chartH;
      
      if (i === 0) {
        ctx.moveTo(x, y);
      } else {
        ctx.lineTo(x, y);
      }
    });
    
    ctx.stroke();
    
    // 画节点
    recent.forEach((ch, i) => {
      const x = padding + (i / (recent.length - 1)) * chartW;
      const score = ch.review_score || 5;
      const y = H - padding - (score / 10) * chartH;
      
      ctx.beginPath();
      ctx.arc(x, y, 4, 0, Math.PI * 2);
      ctx.fillStyle = '#8a9e3c';
      ctx.fill();
      
      // 画章节号
      ctx.fillStyle = '#888';
      ctx.font = '10px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(ch.num, x, H - padding + 15);
    });
    
    // 保存节点位置用于点击检测
    window._emotionNodes = recent.map((ch, i) => {
      const x = padding + (i / (recent.length - 1)) * chartW;
      const score = ch.review_score || 5;
      const y = H - padding - (score / 10) * chartH;
      return { chapter: ch, x: x, y: y, r: 8 };
    });
    
    ctx.restore();
  };
  
  render();
  
  // 缩放（滚轮）
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    _emotionChartScale = Math.max(0.5, Math.min(3, _emotionChartScale * delta));
    render();
  };
  // 拖拽平移
  let dragging = false, lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => { dragging = true; lastX = e.offsetX; lastY = e.offsetY; };
  canvas.onmousemove = (e) => {
    if (!dragging) return;
    _emotionChartOffsetX += e.offsetX - lastX;
    _emotionChartOffsetY += e.offsetY - lastY;
    lastX = e.offsetX; lastY = e.offsetY;
    render();
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  // 手机双指捏合缩放
  let lastTouchDist = 0;
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      lastTouchDist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    if (e.touches.length === 2) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      const delta = dist / lastTouchDist;
      _emotionChartScale = Math.max(0.5, Math.min(3, _emotionChartScale * delta));
      lastTouchDist = dist;
      render();
    } else if (e.touches.length === 1 && dragging) {
      _emotionChartOffsetX += e.touches[0].clientX - lastX;
      _emotionChartOffsetY += e.touches[0].clientY - lastY;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
      render();
    }
  };
  canvas.ontouchend = () => { dragging = false; };
  
  // 点击节点显示详情
  canvas.onclick = (e) => {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const x = (e.clientX - rect.left) * scaleX;
    const y = (e.clientY - rect.top) * scaleY;
    
    // 转换回世界坐标
    const worldX = (x - _emotionChartOffsetX) / _emotionChartScale;
    const worldY = (y - _emotionChartOffsetY) / _emotionChartScale;
    
    // 检测点击了哪个节点
    const nodes = window._emotionNodes || [];
    const clicked = nodes.find(n => {
      const dx = worldX - n.x;
      const dy = worldY - n.y;
      return Math.sqrt(dx*dx + dy*dy) < n.r;
    });
    
    const detailCard = document.getElementById('emotionDetailCard');
    const detailContent = document.getElementById('emotionDetailContent');
    
    if (clicked) {
      const ch = clicked.chapter;
      detailCard.style.display = 'block';
      detailContent.innerHTML = `
        <div style="font-size:16px;font-weight:600;color:var(--text)">第${ch.num}章 · ${ch.title || ''}</div>
        <div style="font-size:12px;color:var(--text-dim);margin-top:4px">评分：${ch.review_score || '暂无'} / 10</div>
        ${ch.summary ? `<div style="font-size:13px;margin-top:8px;line-height:1.6;color:var(--text)">${ch.summary}</div>` : ''}
      `;
    } else {
      detailCard.style.display = 'none';
    }
  };
}

function toggleFullscreen(canvasId) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  
  // 检查是否已经全屏
  if (document.fullscreenElement) {
    document.exitFullscreen();
  } else {
    canvas.requestFullscreen();
  }
}

// 通用的缩放/拖拽组件
function enablePanZoom(canvasId, renderFn) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  
  // 复用已有的 state，不要每次都重置
  if (!canvas._panZoom) {
    canvas._panZoom = { scale: 1, offsetX: 0, offsetY: 0 };
  }
  const state = canvas._panZoom;
  
  // 鼠标滚轮缩放
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.95 : 1.05;
    state.scale = Math.max(0.5, Math.min(3, state.scale * delta));
    if (renderFn) renderFn();
  };
  
  // 鼠标拖拽平移
  let dragging = false, lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => { dragging = true; lastX = e.offsetX; lastY = e.offsetY; };
  canvas.onmousemove = (e) => {
    if (!dragging) return;
    state.offsetX += e.offsetX - lastX;
    state.offsetY += e.offsetY - lastY;
    lastX = e.offsetX; lastY = e.offsetY;
    if (renderFn) renderFn();
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  
  // 手机双指捏合缩放
  let lastTouchDist = 0;
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      lastTouchDist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    if (e.touches.length === 2) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      const delta = dist / lastTouchDist;
      state.scale = Math.max(0.5, Math.min(3, state.scale * delta));
      lastTouchDist = dist;
      if (renderFn) renderFn();
    } else if (e.touches.length === 1 && dragging) {
      state.offsetX += e.touches[0].clientX - lastX;
      state.offsetY += e.touches[0].clientY - lastY;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
      if (renderFn) renderFn();
    }
  };
  canvas.ontouchend = () => { dragging = false; };
}

function toggleCharGraphFullscreen() { toggleFullscreen('charRelationCanvas'); }
function toggleOutlineFullscreen() { toggleFullscreen('outlineCanvas'); }
function toggleEmotionChartFullscreen() { toggleFullscreen('emotionChartCanvas'); }
function togglePowerSystemFullscreen() { toggleFullscreen('powerSystemCanvas'); }
function toggleRomanceFullscreen() { toggleFullscreen('romanceCanvas'); }
function toggleTimelineFullscreen() { toggleFullscreen('timelineCanvas'); }

async function expandScene(ev) {
  const input = document.getElementById('expandInput').value.trim();
  if (!input) {
    toast('请先输入简单描述', 'err');
    return;
  }
  // 之前依赖隐式的 window.event，在某些浏览器/键盘触发下拿不到按钮会导致报错
  const btn = (ev && ev.currentTarget) || document.querySelector('[onclick="expandScene()"], [onclick="expandScene(event)"]');
  const oldText = btn ? btn.textContent : '';
  if (btn) { btn.textContent = '扩写中…'; btn.disabled = true; }

  try {
    const r = await api('/api/expand', {
      method: 'POST',
      body: JSON.stringify({project: currentProject, description: input})
    });
    if (r.expanded) {
      document.getElementById('expandResult').style.display = 'block';
      document.getElementById('expandOutput').value = r.expanded;
      toast('扩写完成');
    } else {
      toast('扩写失败：' + (r.error || '接口没有返回内容'), 'err');
    }
  } catch(e) {
    toast('扩写失败：' + e.message, 'err');
  } finally {
    if (btn) { btn.textContent = oldText || '开始扩写'; btn.disabled = false; }
  }
}

async function aiModifyChapter() {
  const chNum = document.getElementById('editChapterSelect').value;
  if (!chNum) return;
  const originalText = document.getElementById('originalChapterText').value;
  const optimizeType = document.getElementById('optimizeType').value;
  
  // 根据优化类型，生成不同的prompt
  let prompt = '';
  if (optimizeType === 'structure') {
    prompt = '请优化这一章的结构，包括：节奏、场景顺序、删减冗余内容。只改结构问题，不要改文风。';
  } else if (optimizeType === 'style') {
    prompt = '请优化这一章的语气和风格，包括：人物声音一致性、世界观一致性。只改风格问题，不要改剧情。';
  } else if (optimizeType === 'polish') {
    prompt = '请润色这一章的句子，包括：删掉副词、过滤词、变化句子节奏。只改句子，不要改剧情。';
  } else if (optimizeType === 'reader') {
    prompt = '请从读者视角分析这一章：1. 哪里会让读者觉得爽？2. 哪里会让读者觉得无聊？3. 读者会不会想看下一章？给出评分（1-10分）。';
  }
  
  toast('AI正在优化...');
  try {
    const r = await (await fetch('/api/modify_chapter', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project: currentProject, chapter_num: chNum, modify_request: prompt, modify_suggestion: '', save: false})
    })).json();
    if (r.ok && r.new_content) {
      document.getElementById('modifiedChapterText').value = r.new_content;
      toast('AI优化完成，请检查后点击应用修改');
    } else {
      toast('AI优化失败：' + (r.error || ''), 'err');
    }
  } catch(e) {
    toast('AI优化失败', 'err');
  }
}

async function saveAiResultToFeedback() {
  const chNum = document.getElementById('editChapterSelect').value;
  if (!chNum) return;
  const aiResult = document.getElementById('aiResultText').value;
  if (!aiResult) return;
  try {
    const r = await (await fetch('/api/add_feedback', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({project: currentProject, chapter_num: chNum, feedback: aiResult})
    })).json();
    if (r.ok) toast('已加到待处理修改建议！');
    else toast('添加失败', 'err');
  } catch(e) {
    toast('添加失败', 'err');
  }
}

async function aiDiagnoseChapter() {
  const chNum = document.getElementById('editChapterSelect').value;
  if (!chNum) return;
  const originalText = document.getElementById('originalChapterText').value;
  toast('AI正在诊断...');
  try {
    const r = await (await fetch('/api/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: '请诊断这一章有什么问题，包括：节奏、人物、逻辑、文风等方面，给出具体的修改建议：\n\n' + originalText, project: currentProject, history: []})
    })).json();
    if (r.reply) {
      document.getElementById('aiResultText').value = r.reply;
      toast('AI诊断完成');
    } else {
      toast('AI诊断失败', 'err');
    }
  } catch(e) {
    toast('AI诊断失败', 'err');
  }
}

// ===== 自定义下拉框 =====
// 暂时禁用自定义下拉框，先恢复原生select
// function initCustomSelect(selectElement) {
//   // 隐藏原生select
//   selectElement.style.display = 'none';
//
//   // 创建自定义下拉框
//   const customSelect = document.createElement('div');
//   customSelect.className = 'custom-select';
//
//   // 创建触发按钮
//   const trigger = document.createElement('div');
//   trigger.className = 'custom-select-trigger';
//   trigger.textContent = selectElement.options[selectElement.selectedIndex].textContent;
//
//   // 创建选项列表
//   const options = document.createElement('div');
//   options.className = 'custom-select-options';
//
//   // 填充选项
//   for (let i = 0; i < selectElement.options.length; i++) {
//     const option = document.createElement('div');
//     option.className = 'custom-select-option' + (i === selectElement.selectedIndex ? ' selected' : '');
//     option.textContent = selectElement.options[i].textContent;
//     option.dataset.value = selectElement.options[i].value;
//     option.onclick = function() {
//       selectElement.selectedIndex = i;
//       trigger.textContent = this.textContent;
//       options.querySelectorAll('.custom-select-option').forEach(o => o.classList.remove('selected'));
//       this.classList.add('selected');
//       customSelect.classList.remove('open');
//       // 触发change事件
//       selectElement.dispatchEvent(new Event('change'));
//     };
//     options.appendChild(option);
//   }
//
//   // 点击触发按钮，打开/关闭选项列表
//   trigger.onclick = function(e) {
//     e.stopPropagation();
//     customSelect.classList.toggle('open');
//   };
//
//   // 点击外部，关闭选项列表
//   document.addEventListener('click', function() {
//     customSelect.classList.remove('open');
//   });
//
//   // 组装
//   customSelect.appendChild(trigger);
//   customSelect.appendChild(options);
//
//   // 替换原生select
//   selectElement.parentNode.insertBefore(customSelect, selectElement);
// }

// 页面加载完成后，初始化所有自定义下拉框
// window.addEventListener('load', function() {
//   document.querySelectorAll('select').forEach(sel => {
//     initCustomSelect(sel);
//   });
// });

window.addEventListener('popstate', function(e) {
  let p = (e.state && e.state.page) || '';
  if (!p && location.hash) {
    try { p = decodeURIComponent(location.hash.slice(1)); } catch (_) { p = ''; }
  }
  if (p && document.getElementById('page-' + p)) showPage(p, {fromHistory: true});
});

loadProjects();
loadGenres();
loadChatProjects();

// 支持 ?page=keys 这类直达链接（调试/分享用）
const _qpPage = new URLSearchParams(location.search).get('page');
if (_qpPage) setTimeout(() => showPage(_qpPage), 60);

// 恢复历史对话
loadChatHistory();
initChatScene();

// 如果有上次的项目，自动打开
if (currentProject) {
  openProject(currentProject, false);
}

// 回到上次停留的页面（刷新后不用重新点导航）
(function restoreLastPage() {
  const pages = ['chat','projects','overview','console','optimize','characters','foreshadows','timeline','romance','protagonist','outline','worldview','read','keys','settings','me','me-read','me-storage','me-feedback'];
  // 支持 bookmarks / 分享链接：?page=read&book=书名
  const qs = new URLSearchParams(location.search);
  const qp = qs.get('page');
  const target = (qp && pages.includes(qp)) ? qp : localStorage.getItem('last_page');
  if (target && pages.includes(target) && target !== 'chat' && document.getElementById('page-' + target)) {
    showPage(target);
  }
  const qb = qs.get('book');
  if (qb && document.getElementById('page-read')) {
    setTimeout(() => { showPage('read'); selectBook(qb); }, 60);
  }
})();

// 重启后端
async function restartBackend() {
  toast('正在重启后端...');
  try {
    const res = await fetch('/api/restart', {method: 'POST'});
    if (!res.ok) {
      let msg = '重启失败，请手动重启';
      try { const d = await res.json(); msg = d.error || d.detail || msg; } catch (e) {}
      toast(msg, 'err');
      return;
    }
    setTimeout(() => {
      toast('重启完成！');
      setTimeout(() => location.reload(), 1000);
    }, 3000);
  } catch(e) {
    toast('重启失败，请手动重启', 'err');
  }
}
// 安卓端不提供网页内重启（由 App 进程管理），隐藏误导按钮
(async function () {
  try {
    const h = await (await fetch('/api/health')).json();
    if (h && h.platform === 'android') {
      const b = document.getElementById('restartBackendBtn');
      if (b) b.style.display = 'none';
    }
  } catch (e) {}
})();

// 加载手机访问二维码（二维码服务挂了也要给出可手动输入的地址）
async function loadQRCode() {
  const img = document.getElementById('qrImg');
  if (!img) return;
  let url = '';
  try {
    const r = await api('/api/lan-ip');
    url = (r && r.url) || '';
  } catch (e) {}
  if (!url) url = location.origin;
  const wrap = img.parentElement;
  img.onerror = () => {
    img.style.display = 'none';
    if (wrap && !wrap.querySelector('.qr-fallback')) {
      const d = document.createElement('div');
      d.className = 'qr-fallback';
      d.style.cssText = 'color:#1a2a1a;font-size:12px;text-align:center;width:160px;line-height:1.7;padding:10px;word-break:break-all';
      d.innerHTML = '二维码服务连不上<br>手机浏览器手动输入：<br><b>' + esc(url) + '</b>';
      wrap.appendChild(d);
    }
  };
  // 带访问令牌的局域网地址绝不发给第三方二维码服务；改用本页展示，用户可复制
  if (url.indexOf('token=') >= 0) {
    img.style.display = 'none';
    if (wrap && !wrap.querySelector('.qr-fallback')) {
      const d = document.createElement('div');
      d.className = 'qr-fallback';
      d.style.cssText = 'color:#1a2a1a;font-size:12px;text-align:center;width:220px;line-height:1.7;padding:10px;word-break:break-all';
      d.textContent = '手机与原电脑同一 Wi-Fi 时，在手机浏览器打开下面带令牌的地址：' + url;
      wrap.appendChild(d);
    }
    return;
  }
  img.onload = () => { img.style.display = ''; };
  img.src = 'https://api.qrserver.com/v1/create-qr-code/?size=320x320&margin=8&data=' + encodeURIComponent(url);
}
loadQRCode();

// 初始化自定义下拉框（直接执行，不要等 load 事件）
autoCustomSelects(document);
// 之后动态插进来的 select（章节列表、模型列表、人物筛选）也自动接管
new MutationObserver(() => autoCustomSelects(document)).observe(document.body, { childList: true, subtree: true });
// 点空白处收起所有下拉
document.addEventListener('click', closeAllCustomSelects);
// 打开下拉后的 350ms 内忽略滚动关闭：点击/聚焦可能触发浏览器自动滚动，
// 若立刻关闭，用户（和自动化测试）会看到“点了下拉却打不开”。
function _csCloseOnScroll() {
  const now = Date.now();
  document.querySelectorAll('.cs-wrap.open').forEach(w => {
    if (now - (w._csOpenedAt || 0) > 350) w.classList.remove('open');
  });
}
window.addEventListener('scroll', _csCloseOnScroll, { passive: true, capture: true });
// 上一页/下一屏时也收起

// 如果有当前项目，加载重写下拉框
if (currentProject) {
  loadRewriteChapterList();
  loadExportChapterList();
  loadRomance();
}

async function loadRomance() {
  if (!currentProject) return;
  try {
    const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/romance')).json();
    window._romanceProtagonist = r.protagonist || '主角';
    drawRomanceGraph(r.romance || []);
    
    // 显示感情变化历史
    const historyEl = document.getElementById('romanceHistory');
    if (historyEl) {
      const romanceList = r.romance || [];
      if (romanceList.length) {
        historyEl.innerHTML = romanceList.map(item => `
          <div style="padding:12px;background:var(--bg);border-radius:8px;border-left:3px solid #ff6b6b">
            <div style="font-size:14px;margin-bottom:4px">
              ${item.entity1} × ${item.entity2}
            </div>
            <div style="font-size:12px;color:var(--text-dim)">
              好感度：${item.strength > 0 ? '+' : ''}${item.strength} | 初遇：第${item.first_chapter}章 | 最新：第${item.last_chapter}章
            </div>
          </div>
        `).join('');
      } else {
        historyEl.innerHTML = '<div style="color:var(--text-dim);text-align:center;padding:20px">还没有感情变化记录</div>';
      }
    }
  } catch(e) {}
}

let _romanceGraphScale = 1;
let _romanceGraphOffsetX = 0;
let _romanceGraphOffsetY = 0;

function drawRomanceGraph(romanceList) {
  const canvas = document.getElementById('romanceCanvas');
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  
  const render = () => {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#0a0a14';
    ctx.fillRect(0, 0, W, H);
    ctx.restore();
    
    ctx.save();
    ctx.translate(_romanceGraphOffsetX, _romanceGraphOffsetY);
    ctx.scale(_romanceGraphScale, _romanceGraphScale);
    
    if (!romanceList.length) {
      ctx.fillStyle = '#888';
      ctx.font = '14px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText('还没有感情线记录', W/2, H/2);
      ctx.restore();
      return;
    }
    
    // 主角在中间
    const cx = W / 2, cy = H / 2;
    const mainChar = window._romanceProtagonist || romanceList[0].entity1;
    
    // 收集所有角色
    const chars = new Set();
    romanceList.forEach(r => {
      chars.add(r.entity1);
      chars.add(r.entity2);
    });
    const charArray = Array.from(chars);
    
    // 计算每个角色的位置
    const positions = {};
    positions[mainChar] = {x: cx, y: cy};
    const otherChars = charArray.filter(c => c !== mainChar);
    const radius = Math.min(W, H) / 3;
    otherChars.forEach((c, i) => {
      const angle = (i / otherChars.length) * Math.PI * 2 - Math.PI / 2;
      positions[c] = {
        x: cx + radius * Math.cos(angle),
        y: cy + radius * Math.sin(angle)
      };
    });
    
    // 画连线
    romanceList.forEach(r => {
      const p1 = positions[r.entity1];
      const p2 = positions[r.entity2];
      if (!p1 || !p2) return;
      ctx.beginPath();
      ctx.moveTo(p1.x, p1.y);
      ctx.lineTo(p2.x, p2.y);
      ctx.strokeStyle = r.strength > 0 ? '#ff6b6b' : '#888';
      ctx.lineWidth = Math.abs(r.strength) / 20 + 1;
      ctx.stroke();
    });
    
    // 画节点
    charArray.forEach(c => {
      const p = positions[c];
      ctx.beginPath();
      ctx.arc(p.x, p.y, 30, 0, Math.PI * 2);
      ctx.fillStyle = c === mainChar ? '#ff6b6b' : '#4a9eff';
      ctx.fill();
      ctx.strokeStyle = '#fff';
      ctx.lineWidth = 2;
      ctx.stroke();
      
      // 画名字
      ctx.fillStyle = '#fff';
      ctx.font = '12px sans-serif';
      ctx.textAlign = 'center';
      ctx.fillText(c, p.x, p.y + 50);
    });
    
    // 保存节点位置用于点击检测
    window._romanceNodes = charArray.map(c => ({ char: c, x: positions[c].x, y: positions[c].y, r: 30 }));
    
    ctx.restore();
  };
  
  render();
  
  // 缩放（滚轮）
  canvas.onwheel = (e) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? 0.9 : 1.1;
    _romanceGraphScale = Math.max(0.5, Math.min(3, _romanceGraphScale * delta));
    render();
  };
  // 拖拽平移
  let dragging = false, lastX = 0, lastY = 0;
  canvas.onmousedown = (e) => { dragging = true; lastX = e.offsetX; lastY = e.offsetY; };
  canvas.onmousemove = (e) => {
    if (!dragging) return;
    _romanceGraphOffsetX += e.offsetX - lastX;
    _romanceGraphOffsetY += e.offsetY - lastY;
    lastX = e.offsetX; lastY = e.offsetY;
    render();
  };
  canvas.onmouseup = () => { dragging = false; };
  canvas.onmouseleave = () => { dragging = false; };
  // 手机双指捏合缩放
  let lastTouchDist = 0;
  canvas.ontouchstart = (e) => {
    if (e.touches.length === 2) {
      lastTouchDist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
    } else if (e.touches.length === 1) {
      dragging = true;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
    }
  };
  canvas.ontouchmove = (e) => {
    e.preventDefault();
    if (e.touches.length === 2) {
      const dist = Math.hypot(
        e.touches[0].clientX - e.touches[1].clientX,
        e.touches[0].clientY - e.touches[1].clientY
      );
      const delta = dist / lastTouchDist;
      _romanceGraphScale = Math.max(0.5, Math.min(3, _romanceGraphScale * delta));
      lastTouchDist = dist;
      render();
    } else if (e.touches.length === 1 && dragging) {
      _romanceGraphOffsetX += e.touches[0].clientX - lastX;
      _romanceGraphOffsetY += e.touches[0].clientY - lastY;
      lastX = e.touches[0].clientX;
      lastY = e.touches[0].clientY;
      render();
    }
  };
  canvas.ontouchend = () => { dragging = false; };
  
  // 点击节点显示详情
  canvas.onclick = (e) => {
    const rect = canvas.getBoundingClientRect();
    const scaleX = canvas.width / rect.width;
    const scaleY = canvas.height / rect.height;
    const x = (e.clientX - rect.left) * scaleX;
    const y = (e.clientY - rect.top) * scaleY;
    
    // 转换回世界坐标
    const worldX = (x - _romanceGraphOffsetX) / _romanceGraphScale;
    const worldY = (y - _romanceGraphOffsetY) / _romanceGraphScale;
    
    // 检测点击了哪个节点
    const nodes = window._romanceNodes || [];
    const clicked = nodes.find(n => {
      const dx = worldX - n.x;
      const dy = worldY - n.y;
      return Math.sqrt(dx*dx + dy*dy) < n.r;
    });
    
    const detailBox = document.getElementById('romanceDetail');
    
    if (clicked) {
      // 找到和这个角色相关的所有关系
      const rels = romanceList.filter(r => r.entity1 === clicked.char || r.entity2 === clicked.char);
      let html = `<div style="font-size:16px;font-weight:600;color:var(--text)">${clicked.char}</div>`;
      html += `<div style="margin-top:8px">感情关系：</div>`;
      rels.forEach(r => {
        const other = r.entity1 === clicked.char ? r.entity2 : r.entity1;
        const status = r.strength > 0 ? `好感度 +${r.strength}` : `好感度 ${r.strength}`;
        const color = r.strength > 0 ? '#ff6b6b' : '#888';
        html += `<div style="margin-top:6px;font-size:13px;color:var(--text)">
          和 <b>${other}</b>：<span style="color:${color}">${status}</span>
        </div>`;
      });
      detailBox.innerHTML = html;
    } else {
      detailBox.innerHTML = '点击关系图上的节点查看详情';
    }
  };
}

async function loadExportChapterList() {
  if (!currentProject) return;
  const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/chapters')).json();
  const sel = document.getElementById('exportChapterSelect');
  if (!sel) return;
  sel.innerHTML = '<option value="">导出整本（所有章节）</option>' + r.chapters.map(c => `<option value="${Number(c.num) || 0}">第${Number(c.num) || 0}章 ${esc(c.title || '')}</option>`).join('');
  // 重新初始化自定义下拉框
  if (sel.previousElementSibling && sel.previousElementSibling.classList.contains('custom-select-wrapper')) {
    sel.previousElementSibling.remove();
  }
  initCustomSelect(sel);
}

// ===== 模型分工 / 文风锚 / 评测台 =====
const ROLE_LABELS = { writer: '写稿', reviser: '修稿', reviewer: '责编', judge: '审计', planner: '规划' };

async function loadModelRoles() {
  const box = document.getElementById('roleRows');
  if (!box) return;
  try {
    const d = await api('/api/models');
    const slots = d.slots || [];
    if (!slots.length) { box.innerHTML = '<div class="hint">还没有配置模型，先去「API 设置」填上。</div>'; return; }
    box.innerHTML = Object.keys(ROLE_LABELS).map(k => {
      const cur = (d.roles || {})[k] || 1;
      const opts = slots.map(s => `<option value="${s.slot}" ${s.slot === cur ? 'selected' : ''}>${(s.model || s.name || ('模型' + s.slot))}</option>`).join('');
      return `<div class="role-row"><span class="role-name">${ROLE_LABELS[k]}</span><select data-role="${k}">${opts}</select></div>`;
    }).join('');
  } catch (e) {
    box.innerHTML = '<div class="hint">读取失败：' + esc(e.message) + '</div>';
  }
}

async function saveModelRoles() {
  const payload = {};
  document.querySelectorAll('#roleRows select[data-role]').forEach(s => { payload[s.dataset.role] = Number(s.value); });
  const msg = document.getElementById('roleMsg');
  try {
    await api('/api/model_roles', { method: 'POST', body: JSON.stringify(payload) });
    if (msg) { msg.textContent = '已保存，下一章生效'; setTimeout(() => msg.textContent = '', 2500); }
    toast('模型分工已保存');
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

async function loadVoice(rotate) {
  const note = document.getElementById('voiceNote');
  const samples = document.getElementById('voiceSamples');
  const banned = document.getElementById('voiceBanned');
  if (!note) return;
  const book = currentReadBook || currentProject;
  if (!book) { document.getElementById('voiceStatus').textContent = '先选一本书'; return; }
  try {
    if (rotate) await api('/api/projects/' + encodeURIComponent(book) + '/voice', { method: 'POST', body: JSON.stringify({ samples: [] }) });
    const d = await api('/api/projects/' + encodeURIComponent(book) + '/voice');
    const v = d.voice || {};
    note.value = v.note || '';
    samples.value = (v.samples || []).join('\n\n');
    banned.value = (v.banned || []).join('、');
    document.getElementById('voiceStatus').textContent =
      `《${book}》· ${(v.samples || []).length} 段范文 · ${(v.banned || []).length} 个禁用词 · 注入 ${(d.block || '').length} 字`;
  } catch (e) {
    document.getElementById('voiceStatus').textContent = '读取失败：' + e.message;
  }
}

async function saveVoice() {
  const book = currentReadBook || currentProject;
  if (!book) return toast('先选一本书', 'error');
  const payload = {
    note: document.getElementById('voiceNote').value,
    samples: document.getElementById('voiceSamples').value.split(/\n{2,}/).map(s => s.trim()).filter(Boolean),
    banned: document.getElementById('voiceBanned').value,
  };
  const msg = document.getElementById('voiceMsg');
  try {
    await api('/api/projects/' + encodeURIComponent(book) + '/voice', { method: 'POST', body: JSON.stringify(payload) });
    if (msg) { msg.textContent = '已保存，下一章生效'; setTimeout(() => msg.textContent = '', 2500); }
    toast('文风锚已保存');
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

async function runBench() {
  const book = currentReadBook || currentProject;
  if (!book) return toast('先选一本书', 'error');
  const words = Number(document.getElementById('benchWords').value) || 1000;
  const msg = document.getElementById('benchMsg');
  const box = document.getElementById('benchResult');
  if (msg) msg.textContent = '跑着呢，每个模型写一章，可能要几分钟…';
  if (box) box.innerHTML = '';
  try {
    const d = await api('/api/projects/' + encodeURIComponent(book) + '/bench', { method: 'POST', body: JSON.stringify({ words }) });
    renderBench(d);
    if (msg) msg.textContent = '';
  } catch (e) {
    if (msg) msg.textContent = '评测失败：' + e.message;
  }
}

function renderBench(d) {
  const box = document.getElementById('benchResult');
  if (!box) return;
  const rows = (d && d.rows) || [];
  if (!rows.length) { box.innerHTML = '<div class="hint">还没有评测记录</div>'; return; }
  box.innerHTML = `<div class="hint" style="margin-bottom:8px">第 ${esc(d.chapter)} 章 · ${esc(d.words)} 字/版 · ${esc(d.at || '')}</div>` +
    rows.map((r, i) => {
      const score = (r.score === null || r.score === undefined) ? '--' : r.score;
      const cls = r.error ? 'bench-bad' : (Number(score) >= 7 ? 'bench-good' : 'bench-mid');
      return `<div class="bench-row" onclick="this.classList.toggle('open')">
        <div class="bench-head">
          <span class="bench-model">${esc(r.model || ('模型' + r.slot))}</span>
          <span class="bench-score ${cls}">${r.error ? '失败' : score + ' 分'}</span>
          <span class="bench-meta">${r.words || 0} 字 · ${r.secs}s</span>
        </div>
        <div class="bench-ex">${r.error ? r.error : (r.excerpt || '').replace(/</g, '&lt;')}</div>
      </div>`;
    }).join('');
}
// ===== 引擎开关 =====
const TOGGLE_META = [
  ['voice_anchor', '文风锚', '写作时注入你自己的范文与禁用词，换模型不换味'],
  ['beats_guide', '节拍表', '把本章必须发生的节点写进 prompt，防跑题'],
  ['gate_review', '审核闸门', '写完先查占位符/字数/节拍，不过就重写一次'],
  ['deep_audit', '39 维深审', '审计分偏低时自动跑 39 维体检，找硬伤'],
  ['quality_stop', '质量熔断', '连续 2 章低于 5 分自动停线，别继续烧'],
  ['roleplay', '角色排演', '写前先让角色把对话演一遍'],
  ['scenes', '场景拆解', '把本章拆成 3-5 个场景再写'],
  ['auto_patrol', '跨章巡检', '定期回头查前后章有没有矛盾'],
  ['state_changes', '人物状态表', '每章记录人物状态变化'],
  ['style_guard', '风格指纹', '按成品统计的句长/段长/对话比/口癖密度写，写完校验'],
  ['para_lib', '段落库', '写同类场景前，调 2 段成品里的同类段落当参照'],
  ['beat_lib', '节拍类型库', '导演只能从 8 类节拍里选，节奏不跑偏'],
  ['targeted_rewrite', '定向重写', '只改没达标的那几段，不整章重来'],
  ['golden_set', '黄金集回归', '改完 prompt 用同一批考题对比，防止越改越差'],
  ['reader_review', '成品验收', '每章让模型当读者打分（开场/进展/想不想看下一章），挂了计入封顶'],
  ['truth_confirm', '设定确认门', '每章落库后先停在设定变更回执，你确认后再继续下一章（默认关，不打断自动流水线）'],
  ['vector_rag', '向量检索', '语义记忆检索（要先建索引）'],
  ['auto_export', '自动导出', '全书写完自动导出 TXT'],
  ['prose_repair', '文风局部修复', '重复段/剧本化等文风问题只改命中段，不整章重写'],
  ['targeted_state_repair', '状态矛盾局部修复', '凭空物件、物件归属矛盾只改命中段并重检'],
  ['targeted_continuity_repair', '连贯性局部修复', '时间线/硬跳场/跨章衔接硬伤只改命中段并重检'],
  ['targeted_term_repair', '禁写词局部修复', '写到禁用词时只改命中段'],
];

async function loadToggles() {
  const box = document.getElementById('toggleList');
  if (!box) return;
  const book = currentReadBook || currentProject;
  if (!book) { box.innerHTML = '<div class="hint">先选一本书</div>'; return; }
  try {
    const d = await api('/api/projects/' + encodeURIComponent(book) + '/toggles');
    const tg = d.toggles || {};
    box.innerHTML = TOGGLE_META.map(([k, name, desc]) => {
      const on = tg[k] ? 'on' : '';
      return `<div class="sw-row" onclick="toggleEngine('${k}', ${tg[k] ? 'false' : 'true'})">
        <div class="sw-text"><div class="sw-name">${name}</div><div class="sw-desc">${desc}</div></div>
        <div class="sw ${on}"><i></i></div>
      </div>`;
    }).join('');
    const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
    setVal('tgDeepBelow', tg.deep_audit_below ?? 7);
    setVal('tgPatrol', tg.patrol_interval ?? 10);
    setVal('tgDelay', tg.inter_chapter_delay ?? 0);
  } catch (e) {
    box.innerHTML = '<div class="hint">读取失败：' + esc(e.message) + '</div>';
  }
}

async function toggleEngine(key, value) {
  const book = currentReadBook || currentProject;
  if (!book) return;
  try {
    await api('/api/projects/' + encodeURIComponent(book) + '/toggles', {
      method: 'POST', body: JSON.stringify({ [key]: value })
    });
    loadToggles();
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

async function saveToggleNum(key, value) {
  const book = currentReadBook || currentProject;
  if (!book) return;
  const num = Number(value);
  if (!Number.isFinite(num)) return toast('请输入数字', 'error');
  try {
    await api('/api/projects/' + encodeURIComponent(book) + '/toggles', {
      method: 'POST', body: JSON.stringify({ [key]: num })
    });
    toast('已保存');
  } catch (e) { toast('保存失败：' + e.message, 'error'); }
}

// ===== 风格指纹 / 段落库 / 黄金集 =====
function _book() { return currentReadBook || currentProject; }

async function loadStyle() {
  const st = document.getElementById('styleStatus');
  if (!st) return;
  const book = _book();
  if (!book) { st.textContent = '先选一本书'; return; }
  try {
    const d = await api('/api/projects/' + encodeURIComponent(book) + '/style');
    const t = (d.profile || {}).target || {};
    const from = (d.profile || {}).built_from || {};
    const has = Object.keys(t).length > 0;
    st.textContent = has
      ? `《${book}》· 取样 ${(from.chapters || []).length} 章 / ${from.chars || 0} 字 · 注入 ${(d.block || '').length} 字`
      : `《${book}》· 还没有指纹，点下面"从成品重算"`;
    const box = document.getElementById('styleMetrics');
    if (!box) return;
    if (!has) { box.style.display = 'none'; box.innerHTML = ''; return; }
    const rows = [
      ['平均句长', t.sent_avg + ' 字'],
      ['短句占比（≤8字）', Math.round(t.short_ratio * 100) + '%'],
      ['超长句占比（>25字）', Math.round(t.long_ratio * 100) + '%'],
      ['段落均长', t.para_avg + ' 字'],
      ['对话字数占比', Math.round(t.dialog_ratio * 100) + '%'],
      ['口癖密度', t.cliche_per_k + ' 次/千字'],
      ['心理词密度', t.inner_per_k + ' 次/千字'],
      ['比喻密度', t.simile_per_k + ' 次/千字'],
    ];
    box.style.display = 'block';
    box.innerHTML = rows.map(([k, v]) =>
      `<div class="sw-row" style="cursor:default"><div class="sw-text"><div class="sw-name">${k}</div></div><div class="sw-name" style="color:var(--accent,#5b8cff)">${v}</div></div>`
    ).join('');
  } catch (e) { st.textContent = '读取失败：' + e.message; }
}

async function buildStyle() {
  const book = _book();
  if (!book) return toast('先选一本书', 'error');
  const msg = document.getElementById('styleMsg');
  if (msg) msg.textContent = '正在统计…';
  try {
    const d = await api('/api/projects/' + encodeURIComponent(book) + '/style', { method: 'POST', body: JSON.stringify({ top_n: 8 }) });
    if (msg) msg.textContent = d.ok ? '已重算' : (d.error || '失败');
    await loadStyle();
    toast('风格指纹已更新');
  } catch (e) { if (msg) msg.textContent = '失败：' + e.message; }
}

async function loadLibStatus() {
  const box = document.getElementById('libStatus');
  if (!box) return;
  const book = _book();
  if (!book) { box.textContent = '先选一本书'; return; }
  try {
    const p = await api('/api/projects/' + encodeURIComponent(book) + '/paralib');
    const g = await api('/api/projects/' + encodeURIComponent(book) + '/golden');
    const built = p.built || {};
    const n = Object.values(built).reduce((a, b) => a + (b || 0), 0);
    const runs = g.runs || [];
    const last = runs[runs.length - 1];
    box.innerHTML =
      `段落库：<b>${n}</b> 段 ` + Object.entries(built).map(([k, v]) => `${k} ${v}`).join(' · ') + '<br>' +
      `黄金集：<b>${(g.items || []).length}</b> 道考题` +
      (last ? ` · 上次 ${last.at}：审计 ${last.avg_score ?? '--'} / 指纹 ${last.avg_style ?? '--'}` : ' · 还没跑过');
  } catch (e) { box.textContent = '读取失败：' + e.message; }
}

async function buildParalib() {
  const book = _book();
  if (!book) return toast('先选一本书', 'error');
  toast('正在切段建库…');
  try {
    await api('/api/projects/' + encodeURIComponent(book) + '/paralib', { method: 'POST', body: JSON.stringify({ per_type: 24 }) });
    await loadLibStatus();
    toast('段落库已重建');
  } catch (e) { toast('失败：' + e.message, 'error'); }
}

async function buildGolden() {
  const book = _book();
  if (!book) return toast('先选一本书', 'error');
  toast('正在冻结考题…');
  try {
    const d = await api('/api/projects/' + encodeURIComponent(book) + '/golden', { method: 'POST', body: JSON.stringify({ n: 4 }) });
    await loadLibStatus();
    toast(d.ok ? `已冻结 ${d.items} 道考题` : (d.error || '失败'));
  } catch (e) { toast('失败：' + e.message, 'error'); }
}

async function runGolden() {
  const book = _book();
  if (!book) return toast('先选一本书', 'error');
  if (!(await uiConfirm('跑黄金集会真实调用模型：每道题 × 每个模型槽位各写一章，会消耗 token、耗时几分钟。确定现在跑？',
      { title: '跑黄金集', okText: '开跑', cancelText: '再等等' }))) return;
  const msg = document.getElementById('goldenMsg');
  const box = document.getElementById('goldenResult');
  if (msg) msg.textContent = '跑着呢，每道题写一章，几分钟…';
  if (box) box.innerHTML = '';
  try {
    const d = await api('/api/projects/' + encodeURIComponent(book) + '/golden', { method: 'POST', body: JSON.stringify({ run: true, limit: 3 }) });
    if (!d.ok) { if (msg) msg.textContent = d.error || '失败'; return; }
    if (msg) msg.textContent = '';
    const rows = d.rows || [];
    box.innerHTML = `<div class="hint" style="margin-bottom:8px">平均：审计 ${esc(d.avg_score ?? '--')} 分 · 指纹 ${esc(d.avg_style ?? '--')}</div>` +
      rows.map(r => `<div class="bench-row"><div class="bench-head">
        <span class="bench-model">第${esc(r.chapter)}章 · ${esc(r.model || ('模型' + r.slot))}</span>
        <span class="bench-score ${r.error ? 'bench-bad' : (Number(r.score) >= 7 ? 'bench-good' : 'bench-mid')}">${r.error ? '失败' : (r.score ?? '--') + ' 分'}</span>
        <span class="bench-meta">指纹 ${r.style ?? '--'} · ${r.words || 0} 字</span></div>
        ${r.error ? `<div class="bench-ex">${esc(r.error)}</div>` : ''}</div>`).join('');
    await loadLibStatus();
  } catch (e) { if (msg) msg.textContent = '失败：' + e.message; }
}

// ===== 设定体检（规则层）=====
async function runCanonCheck(silent) {
  const out = document.getElementById('canonOut');
  if (!out) return null;
  if (!currentProject) { out.textContent = '先在书架选一本书'; return null; }
  if (!silent) out.textContent = '检查中…';
  try {
    const d = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/canon/check')).json();
    const dec = d.decision || {};
    const lv = { auto_fix: '可自动修', ask_human: '要你拍板', auto_redo: '建议重写', warn: '提醒' };
    let html = '';
    const list = (d.errors || []).concat(d.warnings || []);
    if (!list.length) html += '<div style="color:#4caf50">设定自洽，可以直接开写</div>';
    list.forEach(f => {
      const bad = f.level === 'ask_human';
      html += `<div style="margin:4px 0;color:${bad ? '#e57373' : '#bbb'}">· ${esc(f.msg)} <span class="hint">[${lv[f.level] || f.level}]</span></div>`;
    });
    const groups = [['auto_fix', '可自动修'], ['auto_redo', '会判废重写'], ['must_ask', '拦下等你决定'], ['warnings', '只提示']];
    const gs = groups.map(([k, name]) => (dec[k] && dec[k].length) ? `${name} ${dec[k].length} 项` : '').filter(Boolean);
    if (gs.length) html += `<div class="hint" style="margin-top:6px">${gs.join('　·　')}　·　${dec.can_start ? '可开写' : '开写会被拦'}</div>`;
    const tp = d.top || [];
    if (tp.length) {
      html += '<div class="hint" style="margin-top:6px">最常犯：' + tp.map(r =>
        `${r.code} ${r.total} 次（拦${r.blocked || 0}/修${r.fixed || 0}/重${r.redo || 0}）`).join('；') + '</div>';
    }
    const st = d.incidents || {};
    const keys = Object.keys(st);
    if (keys.length) {
      html += '<div class="hint" style="margin-top:6px">历史触发：' + keys.map(k => {
        const v = st[k];
        return `${k} 拦${v.blocked || 0}/修${v.fixed || 0}/重${v.redo || 0}/提${v.warn || 0}`;
      }).join('；') + '</div>';
    }
    out.innerHTML = html;
    return d;
  } catch (e) { if (!silent) out.textContent = '检查失败：' + e.message; return null; }
}

async function repairCanon() {
  const out = document.getElementById('canonOut');
  if (!currentProject) { out.textContent = '先在书架选一本书'; return; }
  out.textContent = '修复中…';
  try {
    const r = await (await fetch('/api/projects/' + encodeURIComponent(currentProject) + '/canon/repair', { method: 'POST' })).json();
    const ch = (r.changes || []).map(c => `${c.field}: ${c.before} → ${c.after}`).join('；');
    out.innerHTML = `<div style="color:#4caf50">已修 ${(r.changes || []).length} 项${ch ? '：' + esc(ch) : ''}</div><div class="hint">备份 ${esc(r.backup || '')}，如需还原到 story/state/ 下找同名 .bak 文件</div>`;
    await runCanonCheck(true);
    return r;
  } catch (e) { out.textContent = '修复失败：' + e.message; }
}

// ===== 运行诊断 =====
async function runDiagnostics() {
  const out = document.getElementById('diagOut');
  const msg = document.getElementById('diagMsg');
  if (!out) return;
  if (msg) msg.textContent = '读取中…';
  try {
    const d = await (await fetch('/api/diagnostics?limit=20')).json();
    const st = d.stats || {};
    let html = `<div class="hint">被吞异常累计 ${st.total || 0} 次</div>`;
    (st.top || []).forEach(r => {
      html += `<div style="margin:3px 0;color:#e0b060">· ${esc(r.where)} <span class="hint">${r.n} 次</span></div>`;
    });
    if (!(st.top || []).length) html += '<div style="color:#4caf50">没有异常被吞掉</div>';
    const rec = (d.recent || []).slice(-8);
    if (rec.length) {
      html += '<div class="hint" style="margin-top:8px">最近日志</div>';
      rec.forEach(l => { html += `<div class="hint" style="font-family:monospace">${esc(l)}</div>`; });
    }
    out.innerHTML = html;
    if (msg) msg.textContent = '';
  } catch (e) {
    out.textContent = '诊断失败：' + e.message;
    if (msg) msg.textContent = '';
  }
}

// ===== 让 AI 改这一章（流式） =====
function _chatEditBox() { return document.getElementById('chatEditBox'); }

function _chatEditBubble(role, text) {
  const box = _chatEditBox();
  if (!box) return null;
  const tip = box.querySelector('.chat-edit-tip');
  if (tip) tip.remove();
  const div = document.createElement('div');
  div.className = 'chat-edit-item ' + (role === 'user' ? 'is-user' : 'is-ai');
  div.textContent = text;
  box.appendChild(div);
  box.scrollTop = box.scrollHeight;
  return div;
}

async function runChatEdit() {
  const inp = document.getElementById('chatEditInput');
  const btn = document.getElementById('chatEditSend');
  const book = currentReadBook || currentProject;
  const text = (inp && inp.value || '').trim();
  if (!text) return;
  if (!book || !currentChapter) { toast('先打开一章再改', 'err'); return; }
  inp.value = '';
  _chatEditBubble('user', text);
  const ai = _chatEditBubble('ai', '改稿中…');
  if (btn) btn.disabled = true;
  let buf = '';
  try {
    const resp = await fetch('/api/chat-edit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project: book, chapter: currentChapter, instruction: text }),
    });
    if (!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
    const reader = resp.body.getReader();
    const dec = new TextDecoder('utf-8');
    let tail = '';
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      tail += dec.decode(value, { stream: true }).replace(/\r\n/g, '\n');
      const parts = tail.split('\n\n');
      tail = parts.pop() || '';
      for (const p of parts) {
        if (!p.startsWith('data:')) continue;
        // 按标准 SSE 多行 data: 拼回换行；[DONE] 控制帧不拼进正文
        const payload = p.split('\n')
          .filter(l => l.startsWith('data:'))
          .map(l => l.slice(5).replace(/^ /, ''))
          .join('\n');
        if (payload === '[DONE]') continue;
        buf += payload;
        if (ai) { ai.textContent = buf; const box = _chatEditBox(); if (box) box.scrollTop = box.scrollHeight; }
      }
    }
    if (!buf && ai) ai.textContent = '没有拿到修改结果，稍后重试';
    else if (/未保存：/.test(buf)) { if (ai) ai.textContent = buf; }
    else {
      toast('已更新这一章', 'ok');
      // 重新加载当前章正文，让阅读区和编辑框同步成改后的内容，防止旧稿覆盖新稿
      try { if (currentChapter && typeof loadChapter === 'function') await loadChapter(currentChapter); } catch (e) {}
    }
  } catch (e) {
    if (ai) ai.textContent = '改稿失败：' + e.message;
  } finally {
    if (btn) btn.disabled = false;
  }
}

function clearChat() {
  const box = _chatEditBox();
  if (!box) return;
  box.innerHTML = '<div class="chat-edit-tip">说想怎么改：把这段写得更狠 / 删掉解释 / 对话更自然</div>';
}

// ===== 我的页：创作概览 / 阅读设置 / 存储与缓存 / 帮助与支持 / 关于 =====
const ME_REPO_ISSUES = 'https://github.com/Pomelo8023/Pomelo-wenchuang/issues';

function _meText(id, val) {
  const el = document.getElementById(id);
  if (el) el.textContent = val;
}

function _meFmtBytes(n) {
  n = Number(n) || 0;
  if (n < 1024) return n + ' B';
  if (n < 1024 * 1024) return (n / 1024).toFixed(n < 10240 ? 1 : 0) + ' KB';
  if (n < 1024 * 1024 * 1024) return (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB';
  return (n / 1073741824).toFixed(2) + ' GB';
}

function _meFmtNum(n) {
  n = Number(n) || 0;
  if (n >= 100000000) return (n / 100000000).toFixed(2) + '亿';
  if (n >= 10000) return (n / 10000).toFixed(1) + '万';
  return n.toLocaleString('zh-CN');
}

function _meFmtTime(ts) {
  if (!ts) return '暂无';
  const d = new Date(Number(ts) * 1000);
  if (isNaN(d.getTime())) return '暂无';
  const p = v => String(v).padStart(2, '0');
  return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

async function _meCopy(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (e) {}
  try {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch (e) {
    return false;
  }
}

async function meCopyText(text) {
  const ok = await _meCopy(text);
  toast(ok ? '已复制' : '复制失败，请长按手动复制', ok ? 'ok' : 'warn');
}

async function loadMe() {
  applyReadSettings();
  try {
    const d = await api('/api/me/overview');
    window._meOverview = d;
    _meText('meStatProjects', String(d.projects || 0));
    _meText('meStatWords', _meFmtNum(d.words));
    _meText('meStatStorage', _meFmtBytes(d.storage_bytes));
    _meText('meHeroSub', 'v' + (d.version || '') + ' · 本地创作工作台');
    _meText('meVersionSub', '版本 v' + (d.version || '') + ' · 简介 / 协议 / 开源许可');
    _meText('meStorageSub', _meFmtBytes(d.storage_bytes) + ' · 草稿缓存 ' + _meFmtBytes(d.cache_bytes));
    _meText('meBackupSub', d.backup_files ? (d.backup_files + ' 个备份 · 最近 ' + _meFmtTime(d.latest_backup)) : '暂无备份文件');
  } catch (e) {
    _meText('meHeroSub', '读取本地统计失败，点此重试');
  }
  try {
    const k = await api('/api/keys');
    const slots = [1, 2, 3].filter(i => k['BASE_URL' + i] && k['MODEL' + i] && k['API_KEY' + i]).length;
    const mainModel = k.MODEL1 ? ('主力 ' + k.MODEL1) : '';
    _meText('meModelSub', slots ? ('已配置 ' + slots + ' 条线' + (mainModel ? ' · ' + mainModel : '')) : '还没有配置 API，点这里填写');
  } catch (e) {}
}

async function loadMeStorage() {
  try {
    const d = await api('/api/me/overview');
    window._meOverview = d;
    _meText('meStorageTotal', _meFmtBytes(d.storage_bytes));
    _meText('meStorageBooks', (d.projects || 0) + ' 部 / ' + (d.chapters || 0) + ' 章');
    _meText('meStorageWords', _meFmtNum(d.words) + ' 字');
    _meText('meCacheDetail', (d.rejected_drafts || 0) + ' 份拒收草稿，' + (d.working_drafts || 0) + ' 份工作稿');
    _meText('meCacheSize', _meFmtBytes(d.cache_bytes) + '（' + (d.cache_files || 0) + ' 个文件）');
    _meText('meBackupStats', d.backup_files ? (d.backup_files + ' 个文件 · ' + _meFmtBytes(d.backup_bytes) + ' · 最近 ' + _meFmtTime(d.latest_backup)) : '暂无备份');
    const btn = document.getElementById('meClearCacheBtn');
    if (btn) {
      btn.textContent = d.cache_files ? ('清理草稿缓存（' + _meFmtBytes(d.cache_bytes) + '）') : '暂无缓存可清理';
      btn.disabled = !d.cache_files;
    }
  } catch (e) {
    toast('读取存储信息失败：' + e.message, 'err');
  }
}

async function clearMeCache() {
  let d = window._meOverview;
  if (!d) {
    try { d = await api('/api/me/overview'); window._meOverview = d; } catch (e) { toast('读取缓存信息失败：' + e.message, 'err'); return; }
  }
  if (!d.cache_files) { toast('目前没有可清理的草稿缓存'); return; }
  const ok = await myConfirm('将清理 ' + d.cache_files + ' 个草稿缓存文件，释放约 ' + _meFmtBytes(d.cache_bytes) + '。\n\n只删除拒收草稿和未提交工作稿，不会动已落库正文、设定、人物、伏笔和备份。', '清理草稿缓存');
  if (!ok) return;
  const btn = document.getElementById('meClearCacheBtn');
  if (btn) btn.disabled = true;
  try {
    const r = await api('/api/me/cache/clear', { method: 'POST' });
    toast('已清理 ' + (r.removed || 0) + ' 个文件，释放 ' + _meFmtBytes(r.freed_bytes), 'ok');
    await loadMeStorage();
    window._meOverview = null;
    loadMe();
  } catch (e) {
    toast('清理失败：' + e.message, 'err');
  } finally {
    if (btn) btn.disabled = !(window._meOverview && window._meOverview.cache_files);
  }
}

function meOpenExport() {
  if (!currentProject) {
    toast('先到书架或写作里打开一本书，再导出', 'warn');
    showPage('read');
    return;
  }
  showPage('settings');
  setTimeout(() => {
    const el = document.getElementById('exportCard');
    if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, 120);
}

async function submitMeFeedback() {
  const ta = document.getElementById('meFeedbackText');
  const ct = document.getElementById('meFeedbackContact');
  const btn = document.getElementById('meFeedbackBtn');
  const content = ta ? ta.value.trim() : '';
  const contact = ct ? ct.value.trim() : '';
  if (!content) { toast('先写点反馈内容', 'warn'); if (ta) ta.focus(); return; }
  if (btn) btn.disabled = true;
  try {
    const r = await api('/api/me/feedback', {
      method: 'POST',
      body: JSON.stringify({ content, contact })
    });
    let ver = (window._meOverview && window._meOverview.version) || '';
    if (!ver) {
      try { const vd = await api('/api/version'); ver = vd.version || ''; } catch (e) {}
    }
    const text = '【Pomelo文创反馈】\n内容：' + content + '\n联系方式：' + (contact || '（未填）') + '\n版本：v' + ver + '\n时间：' + (r.created_at || '');
    const copied = await _meCopy(text);
    if (copied) {
      toast('已保存到本机并复制，可粘贴发给作者', 'ok');
      if (ta) ta.value = '';
      if (ct) ct.value = '';
    } else {
      // 复制失败时把拼接好的文字放回输入框，方便长按手动复制
      if (ta) { ta.value = text; ta.focus(); ta.select(); }
      toast('已保存到本机；自动复制失败，已把内容放回输入框', 'warn');
    }
  } catch (e) {
    toast('保存失败：' + e.message, 'err');
  } finally {
    if (btn) btn.disabled = false;
  }
}

// ===== 作者信任包：备份与一键恢复 =====
async function loadBackupDetail() {
  const body = document.getElementById('meDetailBody');
  if (!body) return;
  body.innerHTML = '<div class="me-card me-pad"><p class="me-detail-p">正在读取恢复点…</p></div>';
  try {
    const r = await api('/api/me/backups');
    const groups = r.projects || [];
    window._backupGroups = groups;
    window._backupPoints = [];
    let flatIdx = 0;
    const groupHtml = groups.map((g, gi) => {
      const pts = g.points || [];
      const rows = pts.map(pt => {
        const myIdx = flatIdx++;
        window._backupPoints.push(Object.assign({}, pt, { project: g.project, title: g.title || g.project }));
        return '<div class="me-pad" style="border-top:1px solid var(--border)">' +
          '<div class="me-row-title" style="font-size:13px">' + esc(pt.label || pt.id) + '</div>' +
          '<div class="me-kv"><span>备份时间</span><b>' + _meFmtTime(pt.timestamp) + '</b></div>' +
          '<div class="me-kv"><span>包含内容</span><b>' + (Number(pt.chapters) || 0) + ' 章 · ' + _meFmtNum(pt.words || 0) + ' 字 · ' + _meFmtBytes(pt.bytes || 0) + '</b></div>' +
          '<div class="me-kv"><span>说明</span><b style="font-weight:400;text-align:right;word-break:break-word">' + esc(pt.note || '') + '</b></div>' +
          '<div class="me-actions" style="margin-top:8px"><button type="button" class="btn btn-ghost" onclick="restoreBackupPointByIndex(' + myIdx + ')">恢复到此快照</button></div>' +
          '</div>';
      }).join('');
      return '<div class="me-card" style="margin-top:12px">' +
        '<div class="me-pad" style="display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap">' +
          '<div><div class="me-row-title">' + esc(g.title || g.project) + '</div><div class="hint">' + pts.length + ' 个可恢复快照</div></div>' +
          '<button type="button" class="btn btn-primary" onclick="createManualBackupForIndex(' + gi + ')">立即备份</button>' +
        '</div>' +
        (rows || '<div class="me-pad" style="border-top:1px solid var(--border)"><p class="me-detail-p">这本书还没有恢复点，点右上角「立即备份」创建第一份。</p></div>') +
        '</div>';
    }).join('');
    let html = '<div class="me-card me-pad"><div class="me-detail-h">一键备份与恢复</div>' +
      '<p class="me-detail-p">每次写完一章都会自动保存「最新进度」快照，每 10 章另存一份归档，每天首次启动再做一份每日备份。点任意快照可一键恢复；恢复前会自动为当前状态留一份「恢复前自动备份」，恢复错了还能退回来。</p>' +
      '<p class="me-note">恢复会覆盖那本书当前的正文、设定状态和章节计划；生成中的书需要先暂停。恢复失败或不确定时，先点「立即备份」再操作。</p></div>';
    html += groupHtml || '<div class="me-card me-pad" style="margin-top:12px"><p class="me-detail-p">书架上还没有作品。</p></div>';
    html += '<div class="me-card me-pad" style="margin-top:12px"><div class="me-detail-h">恢复说明</div>' +
      '<p class="me-detail-p">完整快照同时包含正文数据库与设定状态（truth / 人物 / 章纲），恢复后两者时间点一致。旧版「story_latest.db」单库备份也会列出，恢复时会按章节正文重建设定前情。</p>' +
      '<p class="me-note">恢复过程全部在本机完成，不会上传任何数据。</p></div>';
    body.innerHTML = html;
  } catch (e) {
    body.innerHTML = '<div class="me-card me-pad"><p class="me-detail-p">读取备份列表失败：' + esc(e.message || e) + '</p></div>';
  }
}

async function createManualBackupForIndex(gi) {
  const g = (window._backupGroups || [])[Number(gi)];
  if (!g || !g.project) { toast('作品不存在，请刷新列表', 'err'); return; }
  try {
    const r = await api('/api/projects/' + encodeURIComponent(g.project) + '/backups/create', { method: 'POST' });
    toast('备份已创建：' + ((r.point && r.point.label) || '手动备份'), 'ok');
    await loadBackupDetail();
  } catch (e) {
    toast('创建备份失败：' + (e.message || e), 'err');
  }
}

async function restoreBackupPointByIndex(idx) {
  const pts = window._backupPoints || [];
  const pt = pts[Number(idx)];
  if (!pt) { toast('恢复点不存在，请刷新列表', 'err'); return; }
  const title = pt.title || pt.project || '';
  const label = pt.label || pt.id;
  const msg = '确定把《' + title + '》恢复到以下备份吗？\n\n' + label +
    '\n时间：' + _meFmtTime(pt.timestamp) +
    '\n包含：' + (Number(pt.chapters) || 0) + ' 章 · ' + _meFmtNum(pt.words || 0) + ' 字' +
    '\n\n⚠️ 当前正文和设定会被这份快照覆盖。恢复前会自动保存一份「恢复前自动备份」，恢复错了还能退回来。';
  const ok = await myConfirm(msg, '恢复备份');
  if (!ok) return;
  try {
    const r = await api('/api/projects/' + encodeURIComponent(pt.project || '') + '/backups/restore', {
      method: 'POST', body: JSON.stringify({ point_id: pt.id, confirm: true })
    });
    toast('已恢复：' + ((r.restored && r.restored.label) || label) + '（' + (r.chapters || 0) + ' 章），重新进入作品即可看到', 'ok');
    await loadBackupDetail();
    if (typeof loadProjects === 'function') { try { await loadProjects(); } catch (e) {} }
  } catch (e) {
    toast('恢复失败：' + (e.message || e), 'err');
  }
}

async function openMeDetail(key) {
  const meta = {
    faq: ['常见问题', '关于生成、密钥、导出和数据'],
    tutorial: ['使用教程', '从配置模型到导出的五步流程'],
    contact: ['联系作者', 'GitHub Issues 与反馈方式'],
    diagnose: ['故障诊断', '检查后端状态并复制诊断信息'],
    backup: ['备份与恢复', '自动备份位置、时间与恢复说明'],
    about: ['关于文创', '版本信息与项目简介'],
    privacy: ['隐私政策与用户协议', '本地数据与接口调用说明'],
    license: ['开源许可', '使用的开源组件说明']
  }[key] || ['详情', ''];
  showPage('me-detail');
  _meText('meDetailTitle', meta[0]);
  _meText('meDetailSub', meta[1]);
  const topTitle = document.getElementById('pageTitle');
  if (topTitle) topTitle.textContent = meta[0];
  const body = document.getElementById('meDetailBody');
  if (!body) return;
  body.innerHTML = '<div class="me-card me-pad"><p class="me-detail-p">加载中…</p></div>';

  if (key === 'faq') {
    const items = [
      ['生成一直没有开始或卡住？', '先去「我的 → AI 模型与密钥」确认至少一条线路的地址、模型名、密钥都填好，并点「试一下这条线」。生成中可到「写作控制台」看进度和实时日志；同一时间只允许一本书生成，另一本文会提示已有任务在跑。'],
      ['密钥保存了还提示没配齐？', '检查这一条线的 API 地址、模型名、API 密钥三项是否都填全并保存；每条线下面的「试一下这条线」会先自动保存当前这一条。模型分工里被分到未配置线路的岗位也可能报错。'],
      ['生成到一半断了怎么办？', '写手完成但还没提交的工作稿会保存在该作品的 story/drafts 目录，同任务单下继续生成会复用；落库闸门拒收的草稿会另存为「第N章_拒收_时间」，可在写作控制台点「查看拒收草稿」。注意：在「存储与缓存」清理草稿缓存会删除这些文件。'],
      ['对某一章不满意怎么改？', '在书架打开那一章，用「⋯ → 编辑本章」手动改，或用「让 AI 改这一章」下修改要求。重写旧章节时会更新该章的派生设定记录，并检查后面几章是否出现前后矛盾。'],
      ['导出的小说在哪里？', '进入「我的 → 导出小说」，可选整本或单章导出 TXT / EPUB / PDF；阅读页右上角「⋯」也能导出当前章或整本。'],
      ['我的数据和密钥会上传吗？', '作品正文、设定、备份和 API 密钥保存在本机。只有生成、改写、拆大纲等调用模型时，请求才会直接发往你填写的 API 地址；App 没有自建云端同步。'],
      ['自动备份放在哪里？', '每本作品目录下都有「备份」文件夹，保存 story_latest.db 与每 10 章的阶段性快照。可在「我的 → 备份与恢复」查看每本书的备份时间和大小。'],
      ['清理缓存会删掉小说吗？', '不会。清理只删除拒收草稿和未提交工作稿，已落库的章节正文、设定、人物、伏笔、感情线和备份都不动。']
    ];
    body.innerHTML = '<div class="me-card me-pad">' + items.map((it, i) =>
      '<div class="me-detail-item"' + (i ? '' : ' style="padding-top:0"') + '><div class="me-row-title">' + esc(it[0]) + '</div><p class="me-detail-p">' + esc(it[1]) + '</p></div>'
    ).join('') + '</div>';
    return;
  }

  if (key === 'tutorial') {
    const steps = [
      ['1. 配置模型', '进入「我的 → AI 模型与密钥」，填入任意一条 OpenAI 兼容线路的地址、模型名和密钥并保存；需要换岗位模型时在「模型分工」里调整。'],
      ['2. 新建作品与设定', '在「写作」新建作品，进入项目设定页填写题材、世界观、人物、感情线和大纲等资料，保存后生成时才会使用。'],
      ['3. 生成章节', '打开「写作控制台」，设置章节范围后开始生成；过程中可以看当前进度、实时日志，以及被拒收草稿的提示。'],
      ['4. 阅读与修改', '在「书架」打开章节阅读，点右上角 Aa 调主题、字号和行距；点「⋯」可编辑本章、导出，或用「让 AI 改这一章」下修改要求。'],
      ['5. 导出与备份', '在「我的 → 导出小说」导出 TXT / EPUB / PDF；自动备份在每本作品的「备份」文件夹，可在「我的 → 备份与恢复」查看。']
    ];
    body.innerHTML = '<div class="me-card me-pad">' + steps.map((it, i) =>
      '<div class="me-detail-item"' + (i ? '' : ' style="padding-top:0"') + '><div class="me-row-title">' + esc(it[0]) + '</div><p class="me-detail-p">' + esc(it[1]) + '</p></div>'
    ).join('') + '</div>';
    return;
  }

  if (key === 'contact') {
    body.innerHTML =
      '<div class="me-card me-pad">' +
      '<div class="me-detail-h">GitHub Issues</div>' +
      '<p class="me-detail-p">遇到问题或有建议，可以在项目仓库提交 Issue：</p>' +
      '<p class="me-detail-p"><span class="me-link">' + esc(ME_REPO_ISSUES) + '</span></p>' +
      '<div class="me-actions"><button type="button" class="btn btn-primary" onclick="meCopyText(\'' + ME_REPO_ISSUES + '\')">复制仓库地址</button>' +
      '<button type="button" class="btn btn-ghost" onclick="showPage(\'me-feedback\')">写意见反馈</button></div>' +
      '<p class="me-note">App 内没有绑定邮箱或在线客服，作者回复以 GitHub Issue 为准。提交前可以先到「帮助与支持 → 故障诊断」复制诊断信息，附在 Issue 里更容易定位。</p>' +
      '</div>';
    return;
  }

  if (key === 'diagnose') {
    body.innerHTML = '<div id="meDiagBox"></div><div class="me-actions">' +
      '<button type="button" class="btn btn-primary" onclick="refreshMeDiagnose()">重新检查</button>' +
      '<button type="button" class="btn btn-ghost" onclick="meCopyDiagnose()">复制诊断信息</button></div>';
    refreshMeDiagnose();
    return;
  }

  if (key === 'backup') {
    await loadBackupDetail();
    return;
  }

  if (key === 'about') {
    let d = null;
    try { d = await api('/api/me/overview'); window._meOverview = d; } catch (e) {}
    const ver = (d && d.version) || '';
    body.innerHTML =
      '<div class="me-card me-pad">' +
      '<div class="me-detail-h">Pomelo文创</div>' +
      '<p class="me-detail-p">面向长篇小说的本地创作工作台：管理设定、人物、伏笔与感情线，调用你配置的 AI 模型生成大纲和章节，并在书架里阅读、修改与导出。</p>' +
      '<div class="me-kv"><span>当前版本</span><b>' + (ver ? 'v' + esc(ver) : '未知') + '</b></div>' +
      '<div class="me-kv"><span>运行平台</span><b>' + esc((d && d.platform) || '本机') + '</b></div>' +
      '<div class="me-kv"><span>数据位置</span><b>仅保存在本机</b></div>' +
      '</div>' +
      '<div class="me-card me-pad" style="margin-top:12px">' +
      '<div class="me-detail-h">版本更新</div>' +
      '<p class="me-detail-p">这是离线安装版，不连接更新服务器；升级请通过你获取安装包的渠道安装新版本。升级前建议保留本机作品目录的备份。</p>' +
      '<div class="me-actions"><button type="button" class="btn btn-ghost" onclick="meCopyText(\'' + ME_REPO_ISSUES + '\')">复制项目地址</button></div>' +
      '</div>';
    return;
  }

  if (key === 'privacy') {
    body.innerHTML =
      '<div class="me-card me-pad">' +
      '<div class="me-detail-h">隐私说明</div>' +
      '<ul class="me-detail-list">' +
      '<li><b>本地保存：</b>作品正文、设定、人物关系、伏笔、备份、界面偏好和 API 密钥均保存在本机应用目录或本机存储中。</li>' +
      '<li><b>接口调用：</b>只有在你触发生成、改写、拆大纲等操作时，App 才会把必要内容发送到你配置的 API 地址，由对应的模型服务商处理。</li>' +
      '<li><b>不内置统计：</b>App 不包含广告、埋点统计或云同步；「意见反馈」只在点击保存时写入本机文件，并复制到剪贴板，不会自动上传。</li>' +
      '<li><b>缓存清理：</b>「清理草稿缓存」只删除拒收草稿和未提交工作稿，不会删除已落库章节正文、设定和备份。</li>' +
      '</ul></div>' +
      '<div class="me-card me-pad" style="margin-top:12px">' +
      '<div class="me-detail-h">用户协议要点</div>' +
      '<p class="me-detail-p">使用本应用即表示你同意：自行妥善保管 API 密钥并承担接口费用；生成内容仅作为创作辅助，你需要自行审核其真实性、合法性与版权风险；请遵守所在地法律法规以及模型服务商的使用条款，不要用本应用生成或传播违法内容。</p>' +
      '</div>';
    return;
  }

  if (key === 'license') {
    body.innerHTML =
      '<div class="me-card me-pad">' +
      '<div class="me-detail-h">开源组件</div>' +
      '<p class="me-detail-p">本应用使用 Python、SQLite、FastAPI、Uvicorn、Pydantic 等开源软件构建，Android 端使用系统 WebView 渲染界面；各组件版权归其原作者所有，并遵循各自的开源许可协议。</p>' +
      '<p class="me-note">如需查看具体版本的许可文本，请以对应开源项目的官方仓库为准。</p>' +
      '</div>';
    return;
  }
}

async function refreshMeDiagnose() {
  const box = document.getElementById('meDiagBox');
  if (!box) return;
  box.innerHTML = '<div class="me-card me-pad"><p class="me-detail-p">正在检查…</p></div>';
  let h = null, v = null, o = null;
  try { const r = await fetch('/api/health'); if (r.ok) h = await r.json(); } catch (e) {}
  try { const r = await fetch('/api/version'); if (r.ok) v = await r.json(); } catch (e) {}
  try { o = await api('/api/me/overview'); } catch (e) {}
  const lines = [
    '后端状态：' + (h && h.status === 'ok' ? '正常' : '异常 / 未响应'),
    '应用版本：v' + ((v && v.version) || (o && o.version) || '未知'),
    '运行平台：' + ((v && v.platform) || (o && o.platform) || '未知'),
    '作品统计：' + (o ? (o.projects || 0) + ' 部 / ' + (o.chapters || 0) + ' 章' : '未知'),
    '本地存储：' + (o ? _meFmtBytes(o.storage_bytes) : '未知'),
    '草稿缓存：' + (o ? ((o.cache_files || 0) + ' 个文件 / ' + _meFmtBytes(o.cache_bytes)) : '未知'),
    '正在生成：' + (h && Array.isArray(h.running) && h.running.length ? h.running.join('、') : '无'),
    '检查时间：' + new Date().toLocaleString('zh-CN')
  ];
  box.dataset.raw = lines.join('\n');
  box.innerHTML = '<div class="me-card me-pad">' + lines.map((line, i) => {
    const idx = line.indexOf('：');
    const k = idx > 0 ? line.slice(0, idx) : '';
    const val = idx > 0 ? line.slice(idx + 1) : line;
    return '<div class="me-kv"' + (i ? '' : ' style="padding-top:0"') + '><span>' + esc(k) + '</span><b style="word-break:break-all">' + esc(val) + '</b></div>';
  }).join('') + '</div>' +
    '<p class="me-note">如果状态异常，可以到「创作工具与引擎」里看实时日志或重启后端；仍无法解决时复制上面的诊断信息，附到反馈里。</p>';
}

async function meCopyDiagnose() {
  const box = document.getElementById('meDiagBox');
  if (!box || !box.dataset.raw) { toast('先点「重新检查」生成诊断信息', 'warn'); return; }
  const ok = await _meCopy(box.dataset.raw);
  toast(ok ? '诊断信息已复制' : '复制失败，请长按手动复制', ok ? 'ok' : 'warn');
}
