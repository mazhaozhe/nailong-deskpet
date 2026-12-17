const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');
const { webcrypto } = require('node:crypto');

const appSource = fs.readFileSync(
  path.resolve(__dirname, '../../apps/deskpet/desktop/renderer/app.js'), 'utf8'
);

function documentRenderer(fetch, document) {
  const window = {};
  vm.runInNewContext(appSource.replace(/const app = new DeskpetApp\(\);\r?\n  app\.init\(\);/,
    'Object.assign(window, { Api, DeskpetApp, todoTiming, noticeActionTitle });'),
    { window, document, fetch, URLSearchParams, TextDecoderStream, TextEncoder, Blob, crypto: webcrypto });
  return window;
}

function documentApi(fetch) {
  const window = documentRenderer(fetch);
  return Object.assign(Object.create(window.Api.prototype), { uid: 'local-user' });
}

test('故事邀请和戏中台词不触发桌面操作，直接命令仍可用', () => {
  const intents = require('../../apps/deskpet/desktop/renderer/intents.js');
  assert.equal(intents.detectTaskIntent('陪我玩轮流编故事'), null);
  assert.equal(intents.detectTaskIntent('故事里的主角说要写报告'), null);
  assert.equal(intents.detectOpenIntent('台词是打开 https://github.com'), null);
  assert.ok(intents.detectTaskIntent('写报告'));
  assert.ok(intents.detectOpenIntent('打开 https://github.com'));
});

for (const score of [0, 95]) {
  test(`审批等待期间的提醒先展示，下一轮鼓励使用本轮亲密度 · ${score}`, async () => {
    const { ActionDirector } = require('../../apps/deskpet/desktop/renderer/actions.js');
    const input = { value: '想说说今天的事', focus() {} };
    const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => input });
    let now = 0;
    const calls = [], routes = [];
    const director = new ActionDirector({ now: () => now, pet: {
      switchTo(anim, mode, motion) { calls.push([anim, motion?.id, motion?.score]); },
      clip(id, score) { return { id, score, duration: 960 }; }
    } });
    const app = Object.assign(Object.create(DeskpetApp.prototype), {
      agentMode: true, director, chatTurns: [], chatSession: 'approval', growth: { intimacy: score },
      api: { async post(route, body) {
        routes.push(route);
        if (routes.length === 1) return { status: 'pending_approval', approval_id: 'local',
          action_requests: [{ name: '虚构请求' }] };
        if (route === '/agent/approve') {
          assert.equal(body.decisions[0].type, 'reject');
          return { status: 'ok', reply: '已拒绝。', mood: 'cheer' };
        }
        return { status: 'ok', reply: '我陪你。', mood: 'encourage' };
      } },
      shell: { async requestApproval() {
        assert.equal(app.approvalBusy, true);
        assert.equal(director.active.source, 'agent');
        app.feedback('alarm');
        assert.equal(director.pending.source, 'feedback-alarm');
        now += 100;
        return [{ type: 'reject' }];
      } },
      setChatPinned() {}, updateChatSend() {}, appendChat() {}, renderGrowth() {},
      showChatTyping() {}, clearChatTyping() {}
    });
    await app.sendChat();
    assert.deepEqual(routes, ['/agent/chat', '/agent/approve']);
    assert.ok(!app.chatRetry && !app.approvalBusy && !app.chatBusy);
    assert.equal(director.active.source, 'feedback-alarm');
    now = director.active.expiresAt + 1;
    director.tick();
    assert.equal(director.current(), 'idle');
    assert.ok(!calls.some(([anim]) => anim === 'laugh'));
    input.value = '现在想听点鼓励';
    await app.sendChat();
    assert.equal(routes.length, 3);
    assert.deepEqual(calls.at(-1).slice(1), ['chat', score]);
  });
}

for (const agentMode of [false, true]) {
  for (const signal of ['done', 'alarm', 'export', 'scan']) {
    test(`任务反馈与聊天交错，原反馈时长不丢，答复不补播 · ${agentMode} · ${signal}`, async () => {
      const { ActionDirector } = require('../../apps/deskpet/desktop/renderer/actions.js');
      const input = { value: '我想说说今天的事情', focus() {} };
      const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => input });
      let now = 10;
      const calls = [], routes = [];
      const director = new ActionDirector({ now: () => now, pet: {
        switchTo(anim, mode, motion) { calls.push([anim, mode, motion?.id]); },
        clip(id, score) { return { id, score, duration: 1100 }; }
      } });
      const app = Object.assign(Object.create(DeskpetApp.prototype), {
        agentMode, director, chatTurns: [], chatSession: 'isolated', growth: { intimacy: 72 },
        api: { async post(route) {
          routes.push(route);
          now += 150;
          return { status: 'ok', reply: '我听着。', mood: 'concerned', data: { reply: '我听着。', mood: 'concerned' } };
        } },
        setChatPinned() {}, updateChatSend() {}, appendChat() {}, renderGrowth() {},
        showChatTyping() {}, clearChatTyping() {}
      });
      app.feedback(signal, { reading: signal === 'scan' });
      if (signal === 'scan') director.finishReading(true);
      const active = director.active;
      const before = calls.slice();
      const expires = active.expiresAt;
      assert.equal(active.motion.score, 72);
      await app.sendChat();
      assert.deepEqual(routes, [agentMode ? '/agent/chat' : '/chat']);
      assert.ok(!app.chatRetry && !app.chatBusy);
      assert.deepEqual(calls, before);
      assert.equal(director.active, active);
      assert.equal(director.active.expiresAt, expires);
      assert.equal(director.waitingJobs.size, 0);
      assert.equal(director.pending, null);
      now = expires + 1;
      director.tick();
      assert.equal(director.current(), 'idle');
      assert.equal(calls.length, before.length + 1);
      input.value = '我又有话说了';
      await app.sendChat();
      assert.equal(director.active.source, 'feedback-chat');
      assert.equal(director.current(), 'sit');
    });
  }
}

