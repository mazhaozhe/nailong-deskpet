// 会话 5：动作调度层（renderer/actions.js）的单元测试。
// 取代原来那份桌宠 UI 单测（小游戏已下架），覆盖：
//   1. 动作键表可枚举且 ≥8 态，优先级单调、anim 都在 manifest 里真实存在；
//   2. 优先级冲突 ≥3 组（思考中收到 mood / 被提起时来任何请求 / 高优先级抢占低优先级）；
//   3. ttl 到期回落 idle，release(source) 精确释放；
//   4. 同键续期不重置帧（不重复 switchTo，避免视觉抖动）。
const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const RENDERER = path.resolve(__dirname, '../../apps/deskpet/desktop/renderer');
const source = fs.readFileSync(path.join(RENDERER, 'actions.js'), 'utf8');
const manifest = JSON.parse(
  fs.readFileSync(path.resolve(__dirname, '../../apps/deskpet/desktop/assets/nailong/manifest.json'), 'utf8')
);

test('扩展图集不可用时，六档互动仍可使用原图集编排', () => {
  const code = fs.readFileSync(path.join(RENDERER, 'choreography.js'), 'utf8');
  const poses = vm.runInNewContext(code + '\nPetMotion.poses');
  const originals = new Set(manifest.animations.flatMap(anim => anim.frames.map(frame => frame.name)));
  for (const track of Object.values(poses)) {
    assert.equal(track[0][0], 0);
    assert.equal(track.at(-1)[0], 1);
    track.forEach(([time, frame], index) => {
      assert.ok(originals.has(frame), frame);
      if (index) assert.ok(time > track[index - 1][0]);
    });
  }
  const { director } = setup();
  const firstPoses = new Set();
  for (const kind of ['welcome', 'sit', 'companion', 'list_clear', 'bedtime', 'anniversary']) {
    director.reset();
    assert.ok(director.playInteraction(kind));
    firstPoses.add(director.active.motion);
    for (const stage of director.active.interaction.stages) assert.ok(poses[stage.motion]);
  }
  assert.equal(firstPoses.size, 6);
});

function setup() {
  let clock = 0;
  const context = { window: {}, performance: { now: () => clock } };
  vm.runInNewContext(source, context);
  const pet = {
    calls: [],
    holds: [],
    modes: [],
    animationDuration(key) {
      const animation = manifest.animations.find((entry) => entry.key === key);
      return animation.frames.length * 1000 / animation.fps;
    },
    switchTo(key, mode) { this.calls.push(key); this.modes.push(mode); return true; },
    setHold(value) { this.holds.push(value); }
  };
  const scene = { dataset: {} };
  const Director = context.window.ActionDirector;
  const director = new Director({ pet, scene, now: () => clock });
  const advance = (ms) => { clock += ms; };
  return { director, pet, scene, advance, Director };
}

test('明确的关怀表情不被通用成长片段替换，阅读中不补播', () => {
  const { director, pet } = setup();
  pet.clip = id => ({ id, duration: 1234 });
  director.playFeedback('chat', 90, { expression: 'sit' });
  assert.equal(pet.calls.at(-1), 'sit');
  assert.equal(director.active.motion, null);
  director.playFeedback('scan', 90, { reading: true });
  assert.equal(director.playFeedback('chat', 90, { expression: 'celebrate' }), false);
  assert.equal(director.pending, null);
});

