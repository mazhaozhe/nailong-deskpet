// 动作调度层（会话 5）：把「谁想让桌宠做什么」收成一条带优先级的通道。
// 设计参考：nigaray703-ops/nigar-kiz-desktop-pet 把「交互决策」从渲染器里拆出来
// （interaction-controller.js）；JOhnsonKC201/pixelpets 用「主进程调度、渲染层只画」
// 的分工；oahc09/Clyde 的「事件 → 动作」映射表 + 空闲降级链。
// 本文件只做决策：帧怎么放、像素怎么画仍然归 pet.js，不重写那两个状态机。
'use strict';

// 优先级：数字大者胜。高优先级占用期间，低优先级请求进队列而不是抢帧
// （抢帧的现场表现就是「动作来回闪」）。
const PRIORITY = Object.freeze({
  IDLE: 0,
  SLEEP: 5,
  MOOD: 20,        // 闲聊 mood 映射出来的表情（shy / sit / idle）
  REACT: 30,       // 点一下的挥手
  CELEBRATE: 40,
  WORK: 50,
  THINKING: 60,
  LAND: 90,        // 松手落地：比 thinking 高，落地的第一下不能被别的请求吃掉
  LIFTED: 100      // 被提起来：最高，只能显式 release
});

// 动作键表（可枚举，验收可直接抽查）：
//  - anim  ：manifest.json 里真实存在的动画 key（本轮不新增 png）；
//  - pose  ：写到 #petScene[data-pose] 上的姿态，纯 CSS 变换（位移/旋转/弹跳/阴影）；
//  - ttl   ：毫秒；0 表示只能靠 release() 结束（lifted 这种主动保持态）。
const ACTIONS = Object.freeze({
  idle: { anim: 'idle', priority: PRIORITY.IDLE, ttl: 0, pose: '' },
  sleep: { anim: 'sleep', priority: PRIORITY.SLEEP, ttl: 30000, pose: '' },
  shy: { anim: 'shy', priority: PRIORITY.MOOD, ttl: 2400, pose: 'pose-shy' },
  sit: { anim: 'sit', priority: PRIORITY.MOOD, ttl: 4000, pose: '' },
  wave: { anim: 'wave', priority: PRIORITY.REACT, ttl: 1800, pose: 'pose-wave' },
  celebrate: { anim: 'laugh', priority: PRIORITY.CELEBRATE, ttl: 2400, pose: 'pose-celebrate' },
  work: { anim: 'work', priority: PRIORITY.WORK, ttl: 3200, pose: 'pose-work' },
  thinking: { anim: 'sit', priority: PRIORITY.THINKING, ttl: 12000, pose: 'pose-thinking' },
  land: { anim: 'idle2', priority: PRIORITY.LAND, ttl: 800, pose: 'pose-land' },
  lifted: { anim: 'idle2', priority: PRIORITY.LIFTED, ttl: 0, pose: 'pose-lifted' },
  lowered: { anim: 'idle', priority: PRIORITY.LIFTED, ttl: 0, pose: 'pose-lowered' },
  grabbed: { anim: 'idle', priority: PRIORITY.LIFTED, ttl: 0, pose: '' },
  runLeft: { anim: 'run', facing: 'left', priority: PRIORITY.LIFTED, ttl: 0, pose: '' },
  runRight: { anim: 'run', facing: 'right', priority: PRIORITY.LIFTED, ttl: 0, pose: '' }
});

const ACTION_KEYS = Object.freeze(Object.keys(ACTIONS));
// 持续请求需要等各自的完成事件，不能与点击、提醒等短反馈争用同一个排队位置。
const JOB_SOURCES = new Set(['read-notice', 'chat', 'agent', 'task']);
const INTERACTION_PRIORITY = PRIORITY.CELEBRATE + 1;
const INTERACTIONS = Object.freeze({
  welcome: [{ key: 'look-around', motion: 'peek' }, { key: 'wave', motion: 'greet' }],
  sit: [{ key: 'sit', motion: 'makeRoom', duration: 4000 }],
  companion: [{ key: 'work', motion: 'read', duration: 1500 }, { key: 'sit', motion: 'chin', duration: 4000 }],
  list_clear: [{ key: 'celebrate', motion: 'stack', duration: 2100 }],
  bedtime: [{ key: 'yawn', motion: 'tuck' }, { key: 'sleep', motion: 'nap', hold: true }],
  anniversary: [{ key: 'celebrate', motion: 'keepsake', duration: 3400 }]
});
const INTERACTION_STEPS = {
  'look-around': { anim: 'idle2' },
  yawn: { anim: 'idle4' }
};