for (const agentMode of [false, true]) {
  test(`回复走真实调度，安慰和报喜分开，熟睡、阅读、拖拽不补播 · ${agentMode}`, async () => {
    const { ActionDirector } = require('../../apps/deskpet/desktop/renderer/actions.js');
    const input = { value: '', focus() {} };
    const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => input });
    let mood, time = 0;
    const played = [];
    const director = new ActionDirector({ pet: {
      animationDuration: () => 800,
      switchTo(anim, mode, motion) { played.push([anim, motion?.id]); },
      clip: id => id === 'chat' ? { id, duration: 1200 } : null
    }, now: () => time });
    const app = Object.assign(Object.create(DeskpetApp.prototype), {
      agentMode, director, chatTurns: [], chatSession: 's', api: { async post() {
        return { status: 'ok', reply: '收到', mood, data: { reply: '收到', mood } };
      } },
      setChatPinned() {}, updateChatSend() {}, appendChat() {}, renderGrowth() {},
      showChatTyping() {}, clearChatTyping() {}
    });
    const ask = async value => {
      input.value = '说说今天';
      mood = value;
      await app.sendChat();
      assert.ok(!app.chatRetry);
    };
    for (const [emotion, expected] of [['concerned','sit'],['cheer','laugh'],[undefined,'idle'],['unknown','idle']]) {
      await ask(emotion);
      assert.deepEqual(played.at(-1), [expected, undefined]);
    }
    for (const state of ['bedtime', 'drag', 'read-notice']) {
      director.reset();
      if (state === 'bedtime') {
        assert.ok(director.playInteraction('bedtime'));
        time += 1000;
        director.tick();
      } else if (state === 'drag') director.play('lifted', { source: state });
      else director.playFeedback('scan', 95, { reading: true });
      const prior = director.active;
      const n = played.length;
      await ask('cheer');
      assert.equal(director.active.key, prior.key);
      assert.equal(played.length, n);
      assert.equal(director.pending, null);
      assert.equal(director.waitingJobs.size, 0);
    }
  });
}

function draftApp(confirm) {
  const input = { value: '通知' }, status = {};
  const scope = documentRenderer(undefined, { querySelector: key => key === '#noticeText' ? input : status });
  if (confirm) scope.confirm = confirm;
  const { DeskpetApp } = scope;
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    machine: {}, checklist: [], showView() {}, feedback() {}, setBubble() {}, renderTodoStrip() {},
    setNoticeBusy(busy) { this.noticeBusy = busy; }, renderChecklist() {}, api: {}
  });
  const result = (...titles) => ({ mode: 'model', data: { items: titles.map(text => ({
    text, action_evidence: text, time_hint: '明天', source: '粘贴文本'
  })) } });
  return { app, input, result };
}

test('确认回执缺失时不能把 HTTP 成功当作已落库', async () => {
  for (const raw of ['', 'null', '{}', '{"created":false}', '{"created":[],"duplicates":true}']) {
    const api = documentApi(async () => new Response(raw));
    await assert.rejects(api.post('/notice/confirm', { confirmation_id: 'same' }), /回执/);
  }
  const api = documentApi(async () => new Response('{"created":[],"duplicates":[]}'));
  assert.equal((await api.post('/notice/confirm')).created.length, 0);
});

test('重拆时手改时间冲突必须明确选择，接受新版也不自动确认', async () => {
  const prompts = [], sends = [];
  const { app, result } = draftApp(message => { prompts.push(message); return prompts.length === 2; });
  const first = result('交表');
  const after = result('交表');
  after.data.items[0].time_hint = '周五';
  app.api.post = async path => { sends.push(path); return sends.length === 1 ? first : after; };
  await app.parseNotice();
  app.checklist[0].time_hint = '周四';
  await app.parseNotice();
  assert.equal(app.checklist[0].time_hint, '周四');
  assert.equal(app.draftBlocked, true);
  await app.parseNotice();
  assert.equal(app.checklist[0].time_hint, '周五');
  assert.equal(app.draftBlocked, false);
  assert.equal(prompts.length, 2);
  assert.ok(prompts[0].includes('周五') && prompts[0].includes('周四'));
  assert.deepEqual(sends, ['/notice/parse','/notice/parse']);
});

test('重拆冲突后改动原文，再拆不能使用过期的候选结果', async () => {
  const { app, input, result } = draftApp(() => false);
  let calls = 0;
  app.api.post = async () => result(['寄表','上传','寄第三份'][calls++]);
  await app.parseNotice();
  app.checklist[0].text = '寄原件';
  await app.parseNotice();
  input.value = '另一份通知';
  await app.parseNotice();
  assert.equal(calls, 3);
  assert.equal(app.checklist[0].text, '寄原件');
  assert.equal(app.draftCurrent(), false);
});

test('本次文字与同名附件按可见顺序只上传一次', async () => {
  const { app, input, result } = draftApp();
  input.value = '仅看蓝色';
  app.noticeFiles = ['甲', '乙乙'].map(value => Object.assign(new Blob([value]), {name: '表.txt'}));
  app.noticeFile = app.noticeFiles[0];
  const uploads = [];
  app.api.parseNoticeDocument = async upload => {
    uploads.push([upload.bundle, await upload.text()]);
    return result('交稿');
  };
  await app.parseNotice();
  assert.deepEqual(uploads, [[true, JSON.stringify({ version: 1, text: input.value,
    files: [{name: '表.txt', size: 3}, {name: '表.txt', size: 6}] }) + '\n甲乙乙']]);
  assert.equal(app.checklist.length, 1);
});