test('动作键表至少 8 态，优先级单调，且全部 anim 都在 manifest 里', (t) => {
  const { director } = setup();
  const table = director.describe();
  assert.ok(table.length >= 8, `动作键只有 ${table.length} 个`);
  const keys = table.map((item) => item.key);
  for (const required of ['idle', 'thinking', 'lifted', 'land', 'work', 'celebrate', 'wave', 'sleep', 'shy']) {
    assert.ok(keys.includes(required), `缺少动作键 ${required}`);
  }
  const anims = new Set(manifest.animations.map((item) => item.key));
  for (const item of table) {
    assert.ok(anims.has(item.anim), `${item.key} 指向的动画 ${item.anim} 不在 manifest 里`);
    assert.equal(typeof item.ttl, 'number');
  }
  const byKey = Object.fromEntries(table.map((item) => [item.key, item.priority]));
  assert.ok(byKey.lifted === Math.max(...table.map((i) => i.priority)), 'lifted 必须是最高优先级');
  assert.ok(byKey.idle === 0, 'idle 必须是最低优先级');
  assert.ok(byKey.lifted > byKey.thinking && byKey.thinking > byKey.work, '优先级链断裂');
  assert.ok(byKey.work > byKey.celebrate && byKey.celebrate > byKey.wave, '优先级链断裂');
  assert.ok(byKey.wave > byKey.shy, '优先级链断裂');
});

test('横拖同向不重播，斜向防抖，转为上下拖不使用跑步，松手后恢复读通知', () => {
  const { director, pet, scene, advance } = setup();
  director.playFeedback('scan', 0, { reading: true });
  director.drag(24, 3);
  assert.equal(director.current(), 'runRight');
  const count = pet.calls.length;
  director.drag(11, 12);
  assert.equal(pet.calls.length, count);
  director.drag(-18, -3);
  assert.equal(director.current(), 'runLeft');
  assert.equal(pet.calls.at(-1), 'run');
  director.drag(-2, -18);
  assert.equal(director.active.motion, 'dangle');
  director.drag(2, 16);
  assert.equal(director.active.motion, 'descend');
  assert.equal(scene.dataset.pose, 'pose-lowered');
  assert.notEqual(pet.calls.at(-1), 'run');
  director.endDrag();
  assert.equal(director.current(), 'land');
  advance(800);
  director.tick();
  assert.equal(director.active.source, 'read-notice');
});

test('横拖停住时收脚，继续拖时恢复，松手不再触发暂停', () => {
  const { director, advance } = setup();
  director.drag(-10, 0);
  advance(250);
  director.tick();
  assert.equal(director.current(), 'grabbed');
  director.drag(8, 0);
  assert.equal(director.current(), 'runRight');
  director.endDrag();
  advance(250);
  director.tick();
  assert.equal(director.current(), 'land');
  advance(600);
  director.tick();
  assert.equal(director.current(), 'idle');
});

test('冲突一：思考态占用时 mood 请求进队列，不抢帧', () => {
  const { director, pet } = setup();
  assert.equal(director.play('thinking', { source: 'chat' }), true);
  pet.calls.length = 0;
  assert.equal(director.play('shy', { priority: director.constructor.PRIORITY.MOOD, source: 'chat-mood' }), false);
  assert.equal(director.current(), 'thinking');
  assert.deepEqual(pet.calls, [], '低优先级请求不许触碰渲染层');
  // 思考结束 → 排队的那条接上
  director.release('chat');
  assert.equal(director.current(), 'shy');
});

test('冲突二：被提起来期间任何请求都进队列，lifted 不被顶掉', () => {
  const { director } = setup();
  director.play('lifted', { source: 'drag' });
  assert.equal(director.play('thinking', { source: 'chat' }), false);
  assert.equal(director.play('celebrate', { source: 'doc' }), false);
  assert.equal(director.current(), 'lifted');
  // 松手：同源接管（land 顶掉自己占着的 lifted），落地后回落到排队里优先级最高的 celebrate
  assert.equal(director.play('land', { ttl: 300, source: 'drag' }), true);
  assert.equal(director.current(), 'land');
  director.tick(1000);
  // 队列只留优先级最高的那一条：thinking(60) 挤掉了 celebrate(40)
  assert.equal(director.current(), 'thinking', '落地后应接上队列里优先级最高的动作');
});