// 原互动仍负责解锁、气泡、打断与唤醒。多阶段动作按列拆分，共用同一行。
const INTERACTION_CLIPS = {
  welcome: ['welcome', 2], sit: ['seat'], companion: ['focus', 2],
  list_clear: ['clear'], bedtime: ['sleep', 3], anniversary: ['memory']
};
const FEEDBACK = {
  scan: 'work', file: 'work', note: 'work', insert: 'work', voice: 'work',
  export: 'work', edit: 'work', ask: 'work', delete: 'work',
  alarm: 'wave', chat: 'wave', done: 'celebrate'
};

class ActionDirector {
  /**
   * @param {object} options
   * @param {object} options.pet      PetController（只需 switchTo / setHold）
   * @param {object} [options.scene]  写 data-action / data-pose 的容器（#petScene）
   * @param {function} [options.onChange] 动作切换回调（画任务小画面等）
   * @param {function} [options.now]  取当前时间（测试可注入）
   */
  constructor({ pet, scene = null, onChange = null, now = null } = {}) {
    this.pet = pet;
    this.scene = scene;
    this.onChange = onChange;
    this.now = now || (() => (typeof performance !== 'undefined' ? performance.now() : Date.now()));
    this.active = null;   // {key, priority, source, expiresAt}
    this.pending = null;  // 低优先级排队中的请求（同优先级/更高优先级直接抢占，不进队）
    this.waitingJobs = new Map();
    this.history = [];    // 最近 20 次切换，验收时可读
    this.apply('idle', { priority: PRIORITY.IDLE, ttl: 0, source: 'init' });
  }

  static get ACTION_KEYS() { return ACTION_KEYS; }
  static get ACTIONS() { return ACTIONS; }
  static get PRIORITY() { return PRIORITY; }

  describe() {
    return ACTION_KEYS.map((key) => ({
      key,
      anim: ACTIONS[key].anim,
      priority: ACTIONS[key].priority,
      ttl: ACTIONS[key].ttl,
      pose: ACTIONS[key].pose
    }));
  }

  current() {
    return this.active ? this.active.key : null;
  }

  drag(dx, dy) {
    if (!dx && !dy) return;
    // 在斜向临界区沿用当前主轴，避免手抖时在跑步和悬起之间来回切换。
    const running = ACTIONS[this.current()]?.anim === 'run';
    const vertical = this.current() === 'lifted' || this.current() === 'lowered';
    const ratio = running ? 0.8 : vertical ? 1.25 : 1;
    if (Math.abs(dx) > Math.abs(dy) * ratio) {
      this.play(dx < 0 ? 'runLeft' : 'runRight', { source: 'drag' });
      this.active.stopRunningAt = this.now() + 200;
    } else {
      this.play(dy < 0 ? 'lifted' : 'lowered', { source: 'drag', motion: dy < 0 ? 'dangle' : 'descend' });
    }
  }

  endDrag() {
    if (this.active?.source === 'drag' && this.current() !== 'land') {
      this.play('land', { ttl: 780, source: 'drag', motion: 'settle' });
    }
  }

  canPlayInteraction({ replace = false } = {}) {
    return this.active.interaction ? replace : this.active.priority < INTERACTION_PRIORITY;
  }

  playInteraction(kind, { text = '', alsoListClear = false, replace = false, score = 0 } = {}) {
    if (!Object.hasOwn(INTERACTIONS, kind) || !this.canPlayInteraction({ replace })) return false;
    const [id, split] = INTERACTION_CLIPS[kind];
    const stages = INTERACTIONS[kind].map((stage, index) => {
      const clip = this.pet?.clip?.(id, score, index ? split : 0, index ? 4 : split);
      if (!clip) return stage;
      // 陪坐、陪做读完后留在最后的姿势，给用户留出看气泡的时间。
      const linger = kind === 'sit' || (kind === 'companion' && index === 1);
      return { ...stage, motion: clip, duration: linger ? stage.duration : clip.duration };
    });
    if (stages.some(({ key }) => !this.pet?.animationDuration((ACTIONS[key] || INTERACTION_STEPS[key]).anim))) {
      return false;
    }
    if (kind === 'bedtime' && this.pending?.source.startsWith('feedback-')) this.pending = null;
    this.applyInteraction({ kind, text, alsoListClear, stages, index: 0 });
    return true;
  }