test('替换输入材料前保护编辑，清空后可选新附件', async () => {
  const { app, result } = draftApp();
  app.api.post = async () => result('交稿');
  await app.parseNotice();
  app.checklist[0].text = '交定稿';
  const next = new File(['新'], '新.txt');
  app.setNoticeFile(next);
  assert.equal(app.checklist[0].text, '交定稿');
  assert.ok(!app.noticeFile);
  app.updateBubbleSummary = () => {};
  app.clearNotice();
  app.setNoticeFile(next);
  assert.equal(app.noticeFile, next);
  assert.equal(app.checklist.length, 0);
});

test('草稿重拆按出处而非行号保留改动、主动清空和删除', async () => {
  const { app, result } = draftApp();
  app.api.post = async () => result('交稿', '打印', '寄出');
  await app.parseNotice();
  app.checklist[0].text = '交终稿';
  app.checklist[0].time_hint = null;
  app.checklist.splice(1, 1);
  app.checklist.push({ item_id: 'manual', text: '手增' });
  app.api.post = async () => result('寄出', '交稿', '打印');
  await app.parseNotice();
  assert.equal(app.checklist.map(x => x.text).join(), '寄出,交终稿,手增');
  assert.equal(app.checklist[1].time_hint, null);
});

test('草稿在超时、晚到、缺件和未决提交时保持原样', async () => {
  const { app, input, result } = draftApp();
  app.api.post = async () => result('交稿');
  await app.parseNotice();
  app.checklist[0].text = '改稿';
  for (const reply of [async () => { throw Error('超时'); },
    async () => ({ ...result('缺页'), warnings: ['缺页'] }),
    async () => { input.value = '新通知'; return result('旧稿'); }]) {
    app.api.post = reply;
    await app.parseNotice();
    assert.equal(app.checklist[0].text, '改稿');
  }
  assert.equal(app.draftCurrent(), false);
  let sent = 0;
  app.checklistConfirmation = { confirmation_id: 'pending' };
  app.api.post = async () => { sent++; };
  await app.parseNotice();
  assert.equal(sent, 0);
  assert.equal(app.checklistConfirmation.confirmation_id, 'pending');
});

test('草稿有效空与损坏不同，失效旧项不能重新确认', async () => {
  const { app, result } = draftApp();
  app.api.post = async () => result('交稿');
  await app.parseNotice();
  app.api.post = async () => ({ data: {} });
  await app.parseNotice();
  assert.equal(app.checklist.length, 1);
  app.api.post = async () => result();
  await app.parseNotice();
  assert.equal(app.checklist.length, 0);
});

test('删除落库后先刷新可能已扣分的亲密度，再决定表现档位', async () => {
  const handlers = {};
  const { DeskpetApp } = documentRenderer(undefined, { createElement: () => ({
    setAttribute() {}, append() {}, focus() {}, addEventListener(_, fn) { handlers[this.className] = fn; }
  }) });
  const played = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    growth: { intimacy: 100 }, api: { async delete() {} },
    async loadGrowth() { this.growth = { intimacy: 99.5 }; }, async loadTodos() {},
    director: { playFeedback(id, score) { played.push([id, score]); } }
  });
  app.todoActions({}, { id: 'item', status: 'done' });
  await handlers['todo-delete']();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(played, [['delete',99.5]]);
});

test('一句话补待办只替换自动值，手动清空和过期回复不被覆盖', async () => {
  const nodes = {
    '#voiceText': { value: '周二取陶碗' }, '#voiceHint': { classList: { add() {}, remove() {} } },
    '#voiceParse': {}, '#todoDeadline': { value: '' }, '#todoTitle': { value: '' }
  };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: s => nodes[s] });
  let finish;
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    api: { post() { return new Promise(resolve => { finish = resolve; }); } },
    feedback() {}, manualTodoFields: new Set(), voiceVersion: 0
  });
  async function respond(data) {
    const task = app.parseVoice();
    finish({ data });
    await task;
  }
  await respond({ title: '取陶碗', deadline: '2031-02-04T15:20:00+08:00' });
  assert.ok(nodes['#todoDeadline'].value);
  nodes['#voiceText'].value = '回信';
  await respond({ title: '回信' });
  assert.equal(nodes['#todoDeadline'].value, '');
  app.manualTodoFields.add('todoDeadline');
  await respond({ title: '回信', deadline: '2031-02-05T15:20:00+08:00' });
  assert.equal(nodes['#todoDeadline'].value, '');
  const waiting = app.parseVoice();
  nodes['#voiceText'].value = '翻译文章';
  app.voiceVersion++;
  finish({ data: { title: '旧任务' } });
  await waiting;
  assert.equal(nodes['#todoTitle'].value, '回信');
  assert.equal(nodes['#voiceParse'].disabled, false);
});

test('添加响应断开后重试复用编号，下一次同名新增使用独立编号', async () => {
  const controls = { '#todoTitle': { value: '取夹子' }, '#todoDeadline': { value: '' }, '#todoGap': { value: '' } };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: s => controls[s] });
  const ids = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    api: { async post(path, req) {
      ids.push(req.request_id);
      if (ids.length === 1) throw Error('lost');
    } },
    feedback() {}, loadGrowth() {}, loadTodos() {}
  });
  await assert.rejects(app.addTodo(), /lost/);
  await Promise.all([app.addTodo(), app.addTodo()]);
  assert.equal(ids.length, 2);
  assert.ok(ids[0]);
  assert.equal(ids[0], ids[1]);
  controls['#todoTitle'].value = '取夹子';
  await app.addTodo();
  assert.notEqual(ids[1], ids[2]);
});

test('收不到待办编号时不把成功状态当成已交付', async () => {
  const api = documentApi(async () => ({ ok: true, async json() { return {}; } }));
  await assert.rejects(api.post('/todos', { title: '取夹子' }), /回执/);
});

