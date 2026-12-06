(() => {
  'use strict';

  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  // 阶段 9：后端 deadline 是带时区的 ISO，<input type="datetime-local"> 只认本地
  // 时区的 YYYY-MM-DDTHH:mm。绝不能用 toISOString().slice(0,16)——那是 UTC，会差 8 小时。
  const toLocalInput = (iso) => {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    const p = (n) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())}T${p(date.getHours())}:${p(date.getMinutes())}`;
  };

  const todoTiming = (todo) => {
    if (todo.deadline) return `截止 · ${new Date(todo.deadline).toLocaleString('zh-CN')}`;
    if (todo.time_hint) return `时间安排 · ${todo.time_hint}`;
    if (todo.source === 'notice') {
      // 旧版把提取到的日期写在标题里。仅展示已有文字，不把它当作提醒的截止值。
      const date = [...todo.title.matchAll(/\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])/g)].at(-1);
      if (date) {
        const afterDate = todo.title.slice(date.index + date[0].length);
        const suffix = afterDate.match(/^[）)]?\s*((?:凌晨|早上|上午|中午|下午|傍晚|晚上)?(?:[零一二两三四五六七八九十\d]{1,3}[点时](?:半|\d{1,2}分)?|\d{1,2}:\d{2})(?:之前|以前|前(?!台))?|之前|以前|前(?!台))/)?.[1];
        return `时间安排 · ${[date[0], suffix].filter(Boolean).join(' ')}`;
      }
    }
    return '无截止时间';
  };

  const calendarWords = /\d{4}-\d{2}-\d{2}|(?:\d{4}年)?\d{1,2}月\d{1,2}[日号]|(?:本|这|下|上)?(?:周|星期)[一二三四五六日天]|今天|明天|后天/.source;
  const clockWords = /(?:凌晨|早上|上午|中午|下午|傍晚|晚上)?\s*(?:\d{1,2}:\d{2}|[零一二两三四五六七八九十\d]{1,3}[点时](?:半|\d{1,2}分)?)/.source;
  const timePhrase = `(?:${calendarWords})(?:\\s*[（(]\\d{4}-\\d{2}-\\d{2}[）)])?(?:\\s*${clockWords})?|${clockWords}`;
  const timing = `(?:在|于|截至|截止到)?\\s*(?:${timePhrase})(?:\\s*(?:之前|以前|前(?!台)))?`;
  const startsWithTiming = new RegExp(`^${timing}[，,：:\\s]*`);
  const relativeOrClock = new RegExp(timePhrase);

  const noticeActionTitle = (text, hasTiming) => {
    const notes = [];
    let action = text.replace(/[（(]((?:[^（）()]|[（(][^（）()]*[）)])*)[）)]/g, (_, note) => {
      const detail = (hasTiming ? note.replace(startsWithTiming, '') : note).replace(/[（）()]/g, '').trim();
      if (detail) notes.push(detail);
      return '';
    });
    if (hasTiming) {
      action = action.replace(startsWithTiming, '').replace(new RegExp(`([，,并])${timing}`, 'g'), '$1');
      const handoff = action.match(/[，,]供[^，,。；]+(?:取走|领取)$/);
      if (handoff && relativeOrClock.test(handoff[0])) action = action.slice(0, handoff.index);
    }
    action = action.trim().replace(/^[，,]+|[，,]+$/g, '');
    const needed = [...new Set(notes)].filter((note) => {
      if (action.includes(note)) return false;
      const placement = note.match(/^(留在|放在|送到)(.+)$/);
      if (!placement) return true;
      const [, verb, place] = placement;
      return !action.split(/[，,。；]/).some((part) => part.includes(verb) && part.endsWith(place));
    });
    return [action, ...needed].filter(Boolean).join('，') || text;
  };
  // 会话 5：动作调度的常量从 actions.js 取（单一事实源，不在两处各写一份优先级）
  const { ActionDirector, PRIORITY } = window;
  const intents = window.DeskpetIntents || { detectOpenIntent: () => null, detectTaskIntent: () => null };
  const growthReasonLabels = {
    chat: '有效聊天', todo_on_time: '完成待办', todo_late: '逾期补做',
    overdue_24h: '超过截止时间 24 小时', overdue_72h: '超过截止时间 72 小时',
    pending_7d: '无截止待办挂起 7 天'
  };
  const interactionText = { welcome: '回来啦！', sit: '我陪你坐会儿。', list_clear: '清单清空啦！', bedtime: '晚安，点我就能叫醒我。' };
  const stageLabels = { new: '初识', familiar: '熟悉', close: '老友' };
  const actionOrder = ['anniversary', 'list_clear', 'welcome'];
  function scoreText(score) {
    const value = Number(score);
    const rounded = value.toFixed(2);
    return value < 100 && rounded === '100.00' ? '99.99' : rounded;
  }

  class Api {
    constructor() {
      // 桌面壳每次拉起后端都换动态端口，localStorage 跟着换分区；
      // 身份统一由主进程随 URL 下发，localStorage 只做兜底。
      const key = 'deskpet_uid';
      const fromShell = new URLSearchParams(location.search).get('uid');
      this.uid = fromShell && /^[0-9a-f-]{36}$/i.test(fromShell)
        ? fromShell
        : localStorage.getItem(key);
      if (!this.uid) this.uid = crypto.randomUUID();
      localStorage.setItem(key, this.uid);
    }

    async request(path, options = {}) {
      const response = await fetch(`/api${path}`, {
        ...options,
        headers: { 'X-User-Id': this.uid, 'Content-Type': 'application/json', ...(options.headers || {}) }
      });
      let data = {};
      try { data = await response.json(); } catch {}
      if (!response.ok) throw new Error(data.detail || `本地请求失败（${response.status}）`);
      return data;
    }

    get(path) { return this.request(path); }
    post(path, body = {}) { return this.request(path, { method: 'POST', body: JSON.stringify(body) }); }
    patch(path, body) { return this.request(path, { method: 'PATCH', body: JSON.stringify(body) }); }
    delete(path) { return this.request(path, { method: 'DELETE' }); }

    async parseNoticeDocument(file, mode, onProgress) {
      const query = new URLSearchParams({ filename: file.name, mode });
      const response = await fetch(`/api/notice/document?${query}`, {
        method: 'POST',
        headers: { 'X-User-Id': this.uid, 'Content-Type': 'application/octet-stream' },
        body: file
      });
      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new Error(typeof data.detail === 'string' ? data.detail : `上传失败（${response.status}）`);
      }

      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let pending = '';
      try {
        for (;;) {
          const { done, value } = await reader.read();
          const lines = `${pending}${done ? '\n' : value}`.split('\n');
          pending = lines.pop();
          for (const line of lines) {
            if (!line.trim()) continue;
            const event = JSON.parse(line);
            if (event.type === 'progress') onProgress(event);
            if (event.type === 'error') throw new Error(event.message);
            if (event.type === 'result') return event;
          }
          if (done) break;
        }
      } finally {
        await reader.cancel().catch(() => {});
      }
      throw new Error('文档处理连接已结束，请重试。');
    }
  }

  class UiStateMachine {
    constructor() { this.state = 'collapsed'; }

    transition(next) {
      const allowed = this.state === 'collapsed'
        ? ['open']
        : ['collapsed', 'open', 'notice', 'todos', 'settings', 'about', 'checklist', 'interaction'];
      if (!allowed.includes(next)) return false;
      this.state = next;
      return true;
    }
  }

  class DeskpetApp {
    constructor() {
      this.api = new Api();
      this.shell = window.deskpetShell || null;
      this.machine = new UiStateMachine();
      this.pet = new PetController($('#petCanvas'), this.shell, () => this.activatePet());
      // 任务小画面必须先就位：ActionDirector 构造时就会同步回调 onChange，
      // 那一下会读 this.taskScene（顺序反了 = 开局就抛 undefined）。
      this.taskScene = new TaskScene($('#taskScene'));
      this.taskTimer = null;
      this.growth = null;
      this.growthTimer = null;
      this.panelWasHidden = false;
      this.handledGrowthEvents = new Set();
      this.claimingGrowthEvent = false;
      // 会话 5：动作调度层。所有动作切换都走 this.director.play()，
      // 不再各处散调 this.pet.switchTo()（散调就会互相抢帧、动作来回闪）。
      this.director = new ActionDirector({
        pet: this.pet,
        scene: $('#petScene'),
        onChange: (key, _action, interaction) => this.onActionChange(key, interaction)
      });
      this.todoCount = 0;
      this.todos = [];
      this.checklist = [];
      this.checklistConfirmation = null;
      this.deadlineHint = null;
      this.noticeFile = null;
      this.noticeBusy = false;
      this.keyConfigured = false;
      this.keyPromptDismissed = false;
      this.toastTimer = null;
      this.bubbleTimer = null;
      this.pointer = null;
      this.todosLoaded = false;
      // 阶段 9：待办行下方的问答区，同一时刻只允许一个展开
      this.qaOpen = null;
      // ---- 会话 3：hover 展开的聊天框 ----
      this.chatSession = crypto.randomUUID ? crypto.randomUUID() : `chat-${Date.now()}`;
      this.chatTurns = [];       // 最近 ≤6 轮，回传做 history 播种（后端有记录时以后端为准）
      this.chatBusy = false;     // 请求在飞：锁住展开态，别让框在等回复时收起来
      this.chatRetry = null;
      this.chatPinned = false;   // 输入框有焦点/有内容：同样锁住
      // ---- 会话 4：完整 Agent 第四态（默认关闭） ----
      this.agentMode = false;    // 只有显式打开才走 /agent/chat
      this.agentModeUpdating = false;
      this.approvalBusy = false; // 审批窗在飞：防重复弹
    }

    async init() {
      if (document.body.classList.contains('desktop') === false && new URLSearchParams(location.search).has('desktop')) {
        document.body.classList.add('desktop');
      }
      this.bindEvents();
      if (this.shell) {
        this.shell.identify(this.api.uid);
        // 兼容两种形态：旧的 'open' 字符串，以及会话 5 的结构化命令对象
        this.shell.onCommand((command) => this.onShellCommand(command));
        this.shell.onSettings((settings) => this.applyDesktopSettings(settings));
        this.shell.getSettings().then((settings) => this.applyDesktopSettings(settings)).catch(() => {});
      }
      // 动作 ttl 的到期判定挂在渲染循环上（不另起定时器，也不跟 pet.js 的 rAF 打架）
      const pump = (now) => { this.director.tick(now); requestAnimationFrame(pump); };
      requestAnimationFrame(pump);
      const jobs = [
        this.pet.load().then(() => this.playPendingGrowthAction()).catch((error) => this.setBubble(error.message)),
        this.syncGrowth().catch(() => this.setBubble('本地成长数据暂时读不到，点我仍可打开清单。')),
        this.loadTodos().catch(() => {
          const count = $('#bubbleCount');
          if (count) count.textContent = '待办暂时没读到';
        }),
        this.loadKeyStatus().catch(() => {}),
        this.loadModelSwitch().catch(() => {}),
        this.syncAgentMode().catch(() => {})
      ];
      await Promise.allSettled(jobs);
      this.updateBubbleSummary();
    }

    // ---- 会话 5：主进程 → 渲染层的命令（结构化对象，旧字符串仍兼容） ----
    onShellCommand(command) {
      if (!command) return;
      if (command === 'open') { this.openPanel(); return; }
      if (typeof command !== 'object') return;
      if (command.type === 'lift') { this.handleLift(command); return; }
      if (command.type === 'pet-activate') { this.activatePet({ openOnly: true }); return; }
      if (command.type === 'interaction') { this.showView('interaction'); return; }
      if (command.type === 'growth-refresh') { this.syncGrowth().catch(() => {}); return; }
      if (command.type === 'open') this.openPanel();
    }

    // 往上拖（主进程 native-click.js 判位移 ≥6px 且 dy<0 才发）：
    // 抬起 → lifted，松手 → land 再回 idle。
    handleLift({ phase, dy } = {}) {
      const moved = Number(dy) || 0;
      if (phase === 'begin' || phase === 'move') {
        if (moved <= -6 || phase === 'move') {
          this.director.play('lifted', { source: 'drag' });
        }
        return;
      }
      if (phase === 'end') {
        // 只有当动作确实还挂在拖拽来源上才落一次地，避免松手后多播一次
        if (this.director.active && this.director.active.source === 'drag') {
          // 同源接管：land 直接顶掉自己占着的 lifted（跨来源的低优先级只能排队）
          this.director.play('land', { ttl: 780, source: 'drag' });
        }
      }
    }

    // 动作切换的副作用：思考态挂任务小画面，其余收起来
    onActionChange(key, interaction) {
      if (!this.taskScene) return;      // 构造期回调兜底（director 先于部分字段就位）
      this.renderInteraction(key, interaction);
      if (this.taskScene.visible && ['lifted', 'land', 'idle'].includes(key)) this.hideTaskScene();
      queueMicrotask(() => this.playPendingGrowthAction());
    }

    showTaskScene(kind, label) {
      this.taskScene.show(kind, label);
      clearTimeout(this.taskTimer);
      // 演出跑完自动收起（不留在桌面上挡视线）
      this.taskTimer = setTimeout(() => this.hideTaskScene(), 5200);
    }

    hideTaskScene() {
      clearTimeout(this.taskTimer);
      this.taskTimer = null;
      this.taskScene.hide();
    }

    bindEvents() {
      $('#closePanel').addEventListener('click', () => this.closePanel());
      $('#openInteractions').addEventListener('click', () => this.showView('interaction'));
      $('#growthActions').addEventListener('click', (event) => {
        const button = event.target.closest('[data-growth-action]');
        if (!button || button.disabled) return;
        if (button.dataset.growthAction === 'companion') this.showView('todos');
        else this.playGrowthAction(button.dataset.growthAction, { replace: true });
      });
      document.addEventListener('visibilitychange', () => {
        if (document.hidden) this.panelWasHidden = this.machine.state !== 'collapsed';
        else this.syncGrowth().catch(() => {});
      });
      $$('.panel-tabs [data-view]').forEach((button) => button.addEventListener('click', () => this.showView(button.dataset.view)));


      $('#parseNotice').addEventListener('click', () => this.parseNotice());
      $('#clearNotice').addEventListener('click', () => {
        $('#noticeText').value = '';
        this.setNoticeFile(null);
      });
      this.bindNoticeFiles();
      $('#confirmChecklist').addEventListener('click', () => this.confirmChecklist());
      $('#exportDocx').addEventListener('click', () => this.exportDocx());
      $('#addTodo').addEventListener('click', () => this.addTodo());
      $('#voiceParse').addEventListener('click', () => this.parseVoice());
      $('#voiceText').addEventListener('keydown', (event) => {
        if (event.key !== 'Enter') return;
        event.preventDefault();
        this.parseVoice();
      });
      $('#laterKey').addEventListener('click', () => { this.keyPromptDismissed = true; $('#keyPrompt').hidden = true; });
      $('#configureKey').addEventListener('click', () => { this.openPanel(); this.showView('settings'); });
      $('#changeKey').addEventListener('click', () => this.changeKey());
      $('#deleteKey').addEventListener('click', () => this.deleteKey());
      $('#checkKey').addEventListener('click', () => this.checkKey());
      $('#modelSwitch').addEventListener('change', (event) => this.setModelSwitch(event.target.value));
      $('#alwaysOnTop').addEventListener('change', (event) => { if (this.shell) this.shell.setAlwaysOnTop(event.target.checked); });
      $('#muted').addEventListener('change', (event) => { if (this.shell) this.shell.setMuted(event.target.checked); });
      $('#nightTheme').addEventListener('change', (event) => this.setTheme(event.target.checked ? 'night' : 'day'));
      $('#testNotification').addEventListener('click', async () => {
        if (this.shell) await this.shell.testNotification();
        else this.toast('浏览器预览不弹系统通知，桌面壳内可用');
      });
      $('#zoomPet').addEventListener('click', () => $('#petCanvas').classList.toggle('zoomed'));
      $$('[data-external]').forEach((link) => link.addEventListener('click', (event) => {
        if (this.shell) { event.preventDefault(); this.shell.openExternal(link.href); }
      }));
      this.bindBubbleHover();
      this.bindChat();
      this.bindAgentMode();
    }

    activatePet({ openOnly = false } = {}) {
      if (this.director.wakeInteraction()) return;
      if (this.machine.state === 'collapsed' || openOnly) this.openPanel({ react: true });
      else {
        this.closePanel();
        if (!this.director.active.interaction) this.director.play('wave', { source: 'activate' });
      }
    }

    openPanel({ react = false } = {}) {
      if (this.machine.state === 'collapsed') {
        this.showView('notice', { react });
        return;
      }
      this.refreshOpenPanel({ react });
    }

    closePanel() {
      this.machine.transition('collapsed');
      $('#panel').hidden = true;
      if (this.director.active.interaction?.kind === 'welcome') this.director.release('interaction');
    }

    showView(name, { react = false } = {}) {
      const opening = this.machine.state === 'collapsed';
      if (opening) this.machine.transition('open');
      this.machine.transition(name);
      $('#panel').hidden = false;
      $$('.view').forEach((view) => view.classList.toggle('active', view.id === `${name}View`));
      $$('.panel-tabs [data-view]').forEach((button) => button.classList.toggle('active', button.dataset.view === name));
      if (name === 'todos') this.loadTodos().catch(() => {});
      if (name === 'settings') { this.loadKeyStatus().catch(() => {}); this.loadModelSwitch().catch(() => {}); }
      if (opening || this.panelWasHidden) this.refreshOpenPanel({ opening, react });
    }

    async refreshOpenPanel({ opening = false, react = false } = {}) {
      const panelOpen = opening || this.panelWasHidden;
      this.panelWasHidden = false;
      const growth = await this.syncGrowth({ panelOpen }).catch(() => null);
      if (react && this.machine.state !== 'collapsed' && !this.director.active.interaction &&
          !growth?.action_events?.some(({ kind }) => kind === 'welcome')) {
        this.director.play('wave', { source: 'activate' });
      }
    }

    setBubble(text, note = '', degraded = false) {
      $('#bubbleText').textContent = text;
      $('#bubbleNote').textContent = note;
      $('#bubble').classList.toggle('degraded', degraded);
    }

    // ---- 气泡：常驻计数 + hover 展开详情 ----

    pendingTodos() {
      return (this.todos || []).filter((todo) => todo.status !== 'done');
    }

    updateBubbleSummary() {
      if (!this.todosLoaded) return;
      const pending = this.pendingTodos();
      const count = $('#bubbleCount');
      if (count) count.textContent = `您还有 ${pending.length} 件待办事件`;
      const nudge = $('#bubbleNudge');
      if (nudge) nudge.textContent = pending.length ? '' : '先歇一会儿吧';
      this.renderTodoStrip(pending.map((todo) => todo.title));
      this.setBubble(this.reminderLine(pending), this.nearestDeadline(pending));
      // 主动关心：复用「待办刷新」这个既有触发点，纯规则生成的关心话术，
      // 零模型调用（不新起后台 Tick，也不为这句话花 token）。
      const care = $('#chatCare');
      if (care) care.textContent = this.chatCareText();
    }

    // 规则生成的关心话术（只看本地已加载的待办，不调模型）
    chatCareText() {
      const pending = this.pendingTodos();
      const titles = pending.map((todo) => String(todo.title || '').trim()).filter(Boolean);
      if (!titles.length) return '清单是空的，先歇一会儿吧';
      const times = pending
        .map((todo) => (todo.deadline ? new Date(todo.deadline).getTime() : NaN))
        .filter((value) => Number.isFinite(value));
      if (times.length) {
        return `最近一件在 ${new Date(Math.min(...times)).toLocaleString('zh-CN')} 前`;
      }
      if (titles.length === 1) return `还剩「${titles[0]}」这一件`;
      return `还有 ${titles.length} 件没做完，一件件来`;
    }

    reminderLine(pending) {
      const titles = pending.map((todo) => String(todo.title || '').trim()).filter(Boolean);
      if (!titles.length) return '眼下没有待办，想歇一会儿就歇一会儿。';
      if (titles.length === 1) return `接下来要做的：${titles[0]}。我陪你慢慢来。`;
      const head = titles.slice(0, 2).join('、');
      const rest = titles.length > 2 ? `，还有 ${titles.length - 2} 件` : '';
      return `接下来要做的：${head}${rest}。我陪你一件件来。`;
    }

    nearestDeadline(pending) {
      const times = pending
        .map((todo) => (todo.deadline ? new Date(todo.deadline).getTime() : NaN))
        .filter((value) => Number.isFinite(value));
      if (!times.length) return '';
      return `最近的一件在 ${new Date(Math.min(...times)).toLocaleString('zh-CN')} 前`;
    }

    // 四小格直接写待办条目，不再放流程解说
    renderTodoStrip(titles) {
      const list = $('#decisionChain');
      if (!list || typeof list.replaceChildren !== 'function') return;
      const entries = (titles || [])
        .map((title) => String(title || '').trim())
        .filter(Boolean)
        .slice(0, 4);
      list.replaceChildren();
      list.hidden = entries.length === 0;
      entries.forEach((title, index) => {
        const cell = document.createElement('li');
        cell.className = 'decision-cell';
        const order = document.createElement('span');
        order.textContent = String(index + 1);
        const text = document.createElement('p');
        text.textContent = title;
        cell.append(order, text);
        list.append(cell);
      });
    }

    bindBubbleHover() {
      const bubble = $('#bubble');
      if (!bubble) return;
      const expand = () => {
        clearTimeout(this.bubbleTimer);
        this.bubbleTimer = null;
        this.setBubbleExpanded(true);
      };
      const leave = () => {
        clearTimeout(this.bubbleTimer);
        this.bubbleTimer = null;
        this.scheduleBubbleCollapse();
      };
      ['#bubbleChip', '#bubbleDetail'].forEach((selector) => {
        const node = $(selector);
        if (!node || typeof node.addEventListener !== 'function') return;
        node.addEventListener('mouseenter', expand);
        node.addEventListener('mouseleave', leave);
      });
      if (this.shell) {
        this.shell.onCursor((point) => {
          this.pointer = point;
          this.syncBubbleHover();
        });
      }
    }

    setBubbleExpanded(expanded) {
      const bubble = $('#bubble');
      const detail = $('#bubbleDetail');
      if (!bubble || !detail) return;
      const next = expanded ? '1' : '0';
      if (bubble.dataset.expanded === next) return;
      bubble.dataset.expanded = next;
      detail.setAttribute('aria-hidden', expanded ? 'false' : 'true');
      if (expanded) {
        const care = $('#chatCare');
        if (care) care.textContent = this.chatCareText();
      } else {
        // 收起态不抢焦点：把输入框的焦点交出去，免得穿透态下还在收键盘事件
        const input = $('#chatInput');
        if (input && document.activeElement === input) input.blur();
      }
    }

    bubbleHoverTarget(point) {
      const bubble = $('#bubble');
      if (!bubble || typeof bubble.getBoundingClientRect !== 'function') return false;
      if (!point || !Number.isFinite(point.x) || !Number.isFinite(point.y)) return false;
      const rect = bubble.getBoundingClientRect();
      const pad = 10;
      return point.x >= rect.left - pad && point.x <= rect.right + pad
        && point.y >= rect.top - pad && point.y <= rect.bottom + pad;
    }

    scheduleBubbleCollapse() {
      const bubble = $('#bubble');
      if (!bubble || bubble.dataset.expanded !== '1' || this.bubbleTimer) return;
      // 打字时锁住展开态：输入框有焦点/有内容，或者回复还在路上，都不收
      if (this.chatPinned || this.chatBusy) return;
      this.bubbleTimer = setTimeout(() => {
        this.bubbleTimer = null;
        if (this.chatPinned || this.chatBusy) return;
        if (this.bubbleHoverTarget(this.pointer)) return;
        this.setBubbleExpanded(false);
      }, 180);
    }

    // 鼠标每 50ms 会被主进程回传一次坐标：hover 在穿透态下也能据此收敛，避免卡住或抖动
    syncBubbleHover() {
      const bubble = $('#bubble');
      if (!bubble) return;
      if (this.bubbleHoverTarget(this.pointer)) {
        clearTimeout(this.bubbleTimer);
        this.bubbleTimer = null;
        this.setBubbleExpanded(true);
        return;
      }
      this.scheduleBubbleCollapse();
    }

    // ---- hover 展开的小聊天框（会话 3） ----

    bindChat() {
      const input = $('#chatInput');
      const send = $('#chatSend');
      if (!input || !send) return;
      input.addEventListener('input', () => this.updateChatSend());
      input.addEventListener('focus', () => this.setChatPinned(true));
      input.addEventListener('blur', () => {
        // 正在等回复、或者框里还有字，都不许自动收起（打到一半框没了最烦）
        this.setChatPinned(this.chatBusy || Boolean(input.value.trim()));
      });
      input.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
          event.preventDefault();
          this.sendChat();
        }
      });
      send.addEventListener('click', () => this.sendChat());
      this.updateChatSend();
    }

    setChatPinned(pinned) {
      this.chatPinned = Boolean(pinned);
      if (this.chatPinned) {
        clearTimeout(this.bubbleTimer);
        this.bubbleTimer = null;
        this.setBubbleExpanded(true);
        return;
      }
      this.scheduleBubbleCollapse();
    }

    updateChatSend() {
      const input = $('#chatInput');
      const send = $('#chatSend');
      if (!input || !send) return;
      send.disabled = this.chatBusy || !input.value.trim();
    }

    appendChat(kind, text) {
      const log = $('#chatLog');
      if (!log) return null;
      const item = document.createElement('li');
      item.className = `chat-msg ${kind}`;
      const body = document.createElement('p');
      // 模型输出一律 textContent：CSP 禁 inline script，也绝不 innerHTML 拼回复
      body.textContent = String(text || '');
      item.append(body);
      log.append(item);
      log.scrollTop = log.scrollHeight;
      return item;
    }

    // 等回复时只在气泡里放三个点，不写任何来源/降级说明小字
    showChatTyping() {
      const log = $('#chatLog');
      if (!log) return null;
      const item = document.createElement('li');
      item.className = 'chat-msg pet chat-typing';
      for (let i = 0; i < 3; i += 1) item.append(document.createElement('i'));
      log.append(item);
      log.scrollTop = log.scrollHeight;
      return item;
    }

    clearChatTyping(item) {
      if (item && item.parentNode) item.parentNode.removeChild(item);
    }

    chatMoodAnimation(mood) {
      // mood 只影响表情/语气，不改任何文字内容；未知值回 idle。
      // 返回值是 actions.js 里的动作键（anim 映射仍只有这一份，不再另写一套）。
      const table = {
        cheer: 'celebrate',
        proud: 'celebrate',
        playful: 'shy',
        encourage: 'wave',
        concerned: 'sit',
        calm: 'idle'
      };
      return table[mood] || 'idle';
    }

    // ---- 会话 5：思考态 + 本地意图（都不烧模型） ----
    beginThinking(source) {
      // ttl 是兜底：请求挂死也必须能自己回落，不许永远卡在思考态
      this.director.play('thinking', { ttl: 15000, source });
    }

    endThinking(source) {
      this.director.release(source);
    }

    // 「打开网址」「玩一局/写文档」在本地就判掉：不等后端、不花 token。
    async handleLocalIntent(text) {
      const open = intents.detectOpenIntent(text);
      if (open) {
        this.appendChat('user', text);
        if (open.allowed) {
          this.director.play('wave', { ttl: 1800, source: 'open-url' });
          if (this.shell) this.shell.openExternal(open.url);
          this.appendChat('pet', `好，我这就替你打开 ${open.url}。`);
        } else {
          this.director.play('shy', { ttl: 2000, source: 'open-url' });
          this.appendChat('pet',
            '这个链接我没敢开：只认 https 且在我白名单里的站点，'
            + 'http、内网地址、脚本链接一律不碰。');
        }
        return true;
      }
      const task = intents.detectTaskIntent(text);
      if (task) {
        this.appendChat('user', text);
        this.runTaskPerformance(task);
        return true;
      }
      return false;
    }

    // 拟人任务演出：thinking → work → celebrate，旁边一块纯 DOM 小画面。
    // 注意：这里**不启动任何浏览器、不控制真实网页**，小画面只是缩略示意。
    async runTaskPerformance(task) {
      this.showTaskScene(task.kind, task.label);
      this.director.play('thinking', { ttl: 2000, source: 'task' });
      await wait(1000);
      this.director.play('work', { ttl: 2600, source: 'task' });
      await wait(1700);
      this.director.play('celebrate', { ttl: 2000, source: 'task' });
      this.appendChat('pet', task.kind === 'play'
        ? '一局走完了，我一直在旁边看着（纯规则局，不开浏览器）。'
        : '文档骨架搭好了，等你点确认，我按清单生成 docx。');
      await wait(1900);
      this.director.release('task');
    }

    async sendChat() {
      const input = $('#chatInput');
      if (!input) return;
      const text = input.value.trim();
      if (!text || this.chatBusy) return;
      // 会话 4：Agent 模式打开 → 走完整 Agent（全工具、需审批、可联网）
      if (this.agentMode) {
        await this.sendAgentChat(text);
        return;
      }
      // 会话 5：本地意图优先（打开网址 / 玩一局 / 写文档）
      if (await this.handleLocalIntent(text)) { input.value = ''; return; }
      input.value = '';
      this.chatBusy = true;
      this.setChatPinned(true);
      this.updateChatSend();
      const turn = this.beginChatTurn(text, 'chat');
      const typing = this.showChatTyping();
      // 请求一发出立刻进思考态：不等后端（关态走规则回复同样有思考态）
      this.beginThinking('chat');
      try {
        const result = await this.api.post('/chat', {
          message: text,
          session_id: this.chatSession,
          request_id: turn.id,
          history: this.chatTurns.slice(-12)
        });
        this.clearChatTyping(typing);
        const reply = (result.data && result.data.reply) || '……';
        this.appendChat('pet', reply);
        this.chatTurns.push({ role: 'assistant', content: reply });
        this.chatTurns = this.chatTurns.slice(-12);
        this.endThinking('chat');
        this.renderGrowth(result.growth);
        if (result.data && result.data.mood) {
          this.director.play(this.chatMoodAnimation(result.data.mood),
            { priority: PRIORITY.MOOD, ttl: 2200, source: 'chat-mood' });
        }
      } catch (error) {
        this.clearChatTyping(typing);
        this.endThinking('chat');
        this.retryChatTurn(input, turn, error);
      } finally {
        this.clearChatTyping(typing);
        this.endThinking('chat');   // 失败 / 超时也一定退出思考态，不许卡死
        this.chatBusy = false;
        // 把焦点还给输入框：连续聊天时框不该因为一次发送就收起
        try { input.focus(); } catch {}
        this.setChatPinned(true);
        this.updateChatSend();
      }
    }

    beginChatTurn(text, mode) {
      const retry = this.chatRetry;
      this.chatRetry = null;
      if (retry?.text === text && retry.mode === mode) return retry;
      this.appendChat('user', text);
      this.chatTurns = this.chatTurns.slice(-11);
      this.chatTurns.push({ role: 'user', content: text });
      return { id: crypto.randomUUID(), text, mode };
    }

    retryChatTurn(input, turn, error) {
      this.chatRetry = turn;
      if (!input.value) input.value = turn.text;
      this.appendChat('pet', `本地服务暂时没回应：${error.message}`);
    }

    // ---- 会话 4：完整 Agent 第四态 ----
    // 来源标注四态如实：模型回 / 规则兜底 / 降级 / 来自网络，绝不混写。
    bindAgentMode() {
      $$('#agentMode, #noticeAgentMode').forEach((toggle) => {
        toggle.addEventListener('change', async () => {
          const next = toggle.checked;
          this.renderAgentMode(true);
          try {
            await this.api.post('/agent/mode', { enabled: next });
            this.agentMode = next;
            this.toast(next ? 'Agent 模式已打开' : 'Agent 模式已关闭');
          } catch (error) {
            this.toast(`切换失败：${error.message}`);
          } finally {
            this.renderAgentMode();
          }
        });
      });
    }

    renderAgentMode(updating = false) {
      this.agentModeUpdating = updating;
      $('#parseNotice').disabled = this.noticeBusy || updating;
      $$('#agentMode, #noticeAgentMode').forEach((toggle) => {
        toggle.checked = this.agentMode;
        toggle.disabled = updating;
        toggle.closest('.agent-toggle').classList.toggle('on', this.agentMode);
      });
    }

    async syncAgentMode() {
      this.renderAgentMode(true);
      try {
        const status = await this.api.get('/agent/status');
        this.agentMode = Boolean(status.agent_mode);
      } finally {
        this.renderAgentMode();
      }
    }

    // 审批循环：pending_approval → 弹窗（无壳环境自动按拒绝处理）→ 提交决定
    // → 可能又是 pending（模型接着要批准别的）→ 最多 3 轮防绕圈。
    async resolveApprovals(first) {
      let current = first;
      for (let round = 0; round < 3 && current
             && current.status === 'pending_approval'; round += 1) {
        const requests = current.action_requests || [];
        const names = requests.map((r) => r.name).join('、');
        this.appendChat('pet',
          `我想${requests.length > 1 ? '分别' : ''}执行：${names}。参数在弹窗里贴出来了，`
          + '60 秒不回应我按拒绝处理，等你决定。');
        let decisions = null;
        if (this.shell && !this.approvalBusy) {
          this.approvalBusy = true;
          try {
            decisions = await this.shell.requestApproval({
              approval_id: current.approval_id,
              action_requests: requests
            });
          } finally {
            this.approvalBusy = false;
          }
        } else if (!this.shell) {
          this.appendChat('pet',
            '审批弹窗只在桌面壳内可用；这里我按「拒绝」处理，操作不会执行。');
        }
        if (!decisions) decisions = requests.map(() => ({ type: 'reject' }));
        current = await this.api.post('/agent/approve', {
          approval_id: current.approval_id,
          decisions
        });
      }
      return current;
    }

    async sendAgentChat(text) {
      const input = $('#chatInput');
      // 会话 5：Agent 链路同样先处理本地意图（打开网址在 Agent 模式下也走同一条白名单）
      if (await this.handleLocalIntent(text)) { input.value = ''; return; }
      input.value = '';
      this.chatBusy = true;
      this.setChatPinned(true);
      this.updateChatSend();
      const turn = this.beginChatTurn(text, 'agent');
      const typing = this.showChatTyping();
      this.beginThinking('agent');
      try {
        let result = await this.api.post('/agent/chat', {
          message: text,
          session_id: this.chatSession,
          request_id: turn.id
        });
        this.clearChatTyping(typing);
        // 审批循环期间继续显示思考态（模型在等你的决定，不是在发呆）
        this.beginThinking('agent');
        result = await this.resolveApprovals(result);
        const reply = result.status === 'ok'
          ? (result.reply || '……')
          : (result.reply || result.degrade_reason || '这次没做成，等下再试。');
        this.appendChat('pet', reply);
        this.chatTurns.push({ role: 'assistant', content: reply });
        this.chatTurns = this.chatTurns.slice(-12);
        this.endThinking('agent');
        this.renderGrowth(result.growth);
        this.director.play(result.status === 'ok' ? 'celebrate' : 'shy',
          { ttl: 2000, source: 'agent-mood' });
      } catch (error) {
        this.clearChatTyping(typing);
        this.retryChatTurn(input, turn, error);
      } finally {
        this.clearChatTyping(typing);
        this.endThinking('agent');
        this.chatBusy = false;
        try { input.focus(); } catch {}
        this.setChatPinned(true);
        this.updateChatSend();
      }
    }

    toast(message) {
      const toast = $('#toast');
      toast.textContent = message;
      toast.classList.add('show');
      clearTimeout(this.toastTimer);
      this.toastTimer = setTimeout(() => toast.classList.remove('show'), 2600);
    }

    async loadGrowth() {
      const result = await this.api.get('/growth');
      this.renderGrowth(result.data);
    }

    async syncGrowth({ panelOpen = false } = {}) {
      try {
        const { data } = await this.api.post('/growth/sync', { panel_open: panelOpen });
        this.renderGrowth(data);
        return data;
      } catch (error) {
        clearTimeout(this.growthTimer);
        this.growthTimer = setTimeout(() => this.syncGrowth().catch(() => {}), 30000);
        throw error;
      }
    }

    renderGrowth(snapshot) {
      if (!snapshot) return;
      const older = this.growth && (snapshot.revision < this.growth.revision ||
        (snapshot.revision === this.growth.revision && Date.parse(snapshot.as_of) < Date.parse(this.growth.as_of)));
      if (older) return;
      const priorTiers = this.growth?.unlocked_tiers;
      this.growth = snapshot;
      const growth = this.growth;
      const text = `认识你的第 ${growth.days_known} 天`;
      $('#daysBadge').textContent = text;
      $('#panelDays').textContent = text;
      $('#stageText').textContent = stageLabels[growth.stage] || '';
      $('#growthScore').textContent = `亲密度 ${scoreText(growth.intimacy)}`;
      $('#growthNext').textContent = growth.next_tier == null ? '' :
        `距 ${growth.next_tier} 档还差 ${scoreText(Math.max(0.01, growth.points_to_next_tier))}`;
      this.renderGrowthDetails(growth);
      if (priorTiers) {
        if (!priorTiers.includes(95) && growth.unlocked_tiers?.includes(95)) {
          this.toast('已解锁晚安，可以在互动菜单使用。');
        } else if (!priorTiers.includes(85) && growth.unlocked_tiers?.includes(85) &&
                   !growth.action_events?.some(({ kind, also_list_clear }) => kind === 'list_clear' || also_list_clear)) {
          this.toast('已解锁清单清空，可以在互动菜单回放。');
        }
      }
      const delay = Date.parse(growth.next_refresh_at) - Date.parse(growth.as_of);
      if (Number.isFinite(delay)) {
        clearTimeout(this.growthTimer);
        this.growthTimer = setTimeout(() => this.syncGrowth().catch(() => {}), Math.max(250, delay));
      }
      this.playPendingGrowthAction();
    }

    renderGrowthDetails(growth) {
      const today = growth.today;
      const reasons = $('#growthReasons');
      reasons.replaceChildren();
      $('#growthToday').textContent = today?.reasons?.length
        ? `今日亲密度 +${scoreText(today.gained)} / −${scoreText(today.lost)}` : '今日暂无亲密度变化';
      for (const reason of today?.reasons || []) {
        const line = document.createElement('li');
        const label = growthReasonLabels[reason.kind];
        if (!label) continue;
        const points = Math.abs(reason.delta);
        const sign = reason.delta < 0 ? '−' : '+';
        const delta = points > 0 && points < 0.01 ? `不足 0.01（${sign}）` : `${sign}${scoreText(points)}`;
        line.textContent = `${label} × ${reason.count} · ${delta}`;
        reasons.append(line);
      }
      const unlocked = growth.unlocked_tiers || [];
      $$('[data-growth-action]').forEach((button) => { button.disabled = !unlocked.includes(Number(button.dataset.tier)); });
      $$('.todo-companion').forEach((button) => { button.hidden = !unlocked.includes(75); });
      const card = growth.anniversary;
      $('#anniversaryCard').hidden = !card;
      if (card) {
        $('#anniversaryDays').textContent = `认识你的第 ${card.days_known} 天`;
        const date = $('#anniversaryDate');
        date.dateTime = card.unlocked_at;
        date.textContent = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'long', timeZone: 'Asia/Shanghai' }).format(new Date(card.unlocked_at));
      }
    }

    async playPendingGrowthAction() {
      if (this.claimingGrowthEvent || document.hidden ||
          !this.director?.canPlayInteraction() || !this.pet.animationDuration('wave')) return;
      const unhandled = (this.growth?.action_events || []).filter((action) => !this.handledGrowthEvents.has(action.id));
      const event = actionOrder.map((kind) => unhandled.find((action) => action.kind === kind)).find(Boolean);
      if (!event) return;
      this.claimingGrowthEvent = true;
      try {
        const result = await this.api.post(`/growth/actions/${encodeURIComponent(event.id)}/claim`);
        this.handledGrowthEvents.add(event.id);
        const visible = !document.hidden && (event.kind !== 'welcome' || this.machine.state !== 'collapsed');
        if (result.claimed && visible) {
          this.playGrowthAction(event.kind, { alsoListClear: event.also_list_clear });
        }
      } catch {
        return;
      } finally {
        this.claimingGrowthEvent = false;
      }
      this.playPendingGrowthAction();
    }

    playGrowthAction(kind, options = {}) {
      const days = this.growth?.anniversary?.days_known;
      const text = options.text ?? (kind === 'anniversary' && days ? `认识你的第 ${days} 天` : interactionText[kind]);
      if (!this.director.playInteraction(kind, { ...options, text }) && options.replace) {
        this.toast('奶龙正在忙，等它空下来再试。');
      }
    }

    renderInteraction(key, interaction) {
      const bubble = $('#interactionBubble');
      bubble.textContent = interaction?.text || '';
      bubble.hidden = !bubble.textContent;
      $('#interactionCheck').hidden = key !== 'celebrate' || !interaction ||
        (interaction.kind !== 'list_clear' && !interaction.alsoListClear);
      $('#interactionConfetti').hidden = key !== 'celebrate' || interaction?.kind !== 'anniversary';
      $('#petCanvas').setAttribute('aria-label', interaction?.kind === 'bedtime'
        ? '奶龙在睡觉，点击或按回车唤醒' : '奶龙，单击打开清单，按住拖动；也可按回车打开');
    }

    async loadTodos() {
      const result = await this.api.get('/todos');
      this.todos = result.data || [];
      this.todosLoaded = true;
      $('#todoCount').textContent = String(this.todos.length);
      const list = $('#todoList');
      list.replaceChildren();
      // 列表重建 = 旧的问答区随之消失，引用要一起清掉，否则会留着个游离节点
      this.qaOpen = null;
      if (!this.todos.length) {
        const empty = document.createElement('div');
        empty.className = 'empty-state';
        empty.textContent = '还没有待办。贴一条通知，我们从第一张对照卡开始。';
        list.append(empty);
        $('#catchupSummary').textContent = '零待办、零预置历史，是正常的新朋友状态。';
        this.updateBubbleSummary();
        return;
      }
      for (const todo of this.todos) {
        const row = document.createElement('div');
        row.className = `todo-item ${todo.status === 'done' ? 'done' : ''}`;
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = todo.status === 'done';
        checkbox.setAttribute('aria-label', `完成 ${todo.title}`);
        checkbox.addEventListener('change', async () => {
          checkbox.disabled = true;
          try {
            const result = await this.api.patch(`/todos/${todo.id}`, { status: checkbox.checked ? 'done' : 'pending' });
            checkbox.checked = result.data.status === 'done';
            this.renderGrowth(result.growth);
            this.loadTodos().catch(() => this.toast('待办已保存，列表暂时没能刷新。'));
          } catch (error) {
            checkbox.checked = todo.status === 'done';
            this.toast(`待办暂时没能更新：${error.message}`);
          } finally {
            checkbox.disabled = false;
          }
        });
        const body = document.createElement('div');
        const title = document.createElement('strong');
        const timing = todoTiming(todo);
        const fromNotice = todo.source === 'notice';
        title.textContent = fromNotice ? noticeActionTitle(todo.title, timing !== '无截止时间') : todo.title;
        const detail = document.createElement('small');
        const gap = fromNotice && todo.gap?.trim() === todo.title.trim() ? '' : todo.gap;
        detail.textContent = `${timing}${gap ? ` · 还差 ${gap}` : ''}`;
        body.append(title, detail);
        // 阶段 9：每条待办一个「问」入口（只读问答，不写库、不改状态）
        const actions = document.createElement('div');
        actions.className = 'todo-actions';
        const ask = document.createElement('button');
        ask.type = 'button';
        ask.className = 'secondary qa-toggle';
        ask.textContent = '问';
        ask.setAttribute('aria-label', `问一句：${todo.title}`);
        ask.addEventListener('click', () => this.toggleTodoQa(row, todo));
        const remove = document.createElement('button');
        remove.textContent = '删';
        remove.setAttribute('aria-label', `删除 ${todo.title}`);
        remove.addEventListener('click', async () => {
          await this.api.delete(`/todos/${todo.id}`);
          await Promise.all([this.loadTodos(), this.loadGrowth()]);
        });
        actions.append(ask, remove);
        if (todo.status !== 'done') {
          const companion = document.createElement('button');
          companion.type = 'button';
          companion.className = 'todo-companion';
          companion.textContent = '陪我做这项';
          companion.hidden = !this.growth?.unlocked_tiers?.includes(75);
          companion.addEventListener('click', () => this.playGrowthAction('companion', { text: todo.title, replace: true }));
          body.append(companion);
        }
        row.append(checkbox, body, actions);
        list.append(row);
      }
      const pending = this.todos.filter((todo) => todo.status !== 'done').length;
      $('#catchupSummary').textContent = pending ? `还有 ${pending} 条待完成，奶龙会按截止时间提醒。` : '这一批都完成了，做得很好。';
      this.updateBubbleSummary();
    }

    // ---- 阶段 9：待办内一问一答（只聊当前这一条，不写库） ----
    toggleTodoQa(row, todo) {
      if (this.qaOpen) {
        const sameRow = this.qaOpen.dataset.todoId === todo.id;
        this.qaOpen.remove();
        this.qaOpen = null;
        if (sameRow) return;
      }
      const panel = document.createElement('div');
      panel.className = 'todo-qa';
      panel.dataset.todoId = todo.id;
      const input = document.createElement('input');
      input.className = 'qa-input';
      input.type = 'text';
      input.maxLength = 200;
      input.placeholder = '问一句，比如「这条还差什么」';
      input.setAttribute('aria-label', `关于「${todo.title}」的提问`);
      const send = document.createElement('button');
      send.type = 'button';
      send.className = 'secondary qa-send';
      send.textContent = '问';
      const answer = document.createElement('div');
      answer.className = 'qa-answer';
      answer.setAttribute('role', 'status');
      const submit = () => this.askTodo(todo, panel);
      send.addEventListener('click', submit);
      input.addEventListener('keydown', (event) => {
        if (event.key !== 'Enter') return;
        event.preventDefault();
        submit();
      });
      panel.append(input, send, answer);
      row.after(panel);
      this.qaOpen = panel;
      input.focus();
    }

    async askTodo(todo, panel) {
      const input = panel.querySelector('.qa-input');
      const send = panel.querySelector('.qa-send');
      const answer = panel.querySelector('.qa-answer');
      const question = (input.value || '').trim();
      if (!question) return;            // 空问题不发请求
      send.disabled = true;
      answer.classList.remove('degraded', 'error');
      answer.textContent = '正在问…';
      try {
        const result = await this.api.post('/task/qa', { todo_id: todo.id, question });
        const content = (result && result.content) || '';
        const degraded = Boolean(result && (result.degraded || result.type === 'degrade'));
        if (degraded) {
          // 降级必须看得见：灰底 + 明确的「模型没干活」口径，不许当成功
          answer.classList.add('degraded');
          const head = content.includes('模型暂不可用') ? '' : '模型暂不可用，以下是规则结果：';
          answer.textContent = `${head}${content || '当前任务还差的信息还没读到'}（规则兜底）`;
        } else if (result && result.type === 'done') {
          answer.textContent = content || '（模型这次没给出内容，再问一次试试）';
          const suggestions = Array.isArray(result.suggestions) ? result.suggestions.filter(Boolean) : [];
          if (suggestions.length) {
            const chips = document.createElement('div');
            chips.className = 'qa-chips';
            suggestions.forEach((text) => {
              const chip = document.createElement('span');
              chip.className = 'qa-chip';
              chip.textContent = text;
              chips.append(chip);
            });
            answer.append(chips);
          }
        } else {
          // type === 'error'（任务不存在等）：红字说明，不弹 alert
          answer.classList.add('error');
          answer.textContent = content || '未找到关联任务，请核对任务 ID';
        }
      } catch (error) {
        answer.classList.add('error');
        answer.textContent = `问不成：${error.message}`;
      } finally {
        send.disabled = false;
      }
    }

    bindNoticeFiles() {
      const input = $('#noticeFile');
      const zone = $('#noticeDropZone');
      const supported = input.accept.split(',');
      const select = (files) => {
        if (this.noticeBusy || !files?.length) return;
        if (files.length > 1) {
          $('#parseStatus').textContent = '一次可拆解一个文件，请单独选择或拖入。';
          return;
        }
        const [file] = files;
        if (!supported.some((extension) => file.name.toLowerCase().endsWith(extension))) {
          $('#parseStatus').textContent = '请选择 PDF、Word（.docx）、TXT 或 PNG、JPG、JPEG 图片。';
          return;
        }
        this.setNoticeFile(file);
      };

      $('#chooseNoticeFile').addEventListener('click', () => input.click());
      input.addEventListener('change', () => {
        select(input.files);
        input.value = '';
      });
      $('#removeNoticeFile').addEventListener('click', () => this.setNoticeFile(null));

      const hasFiles = (event) => event.dataTransfer?.types.includes('Files');
      const stopFileNavigation = (event) => {
        if (hasFiles(event)) event.preventDefault();
      };
      document.addEventListener('dragover', stopFileNavigation);
      document.addEventListener('drop', stopFileNavigation);

      const dragOver = (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = this.noticeBusy ? 'none' : 'copy';
        if (!this.noticeBusy) zone.classList.add('drag-over');
      };
      zone.addEventListener('dragenter', dragOver);
      zone.addEventListener('dragover', dragOver);
      zone.addEventListener('dragleave', (event) => {
        if (!zone.contains(event.relatedTarget)) zone.classList.remove('drag-over');
      });
      zone.addEventListener('drop', (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        zone.classList.remove('drag-over');
        select(event.dataTransfer.files);
      });
    }

    setNoticeFile(file) {
      this.noticeFile = file;
      if (!file) $('#noticeFile').value = '';
      const name = $('#noticeFileName');
      name.textContent = file?.name || '';
      name.title = file?.name || '';
      $('#removeNoticeFile').hidden = !file;
      $('#noticeText').disabled = Boolean(file);
      $('#parseStatus').textContent = '';
      this.checklist = [];
      this.deadlineHint = null;
      this.renderChecklist();
    }

    setNoticeBusy(busy) {
      this.noticeBusy = busy;
      $('#parseNotice').disabled = busy || this.agentModeUpdating;
      $$('#clearNotice, #chooseNoticeFile, #noticeFile, #removeNoticeFile')
        .forEach((control) => { control.disabled = busy; });
      $('#noticeText').disabled = busy || Boolean(this.noticeFile);
      if (busy) $('#noticeDropZone').classList.remove('drag-over');
    }

    async parseNotice() {
      if (this.noticeBusy || this.agentModeUpdating) return;
      const file = this.noticeFile;
      const text = $('#noticeText').value.trim();
      if (!file && !text) { this.toast('先粘贴通知、拖入文件或选择文件'); return; }

      this.showView('notice');
      this.setNoticeBusy(true);
      this.checklist = [];
      this.deadlineHint = null;
      this.renderChecklist();
      const mode = this.agentMode ? 'agent' : 'standard';
      const label = this.agentMode ? 'Agent 文档模式' : '普通模式';
      const status = $('#parseStatus');
      status.textContent = `${label} · ${file ? '正在读取文件' : '正在拆解通知'}…`;
      this.setBubble(status.textContent);
      try {
        const result = file
          ? await this.api.parseNoticeDocument(file, mode, ({ stage, processed, total, location }) => {
            const phase = stage === 'review' ? '正在复核清单' : '正在提取文字与图片';
            const count = total > 0 ? ` ${processed}/${total}` : '';
            status.textContent = `${label} · ${phase}${count}${location ? ` · ${location}` : ''}`;
          })
          : await this.api.post('/notice/parse', { notice_text: text, mode, use_v4_pro: false });
        this.checklist = (result.data.items || []).map((item) => ({
          ...item, text: noticeActionTitle(item.text, Boolean(item.deadline_hint || item.time_hint))
        }));
        this.deadlineHint = file ? null : (result.data.deadline_hint || null);
        this.renderChecklist();
        this.renderTodoStrip(this.checklist.map((item) => item.text));
        if (this.machine.state === 'notice') this.machine.transition('checklist');
        const degraded = Boolean(result.degraded);
        const outcome = { model: '模型抽取完成', rules: '本地规则完成', agent: 'Agent 复核完成' }[result.mode];
        const message = this.checklist.length ? `提取到 ${this.checklist.length} 项，请核对后确认` : '未提取到待办';
        status.textContent = [
          `${label} · ${outcome} · ${message}`,
          result.degrade_reason, ...(result.warnings || [])
        ].filter(Boolean).join('\n');
        this.setBubble(this.checklist.length ? '这几件事请你过一眼。' : '这份通知里没有提取到待办。',
          result.mode === 'rules' ? '（规则版）' : '', degraded);
        if (degraded && !this.keyConfigured && !this.keyPromptDismissed) $('#keyPrompt').hidden = false;
      } catch (error) {
        if (file) {
          status.textContent = `${label} · 文档处理失败\n${error.message}`;
          this.setBubble('文档处理失败，请查看通知页。', '', true);
        } else {
          const pieces = text.split(/[。；;\n]/).map((part) => part.trim()).filter(Boolean);
          this.checklist = pieces.map((piece) => ({ text: noticeActionTitle(piece, false), category: 'deliverable', matched: false }));
          this.renderChecklist();
          this.renderTodoStrip(this.checklist.map((item) => item.text));
          if (this.machine.state === 'notice') this.machine.transition('checklist');
          this.setBubble('本地服务暂时没回应，我先按页面规则分了几条。', '（规则版，未调模型）', true);
          status.textContent = `${label} · 页面规则完成\n${error.message}`;
        }
      } finally {
        this.setNoticeBusy(false);
      }
    }

    renderChecklist() {
      const container = $('#checklist');
      this.checklistConfirmation = null;
      container.replaceChildren();
      this.checklist.forEach((item, index) => {
        const card = document.createElement('div');
        card.className = 'check-card';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.id = `check-${index}`;
        checkbox.checked = Boolean(item.matched);
        checkbox.title = '勾选表示这条已经完成；未勾选项会落入待办';
        const body = document.createElement('div');
        const category = document.createElement('span');
        category.className = 'category';
        category.textContent = item.category;
        const text = document.createElement('p');
        text.textContent = item.text;
        body.append(category, text);
        const sources = item.sources?.length ? item.sources : [item.source].filter(Boolean);
        if (sources.length) {
          const source = document.createElement('small');
          source.className = 'check-source';
          source.textContent = `出处 · ${sources.join('、')}`;
          body.append(source);
        }
        const deadline = toLocalInput(item.deadline_hint);
        if (deadline || item.time_hint || item.needs_review) {
          const details = document.createElement('small');
          details.className = 'check-source';
          details.textContent = [
            deadline ? `截止 · ${deadline.replace('T', ' ')}` : item.time_hint ? `时间安排 · ${item.time_hint}` : '',
            item.needs_review ? '请核对原文' : ''
          ].filter(Boolean).join(' · ');
          body.append(details);
        }
        card.append(checkbox, body);
        container.append(card);
      });
      const button = $('#confirmChecklist');
      button.disabled = this.checklist.length === 0;
      button.textContent = '确认落待办';
    }

    async confirmChecklist() {
      const button = $('#confirmChecklist');
      if (this.noticeBusy || button.disabled || !this.checklist.length) return;
      button.disabled = true;
      button.textContent = '正在提交…';
      this.setNoticeBusy(true);
      let confirmed = false;
      try {
        if (!this.checklistConfirmation) {
          const items = this.checklist.map((item, index) => {
            const checkbox = $(`#check-${index}`);
            checkbox.disabled = true;
            return {
              text: item.text,
              category: item.category,
              matched: checkbox.checked,
              deadline_hint: item.deadline_hint ?? null,
              time_hint: item.time_hint ?? null
            };
          });
          // 请求超时也可能已落库，重试须带回同一份选择和确认编号。
          this.checklistConfirmation = {
            confirmation_id: crypto.randomUUID(), items, deadline_override: this.deadlineHint
          };
        }
        await this.api.post('/notice/confirm', this.checklistConfirmation);
        confirmed = true;
        await Promise.all([this.loadTodos(), this.loadGrowth()]);
        this.director.play('work', { ttl: 2600, source: 'checklist' });
        const pending = this.pendingTodos();
        this.setBubble(this.reminderLine(pending), this.nearestDeadline(pending));
        this.showView('todos');
      } catch (error) {
        this.toast(confirmed ? '清单已保存，列表刷新失败，请重新打开待办页。' : error.message);
      } finally {
        button.textContent = confirmed ? '清单已确认' : '重试确认';
        button.disabled = confirmed;
        this.setNoticeBusy(false);
      }
    }

    // ---- 阶段 9：一句话补待办（只解析、只回填，落库仍由用户点「添加」） ----
    async parseVoice() {
      const hint = $('#voiceHint');
      const text = $('#voiceText').value.trim();
      hint.classList.remove('error', 'degraded');
      if (!text) {
        hint.textContent = '先写一句话，比如「周五前交实验报告」。';
        return;
      }
      const button = $('#voiceParse');
      button.disabled = true;
      hint.textContent = '正在解析这句话…';
      try {
        const result = await this.api.post('/todo/from-voice', { text });
        const data = (result && result.data) || {};
        const title = typeof data.title === 'string' ? data.title.trim() : '';
        const confidence = Number.isFinite(data.confidence)
          ? `置信度 ${Math.round(data.confidence * 100)}%`
          : '置信度未知';
        // 回填，不落库：用户改完点「添加」才走 addTodo()
        if (title) $('#todoTitle').value = title;
        if (data.deadline) $('#todoDeadline').value = toLocalInput(data.deadline);
        if (result && result.degraded) {
          // 降级也要说清楚：这是规则解析的结果，不是模型给的
          const reason = result.degrade_reason ? `：${result.degrade_reason}` : '';
          hint.classList.add('degraded');
          hint.textContent = `规则解析（${confidence}）${reason} · 核对后再点「添加」，不会自动落库`;
        } else if (!title) {
          hint.classList.add('degraded');
          hint.textContent = `没解析出标题（${confidence}），把要做的事写具体点再试`;
        } else {
          hint.textContent = `已解析（${confidence}）· 核对后再点「添加」，不会自动落库`;
        }
      } catch (error) {
        // 失败不清空用户已输入的内容
        hint.classList.add('error');
        hint.textContent = `解析失败：${error.message}`;
      } finally {
        button.disabled = false;
      }
    }

    async addTodo() {
      const title = $('#todoTitle').value.trim();
      if (!title) return;
      await this.api.post('/todos', { title, deadline: $('#todoDeadline').value || null, gap: $('#todoGap').value, source: 'manual' });
      $('#todoTitle').value = '';
      $('#todoDeadline').value = '';
      $('#todoGap').value = '';
      await Promise.all([this.loadTodos(), this.loadGrowth()]);
    }

    async exportDocx() {
      if (!this.todos.length) { $('#exportResult').textContent = '还没有待办可导出。'; return; }
      $('#exportResult').textContent = '正在本机生成 docx…';
      this.director.play('work', { ttl: 2600, source: 'export' });
      try {
        const result = await this.api.post('/export/docx', { todo_ids: this.todos.map((todo) => todo.id), title: '待办交付清单' });
        const link = document.createElement('a');
        link.href = result.download_url;
        link.textContent = '下载待办交付清单.docx';
        link.download = '';
        $('#exportResult').replaceChildren(link);
      } catch (error) { $('#exportResult').textContent = error.message; }
    }

    async loadKeyStatus() {
      const status = await this.api.get('/key/status');
      this.keyConfigured = Boolean(status.configured);
      $('#keyStatus').textContent = this.keyConfigured ? `已配置 · 尾四位 ${status.masked_tail}` : '未配置';
      $('#keyDetail').textContent = this.keyConfigured ? '只显示脱敏尾四位，可修改、删除或检查连通性。' : '自动档会静默使用规则版；首次打开不会索要 Key。';
      if (this.keyConfigured) $('#keyPrompt').hidden = true;
    }

    async changeKey() {
      if (!this.shell) { this.toast('Key 配置仅在桌面壳内开放'); return; }
      $('#keyCheckResult').textContent = '正在打开输入框…页面不会接收明文。';
      try {
        const result = await this.shell.changeKey();
        await this.loadKeyStatus();
        // 取消要如实说取消：之前不管有没有拿到 Key 都回「配置已更新」，等于骗人
        $('#keyCheckResult').textContent = result && result.saved
          ? '已加密保存到本机，本地服务已用新 Key 重启。'
          : '已取消，Key 未修改。';
      } catch (error) { $('#keyCheckResult').textContent = `保存失败：${error.message}`; }
    }

    async deleteKey() {
      $('#keyCheckResult').textContent = '正在删除本机加密份并重启本地服务…';
      if (this.shell) await this.shell.deleteKey();
      else await this.api.delete('/key');
      this.keyConfigured = false;
      $('#keyStatus').textContent = '未配置';
      $('#keyDetail').textContent = '已删除，界面立刻回到规则版。';
      $('#keyCheckResult').textContent = '已清除本机加密份与 Python 进程注入，本地服务已重启。';
    }

    async checkKey() {
      $('#keyCheckResult').textContent = '正在检查…';
      try {
        const result = this.shell ? await this.shell.checkKey() : await this.api.post('/key/check');
        $('#keyCheckResult').textContent = result.detail || (result.ok ? '连通正常' : '未通过');
      } catch (error) { $('#keyCheckResult').textContent = error.message; }
    }

    async loadModelSwitch() {
      const result = await this.api.get('/settings/model-switch');
      $('#modelSwitch').value = result.state;
    }

    async setModelSwitch(state) {
      await this.api.post('/settings/model-switch', { state });
      this.toast(state === 'off' ? '已关闭模型，主流程继续走规则版' : '模型开关已更新');
    }

    applyDesktopSettings(settings) {
      $('#alwaysOnTop').checked = settings.alwaysOnTop;
      $('#muted').checked = settings.muted;
      $('#nightTheme').checked = settings.theme === 'night';
      this.setTheme(settings.theme, false);
    }

    setTheme(theme, persist = true) {
      document.documentElement.dataset.theme = theme === 'night' ? 'night' : 'day';
      $('#nightTheme').checked = theme === 'night';
      if (persist && this.shell) this.shell.setTheme(theme);
    }

  }

  const app = new DeskpetApp();
  app.init();
})();