test('冲突三：高优先级当场抢占低优先级（干活中要思考）', () => {
  const { director, pet } = setup();
  director.play('work', { source: 'export' });
  assert.equal(director.current(), 'work');
  pet.calls.length = 0;
  assert.equal(director.play('thinking', { source: 'chat' }), true);
  assert.equal(director.current(), 'thinking');
  assert.deepEqual(pet.calls, ['sit'], 'thinking 必须落到 sit 帧');
});

test('ttl 到期自动回落 idle，未到期不动', () => {
  const { director, pet, advance } = setup();
  director.play('work', { ttl: 1000, source: 'export' });
  advance(999);
  assert.equal(director.tick(), false);
  assert.equal(director.current(), 'work');
  advance(1);
  assert.equal(director.tick(), true);
  assert.equal(director.current(), 'idle');
  assert.equal(pet.calls[pet.calls.length - 1], 'idle');
  assert.equal(pet.holds[pet.holds.length - 1], false, '回 idle 时要交还控制权');
});

test('release 只放掉自己来源的动作，不误伤别的来源', () => {
  const { director } = setup();
  director.play('thinking', { source: 'chat' });
  assert.equal(director.release('agent'), false);
  assert.equal(director.current(), 'thinking');
  assert.equal(director.release('chat'), true);
  assert.equal(director.current(), 'idle');
  assert.equal(director.current(), 'idle');
});

test('同一动作重复请求只续期，不重复切帧（防抖动）', () => {
  const { director, pet, advance } = setup();
  director.play('thinking', { ttl: 1000, source: 'chat' });
  pet.calls.length = 0;
  advance(500);
  director.play('thinking', { ttl: 4000, source: 'chat' });
  assert.deepEqual(pet.calls, [], '同键续期不该再调 switchTo');
  advance(3999);
  assert.equal(director.tick(), false, '续期后应按新 ttl 计算');
});

test('场景容器暴露 data-action / data-pose，验收可直接查 DOM', () => {
  const { director, scene } = setup();
  director.play('lifted', { source: 'drag' });
  assert.equal(scene.dataset.action, 'lifted');
  assert.equal(scene.dataset.pose, 'pose-lifted');
  director.reset();
  assert.equal(scene.dataset.action, 'idle');
  assert.equal(scene.dataset.pose, undefined);
});

test('未知动作键直接拒绝，不污染当前状态', () => {
  const { director } = setup();
  director.play('work', { source: 'export' });
  assert.equal(director.play('fly-to-moon'), false);
  assert.equal(director.current(), 'work');
});

test('历史记录保留最近切换，便于验收抽查', () => {
  const { director } = setup();
  director.play('thinking', { source: 'chat' });
  director.reset();
  const keys = [...director.history].map((item) => item.key);
  assert.deepEqual(keys.slice(-2), ['thinking', 'idle']);
  assert.ok(director.history.length <= 20);
});

test('问候先东张西望，再挥手一轮，最后回到待机', () => {
  const { director, pet, advance } = setup();
  assert.equal(director.playInteraction('welcome'), true);
  assert.equal(pet.calls.at(-1), 'idle2');
  assert.equal(pet.modes.at(-1), 'once');
  advance(1714);
  assert.equal(director.tick(), false);
  advance(1);
  assert.equal(director.tick(), true);
  assert.equal(pet.calls.at(-1), 'wave');
  advance(1143);
  director.tick();
  assert.equal(director.current(), 'idle');
});

test('晚安打完哈欠后保持睡姿，激活一次就唤醒', () => {
  const { director, pet, advance } = setup();
  director.playInteraction('bedtime');
  assert.equal(pet.calls.at(-1), 'idle4');
  advance(2667);
  director.tick();
  assert.equal(pet.calls.at(-1), 'sleep');
  assert.equal(pet.modes.at(-1), 'hold-last');
  advance(60000);
  assert.equal(director.tick(), false);
  assert.equal(director.current(), 'sleep');
  assert.equal(director.wakeInteraction(), true);
  assert.equal(director.active.motion, 'wake');
  advance(920);
  director.tick();
  assert.equal(director.current(), 'idle');
  assert.equal(director.wakeInteraction(), false);
});