test('补一条只在写入成功后反馈，提醒命令独立播放，不新增待办', async () => {
  const controls = { '#todoTitle': { value: '核对' }, '#todoDeadline': { value: '' }, '#todoGap': { value: '' } };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: s => controls[s] });
  const played = [];
  let requests = 0;
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    growth: { intimacy: 90 },
    director: { playFeedback(id, score) { played.push([id, score]); } },
    api: { async post() { if (++requests === 1) throw Error('offline'); } },
    loadGrowth() {}, loadTodos() {}
  });
  await assert.rejects(app.addTodo(), /offline/);
  assert.deepEqual(played, []);
  await app.addTodo();
  app.onShellCommand({ type: 'due-reminder' });
  assert.deepEqual(played, [['note',90], ['alarm',90]]);
  assert.equal(requests, 2);
});

test('本地拆解服务异常时保留原文，页面不把聊天片段冒充待办', async () => {
  const controls = { '#noticeText': { value: '旧照片。无须回复。' }, '#parseStatus': {} };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: (selector) => controls[selector] });
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    machine: { state: 'notice', transition() {} },
    api: { async post() { throw new Error('连接中断'); } },
    showView() {}, setBubble() {}, renderTodoStrip() {}, renderChecklist() {},
    setNoticeBusy(value) { this.noticeBusy = value; }
  });
  await app.parseNotice();
  assert.equal(app.checklist.length, 0);
  assert.equal(controls['#noticeText'].value, '旧照片。无须回复。');
  assert.match(controls['#parseStatus'].textContent, /拆解失败.*原文/s);
  assert.equal(app.noticeBusy, false);
});

test('中文输入法选词时不发送聊天，完成输入后回车发送', () => {
  const input = Object.assign(new EventTarget(), { value: '提交报告' });
  const send = new EventTarget();
  const controls = { '#chatInput': input, '#chatSend': send };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: (selector) => controls[selector] });
  let sent = 0;
  const app = Object.assign(Object.create(DeskpetApp.prototype), { sendChat: () => { sent += 1; } });
  app.bindChat();
  const enter = (isComposing, keyCode) => input.dispatchEvent(Object.assign(
    new Event('keydown', { cancelable: true }), { key: 'Enter', isComposing, keyCode }
  ));
  assert.equal(enter(true, 13), true);
  assert.equal(enter(false, 229), true);
  assert.equal(sent, 0);
  assert.equal(enter(false, 13), false);
  assert.equal(sent, 1);
});

test('规则回复的原因单独展示，不混入下一轮对话', () => {
  const log = { append(item) { this.item = item; } };
  const { DeskpetApp } = documentRenderer(undefined, {
    querySelector: () => log,
    createElement: () => ({ children: [], append(item) { this.children.push(item); } })
  });
  const app = Object.assign(Object.create(DeskpetApp.prototype), { chatTurns: [] });
  app.finishChatTurn({ text: '好累' }, '歇一会儿吧。', '模型开关=关');
  const [reply, status] = log.item.children;
  assert.equal(reply.textContent, '歇一会儿吧。');
  assert.ok(status?.title.includes('模型开关=关'));
  assert.equal(app.chatTurns[1].content, reply.textContent);
});

test('Agent 无法连接时仍能展示本地安慰和独立的降级原因', async () => {
  const input = { value: '今天有点难过', focus() {} };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => input });
  const bubbles = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    agentMode: true, chatTurns: [], chatSession: 'agent',
    api: { async post() {
      return { status: 'degraded', source: 'rule', reply: '我听着呢。', mood: 'concerned', degrade_reason: '缺少 Key' };
    } },
    setChatPinned() {}, updateChatSend() {}, appendChat(...args) { bubbles.push(args); },
    renderGrowth() {}, showChatTyping() {}, clearChatTyping() {}, beginThinking() {}, endThinking() {},
    director: { play() {} }, resolveApprovals: async result => result
  });
  await app.sendChat();
  assert.deepEqual(bubbles.at(-1), ['pet', '我听着呢。', '缺少 Key']);
  assert.equal(app.chatTurns.at(-1).content, '我听着呢。');
});

test('普通聊天不播种 Agent 或仅限本机的偏好', async () => {
  const input = { value: '继续', focus() {} };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => input });
  const sent = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    chatTurns: [], chatSession: 'session',
    api: { async post(path, payload) { sent.push(payload); return { data: { reply: '好' } }; } },
    setChatPinned() {}, updateChatSend() {}, appendChat() {}, renderGrowth() {}, feedback() {},
    showChatTyping() {}, clearChatTyping() {}, beginThinking() {}, endThinking() {}
  });
  app.finishChatTurn({ text: '仅在本机记住我的昵称是米粒', mode: 'chat' }, '已保存', '', true);
  app.finishChatTurn({ text: '另一段对话', mode: 'agent' }, '独立回复');
  await app.sendChat();
  assert.equal(sent[0].history.length, 0);
});

test('聊天重试沿用请求编号，历史只包含已完成的问答', async () => {
  const input = { value: '我刚下课', focus() {} };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => input });
  const sent = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    chatTurns: [], chatSession: 'session',
    api: { async post(path, payload) {
      sent.push(payload);
      if (sent.length === 1) throw Error('断开');
      return { data: { reply: '辛苦啦' } };
    } },
    setChatPinned() {}, updateChatSend() {}, appendChat() {}, renderGrowth() {}, feedback() {},
    showChatTyping() {}, clearChatTyping() {}, beginThinking() {}, endThinking() {}
  });
  await app.sendChat();
  await app.sendChat();
  input.value = '刚才说了啥';
  await app.sendChat();
  assert.equal(sent[0].request_id, sent[1].request_id);
  assert.deepEqual(sent.map(turn => Array.from(turn.history, item => item.content)),
    [[], [], ['我刚下课', '辛苦啦']]);
});

