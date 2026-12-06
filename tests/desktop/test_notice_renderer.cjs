const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const vm = require('node:vm');

const appSource = fs.readFileSync(
  path.resolve(__dirname, '../../apps/deskpet/desktop/renderer/app.js'), 'utf8'
);

function documentRenderer(fetch, document) {
  const window = {};
  vm.runInNewContext(appSource.replace(/const app = new DeskpetApp\(\);\r?\n  app\.init\(\);/,
    'Object.assign(window, { Api, DeskpetApp, todoTiming, noticeActionTitle });'),
    { window, document, fetch, URLSearchParams, TextDecoderStream });
  return window;
}

function documentApi(fetch) {
  const window = documentRenderer(fetch);
  return Object.assign(Object.create(window.Api.prototype), { uid: 'local-user' });
}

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

test('待办时间区分明确截止、日期安排和旧版标题中的日期', () => {
  const { todoTiming } = documentRenderer();
  assert.match(todoTiming({ deadline: '2026-12-11T16:00:00+08:00' }), /^截止 · /);
  assert.equal(todoTiming({ time_hint: '2026-12-16 之前' }), '时间安排 · 2026-12-16 之前');
  assert.equal(todoTiming({ source: 'notice', title: '到车站乘车（2026-12-17）' }), '时间安排 · 2026-12-17');
  assert.equal(todoTiming({ source: 'notice', title: '留登记单（本周五（2026-12-11）下午四点前留在前台）' }),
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