test('真实任务打断陪做，即使两者正在用同一组 work 帧', () => {
  const { director, pet, scene, advance } = setup();
  director.playInteraction('companion');
  assert.equal(scene.dataset.interaction, 'companion');
  assert.equal(director.play('work', { source: 'checklist', ttl: 500 }), true);
  assert.equal(scene.dataset.interaction, undefined);
  assert.equal(pet.calls.at(-1), 'work');
  assert.equal(pet.modes.at(-1), 'loop');
  advance(500);
  director.tick();
  advance(4000);
  director.tick();
  assert.equal(director.current(), 'idle');
  assert.equal(pet.calls.includes('sit'), false, '打断后的下一段不应复活');
});

test('拖拽优先，忙时互动不进入普通动作队列', () => {
  const { director } = setup();
  director.play('lifted', { source: 'drag' });
  assert.equal(director.playInteraction('anniversary'), false);
  director.release('drag');
  assert.equal(director.current(), 'idle');
});

test('真实帧播放器在表现模式下钳住睡眠末帧，在循环模式下从头播', () => {
  const images = [];
  const canvas = {
    dataset: {},
    addEventListener() {},
    getContext() { return { clearRect() {}, drawImage(image) { images.push(image); } }; }
  };
  const context = { window: {}, performance: { now: () => 0 }, document: { hidden: false }, requestAnimationFrame() {} };
  vm.runInNewContext(fs.readFileSync(path.join(RENDERER, 'pet.js'), 'utf8'), context);
  const player = new context.window.PetController(canvas, null, () => {});
  const sleep = manifest.animations.find(({ key }) => key === 'sleep');
  player.animations.set(sleep.key, sleep);
  sleep.frames.forEach(({ name }) => player.images.set(name, name));
  player.setHold(true);
  player.switchTo('sleep', 'hold-last');
  player.tick(2700);
  assert.equal(images.at(-1), sleep.frames.at(-1).name);
  player.tick(60000);
  assert.equal(images.length, 1);
  player.switchTo('sleep', 'loop');
  player.tick(2700);
  assert.equal(images.at(-1), sleep.frames[0].name);
});

function clipPlayer(random = Math.random) {
  const draws = [];
  const canvas = { dataset: {}, addEventListener() {}, getContext: () => ({
    clearRect() {}, drawImage(...args) { draws.push(args); }, save() {}, restore() {},
    translate() {}, rotate() {}, scale() {}, fillRect() {}, strokeRect() {}, fillText() {}
  }) };
  const context = { window: {}, document: { hidden: false, createElement: () => canvas },
    Math: Object.assign(Object.create(Math), { random }), performance: { now: () => 0 }, requestAnimationFrame() {} };
  vm.runInNewContext(['choreography.js', 'pet.js'].map(file => fs.readFileSync(path.join(RENDERER, file), 'utf8')).join('\n'), context);
  const player = new context.window.PetController(canvas, null, () => {});
  player.manifest = manifest;
  player.originalFrames = new Map();
  manifest.animations.forEach(a => {
    player.animations.set(a.key, a);
    for (const frame of a.frames) {
      player.images.set(frame.name, frame.name);
      player.originalFrames.set(frame.name, { ...frame, ox: a.ox });
    }
  });
  return { player, canvas, draws };
}

test('同名基础动作跨来源仍要判断优先级，不能抢走任务或沿用旧优先级', () => {
  const { director } = setup();
  director.play('work', { source: 'task' });
  assert.equal(director.playFeedback('file', 0), false);
  assert.equal(director.active.source, 'task');
  director.release('task');
  assert.equal(director.active.source, 'feedback-file');
  assert.equal(director.active.priority, 40);
  director.play('work', { source: 'task' });
  assert.equal(director.active.priority, 50);
});