for (const agentMode of [false, true]) {
  test(`断开的成功响应保留原轮编号，用户改写后再发属新轮 · ${agentMode}`, async () => {
    const input = Object.assign(new EventTarget(), { value: '等风来', focus() {} });
    const send = new EventTarget();
    const { DeskpetApp } = documentRenderer(undefined, { querySelector: k => k === '#chatInput' ? input : send });
    const ids = [], bubbles = [];
    const app = Object.assign(Object.create(DeskpetApp.prototype), {
      agentMode, chatTurns: [], chatSession: 's', api: { async post(path, payload) {
        ids.push(payload.request_id);
        if (ids.length < 3) return {};
        return { status: 'ok', reply: '好呀', data: { reply: '好呀' } };
      } },
      setChatPinned() {}, updateChatSend() {}, appendChat(role, text) { bubbles.push([role, text]); },
      renderGrowth() {}, feedback() {}, showChatTyping() {}, clearChatTyping() {}, beginThinking() {}, endThinking() {}
    });
    app.bindChat();
    await app.sendChat();
    assert.equal(input.value, '等风来');
    assert.equal(app.chatTurns.length, 0);
    await app.sendChat();
    assert.equal(ids[0], ids[1]);
    input.value = '';
    input.dispatchEvent(new Event('input'));
    input.value = '等风来';
    input.dispatchEvent(new Event('input'));
    await app.sendChat();
    assert.notEqual(ids[1], ids[2]);
    assert.equal(app.chatTurns.length, 2);
    assert.equal(bubbles.filter(([role]) => role === 'user').length, 2);
  });
}

test('当前清单可见但不进入下一次历史播种', () => {
  const { DeskpetApp } = documentRenderer();
  const seen = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    chatTurns: [], appendChat(role, reply) { seen.push(reply); }
  });
  app.finishChatTurn({ text: '抬头看', mode: 'chat' }, '星星');
  app.finishChatTurn({ text: '查看待办', mode: 'chat' }, '虚构清单标题', '', false, false);
  assert.equal(seen.at(-1), '虚构清单标题');
  assert.deepEqual(app.chatTurns.map(t => t.content), ['抬头看', '星星']);
});

test('长消息和 Agent 回答不会令下一轮普通聊天的历史超过接口上限', async () => {
  const input = { value: '星'.repeat(450), focus() {} };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => input });
  const sent = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    agentMode: true, chatTurns: [], chatSession: 'session',
    api: { async post(path, payload) {
      sent.push(payload);
      return { status: 'ok', reply: '🌟'.repeat(500), data: { reply: '好的' } };
    } },
    setChatPinned() {}, updateChatSend() {}, appendChat() {}, renderGrowth() {}, feedback() {},
    showChatTyping() {}, clearChatTyping() {}, beginThinking() {}, endThinking() {},
    resolveApprovals: async result => result
  });
  await app.sendChat();
  app.agentMode = false;
  input.value = '继续';
  await app.sendChat();
  assert.equal(sent[0].message.length, 450);
  assert.ok(sent[1].history.every(t => Array.from(t.content).length <= 400));
});

for (const [mode, route] of [['普通', '/chat'], ['Agent', '/agent/chat']]) {
  test(`${mode}聊天连续触发发送时只发出一次请求`, async () => {
    const input = { value: '帮我回顾今天的待办', focus() {} };
    const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => input });
    const sent = [];
    let finish;
    const response = new Promise((resolve) => { finish = resolve; });
    const app = Object.assign(Object.create(DeskpetApp.prototype), {
      agentMode: route !== '/chat', chatTurns: [], chatSession: 'test-session',
      api: { post(path, payload) { sent.push([path, payload.message]); return response; } },
      setChatPinned() {}, updateChatSend() {}, appendChat() {}, renderGrowth() {},
      showChatTyping() {}, clearChatTyping() {}, beginThinking() {}, endThinking() {},
      resolveApprovals: async (result) => result
    });
    const first = app.sendChat();
    const second = app.sendChat();
    assert.deepEqual(sent, [[route, '帮我回顾今天的待办']]);
    finish({ status: 'ok', data: { reply: '还有两项待办' }, reply: '还有两项待办' });
    await Promise.all([first, second]);
    assert.equal(app.chatBusy, false);
  });
}

test('确认失败保留通知和原确认编号，保存成功后即使刷新失败也清空通知', async () => {
  const controls = {
    '#confirmChecklist': { disabled: false },
    '#noticeText': { value: '原通知' },
    '#noticeFile': { value: 'notice.pdf' },
    '#noticeFileName': { textContent: 'notice.pdf' },
    '#removeNoticeFile': { hidden: false },
    '#parseStatus': { textContent: '拆解完成' }
  };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: (selector) => controls[selector] });
  const posts = [];
  const messages = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    noticeFile: new File(['notice'], 'notice.pdf'),
    checklist: [
      { text: '上传签字版报告', category: 'deliverable', deadline_hint: '2027-01-05T20:00:00+08:00' },
      { text: '备份数据', category: 'other', time_hint: '1 月 6 日下午' }
    ],
    api: { async post(url, payload) {
      assert.equal(url, '/notice/confirm');
      posts.push(payload);
      if (posts.length === 1) throw new Error('连接中断');
    } },
    machine: { state: 'notice' },
    async loadTodos() { throw new Error('刷新失败'); },
    loadGrowth() {}, renderChecklist() {}, updateBubbleSummary() {},
    toast(message) { messages.push(message); },
    setNoticeBusy(busy) { this.noticeBusy = busy; }
  });
  await app.confirmChecklist();
  assert.equal(app.checklist.length, 2);
  assert.equal(controls['#noticeText'].value, '原通知');
  assert.equal(controls['#noticeFile'].value, 'notice.pdf');
  assert.match(messages[0], /可重试/);
  await app.confirmChecklist();
  assert.equal(posts.length, 2);
  assert.equal(posts[0], posts[1]);
  assert.ok(posts[0].confirmation_id);
  assert.equal(posts[0].deadline_override, undefined);
  assert.deepEqual(JSON.parse(JSON.stringify(posts[0].items)), [
    { text: '上传签字版报告', category: 'deliverable', deadline_hint: '2027-01-05T20:00:00+08:00', time_hint: null },
    { text: '备份数据', category: 'other', deadline_hint: null, time_hint: '1 月 6 日下午' }
  ]);
  assert.equal(app.checklist.length, 0);
  assert.equal(app.checklistConfirmation, null);
  assert.equal(app.noticeFile, null);
  assert.equal(controls['#noticeText'].value, '');
  assert.equal(controls['#noticeFile'].value, '');
  assert.equal(controls['#noticeFileName'].textContent, '');
  assert.equal(controls['#parseStatus'].textContent, '');
  assert.match(messages[1], /已保存.*刷新失败/);
});