  applyInteraction(interaction) {
    const { key, hold, duration } = interaction.stages[interaction.index];
    const action = ACTIONS[key] || INTERACTION_STEPS[key];
    const ttl = hold ? 0 : duration ?? this.pet.animationDuration(action.anim);
    this.apply(key, { priority: INTERACTION_PRIORITY, ttl, source: 'interaction', interaction,
      motion: interaction.stages[interaction.index].motion });
  }

  wakeInteraction() {
    if (this.active.interaction?.kind !== 'bedtime') return false;
    this.release('interaction');
    this.play('sit', { source: 'awake', motion: 'wake', ttl: 920 });
    return true;
  }

  canShowChat(source) {
    const active = this.active;
    if (!active) return true;
    if (active.key === 'sleep' || active.interaction) return false;
    // Thinking may renew its own lease or replace a previous reply. It must not
    // preempt feedback that would have blocked the reply itself.
    if (source && (active.source === source || active.source === 'feedback-chat')) return true;
    return active.priority <= PRIORITY.MOOD;
  }

  playFeedback(id, score, { reading = false, fallback = FEEDBACK[id], expression } = {}) {
    if (!Object.hasOwn(FEEDBACK, id)) return false;
    // 睡眠没有超时，短提示不能等到用户次日唤醒才播放。
    if (this.active?.interaction?.kind === 'bedtime' && !reading) return false;
    if (id === 'chat' && expression) {
      // 情绪只属于这轮回答。拖动、睡眠或工作结束后不再补播。
      if (!this.canShowChat()) return false;
      if (expression !== 'wave') {
        return this.play(expression, { source: 'feedback-chat', priority: PRIORITY.MOOD, ttl: 2000 });
      }
      fallback = expression;
    }
    const clip = this.pet?.clip?.(id, score);
    const motion = clip || (reading ? 'read' : null);
    const key = clip ? FEEDBACK[id] : fallback;
    return this.play(key, {
      motion, source: reading ? 'read-notice' : `feedback-${id}`,
      priority: reading ? PRIORITY.WORK : PRIORITY.CELEBRATE,
      ttl: reading ? 0 : clip?.duration ?? 1600
    });
  }

  finishReading(success) {
    const active = this.active;
    if (success && active?.source === 'read-notice' && active.motion?.id === 'scan') {
      // 快速规则解析也能看到完整一轮。长请求结束时不重新播放。
      const end = active.startedAt + active.motion.duration;
      if (end > this.now()) {
        active.source = 'scan';
        active.priority = PRIORITY.CELEBRATE;
        active.expiresAt = end;
        return;
      }
    }
    this.release('read-notice');
  }

  /**
   * 统一入口：所有动作切换都必须经过这里，禁止各处直接调 pet.switchTo()。
   * @returns {boolean} 是否当场生效（进队或丢弃都返回 false）
   */
  play(key, { priority = null, ttl = null, source = 'app', motion = null } = {}) {
    const action = ACTIONS[key];
    if (!action) return false;
    const wanted = Number.isFinite(priority) ? priority : action.priority;
    const life = Number.isFinite(ttl) ? ttl : action.ttl;

    // 不同来源可能共用同一张图，只有同源、同优先级才允许原地续期。
    const sameSource = this.active?.source === source;
    if (sameSource && this.active.priority === wanted && this.active.key === key &&
        this.active.motion === motion && !this.active.interaction) {
      this.active.expiresAt = life > 0 ? this.now() + life : 0;
      return true;
    }

    // 同源接管：同一个来源（比如拖拽）的后续动作可以直接顶掉自己占着的动作，
    // 否则「松手落地」这种同源收尾会被自己的 lifted 挡住，永远落不下来。
    this.waitingJobs.delete(source);
    if (this.active && wanted < this.active.priority && !sameSource) {
      if (JOB_SOURCES.has(source)) {
        this.waitingJobs.set(source, { key, priority: wanted, motion, source, expiresAt: life ? this.now() + life : 0 });
      } else if (!this.pending || wanted >= this.pending.priority) {
        this.pending = { key, priority: wanted, ttl: life, source, motion, queuedAt: this.now() };
      }
      return false;
    }

    if (source === 'drag' && this.active?.interaction?.kind === 'companion') {
      this.pausedCompanion = { interaction: this.active.interaction, until: this.active.expiresAt };
    }
    if (!sameSource && JOB_SOURCES.has(this.active?.source)) {
      this.waitingJobs.set(this.active.source, this.active);
    }
    this.apply(key, { priority: wanted, ttl: life, source, motion });
    return true;
  }