test('拖拽、思考、读通知和提醒重叠，按优先级恢复未结束的请求', () => {
  const { director, advance } = setup();
  director.playFeedback('scan', 90, { reading: true });
  director.play('thinking', { source: 'chat', motion: 'listen' });
  director.drag(20, 0);
  director.playFeedback('alarm', 90);
  director.endDrag();
  advance(800);
  director.tick();
  assert.equal(director.active.source, 'chat');
  director.release('chat');
  assert.equal(director.active.source, 'read-notice');
  director.finishReading(false);
  assert.equal(director.active.source, 'feedback-alarm');
});

test('拖拽期间任务推进只恢复最新阶段，过期或结束的请求不复活', () => {
  const { director, advance } = setup();
  director.drag(20, 0);
  director.play('thinking', { source: 'task', ttl: 2000 });
  director.play('work', { source: 'task', ttl: 2600 });
  director.play('thinking', { source: 'chat', ttl: 500 });
  director.endDrag();
  advance(800);
  director.tick();
  assert.equal(director.current(), 'work');
  assert.equal(director.active.expiresAt, 2600);
  director.release('task');
  assert.equal(director.current(), 'idle');
});

test('全部动作两两切换，核对优先级、画布、姿态、图集与收尾', t => {
  const { Director } = setup();
  const { player, canvas, draws } = clipPlayer();
  const scene = { dataset: {} };
  let clock = 0;
  const d = new Director({ pet: player, scene, now: () => clock });
  const cases = [];
  const add = (name, priority, start) => cases.push({ name, priority, start });
  for (const [key, action] of Object.entries(Director.ACTIONS)) {
    if (action.priority >= 90) continue;
    add(key, action.priority, () => d.play(key, { source: key }));
  }
  for (const [x,y] of [[-20,0],[20,0],[0,-20],[0,20]]) add('drag'+x+','+y, 100, () => d.drag(x,y));
  add('grabbed', 100, () => d.play('grabbed', { source: 'drag' }));
  add('land', 90, () => d.play('land', { source: 'drag', motion: 'settle' }));
  for (const motion of ['peek','greet','nuzzle','hide']) {
    add(motion, 30, () => d.play('wave', { source: 'activate', motion }));
  }
  add('wake', 20, () => d.play('sit', { source: 'awake', motion: 'wake' }));
  add('listen', 60, () => d.play('thinking', { source: 'chat', motion: 'listen' }));
  add('reading', 50, () => d.playFeedback('scan', 90, { reading: true }));
  for (const score of [0,90,100]) {
    for (const kind of ['welcome','sit','companion','list_clear','bedtime','anniversary']) {
      add(kind+score, 41, () => d.playInteraction(kind, { replace: true, score }));
    }
    for (const id of ['scan','file','note','insert','voice','export','edit','ask','delete','alarm','chat','done']) {
      add(id+score, 40, () => d.playFeedback(id, score));
    }
  }
  const idle = ['idle2','sit','idle3','sleep','idle4','milk-tea'];
  let checked = 0;
  for (const sheets of [true, false]) {
    player.sheets.clear();
    if (sheets) for (const filename of fs.readdirSync(path.join(RENDERER, '../assets/nailong/clips'))) {
      player.sheets.set(path.parse(filename).name, filename);
    }
    const starts = [...cases];
    // 已挥手、陪做第二段、已经睡着时，也要能接住下一个动作。
    for (const score of [0,90,100]) {
      for (const kind of ['welcome','companion','bedtime']) {
        starts.push({ name: kind+score+'/2', priority: 41, start: () => {
          d.playInteraction(kind, { score });
          clock = d.active.expiresAt;
          d.tick();
          assert.equal(d.active.interaction.index, 1);
        } });
      }
    }
    for (const key of idle) {
      if (key === 'milk-tea' && !sheets) continue;
      starts.push({ name: 'idle/'+key, priority: 0, start: () => player.switchTo(
        key === 'milk-tea' ? 'idle' : key, 'once', key === 'milk-tea' ? player.clip(key) : null) });
    }
    for (const first of starts) for (const second of cases) {
      const label = first.name + ' → ' + second.name + ' sheets=' + sheets;
      clock = 0;
      d.reset();
      draws.length = 0;
      first.start();
      player.render(110);
      const before = d.active;
      second.start();
      const sameDrag = before.source === 'drag' && second.name === 'land';
      if (second.priority < first.priority && !sameDrag) {
        assert.equal(d.active, before, label);
      } else assert.equal(d.active.priority, second.priority, label);
      player.render(150);
      assert.equal(canvas.dataset.tier, ['base','close','full'][d.active.motion?.row], label);
      assert.equal(scene.dataset.action, d.current(), label);
      assert.equal(canvas.dataset.action, (Director.ACTIONS[d.current()]?.anim ??
        (d.current() === 'yawn' ? 'idle4' : 'idle2')), label);
      assert.equal(canvas.dataset.motion, d.active.motion?.id ?? d.active.motion ?? '', label);
      assert.equal(canvas.dataset.facing, Director.ACTIONS[d.current()]?.facing, label);
      assert.equal(scene.dataset.interaction, d.active.interaction?.kind, label);
      assert.equal(scene.dataset.pose, d.active.motion?.id ? undefined : Director.ACTIONS[d.current()]?.pose || undefined, label);
      assert.equal(player.hold, d.current() !== 'idle', label);
      assert.ok(draws.every(args => args[0]), label);
      d.endDrag();
      d.finishReading(false);
      for (let i = 0; i < 8 && d.current() !== 'idle'; i++) {
        if (d.active.interaction?.kind === 'bedtime' && d.current() === 'sleep') d.wakeInteraction();
        clock += 31000;
        d.tick();
        player.render(150);
      }
      assert.equal(d.current(), 'idle', label);
      assert.equal(player.hold, false, label);
      assert.equal(canvas.dataset.facing, undefined, label);
      assert.equal(scene.dataset.pose, undefined, label);
      assert.equal(d.pending, null, label);
      assert.equal(d.waitingJobs.size, 0, label);
      checked++;
    }
  }
  t.diagnostic(checked + ' ordered transitions');
});