test('通知的文件选择器同时开放照片和原有文档格式', () => {
  const page = fs.readFileSync(path.resolve(__dirname, '../../apps/deskpet/desktop/renderer/index.html'), 'utf8');
  const chooser = page.match(/<input\b[^>]*\bid="noticeFile"[^>]*>/)?.[0];
  const types = chooser?.match(/\baccept="([^"]+)"/)?.[1].split(',');
  assert.deepEqual(types?.sort(), ['.docx', '.jpeg', '.jpg', '.pdf', '.png', '.txt']);
  assert.match(page, /id="noticeDropZone"[^>]*>\s*<textarea[^>]*placeholder="粘贴通知，或把文件、图片拖到这里…"/);
  assert.doesNotMatch(page, /noticeSamples/);
});

test('拖放和选择文件共用验证流程，忙碌时保留原文件和进度', () => {
  const ids = ['noticeDropZone', 'noticeText', 'noticeFile', 'chooseNoticeFile', 'noticeFileName', 'removeNoticeFile', 'parseStatus'];
  const controls = Object.fromEntries(ids.map((id) => [`#${id}`, new EventTarget()]));
  const document = Object.assign(new EventTarget(), { querySelector: (selector) => controls[selector] });
  const zone = controls['#noticeDropZone'];
  const active = new Set();
  zone.classList = { add: (key) => active.add(key), remove: (key) => active.delete(key) };
  zone.contains = (target) => target === controls['#noticeText'];
  const input = controls['#noticeFile'];
  input.accept = '.pdf,.docx,.txt,.png,.jpg,.jpeg';
  const { DeskpetApp } = documentRenderer(undefined, document);
  const app = Object.assign(Object.create(DeskpetApp.prototype), { renderChecklist() {} });
  app.bindNoticeFiles();

  const picture = new File(['image'], '截图.PNG');
  const pdf = new File(['document'], '会议通知.pdf');
  const drag = (target, type, files = [picture], types = ['Files'], relatedTarget = null) => {
    const event = Object.assign(new Event(type, { cancelable: true }), {
      dataTransfer: { files, types }, relatedTarget
    });
    target.dispatchEvent(event);
    return event;
  };

  assert.equal(drag(zone, 'dragover', [], ['text/plain']).defaultPrevented, false);
  assert.equal(drag(zone, 'dragover').dataTransfer.dropEffect, 'copy');
  assert.ok(active.size);
  drag(zone, 'dragleave', [], ['Files'], controls['#noticeText']);
  assert.ok(active.size);
  assert.equal(drag(zone, 'drop').defaultPrevented, true);
  assert.equal(app.noticeFile, picture);
  assert.equal(controls['#noticeFileName'].textContent, '截图.PNG');
  assert.equal(active.size, 0);

  drag(zone, 'drop', [picture, pdf]);
  assert.equal(app.noticeFile, picture);
  assert.match(controls['#parseStatus'].textContent, /一个文件/);
  drag(zone, 'drop', [new File(['bad'], '通知.exe')]);
  assert.equal(app.noticeFile, picture);
  assert.match(controls['#parseStatus'].textContent, /PNG/);

  app.noticeBusy = true;
  controls['#parseStatus'].textContent = '正在读取文件';
  assert.equal(drag(zone, 'dragover', [pdf]).dataTransfer.dropEffect, 'none');
  drag(zone, 'drop', [pdf]);
  assert.equal(app.noticeFile, picture);
  assert.equal(controls['#parseStatus'].textContent, '正在读取文件');
  app.noticeBusy = false;

  input.files = [pdf];
  input.dispatchEvent(new Event('change'));
  assert.equal(app.noticeFile, pdf);
  drag(zone, 'drop', [picture]);
  assert.equal(app.noticeFile, picture);
  controls['#removeNoticeFile'].dispatchEvent(new Event('click'));
  assert.equal(app.noticeFile, null);
  assert.equal(controls['#noticeText'].disabled, false);
  assert.equal(drag(document, 'drop').defaultPrevented, true);
  assert.equal(app.noticeFile, null);
});

test('软截止保留来源，分段日期各自标注，不开启提醒', () => {
  const { DeskpetApp } = documentRenderer();
  const app = Object.create(DeskpetApp.prototype);
  app.loadChecklist({ data: { items: [{ text: '交稿', time_hint: '2028-02-29 14:00 之前' }] },
    item_meta: [{ time_facts: [{ role: 'deadline', anchor_kind: 'received' }] }] });
  assert.equal(app.checklist[0].timeLabel, '截止');
  assert.equal(app.checklist[0].anchor, '按粘贴日');
  assert.ok(!app.checklist[0].deadline_hint);
});

