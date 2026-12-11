// Pointer lifecycle adapted from d4x1/petex (Apache-2.0); see apps/deskpet/desktop/vendor/petex/SOURCE.md.
// Native window dragging drives the running animation. No autonomous movement.
'use strict';

// 每张透明图集有三行亲密度、四列姿势。各帧停留时间沿用放映室样片（毫秒）。
const CLIP_TIMINGS = Object.freeze({
  scan: [400, 300, 340, 730], file: [350, 300, 240, 840], note: [390, 300, 320, 760],
  alarm: [420, 260, 300, 840], chat: [410, 380, 390, 750], insert: [350, 260, 280, 750],
  voice: [350, 330, 320, 730], done: [360, 190, 230, 780], export: [310, 290, 380, 790],
  edit: [390, 240, 260, 740], ask: [420, 360, 290, 840], delete: [340, 240, 210, 760],
  welcome: [320, 260, 270, 850], seat: [440, 390, 340, 1100], focus: [380, 320, 380, 860],
  clear: [420, 250, 300, 820], sleep: [450, 520, 480, 1650], memory: [440, 370, 430, 1150]
});
// 奶茶不分亲密度，两行连续播放。
const TEA_TIMINGS = [650, 320, 170, 230, 370, 320, 200, 640];

class PetController {
  constructor(canvas, shell, activate) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.shell = shell;
    this.activate = activate;
    this.animations = new Map();
    this.images = new Map();
    this.sheets = new Map();
    this.current = null;
    this.frameIndex = -1;
    this.ignoreMouse = null;
    // 会话 5：true = 当前动作由 ActionDirector 持有，本文件不再自动回 idle、
    // 也不轮播空闲动作（否则 30 秒到点会跟调度层抢帧）。
    this.hold = false;
    canvas.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        activate();
      }
    });
    if (shell) shell.onCursor((point) => this.cursor(point));
    else canvas.addEventListener('click', () => activate());
  }

  async load() {
    const response = await fetch('/static/nailong/manifest.json');
    if (!response.ok) throw new Error('奶龙动作表读取失败');
    this.manifest = await response.json();
    this.originalFrames = new Map();
    for (const animation of this.manifest.animations) {
      this.animations.set(animation.key, animation);
      for (const frame of animation.frames) {
        if (!this.originalFrames.has(frame.name)) this.originalFrames.set(frame.name, { ...frame, ox: animation.ox });
      }
    }
    const names = new Set(this.manifest.animations.flatMap((animation) => animation.frames.map((frame) => frame.name)));
    await Promise.all([...names].map(async (name) => {
      const image = new Image();
      const loaded = new Promise((resolve, reject) => {
        image.onload = resolve;
        image.onerror = () => reject(new Error(`奶龙帧缺失：${name}`));
      });
      image.src = `/static/nailong/frames/${name}.png`;
      await loaded;
      this.images.set(name, image);
    }));
    // All frames share one hit mask so changing poses cannot turn a grabbed pixel transparent.
    const mask = document.createElement('canvas');
    mask.width = this.manifest.meta.cellW;
    mask.height = this.manifest.meta.cellH;
    const ctx = mask.getContext('2d', { willReadFrequently: true });
    for (const animation of this.animations.values()) {
      for (const frame of animation.frames) {
        ctx.drawImage(this.images.get(frame.name), animation.ox, frame.oy, frame.w, frame.h);
      }
    }
    this.mask = ctx.getImageData(0, 0, mask.width, mask.height).data;
    this.maskContext = ctx;
    this.canvas.dataset.animations = String(this.animations.size);
    this.canvas.dataset.frames = String(names.size);
    this.switchTo('idle');
    requestAnimationFrame((now) => this.tick(now));
    // 扩展素材独立加载，损坏或缺失时仍可操作桌宠、播放原动作。
    for (const id of [...Object.keys(CLIP_TIMINGS), 'milk-tea']) {
      const tea = id === 'milk-tea';
      const sheet = new Image();
      sheet.onload = () => {
        if (sheet.naturalWidth !== mask.width * 4 || sheet.naturalHeight !== mask.height * (tea ? 2 : 3)) return;
        this.sheets.set(id, sheet);
        this.canvas.dataset.sheets = String(this.sheets.size);
      };
      sheet.src = `/static/nailong/clips/${id}.${tea ? 'png' : 'webp'}`;
    }
  }

  clip(id, score, first = 0, end) {
    if (!this.sheets.has(id)) return null;
    const row = id === 'milk-tea' ? null : score >= 100 ? 2 : score >= 90 ? 1 : 0;
    const times = (row === null ? TEA_TIMINGS : CLIP_TIMINGS[id]).slice(first, end);
    return { id, row, first, times, duration: times.reduce((sum, ms) => sum + ms, 0) };
  }

  drawClip(now) {
    const { id, row, first, times, duration } = this.motion;
    let ms = Math.max(0, now - this.startedAt);
    if (this.playbackMode === 'loop') ms %= duration;
    let i = 0;
    while (i < times.length - 1 && ms >= times[i]) ms -= times[i++];
    if (this.frameIndex === first + i && !this.blending) return;
    const changed = this.frameIndex !== first + i;
    this.frameIndex = first + i;
    const { cellW: w, cellH: h } = this.manifest.meta;
    const col = this.frameIndex % 4;
    const sheetRow = row ?? Math.floor(this.frameIndex / 4);
    const crop = [this.sheets.get(id), col * w, sheetRow * h, w, h, 0, 0, w, h];
    this.ctx.clearRect(0, 0, w, h);
    this.ctx.drawImage(...crop);
    // 只扩展当前姿势的点击范围，避免旧道具的透明位置长期拦截鼠标。
    if (changed && this.maskContext) {
      this.maskContext.clearRect(0, 0, w, h);
      this.maskContext.drawImage(...crop);
      this.clipMask = this.maskContext.getImageData(0, 0, w, h).data;
    }
    this.finishBlend(now);
  }

  hitTest(point) {
    if (!this.mask) return false;
    const rect = this.canvas.getBoundingClientRect();
    const x = Math.floor((point.x - rect.x) * this.canvas.width / rect.width);
    const y = Math.floor((point.y - rect.y) * this.canvas.height / rect.height);
    if (x < 0 || y < 0 || x >= this.canvas.width || y >= this.canvas.height) return false;
    const alpha = (y * this.canvas.width + x) * 4 + 3;
    return this.mask[alpha] > 16 || this.clipMask?.[alpha] > 16;
  }

  cursor(point) {
    if (!this.shell) return;
    // 常驻的小气泡只做 hover 目标，始终点击穿透；详情框展开后 pointer-events 变 auto，才接管鼠标。
    const element = document.elementFromPoint(point.x, point.y);
    const interactive = element?.closest('.panel,.bubble-detail') || this.hitTest(point);
    const ignore = !interactive;
    if (ignore !== this.ignoreMouse) {
      this.ignoreMouse = ignore;
      this.shell.setMousePassthrough(ignore);
    }
  }

  animationDuration(key) {
    const animation = this.animations.get(key);
    return animation ? animation.frames.length * 1000 / animation.fps : 0;
  }

  switchTo(key, mode = null, motion = null, duration = 0, facing = null) {
    if (key === 'walk' || key === 'stroll') return false;
    if (key === 'run' && (!this.hold || !['left', 'right'].includes(facing))) return false;
    const animation = this.animations.get(key);
    if (!animation) return false;
    // 左右掉头只翻转当前步态，保留跑步的时间轴。
    const turning = key === 'run' && this.current === animation;
    if (facing) this.canvas.dataset.facing = facing;
    else delete this.canvas.dataset.facing;
    this.mirror = Boolean(facing && animation.facing !== facing);
    this.blending = Boolean(this.current && (this.motion || motion) && this.frameIndex >= 0);
    if (this.blending) {
      if (!this.previousPose) {
        this.previousPose = document.createElement('canvas');
        this.previousPose.width = this.canvas.width;
        this.previousPose.height = this.canvas.height;
      }
      const previous = this.previousPose.getContext('2d');
      previous.clearRect(0, 0, this.canvas.width, this.canvas.height);
      previous.drawImage(this.canvas, 0, 0);
    }
    this.current = animation;
    this.clipMask = null;
    this.playbackMode = mode;
    this.motion = motion;
    this.motionMs = mode === 'loop' ? Math.min(duration || 1800, 2400) : duration || 1800;
    this.canvas.dataset.motion = motion?.id || motion || '';
    if (motion?.id && motion.row != null) this.canvas.dataset.tier = ['base', 'close', 'full'][motion.row];
    else delete this.canvas.dataset.tier;
    if (!turning) this.startedAt = performance.now();
    this.idleAt = this.startedAt + 30000;
    this.frameIndex = -1;
    this.canvas.dataset.action = key;
    return true;
  }

  // 会话 5：调度层接管/交还。「接管期间不自动回 idle、不轮播 idle」是硬要求，
  // 否则被提起来 / 思考中的姿态会在 30 秒到点被 tick() 抢回 idle。
  setHold(hold) {
    const next = Boolean(hold);
    if (next === this.hold) return;
    this.hold = next;
    if (!next) this.idleAt = performance.now() + 30000;
  }

  tick(now) {
    requestAnimationFrame((time) => this.tick(time));
    if (document.hidden || !this.current) return;
    this.render(now);
  }

  render(now) {
    const animation = this.current;
    const count = animation.frames.length;
    const elapsed = Math.floor(Math.max(0, now - this.startedAt) * animation.fps / 1000);
    if (!this.hold) {
      if (this.playbackMode === 'once' && this.motion?.id && now - this.startedAt >= this.motion.duration) {
        this.switchTo('idle');
        return;
      }
      if (!animation.loop && !animation.hold && elapsed >= count * (animation.repeat || 1)) {
        this.switchTo('idle');
        return;
      }
      if (now >= this.idleAt) {
        if (document.activeElement?.matches('textarea,input,[contenteditable="true"]')) {
          this.idleAt = now + 30000;
          return;
        }
        const actions = ['idle2', 'sit', 'idle3', 'sleep', 'idle4', 'idle'];
        if (this.sheets.has('milk-tea')) actions.push('milk-tea');
        const options = actions.filter((key) => key !== this.lastIdle);
        this.lastIdle = options[Math.floor(Math.random() * options.length)];
        if (this.lastIdle === 'milk-tea') this.switchTo('idle', 'once', this.clip('milk-tea'));
        else this.switchTo(this.lastIdle);
        return;
      }
    }
    if (this.motion?.id) {
      this.drawClip(now);
      return;
    }
    if (this.motion) {
      const elapsedMs = Math.max(0, now - this.startedAt);
      const t = this.playbackMode === 'loop' ? (elapsedMs % this.motionMs) / this.motionMs : Math.min(1, elapsedMs / this.motionMs);
      const sample = Math.round(t * 120);
      if (sample === this.frameIndex && !this.blending) return;
      this.frameIndex = sample;
      this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
      PetMotion.draw(this.ctx, this.originalFrames, this.images, this.motion, t);
      this.finishBlend(now);
      return;
    }
    // 调度权决定是否轮播空闲动作，播放模式单独决定当前帧如何推进。
    let index;
    if (this.playbackMode === 'once' || this.playbackMode === 'hold-last') {
      index = Math.min(elapsed, count - 1);
    } else if (this.playbackMode === 'loop' || animation.loop) {
      index = elapsed % count;
    } else {
      index = Math.min(elapsed, count * (animation.repeat || 1) - 1) % count;
    }
    if (index === this.frameIndex && !this.blending) return;
    this.frameIndex = index;
    const frame = animation.frames[index];
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    if (this.mirror) {
      this.ctx.save();
      this.ctx.translate(this.canvas.width, 0);
      this.ctx.scale(-1, 1);
    }
    this.ctx.drawImage(this.images.get(frame.name), animation.ox, frame.oy, frame.w, frame.h);
    if (this.mirror) this.ctx.restore();
    this.finishBlend(now);
  }

  finishBlend(now) {
    if (!this.blending) return;
    const opacity = 1 - (now - this.startedAt) / 85;
    this.blending = opacity > 0;
    if (!this.blending) return;
    this.ctx.save();
    this.ctx.globalAlpha = opacity;
    this.ctx.drawImage(this.previousPose, 0, 0);
    this.ctx.restore();
  }
}

window.PetController = PetController;