test('待机随机抽到奶茶后按原节奏跨两行，播完回待机，无图集时跳过', () => {
  const { player, canvas, draws } = clipPlayer(() => 0.999);
  player.switchTo('idle');
  player.tick(30000);
  assert.equal(canvas.dataset.action, 'idle');
  assert.equal(player.lastIdle, 'idle');
  player.sheets.set('milk-tea', 'tea.png');
  player.tick(30000);
  assert.equal(canvas.dataset.motion, 'milk-tea');
  assert.equal(canvas.dataset.tier, undefined);
  for (const time of [0, 650, 970, 1140, 1370, 1740, 2060, 2260, 2899]) player.tick(time);
  assert.deepEqual(draws.filter(a => a[0] === 'tea.png').map(a => a.slice(1,3)),
    [[0,0],[192,0],[384,0],[576,0],[0,208],[192,208],[384,208],[576,208]]);
  player.tick(2900);
  assert.equal(canvas.dataset.action, 'idle');
  assert.equal(canvas.dataset.motion, '');
  player.tick(30000);
  assert.notEqual(canvas.dataset.motion, 'milk-tea');
});

test('按当前亲密度选择图集行，按原样片时长切帧并停住末帧', () => {
  const { player, canvas, draws } = clipPlayer();
  assert.equal(player.clip('note', 100), null);
  player.sheets.set('note', 'note.webp');
  for (const [score, row] of [[0,0], [89.99,0], [90,1], [99.99,1], [100,2]]) {
    assert.equal(player.clip('note', score).row, row);
  }
  player.setHold(true);
  player.switchTo('work', 'once', player.clip('note', 90));
  for (const time of [0,389,390,690,1010,3500]) player.tick(time);
  assert.deepEqual(draws.map(args => args.slice(1,3)), [[0,208],[192,208],[384,208],[576,208]]);
  assert.equal(canvas.dataset.motion, 'note');
});