test('按卡片保存来源、安排和已编辑事项，删除相邻项后不串位', async () => {
  const control = { disabled: false };
  const { DeskpetApp } = documentRenderer(undefined, { querySelector: () => control });
  const app = Object.create(DeskpetApp.prototype);
  app.loadChecklist({
    data: { items: [
      { text: '原第一项' },
      { text: '明早请把展板放到西厅', time_hint: '2027-01-01 早上', category: 'other' }
    ] },
    extraction_stats: { model_retained: 1 },
    item_meta: [
      { item_id: 'r0', action_text: '整理资料', origin: 'rules' },
      { item_id: 'm3', action_text: '把展板放到西厅', origin: 'model',
        time_facts: [{ role: 'schedule', anchor_kind: 'received' }] }
    ]
  });
  const removed = app.checklist.shift();
  assert.equal(removed.origin, '规则补充');
  const item = app.checklist[0];
  assert.equal(item.item_id, 'm3');
  assert.equal(item.origin, '模型提取');
  assert.equal(item.text, '把展板放到西厅');
  item.text = '把展板放到东厅';
  let payload;
  Object.assign(app, { api: { async post(_, body) { payload = body; throw Error('offline'); } },
    setNoticeBusy() {}, toast() {} });
  await app.confirmChecklist();
  assert.equal(payload.items[0].text, '把展板放到东厅');
  assert.equal(payload.items[0].time_hint, '2027-01-01 早上');
  assert.equal(payload.items[0].deadline_hint, null);
});

test('待办同时展示执行安排和独立截止', () => {
  const { todoTiming } = documentRenderer();
  const both = todoTiming({ deadline: '2027-01-04T12:00:00+08:00', time_hint: '2027-01-02 早上' });
  assert.match(both, /截止 · /);
  assert.match(both, /安排 · 2027-01-02 早上/);
});

test('待办时间区分明确截止、日期安排和旧版标题中的日期', () => {
  const { todoTiming } = documentRenderer();
  assert.match(todoTiming({ deadline: '2026-12-11T16:00:00+08:00' }), /^截止 · /);
  assert.equal(todoTiming({ time_hint: '2026-12-16 之前' }), '时间安排 · 2026-12-16 之前');
  const oldTravelTitle = '到车站乘车（2026-12-17）';
  assert.equal(todoTiming({ source: 'notice', title: oldTravelTitle, gap: oldTravelTitle }), '时间安排 · 2026-12-17');
  assert.equal(todoTiming({ source: 'notice', title: oldTravelTitle, gap: '' }), '无截止时间');
  const oldHandoffTitle = '留登记单（本周五（2026-12-11）下午四点前留在前台）';
  assert.equal(todoTiming({ source: 'notice', title: oldHandoffTitle, gap: oldHandoffTitle }),
    '时间安排 · 2026-12-11 下午四点前');
  assert.equal(todoTiming({ source: 'manual', title: '整理存档' }), '无截止时间');
});

test('通知标题只保留动作和必要信息，有时间栏时去掉重复时间', () => {
  const { noticeActionTitle } = documentRenderer();
  assert.equal(noticeActionTitle('在下周三之前买好去东星湖公园的车票（2026-12-16 之前）', true),
    '买好去东星湖公园的车票');
  assert.equal(noticeActionTitle('下周四去车站乘车（前往东星湖公园）（2026-12-17）', true),
    '去车站乘车，前往东星湖公园');
  assert.equal(noticeActionTitle('把签过字的纸质借用登记单（用上学期那张空白表）留在图书馆前台，供小明周五下午四点取走（本周五（2026-12-11）下午四点前留在前台）', true),
    '把签过字的纸质借用登记单留在图书馆前台，用上学期那张空白表');
  assert.equal(noticeActionTitle('补全紧急联系人并在明天傍晚六点前私发给小明', true),
    '补全紧急联系人并私发给小明');
  assert.equal(noticeActionTitle('周五之前提交报告（PDF，单面打印）', false),
    '周五之前提交报告，PDF，单面打印');
  assert.equal(noticeActionTitle('提交材料（2026-12-16之前须附签字页）', true),
    '提交材料，须附签字页');
});

test('文档上传流分块时保留中文文件名、进度和最终结果', async () => {
  const file = new File(['请上传实验报告'], '报告 & 时间.txt');
  const progress = { type: 'progress', stage: 'extract', processed: 1, total: 2, location: '第 1 页' };
  const result = {
    type: 'result', mode: 'rules', degraded: true, degrade_reason: '模型输出达到上限，已重试',
    data: { items: [{ text: '提交报告', source: '第 2 页' }] }
  };
  const wire = Buffer.from(JSON.stringify(progress) + '\n' + JSON.stringify(result));
  const split = wire.indexOf(Buffer.from('页')) + 1;
  const api = documentApi(async (url, options) => {
    assert.equal(url, '/api/notice/document?filename=%E6%8A%A5%E5%91%8A+%26+%E6%97%B6%E9%97%B4.txt&mode=agent');
    assert.equal(options.headers['X-User-Id'], 'local-user');
    assert.equal(options.headers['Content-Type'], 'application/octet-stream');
    assert.equal(options.body, file);
    return new Response(new ReadableStream({
      start(controller) {
        controller.enqueue(wire.subarray(0, split));
        controller.enqueue(wire.subarray(split));
        controller.close();
      }
    }));
  });
  const updates = [];
  const parsed = await api.parseNoticeDocument(file, 'agent', (event) => updates.push(event));
  assert.deepEqual(JSON.parse(JSON.stringify(updates)), [progress]);
  assert.deepEqual(JSON.parse(JSON.stringify(parsed)), result);
});

test('服务在文档处理中报错时展示具体原因', async () => {
  const api = documentApi(async () => new Response('{"type":"error","message":"无法读取加密 PDF"}\n'));
  await assert.rejects(
    api.parseNoticeDocument(new File(['PDF'], 'notice.pdf'), 'standard', () => {}),
    /无法读取加密 PDF/
  );
});