  /**
   * 显式释放某个来源占着的动作（如聊天请求结束）。
   * 只有当前动作确实来自该来源才回落，避免误释放别人的动作。
   */
  release(source) {
    let released = this.waitingJobs.delete(source);
    if (this.pending && this.pending.source === source) {
      this.pending = null;
      released = true;
    }
    if (!this.active || this.active.source !== source) return released;
    this.active = null;
    this.settle();
    return true;
  }

  /** 清空一切占用，回 idle（面板收起、页面重载等场景）。 */
  reset() {
    this.waitingJobs.clear();
    this.pausedCompanion = null;
    this.pending = null;
    this.active = null;
    this.apply('idle', { priority: PRIORITY.IDLE, ttl: 0, source: 'reset' });
  }

  /** 由渲染循环驱动（app.js 的 rAF 每帧调一次）。测试可手动喂时间戳。 */
  tick(now = null) {
    const at = Number.isFinite(now) ? now : this.now();
    if (this.active?.stopRunningAt && at >= this.active.stopRunningAt) {
      return this.play('grabbed', { source: 'drag' });
    }
    if (!this.active || !this.active.expiresAt) return false;
    if (at < this.active.expiresAt) return false;
    const interaction = this.active.interaction;
    if (interaction && interaction.index + 1 < interaction.stages.length) {
      this.applyInteraction({ ...interaction, index: interaction.index + 1 });
      return true;
    }
    this.active = null;
    this.settle();
    return true;
  }

  /** ttl 到期 / 被释放之后：有排队就接上，没有就回 idle。 */
  settle() {
    const now = this.now();
    let job = null;
    for (const candidate of this.waitingJobs.values()) {
      if (candidate.expiresAt && candidate.expiresAt <= now) this.waitingJobs.delete(candidate.source);
      else if (!job || candidate.priority >= job.priority) job = candidate;
    }
    if (job && (!this.pending || job.priority >= this.pending.priority)) {
      this.waitingJobs.delete(job.source);
      this.pausedCompanion = null;
      this.apply(job.key, { ...job, ttl: job.expiresAt ? job.expiresAt - now : 0 });
      return;
    }
    const next = this.pending;
    const companion = this.pausedCompanion;
    this.pausedCompanion = null;
    this.pending = null;
    if (next && (next.source !== 'activate' || this.now() - next.queuedAt < 600)) {
      this.apply(next.key, next);
      return;
    }
    if (companion && this.now() < companion.until) {
      this.applyInteraction({ ...companion.interaction, index: 1 });
      return;
    }
    this.apply('idle', { priority: PRIORITY.IDLE, ttl: 0, source: 'idle' });
  }

  apply(key, { priority, ttl, source, interaction = null, motion = null }) {
    const action = ACTIONS[key] || INTERACTION_STEPS[key];
    const startedAt = this.now();
    const expiresAt = ttl > 0 ? startedAt + ttl : 0;
    this.active = { key, priority, source, startedAt, expiresAt, interaction, motion };
    this.history.push({ key, priority, source, at: Math.round(this.now()) });
    if (this.history.length > 20) this.history.shift();
    if (this.pet) {
      // hold=true：由调度层决定何时结束，pet.js 不要自作主张回 idle / 轮播 idle
      if (typeof this.pet.setHold === 'function') this.pet.setHold(key !== 'idle');
      const mode = interaction
        ? (interaction.stages[interaction.index].hold ? 'hold-last' : 'once')
        : (motion?.id && ttl ? 'once' : key === 'idle' ? null : 'loop');
      this.pet.switchTo(action.anim, mode, motion, ttl, action.facing);
    }
    if (this.scene) {
      this.scene.dataset.action = key;
      this.scene.dataset.priority = String(priority);
      if (action.pose && !motion?.id) this.scene.dataset.pose = action.pose;
      else delete this.scene.dataset.pose;
      if (interaction) this.scene.dataset.interaction = interaction.kind;
      else delete this.scene.dataset.interaction;
    }
    if (typeof this.onChange === 'function') this.onChange(key, action, interaction);
  }
}

if (typeof module !== 'undefined' && module.exports) module.exports = { ActionDirector, ACTIONS, PRIORITY };
if (typeof window !== 'undefined') window.ActionDirector = ActionDirector;