test('12 种操作分别使用自己的图集，拖拽后保留排队的动作和亲密度', () => {
  const { director, pet, advance } = setup();
  const { player } = clipPlayer();
  pet.clip = player.clip.bind(player);
  for (const id of ['scan','file','note','alarm','chat','insert','voice','done','export','edit','ask','delete']) {
    player.sheets.set(id, id);
    director.reset();
    director.play('lifted', { source: 'drag' });
    director.playFeedback(id, 100);
    assert.equal(director.current(), 'lifted');
    director.play('land', { source: 'drag' });
    advance(800);
    director.tick();
    assert.equal(director.active.motion.id, id);
    assert.equal(director.active.motion.row, 2);
    advance(3000);
    director.tick();
    assert.equal(director.current(), 'idle');
  }
});

test('成长互动按分数换图，晚安保持末帧直到唤醒', () => {
  const { director, pet, advance } = setup();
  const { player } = clipPlayer();
  pet.clip = player.clip.bind(player);
  for (const [kind,id] of Object.entries({welcome:'welcome',sit:'seat',companion:'focus',
    list_clear:'clear',anniversary:'memory',bedtime:'sleep'})) {
    player.sheets.set(id,id);
    director.reset();
    assert.ok(director.playInteraction(kind, { score: 95 }));
    assert.equal(director.active.motion.id,id);
    assert.equal(director.active.motion.row,1);
  }
  advance(1450);
  director.tick();
  assert.equal(director.current(),'sleep');
  assert.equal(director.active.motion.first,3);
  advance(60000);
  assert.equal(director.tick(),false);
  assert.ok(director.wakeInteraction());
});

test('规则解析够快时仍播完扫描，拖动中的失败不留下常驻动作', () => {
  const { director, pet, advance } = setup();
  const { player } = clipPlayer();
  player.sheets.set('scan', 'scan');
  pet.clip = player.clip.bind(player);
  director.playFeedback('scan', 90, { reading: true });
  advance(40);
  director.finishReading(true);
  assert.equal(director.active.motion.id, 'scan');
  advance(1730);
  director.tick();
  assert.equal(director.current(), 'idle');
  director.playFeedback('scan', 90, { reading: true });
  director.play('lifted', { source: 'drag' });
  director.finishReading(false);
  director.release('drag');
  assert.equal(director.current(), 'idle');
});

test('聊天 finally 释放思考态不会取消已经返回的答复动画', () => {
  const { director, pet } = setup();
  const { player } = clipPlayer();
  player.sheets.set('chat', 'chat');
  pet.clip = player.clip.bind(player);
  director.playFeedback('chat', 100);
  director.release('chat');
  assert.equal(director.active.motion?.id, 'chat');
});

test('晚安期间不积压过时提醒，唤醒动作立即执行', () => {
  const { director, advance } = setup();
  director.playInteraction('bedtime');
  advance(2700);
  director.tick();
  director.playFeedback('alarm', 100);
  advance(60000);
  director.wakeInteraction();
  assert.equal(director.active.motion, 'wake');
  assert.equal(director.pending, null);
});

test('陪坐时排队的提醒不会跨过晚安保留到唤醒', () => {
  const { director, advance } = setup();
  director.playInteraction('sit');
  director.playFeedback('alarm', 100);
  assert.ok(director.playInteraction('bedtime', { replace: true }));
  advance(60000);
  director.tick();
  director.wakeInteraction();
  assert.equal(director.active.motion, 'wake');
});