test('需核对的卡片保留小字提示，删除后只提交剩余事项，无额外勾选', async () => {
  const nodes = [];
  const controls = { '#confirmChecklist': {}, '#checklist': { replaceChildren() {} },
    '#checklistHelp': {}, '#addChecklistItem': { focus() {} } };
  const { DeskpetApp } = documentRenderer(undefined, {
    querySelector: key => controls[key], querySelectorAll: () => [],
    createDocumentFragment: () => ({ append() {} }),
    createElement(tag) {
      const node = { tag, append() {}, setAttribute() {}, remove() {},
        addEventListener(event, handler) { this[event] = handler; } };
      nodes.push(node);
      return node;
    }
  });
  const posts = [];
  const app = Object.assign(Object.create(DeskpetApp.prototype), {
    checklist: [{text:'提交票据'}, {text:'领取钥匙', needs_review:true}],
    checklistReady: true, api: { async post(url, data) { posts.push(data); return {created:[{}]}; } },
    machine: {state:'notice'}, setNoticeBusy() {}, loadTodos() {}, loadGrowth() {},
    clearNotice() { this.resetChecklist(); }, renderTodoStrip() {}, feedback() {}, toast() {},
    pendingTodos() {return [];}, setBubble() {}, reminderLine() {}, nearestDeadline() {}, showView() {}
  });
  app.renderChecklist();
  assert.ok(nodes.some(n => n.tag === 'small' && n.textContent.includes('请核对原文')));
  assert.ok(!nodes.some(n => n.type === 'checkbox'));
  assert.equal(controls['#confirmChecklist'].textContent,'加入待办（2）');
  nodes.find(n => n.className === 'danger check-delete').click();
  assert.equal(posts.length, 0);
  assert.equal(controls['#confirmChecklist'].textContent,'加入待办（1）');
  await app.confirmChecklist();
  assert.equal(posts.length, 1);
  assert.equal(posts[0].items.length, 1);
  assert.equal(posts[0].items[0].text, '领取钥匙');
  assert.equal(app.checklist.length, 0);
  assert.equal(app.checklistConfirmation, null);
});

test('否定、引用、审批和路径中的动词不能直接触发本地动作', () => {
  const intents = require('../../apps/deskpet/desktop/renderer/intents.js');
  const site = 'https://github.com/open-source';
  assert.equal(intents.detectOpenIntent('请打开 ' + site).allowed, true);
  for (const text of ['请不要打开 ', '我没说要打开 ', '示例：打开 ', '等待审批后打开 ', '仅记录 ', 'do not open ']) {
    assert.equal(intents.detectOpenIntent(text + site), null);
  }
  assert.equal(intents.detectOpenIntent('打开 ' + site + '，算了别开'), null);
  assert.equal(intents.detectTaskIntent('先不要导出'), null);
  assert.equal(intents.detectTaskIntent('帮我导出').kind, 'doc');
});

test('审批窗超时关闭并释放请求，迟到的确认无效', async () => {
  const main = fs.readFileSync(path.resolve(__dirname, '../../apps/deskpet/desktop/main.js'), 'utf8');
  const code = main.slice(main.indexOf('function openApprovalDialog('), main.indexOf('// Key 输入框'));
  const pendingApprovals = new Map();
  let fire;
  let closed = false;
  class Dialog extends require('node:events').EventEmitter {
    webContents = this;
    setMenuBarVisibility() {}
    async loadFile() {}
    isDestroyed() { return closed; }
    destroy() { closed = true; this.emit('closed'); }
  }
  const open = vm.runInNewContext(code + '\nopenApprovalDialog', {
    BrowserWindow: Dialog, mainWindow: null, pendingApprovals, path, __dirname, crypto: webcrypto,
    setTimeout: (fn,ms) => { assert.equal(ms,60000); fire = fn; return 1; },
    clearTimeout: () => {}
  });
  const result = open({ action_requests:[{}] });
  const finish = [...pendingApprovals.values()][0];
  assert.equal(typeof fire, 'function');
  fire();
  finish([{type:'approve'}]);
  assert.equal(await result, null);
  assert.equal(closed, true);
  assert.equal(pendingApprovals.size, 0);
});

test('协作故事邀请不进入游戏捷径，原快捷命令保持可用', () => {
  const intents = require('../../apps/deskpet/desktop/renderer/intents.js');
  for (const text of ['陪我玩故事接龙，你先来。', '陪我玩一人一句讲故事', '来玩个游戏，故事接龙']) {
    assert.equal(intents.detectTaskIntent(text), null);
  }
  assert.equal(intents.detectTaskIntent('陪我玩一局').kind, 'play');
  assert.equal(intents.detectTaskIntent('写一份报告').kind, 'doc');
});

test('重排后依来源和动作保留清空、手填和删除，不能串到同一引文的另一项', () => {
  const { DeskpetApp } = documentRenderer();
  const app = Object.create(DeskpetApp.prototype);
  const titles = ['备份目录', '核对目录', '装订目录'];
  const preview = order => app.projectChecklist({
    data: { items: order.map(i => ({ text: titles[i], deadline_hint: '2031-04-04T17:00:00+08:00' })) },
    item_meta: order.map((i, pos) => ({ item_id: 'm1.' + pos, origin: 'model',
      action_text: titles[i], action_key: i === 2 ? 'b' : 'a' }))
  });
  app.draftBase = preview([0, 1, 2]);
  app.checklist = [{ ...app.draftBase[0], deadline_hint: null }, { ...app.draftBase[2], text: '装订两本' },
    { item_id: 'manual', text: '自行补充' }];
  const merged = app.mergeDraft(preview([2, 1, 0]), true);
  assert.equal(merged.length, 3);
  assert.equal(merged[0].text, '装订两本');
  assert.equal(merged[1].text, titles[0]);
  assert.equal(merged[1].deadline_hint, null);
  assert.equal(merged[2].text, '自行补充');
  assert.equal(app.mergeDraft(preview([2, 1]), true), null);
  assert.equal(app.mergeDraft([], true), null);
});

test('协作接龙和真实游戏入口保持分离', () => {
  const intents = require('../../apps/deskpet/desktop/renderer/intents.js');
  assert.equal(intents.detectTaskIntent('陪我玩个接龙，你先说一句'), null);
  assert.equal(intents.detectTaskIntent('陪我玩一局').kind, 'play');
});
