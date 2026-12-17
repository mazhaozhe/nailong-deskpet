(() => {
  'use strict';

  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const isSubmitEnter = (event) => event.key === 'Enter' && !event.isComposing && event.keyCode !== 229;
  // 阶段 9：后端 deadline 是带时区的 ISO，<input type="datetime-local"> 只认本地
  // 时区的 YYYY-MM-DDTHH:mm。绝不能用 toISOString().slice(0,16)——那是 UTC，会差 8 小时。
  const toLocalInput = (iso) => {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    const p = (n) => String(n).padStart(2, '0');
    return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())}T${p(date.getHours())}:${p(date.getMinutes())}`;
  };

  const localInputWithOffset = (value) => {
    const offset = -new Date(value).getTimezoneOffset();
    const minutes = Math.abs(offset);
    const hoursPart = String(Math.floor(minutes / 60)).padStart(2, '0');
    const minutesPart = String(minutes % 60).padStart(2, '0');
    return `${value}${offset < 0 ? '-' : '+'}${hoursPart}:${minutesPart}`;
  };

  function createTaskFields({ text, deadline, timeHint }) {
    const fields = document.createElement('fieldset');
    fields.className = 'task-fields';
    const field = (label, control) => {
      const wrapper = document.createElement('label');
      wrapper.textContent = label;
      wrapper.append(control);
      fields.append(wrapper);
    };
    const title = document.createElement('textarea');
    title.rows = 2;
    title.required = true;
    title.value = text;
    field('事项内容', title);
    const due = document.createElement('input');
    due.type = 'datetime-local';
    const initialDeadline = toLocalInput(deadline);
    due.value = initialDeadline;
    field('截止时间（可留空）', due);
    const hint = document.createElement('input');
    hint.type = 'text';
    hint.maxLength = 80;
    hint.value = timeHint || '';
    field('时间备注（可留空）', hint);
    return {
      fields, title,
      read: () => ({
        text: title.value.trim(),
        deadline: due.value === initialDeadline ? deadline : (due.value ? localInputWithOffset(due.value) : null),
        timeHint: hint.value.trim() || null
      })
    };
  }

  const roleLabel = (role) => ({ trigger: '时机', activity: '活动', deadline: '截止' })[role] || '安排';
  const describeHint = (hint, label, parts) => {
    if (!hint) return '';
    const sections = hint.split('；');
    return sections.map((value, i) => {
      if (value.startsWith('截止')) return value;
      const fallback = sections.length > 1 && value.endsWith(' 之前') ? '截止' : label;
      const name = parts?.[i]?.value === value ? roleLabel(parts[i].role) : fallback;
      return name + ' · ' + value;
    }).join('　');
  };

  const todoTiming = (todo) => {
    if (todo.deadline) return [
      `截止 · ${new Date(todo.deadline).toLocaleString('zh-CN')}`,
      todo.time_hint && `安排 · ${todo.time_hint}`
    ].filter(Boolean).join('　');
    if (/^(等|收到|待定|截止另行通知)/.test(todo.time_hint || '')) return `时机 · ${todo.time_hint}`;
    if (todo.time_hint) return describeHint(todo.time_hint, '时间安排');
    if (todo.source === 'notice' && todo.gap === todo.title) {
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
  const { ActionDirector } = window;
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
      if (path === '/todos' && options.method === 'POST' &&
          (typeof data?.data?.id !== 'string' || !data.data.id.trim())) {
        throw Error('添加回执未收全，请沿用原编号重试。');
      }
      if (path === '/notice/confirm' && (!Array.isArray(data?.created) ||
          (data.duplicates !== undefined && !Array.isArray(data.duplicates)))) {
        throw Error('确认回执未收全，请沿用原编号重试。');
      }
      return data;
    }

    get(path) { return this.request(path); }
    post(path, body = {}) { return this.request(path, { method: 'POST', body: JSON.stringify(body) }); }
    patch(path, body) { return this.request(path, { method: 'PATCH', body: JSON.stringify(body) }); }
    delete(path) { return this.request(path, { method: 'DELETE' }); }

    async parseNoticeDocument(file, mode, onProgress) {
      const query = new URLSearchParams({ filename: file.name, mode });
      const route = file.bundle ? `bundle?mode=${mode}` : `document?${query}`;
      const response = await fetch(`/api/notice/${route}`, {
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
      this.noticeDigest = null;
      this.checklistConfirmation = null;
      this.checklistReady = false;
      this.noticeFile = null;
      this.noticeBusy = false;
      this.keyConfigured = false;
      this.keyPromptDismissed = false;
      this.toastTimer = null;
      this.bubbleTimer = null;
      this.pointer = null;
      this.todosLoaded = false;
      this.todoPanel = null;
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
      let frame = null;
      const pump = (now) => {
        frame = null;
        if (document.hidden) return;
        this.director.tick(now);
        frame = requestAnimationFrame(pump);
      };
      const syncFrame = () => {
        if (document.hidden) {
          if (frame !== null) cancelAnimationFrame(frame);
          frame = null;
        } else if (frame === null) frame = requestAnimationFrame(pump);
      };
      document.addEventListener('visibilitychange', syncFrame);
      syncFrame();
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
      if (command.type === 'due-reminder') { this.feedback('alarm'); return; }
      if (command.type === 'growth-refresh') { this.syncGrowth().catch(() => {}); return; }
      if (command.type === 'open') this.openPanel();
    }

    handleLift({ phase, dx = 0, dy = 0 } = {}) {
      if (phase === 'begin' || phase === 'move') {
        this.director.drag(dx, dy);
      } else if (phase === 'end') {
        this.director.endDrag();
      }
    }

    // 动作切换的副作用：思考态挂任务小画面，其余收起来
    onActionChange(key, interaction) {
      if (!this.taskScene) return;      // 构造期回调兜底（director 先于部分字段就位）
      this.renderInteraction(key, interaction);
      if (this.taskScene.visible && (this.director.active.source === 'drag' || key === 'idle')) this.hideTaskScene();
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
      $('#noticeText').addEventListener('input', () => this.updateChecklistControls());
      $('#clearNotice').addEventListener('click', () => this.clearNotice());
      this.bindNoticeFiles();
      $('#confirmChecklist').addEventListener('click', () => this.confirmChecklist());
      $('#addChecklistItem').addEventListener('click', () => {
        this.checklist.push({ item_id: crypto.randomUUID(), text: '', category: 'other' });
        this.renderChecklist({ editLast: true });
        this.feedback('insert');
      });
      $('#exportDocx').addEventListener('click', () => this.exportDocx());
      $('#addTodo').addEventListener('click', () => {
        this.addTodo().catch(() => this.toast('添加结果未确认，可重试。'));
      });
      this.voiceVersion = 0;
      this.manualTodoFields = new Set();
      $('#voiceText').addEventListener('input', () => {
        this.voiceVersion += 1;
        $('#voiceHint').textContent = '';
      });
      for (const id of ['todoTitle', 'todoDeadline', 'todoGap']) {
        $('#' + id).addEventListener('input', () => {
          this.manualTodoFields.add(id);
          this.todoRequest = null;
        });
      }
      $('#voiceParse').addEventListener('click', () => this.parseVoice());
      $('#voiceText').addEventListener('keydown', (event) => {
        if (!isSubmitEnter(event)) return;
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
        if (this.shell) {
          if (await this.shell.testNotification()) this.feedback('alarm');
          else this.toast('系统通知暂时不可用。');
        }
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
        if (!this.director.active.interaction) this.reactToTouch();
      }
    }

    reactToTouch() {
      const now = performance.now();
      this.touchCount = now - (this.lastTouchAt ?? -Infinity) < 1800 ? this.touchCount + 1 : 1;
      this.lastTouchAt = now;
      const score = this.growth?.intimacy ?? 0;
      const motion = this.touchCount >= 3 ? 'hide' : score >= 75 && this.touchCount === 2 ? 'nuzzle'
        : score >= 40 ? 'greet' : 'peek';
      this.director.play('wave', { source: 'activate', motion, ttl: 960 });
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

    showView(name, { react = false, refreshTodos = true } = {}) {
      const opening = this.machine.state === 'collapsed';
      if (opening) this.machine.transition('open');
      this.machine.transition(name);
      $('#panel').hidden = false;
      $$('.view').forEach((view) => view.classList.toggle('active', view.id === `${name}View`));
      $$('.panel-tabs [data-view]').forEach((button) => button.classList.toggle('active', button.dataset.view === name));
      if (name === 'todos' && refreshTodos) this.loadTodos().catch(() => {});
      if (name === 'settings') { this.loadKeyStatus().catch(() => {}); this.loadModelSwitch().catch(() => {}); }
      if (opening || this.panelWasHidden) this.refreshOpenPanel({ opening, react });
    }

    async refreshOpenPanel({ opening = false, react = false } = {}) {
      const panelOpen = opening || this.panelWasHidden;
      this.panelWasHidden = false;
      const growth = await this.syncGrowth({ panelOpen }).catch(() => null);
      if (react && this.machine.state !== 'collapsed' && !this.director.active.interaction &&
          !growth?.action_events?.some(({ kind }) => kind === 'welcome')) {
        this.reactToTouch();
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
      input.addEventListener('input', () => {
        if (this.chatRetry && input.value.trim() !== this.chatRetry.text) this.chatRetry = null;
        this.updateChatSend();
      });
      input.addEventListener('focus', () => this.setChatPinned(true));
      input.addEventListener('blur', () => {
        // 正在等回复、或者框里还有字，都不许自动收起（打到一半框没了最烦）
        this.setChatPinned(this.chatBusy || Boolean(input.value.trim()));
      });
      input.addEventListener('keydown', (event) => {
        if (isSubmitEnter(event)) {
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

    appendChat(kind, text, reason = '') {
      const log = $('#chatLog');
      if (!log) return null;
      const item = document.createElement('li');
      item.className = `chat-msg ${kind}`;
      const body = document.createElement('p');
      // 模型输出一律 textContent：CSP 禁 inline script，也绝不 innerHTML 拼回复
      body.textContent = String(text || '');
      item.append(body);
      if (reason) {
        const status = document.createElement('small');
        status.textContent = '本地回复';
        status.title = reason;
        status.setAttribute?.('aria-label', reason);
        item.append(status);
      }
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

    feedback(id, options) {
      this.director?.playFeedback?.(id, this.growth?.intimacy ?? 0, options);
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
      return Object.hasOwn(table, mood) ? table[mood] : 'idle';
    }

    // ---- 会话 5：思考态 + 本地意图（都不烧模型） ----
    beginThinking(source) {
      // 勿让思考态先打断原动作，再误以为可以展示答复表情。
      if ((source === 'chat' || source === 'agent') && !this.director.canShowChat(source)) return;
      // ttl 是兜底：请求挂死也必须能自己回落，不许永远卡在思考态
      this.director.play('thinking', { ttl: 15000, source, motion: 'listen' });
    }

    endThinking(source) {
      this.director.release(source);
    }

    // 「打开网址」「玩一局/写文档」在本地就判掉：不等后端、不花 token。
    handleLocalIntent(text) {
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
      input.value = '';
      // 本地意图在两种聊天模式共用，先处理再选择后端路由。
      if (!this.storyActive && this.handleLocalIntent(text)) { this.updateChatSend(); return; }
      // 会话 4：Agent 模式打开 → 走完整 Agent（全工具、需审批、可联网）
      if (this.agentMode) {
        await this.sendAgentChat(text);
        return;
      }
      this.chatBusy = true;
      this.setChatPinned(true);
      this.updateChatSend();
      const turn = this.beginChatTurn(text, 'chat');
      const timing = this.lastOrdinaryChatTiming = { start: globalThis.performance?.now?.() };
      const typing = this.showChatTyping();
      // 请求一发出立刻进思考态：不等后端（关态走规则回复同样有思考态）
      this.beginThinking('chat');
      try {
        const result = await this.api.post('/chat', {
          message: text,
          session_id: this.chatSession,
          request_id: turn.id,
          history: this.chatTurns.filter(row => row.mode !== 'agent')
            .map(({ role, content }) => ({ role, content }))
        });
        this.clearChatTyping(typing);
        const reply = result?.data?.reply;
        if (typeof reply !== 'string' || !reply.trim()) throw Error('回复未收全，可重试原消息。');
        this.storyActive = Boolean(result.story_active);
        this.finishChatTurn(turn, reply, result.degraded ? result.degrade_reason : '', result.local_only, result.history_safe);
        timing.replyRendered = globalThis.performance?.now?.();
        this.endThinking('chat');
        this.renderGrowth(result.growth);
        if (result.data?.reply) this.feedback('chat', { expression: this.chatMoodAnimation(result.data.mood) });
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
      return { id: crypto.randomUUID(), text, mode };
    }

    finishChatTurn(turn, reply, reason = '', localOnly = false, historySafe = true) {
      this.appendChat('pet', reply, reason);
      turn.delivered = true;
      if (!historySafe && !localOnly) return;
      if (localOnly || Array.from(turn.text).length > 400 || Array.from(reply).length > 400) {
        this.chatTurns = [];
        return;
      }
      this.chatTurns.push({ role: 'user', content: turn.text, mode: turn.mode },
        { role: 'assistant', content: reply, mode: turn.mode });
      this.chatTurns = this.chatTurns.slice(-12);
    }

    retryChatTurn(input, turn, error) {
      if (turn.delivered) return;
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
            this.storyActive = false;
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
        if (!result?.status || (result.status === 'ok' &&
            (typeof result.reply !== 'string' || !result.reply.trim()))) {
          throw Error('回复未收全，可重试原消息。');
        }
        const reply = result.status === 'ok'
          ? (result.reply || '……')
          : (result.reply || result.degrade_reason || '这次没做成，等下再试。');
        this.finishChatTurn(turn, reply, result.mood && result.status === 'degraded' ? result.degrade_reason : '', result.local_only);
        this.endThinking('agent');
        this.renderGrowth(result.growth);
        this.feedback('chat', { expression: this.chatMoodAnimation(result.mood) });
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
      if (!this.director.playInteraction(kind, { ...options, text, score: this.growth?.intimacy }) && options.replace) {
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
      const editor = this.todoPanel?.matches('.task-editor') ? this.todoPanel : null;
      const focused = editor?.contains(document.activeElement) ? document.activeElement : null;
      list.replaceChildren();
      this.todoPanel = null;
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
            if (checkbox.checked && !result.growth?.action_events?.some(
              e => e.kind === 'list_clear' || e.kind === 'anniversary'
            )) this.feedback('done');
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
        const legacyNotice = todo.source === 'notice' && todo.gap === todo.title;
        title.textContent = legacyNotice ? noticeActionTitle(todo.title, timing !== '无截止时间') : todo.title;
        const detail = document.createElement('small');
        detail.textContent = [timing, !legacyNotice && todo.gap && `还差 ${todo.gap}`]
          .filter(Boolean).join(' · ');
        body.append(title, detail);
        row.append(checkbox, body, this.todoActions(row, todo));
        list.append(row);
        if (editor?.dataset.todoId === todo.id) {
          list.append(editor);
          this.todoPanel = editor;
          focused?.focus({ preventScroll: true });
        }
      }
      const pending = this.todos.filter((todo) => todo.status !== 'done').length;
      $('#catchupSummary').textContent = pending ? `还有 ${pending} 条待完成，奶龙会按截止时间提醒。` : '这一批都完成了，做得很好。';
      this.updateBubbleSummary();
    }

    todoActions(row, todo) {
      const details = document.createElement('details');
      details.className = 'todo-actions';
      details.setAttribute('name', 'todo-actions');
      const summary = document.createElement('summary');
      summary.textContent = '操作';
      summary.setAttribute('aria-label', `操作：${todo.title}`);
      const actions = document.createElement('div');
      const action = (label, className, run) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = className;
        button.textContent = label;
        button.addEventListener('click', () => {
          details.open = false;
          summary.focus();
          run();
        });
        actions.append(button);
        return button;
      };
      action('编辑', 'todo-edit', () => this.editTodo(row, todo));
      action('问一句', 'qa-toggle', () => this.toggleTodoQa(row, todo));
      if (todo.status !== 'done') {
        const companion = action('陪我做', 'todo-companion', () => {
          this.playGrowthAction('companion', { text: todo.title, replace: true });
        });
        companion.hidden = !this.growth?.unlocked_tiers?.includes(75);
      }
      action('删除', 'todo-delete', async () => {
        try {
          await this.api.delete(`/todos/${todo.id}`);
          await Promise.all([this.loadTodos(), this.loadGrowth()]);
          this.feedback('delete');
        } catch (error) {
          this.toast(`删除操作未完成：${error.message}`);
        }
      });
      details.append(summary, actions);
      return details;
    }

    editTodo(row, todo) {
      this.todoPanel?.remove();
      const form = document.createElement('form');
      form.className = 'task-editor';
      form.dataset.todoId = todo.id;
      const editor = createTaskFields({ text: todo.title, deadline: todo.deadline, timeHint: todo.time_hint });
      const actions = document.createElement('div');
      actions.className = 'primary-actions';
      const save = document.createElement('button');
      save.type = 'submit';
      save.className = 'primary';
      save.textContent = '保存';
      const cancel = document.createElement('button');
      cancel.type = 'button';
      cancel.className = 'secondary';
      cancel.textContent = '取消';
      cancel.addEventListener('click', () => {
        form.previousElementSibling?.querySelector('summary')?.focus();
        form.remove();
        this.todoPanel = null;
      });
      const status = document.createElement('div');
      status.className = 'status-text error';
      status.setAttribute('role', 'status');
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        if (save.disabled) return;
        const { text, deadline, timeHint } = editor.read();
        if (!text) { status.textContent = '请填写事项内容。'; return; }
        editor.fields.disabled = save.disabled = cancel.disabled = true;
        status.textContent = '';
        try {
          const result = await this.api.patch(`/todos/${todo.id}`, { title: text, deadline, time_hint: timeHint });
          this.renderGrowth(result.growth);
          this.feedback('edit');
        } catch (error) {
          status.textContent = `保存失败：${error.message}`;
          editor.fields.disabled = save.disabled = cancel.disabled = false;
          return;
        }
        form.remove();
        if (this.todoPanel === form) this.todoPanel = null;
        await this.loadTodos().catch(() => this.toast('待办已保存，列表暂时没能刷新。'));
      });
      actions.append(save, cancel);
      form.append(editor.fields, actions, status);
      row.after(form);
      this.todoPanel = form;
      editor.title.focus();
    }

    // ---- 阶段 9：待办内一问一答（只聊当前这一条，不写库） ----
    toggleTodoQa(row, todo) {
      if (this.todoPanel) {
        const sameRow = this.todoPanel.matches('.todo-qa') && this.todoPanel.dataset.todoId === todo.id;
        this.todoPanel.remove();
        this.todoPanel = null;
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
        if (!isSubmitEnter(event)) return;
        event.preventDefault();
        submit();
      });
      panel.append(input, send, answer);
      row.after(panel);
      this.todoPanel = panel;
      input.focus();
    }

    async askTodo(todo, panel) {
      const input = panel.querySelector('.qa-input');
      const send = panel.querySelector('.qa-send');
      const answer = panel.querySelector('.qa-answer');
      const question = (input.value || '').trim();
      if (!question || send.disabled) return;
      send.disabled = true;
      answer.classList.remove('degraded', 'error');
      answer.textContent = '正在问…';
      try {
        const result = await this.api.post('/task/qa', { todo_id: todo.id, question });
        const content = (result && result.content) || '';
        const degraded = Boolean(result && (result.degraded || result.type === 'degrade'));
        if (degraded || result?.type === 'done') this.feedback('ask');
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
        if (this.checklistConfirmation) return;
        if (files.length > 32 || (files.length > 1 && !input.multiple)) {
          $('#parseStatus').textContent = input.multiple ? '一次最多 32 个文件。' : '当前选择器只支持一个文件。';
          return;
        }
        if (!Array.from(files).every(file => supported.some(extension => file.name.toLowerCase().endsWith(extension)))) {
          $('#parseStatus').textContent = '请选择 PDF、Word（.docx）、TXT 或 PNG、JPG、JPEG 图片。';
          return;
        }
        this.setNoticeFile(files[0], Array.from(files));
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

    setNoticeFile(file, selection = file ? [file] : []) {
      if (this.checklistConfirmation) return;
      if (this.draftBase && !this.mergeDraft([], false)) {
        $('#parseStatus').textContent = '已保留编辑中的清单，确认或清空后再换材料。';
        return;
      }
      this.noticeFiles = selection;
      this.noticeFile = file;
      if (!file) $('#noticeFile').value = '';
      const name = $('#noticeFileName');
      name.textContent = selection.length > 1 ? selection.map((f,i) => `${i+1}. ${f.name}`).join('、') : file?.name || '';
      name.title = name.textContent;
      $('#removeNoticeFile').hidden = !file;
      $('#noticeText').disabled = Boolean(this.noticeBusy);
      $('#parseStatus').textContent = '';
      this.resetChecklist();
    }

    clearNotice() {
      if (this.checklistConfirmation) return;
      this.draftBase = null;
      $('#noticeText').value = '';
      this.setNoticeFile(null);
      this.updateBubbleSummary();
    }

    setNoticeBusy(busy) {
      this.noticeBusy = busy;
      const locked = busy || Boolean(this.checklistConfirmation);
      $('#parseNotice').disabled = locked || this.agentModeUpdating;
      $$('#clearNotice, #chooseNoticeFile, #noticeFile, #removeNoticeFile')
        .forEach((control) => { control.disabled = locked; });
      $('#noticeText').disabled = locked;
      if (busy) $('#noticeDropZone').classList.remove('drag-over');
      this.updateChecklistControls({ syncRows: true });
    }

    async parseNotice() {
      if (this.noticeBusy || this.agentModeUpdating || this.checklistConfirmation) return;
      const file = this.noticeFile;
      const text = $('#noticeText').value.trim();
      if (!file && !text) { this.toast('先粘贴通知、拖入文件或选择文件'); return; }
      const files = this.noticeFiles ?? (file ? [file] : []);
      let upload = file;
      if (file && (text || files.length > 1)) {
        const meta = { version: 1, text, files: files.map(({name, size}) => ({name, size})) };
        upload = new Blob([JSON.stringify(meta) + '\n', ...files]);
        upload.bundle = true;
      }

      this.showView('notice');
      this.setNoticeBusy(true);
      this.feedback('scan', { reading: true });
      const ticket = this.noticeTicket = Symbol();
      const timing = this.lastNoticeTiming = { start: globalThis.performance?.now?.() };
      this.checklist ??= [];
      const mode = this.agentMode ? 'agent' : 'standard';
      const label = this.agentMode ? 'Agent 文档模式' : '普通模式';
      const status = $('#parseStatus');
      status.textContent = `${label} · ${file ? '正在读取文件' : '正在拆解通知'}…`;
      this.setBubble(status.textContent);
      try {
        const pending = this.pendingPreview;
        this.pendingPreview = null;
        const reusable = pending && pending.file === file && pending.text === text &&
          pending.mode === mode && pending.day === new Date().toDateString();
        const result = reusable ? pending.result : file
          ? await this.api.parseNoticeDocument(upload, mode, ({ stage, processed, total, location }) => {
            if (ticket !== this.noticeTicket) return;
            timing.firstProgress ??= globalThis.performance?.now?.();
            const phase = stage === 'review' ? '正在复核清单' : '正在提取文字与图片';
            const count = total > 0 ? ` ${processed}/${total}` : '';
            status.textContent = `${label} · ${phase}${count}${location ? ` · ${location}` : ''}`;
          })
          : await this.api.post('/notice/parse', { notice_text: text, mode, use_v4_pro: false });
        timing.resultReceived = globalThis.performance?.now?.();
        if (ticket !== this.noticeTicket || file !== this.noticeFile || text !== $('#noticeText').value.trim()) return;
        let digest = file && /^[0-9a-f]{64}$/.test(result?.notice_digest) ? result.notice_digest : null;
        if (!digest) {
          const material = upload?.bundle ? new Blob([result.material_context || 'v3', '\n', upload]) : upload;
          const bytes = file ? await material.arrayBuffer() : new TextEncoder().encode(text.replace(/\s+/g, ' '));
          const hash = await crypto.subtle.digest('SHA-256', bytes);
          digest = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2, '0')).join('');
        }
        if (ticket !== this.noticeTicket || file !== this.noticeFile || text !== $('#noticeText').value.trim()) return;
        if (!Array.isArray(result?.data?.items) || result.data.items.some(x => !x || typeof x.text !== 'string' || !x.text.trim()))
          throw Error('清单格式不完整');
        const draft = this.projectChecklist(result);
        const same = this.draftCurrent();
        if (this.checklistReady && (result.warnings?.length || (result.degraded && result.mode !== 'rules'))) {
          status.textContent = '结果不完整，已保留上次清单。' + (result.degrade_reason || result.warnings?.[0] || '');
          return;
        }
        let merged = this.mergeDraft(draft, same);
        if (!merged) {
          this.draftBlocked = true;
          this.pendingPreview = { file, text, mode, result, day: new Date().toDateString() };
          const conflicts = [];
          const reconciled = this.mergeDraft(draft, same, conflicts);
          const field = conflicts[0];
          const detail = reconciled && field
            ? `${field.label}有 ${conflicts.length} 处冲突。\n手改：${field.old}\n新版：${field.next}\n采用新版冲突值，保留其余编辑？`
            : `原稿与新版无法逐项对应。\n用新版 ${draft.length} 项替换原稿及手动改动？`;
          if (!window.confirm?.(detail + '\n取消会保留原稿。')) {
            status.textContent = '已保留原稿。再次拆解可核对这份结果。';
            return;
          }
          merged = reconciled || draft.map(row => ({ ...row }));
          this.pendingPreview = null;
        }
        this.noticeDigest = digest;
        this.draftInput = { file, text };
        this.draftBlocked = false;
        this.draftBase = draft;
        this.checklist = merged;
        this.checklistReady = true;
        this.renderChecklist();
        timing.rendered = true;
        this.renderTodoStrip(this.checklist.map((item) => item.text));
        if (this.machine.state === 'notice') this.machine.transition('checklist');
        const degraded = Boolean(result.degraded);
        const stats = result.extraction_stats;
        const outcome = result.mode === 'agent' && !stats?.review_complete ? '复核未完成'
          : stats?.model_retained === 0 && result.mode !== 'rules' ? '模型未保留事项' : { model: '模型抽取完成', rules: '本地规则完成', agent: 'Agent 复核完成' }[result.mode];
        const message = this.checklist.length ? `提取到 ${this.checklist.length} 项，请核对拆解结果` : '未提取到待办';
        status.textContent = [
          `${label} · ${outcome} · ${message}`,
          stats?.model_retained != null && result.mode !== 'rules' && stats.rules_added > 0 ? '模型保留 ' + stats.model_retained + ' 项，规则补充 ' + stats.rules_added + ' 项' : '',
          result.degrade_reason, ...(result.warnings || [])
        ].filter(Boolean).join('\n');
        this.setBubble(this.checklist.length ? '这几件事请你过一眼。' : '这份通知里没有提取到待办。',
          result.mode === 'rules' ? '（规则版）' : '', degraded);
        if (degraded && !this.keyConfigured && !this.keyPromptDismissed) $('#keyPrompt').hidden = false;
      } catch (error) {
        if (ticket !== this.noticeTicket) return;
        status.textContent = `${label} · 拆解失败，${file ? '已保留所选文件' : '已保留原文'}，可重试。\n${error.message}`;
        this.setBubble('这次拆解没完成，请查看通知页。', '', true);
      } finally {
        if (!this.noticeTicket || ticket === this.noticeTicket) {
          this.director?.finishReading(this.checklistReady);
          this.setNoticeBusy(false);
          if (timing.rendered) timing.editable = globalThis.performance?.now?.();
        }
      }
    }

    resetChecklist() {
      this.pendingPreview = null;
      this.noticeTicket = this.draftInput = this.draftBase = null;
      this.draftBlocked = false;
      this.noticeDigest = null;
      this.checklist = [];
      this.checklistConfirmation = null;
      this.checklistReady = false;
      this.renderChecklist();
    }

    loadChecklist(result) {
      this.checklist = this.projectChecklist(result);
    }

    draftCurrent() {
      return !this.draftInput || (this.noticeFile === this.draftInput.file &&
        $('#noticeText').value.trim() === this.draftInput.text);
    }

    mergeDraft(next, same, conflicts = null) {
      const rows = next.map(row => ({ ...row }));
      if (!this.draftBase) return rows;
      const current = new Map(this.checklist.map(row => [row.item_id, row]));
      const identity = row => row.actionKey || JSON.stringify([row.sources, row.source, row.action_evidence || row.text]);
      // Reordering must not move edits. If a citation supports several actions,
      // use the original title only to disambiguate, never the edited text.
      const group = items => {
        const byKey = new Map();
        for (const row of items) {
          const key = identity(row);
          if (!byKey.has(key)) byKey.set(key, []);
          byKey.get(key).push(row);
        }
        return byKey;
      };
      const originals = group(this.draftBase);
      const replacements = group(rows);
      const before = new Set(this.draftBase.map(row => row.item_id));
      const manual = this.checklist.filter(row => !before.has(row.item_id));
      const dropped = new Set();
      if (manual.length && !same) return null;
      for (const old of this.draftBase) {
        const edited = current.get(old.item_id);
        const fields = ['text', 'time_hint', 'deadline_hint'].filter(k => (edited?.[k] ?? null) !== (old[k] ?? null));
        if (edited && !fields.length) continue;
        if (!same) return null;
        let matches = replacements.get(identity(old)) || [];
        const former = originals.get(identity(old));
        if (!edited && !matches.length && !rows.length) continue;
        if (old.actionKey && former.length === matches.length && former.length > 1) {
          if (former.filter(row => row.text === old.text).length !== 1) return null;
          matches = matches.filter(row => row.text === old.text);
        } else if (former.length !== 1) return null;
        if (matches.length !== 1) return null;
        const [row] = matches;
        if (!edited) { dropped.add(row); continue; }
        for (const field of fields) {
          if ((row[field] ?? null) !== (old[field] ?? null) && row[field] !== edited[field]) {
            if (!conflicts) return null;
            const value = v => String(v || '已清空').slice(0, 48);
            conflicts.push({ label: value(old.text), old: value(edited[field]), next: value(row[field]) });
            continue;
          }
          row[field] = edited[field];
        }
        if (fields.includes('time_hint') && row.time_hint === edited.time_hint)
          Object.assign(row, { timeLabel: '安排', timeParts: null, anchor: '', unresolved: false });
      }
      return rows.filter(row => !dropped.has(row)).concat(manual);
    }

    projectChecklist(result) {
      const retained = result.extraction_stats?.model_retained;
      return (result.data.items || []).map((item, i) => {
        const meta = result.item_meta?.[i];
        const model = meta ? meta.origin === 'model' : i < retained;
        const timing = meta?.time_facts?.find(fact => fact.value === item.time_hint)
          || meta?.time_facts?.find(fact => fact.role !== 'deadline' || !item.deadline_hint);
        return {
          ...item, item_id: meta?.item_id || crypto.randomUUID(),
          actionKey: meta?.action_key,
          text: meta?.action_text || item.text,
          origin: model ? '模型提取' : result.mode === 'rules' ? '本地规则'
            : meta || retained != null ? '规则补充' : '',
          timeLabel: roleLabel(timing?.role), timeParts: meta?.time_parts,
          anchor: timing?.anchor_kind === 'received' ? (this.noticeFile ? '按导入日' : '按粘贴日') : '',
          unresolved: meta?.review_codes?.includes('time_unresolved')
        };
      });
    }

    renderChecklist({ editLast = false } = {}) {
      const container = $('#checklist');
      const cards = document.createDocumentFragment();
      let focusTarget;
      this.checklist.forEach((item) => {
        const card = document.createElement('div');
        card.className = 'check-card';
        const remove = document.createElement('button');
        remove.type = 'button';
        remove.className = 'danger check-delete';
        remove.textContent = '删除';
        const body = document.createElement('div');
        const text = document.createElement('p');
        body.append(text);
        const sources = item.sources?.length ? item.sources : [item.source].filter(Boolean);
        if (sources.length) {
          const source = document.createElement('small');
          source.className = 'check-source';
          source.textContent = `出处 · ${sources.join('、')}`;
          body.append(source);
        }
        const timing = document.createElement('small');
        timing.className = 'check-source';
        const refresh = () => {
          text.textContent = item.text || '新事项';
          remove.setAttribute('aria-label', `删除：${text.textContent}`);
          const deadline = toLocalInput(item.deadline_hint);
          timing.textContent = [
            item.origin,
            deadline && `截止 · ${deadline.replace('T', ' ')}`,
            item.time_hint && describeHint(item.time_hint, item.timeLabel || '安排', item.timeParts)
              + (item.anchor ? '（' + item.anchor + '）' : ''),
            item.needs_review || item.unresolved ? '请核对原文' : ''
          ].filter(Boolean).join(' · ');
          timing.hidden = !timing.textContent;
        };
        const edit = document.createElement('details');
        edit.className = 'check-edit';
        const summary = document.createElement('summary');
        summary.textContent = '编辑';
        edit.append(summary);
        const createEditor = () => {
          const editor = createTaskFields({ text: item.text, deadline: item.deadline_hint, timeHint: item.time_hint });
          editor.fields.disabled = this.noticeBusy || Boolean(this.checklistConfirmation);
          edit.append(editor.fields);
          editor.fields.addEventListener('input', () => {
            const { text, deadline, timeHint } = editor.read();
            if ((item.time_hint ?? null) !== timeHint) {
              Object.assign(item, { anchor: '', timeLabel: '安排', timeParts: null, unresolved: false });
            }
            Object.assign(item, { text, deadline_hint: deadline, time_hint: timeHint });
            refresh();
            this.renderTodoStrip(this.checklist.map((entry) => entry.text));
            this.updateChecklistControls();
          });
          return editor.title;
        };
        remove.addEventListener('click', () => {
          const neighbor = card.nextElementSibling || card.previousElementSibling;
          this.checklist = this.checklist.filter((entry) => item.item_id ? entry.item_id !== item.item_id : entry !== item);
          card.remove();
          this.renderTodoStrip(this.checklist.map((entry) => entry.text));
          this.updateChecklistControls();
          (neighbor?.querySelector('.check-delete') || $('#addChecklistItem')).focus();
        });
        refresh();
        body.append(timing, edit);
        card.append(body, remove);
        cards.append(card);
        if (editLast && item === this.checklist.at(-1)) {
          edit.open = true;
          focusTarget = createEditor();
        } else {
          summary.addEventListener('click', createEditor, { once: true });
        }
      });
      container.replaceChildren(cards);
      this.updateChecklistControls({ syncRows: true });
      focusTarget?.focus();
    }

    updateChecklistControls({ syncRows = false } = {}) {
      const locked = this.noticeBusy || Boolean(this.checklistConfirmation);
      if (syncRows) {
        $$('#checklist .check-delete, #checklist fieldset').forEach((control) => { control.disabled = locked; });
      }
      const add = $('#addChecklistItem');
      add.hidden = !this.checklistReady;
      add.disabled = locked;
      const help = $('#checklistHelp');
      help.hidden = !this.checklistReady || locked;
      help.textContent = this.checklist.length ? '可编辑内容和时间，也可删除不需要的事项。' : '清单为空，可以补一项。';
      const button = $('#confirmChecklist');
      const count = this.checklist.length;
      const ready = count > 0 && this.checklist.every((item) => item.text.trim());
      button.disabled = this.noticeBusy || (!this.checklistConfirmation && (!ready || !this.draftCurrent() || this.draftBlocked));
      button.textContent = this.checklistConfirmation ? (this.noticeBusy ? '正在提交…' : '重试确认')
        : `加入待办${count ? `（${count}）` : ''}`;
    }

    async confirmChecklist() {
      const button = $('#confirmChecklist');
      if (!this.checklistConfirmation && (!this.draftCurrent() || this.draftBlocked)) return;
      if (this.noticeBusy || button.disabled || !this.checklist.length) return;
      if (!this.checklistConfirmation) {
        const items = this.checklist.map((item) => ({
          text: item.text.trim(), category: item.category,
          deadline_hint: item.deadline_hint ?? null, time_hint: item.time_hint ?? null
        }));
        // 请求超时后仍可能已经落库，重试须回传同一份清单和确认编号。
        this.checklistConfirmation = { confirmation_id: crypto.randomUUID(), notice_digest: this.noticeDigest, items };
      }
      this.setNoticeBusy(true);
      let count = this.checklistConfirmation.items.length;
      const timing = this.lastConfirmationTiming = { start: globalThis.performance?.now?.() };
      let saved = false;
      try {
        let result = await this.api.post('/notice/confirm', this.checklistConfirmation);
        if (result?.duplicates?.length) {
          const titles = result.duplicates.map(t => t.title + ' ' + todoTiming(t)).join('\n');
          const create = window.confirm('已有相同待办或截止变更，原项不会被覆盖：\n' + titles + '\n仍要另建全部待办吗？');
          if (!create && !window.confirm('跳过上述待办，仅加入其余新项吗？取消可返回编辑。')) {
            this.checklistConfirmation = null;
            return;
          }
          this.checklistConfirmation.duplicate_policy = create ? 'create' : 'skip';
          result = await this.api.post('/notice/confirm', this.checklistConfirmation);
        }
        count = result?.created?.length ?? count;
        saved = true;
        timing.accepted = globalThis.performance?.now?.();
        this.checklistConfirmation = null;
        this.clearNotice();
        await Promise.all([this.loadTodos(), this.loadGrowth()]);
        this.feedback('file');
        const pending = this.pendingTodos();
        this.setBubble(this.reminderLine(pending), this.nearestDeadline(pending));
        if (['notice', 'checklist'].includes(this.machine.state)) this.showView('todos', { refreshTodos: false });
        this.toast(`已加入 ${count} 项待办`);
      } catch (error) {
        this.toast(saved ? '清单已保存，列表刷新失败，请重新打开待办页。' : `确认失败，可重试：${error.message}`);
      } finally {
        this.setNoticeBusy(false);
      }
    }

    // ---- 阶段 9：一句话补待办（只解析、只回填，落库仍由用户点「添加」） ----
    async parseVoice() {
      if (this.parsingVoice || this.addingTodo) return;
      const hint = $('#voiceHint');
      const version = ++this.voiceVersion;
      const text = $('#voiceText').value.trim();
      hint.classList.remove('error', 'degraded');
      if (!text) {
        hint.textContent = '先写一句话，比如「周五前交实验报告」。';
        return;
      }
      const button = $('#voiceParse');
      this.parsingVoice = true;
      button.disabled = true;
      hint.textContent = '正在解析这句话…';
      try {
        const result = await this.api.post('/todo/from-voice', { text });
        if (version !== this.voiceVersion || $('#voiceText').value.trim() !== text) return;
        const data = (result && result.data) || {};
        const title = typeof data.title === 'string' ? data.title.trim() : '';
        const confidence = Number.isFinite(data.confidence)
          ? `置信度 ${Math.round(data.confidence * 100)}%`
          : '置信度未知';
        // 回填，不落库：用户改完点「添加」才走 addTodo()
        if (!this.manualTodoFields.has('todoTitle')) {
          $('#todoTitle').value = title;
          if (title) this.feedback('voice');
        }
        if (!this.manualTodoFields.has('todoDeadline')) {
          $('#todoDeadline').value = data.deadline ? toLocalInput(data.deadline) : '';
        }
        if (result && result.degraded) {
          const reason = result.degrade_reason ? `：${result.degrade_reason}` : '';
          hint.classList.add('degraded');
          hint.textContent = `降级解析（${confidence}）${reason} · 核对后再点「添加」`;
        } else if (!title) {
          hint.classList.add('degraded');
          hint.textContent = `没解析出标题（${confidence}），把要做的事写具体点再试`;
        } else {
          hint.textContent = `已解析（${confidence}）· 核对后再点「添加」，不会自动落库`;
        }
      } catch (error) {
        if (version !== this.voiceVersion) return;
        hint.classList.add('error');
        hint.textContent = `解析失败：${error.message}`;
      } finally {
        this.parsingVoice = false;
        button.disabled = false;
      }
    }

    async addTodo() {
      const title = $('#todoTitle').value.trim();
      if (!title || this.addingTodo) return;
      const payload = { title, deadline: $('#todoDeadline').value || null, gap: $('#todoGap').value, source: 'manual' };
      const fingerprint = JSON.stringify(payload);
      if (this.todoRequest?.fingerprint !== fingerprint) {
        this.todoRequest = { fingerprint, id: crypto.randomUUID() };
      }
      const pending = this.todoRequest;
      this.voiceVersion = (this.voiceVersion || 0) + 1;
      this.addingTodo = true;
      const button = $('#addTodo');
      if (button) button.disabled = true;
      let saved = false;
      try {
        await this.api.post('/todos', { ...payload, request_id: pending.id });
        saved = true;
        if (this.todoRequest === pending) {
          this.todoRequest = null;
          this.voiceVersion += 1;
          this.manualTodoFields?.clear();
          for (const id of ['todoTitle', 'todoDeadline', 'todoGap']) $('#' + id).value = '';
        }
        this.feedback('note');
        await Promise.all([this.loadTodos(), this.loadGrowth()]);
      } catch (error) {
        if (!saved) throw error;
        this.toast('待办已保存，列表刷新失败。');
      } finally {
        this.addingTodo = false;
        if (button) button.disabled = false;
      }
    }

    async exportDocx() {
      if (!this.todos.length) { $('#exportResult').textContent = '还没有待办可导出。'; return; }
      $('#exportResult').textContent = '正在本机生成 docx…';
      try {
        const result = await this.api.post('/export/docx', { todo_ids: this.todos.map((todo) => todo.id), title: '待办交付清单' });
        const link = document.createElement('a');
        link.href = result.download_url;
        link.textContent = '下载待办交付清单.docx';
        link.download = '';
        $('#exportResult').replaceChildren(link);
        this.feedback('export');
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
