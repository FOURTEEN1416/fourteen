/**
 * 端到端截图与冒烟：登录 → 消息 → 单聊 → 发一句 → 等流式 → 生活 → 角色 → 我
 *
 * 用法（PowerShell）：
 *   cd D:\Desktop\ai-girlfriend\frontend
 *   node ..\scripts\shots_app.js --url http://127.0.0.1:8082 --out ..\docs\app\screenshots\flow
 *
 * 前置：Expo Web 已启动、后端 API 已在 8000 跑着、本地测试账号存在（密码经 --pass 或 AGF_SMOKE_PASS 传入，不入库）。
 */

const path = require('path');
const fs = require('fs');
const { chromium } = require(path.join(__dirname, '..', 'frontend', 'node_modules', 'playwright'));

function arg(name, fallback) {
  const hit = process.argv.find((a) => a.startsWith(`--${name}=`) || a === `--${name}`);
  if (!hit) return fallback;
  const eq = hit.indexOf('=');
  return eq === -1 ? process.argv[process.argv.indexOf(hit) + 1] : hit.slice(eq + 1);
}

const URL_BASE = arg('url', 'http://127.0.0.1:8082');
const OUT = arg('out', path.join(__dirname, '..', 'docs', 'app', 'screenshots', 'flow'));
const USER = arg('user', process.env.AGF_SMOKE_USER || 'preview_app');
const PASS = arg('pass', process.env.AGF_SMOKE_PASS || '');
if (!PASS) {
  console.error('缺少密码：传 --pass=<pw> 或设置环境变量 AGF_SMOKE_PASS（不入库）');
  process.exit(1);
}
const W = 390;
const H = 844;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  fs.mkdirSync(path.dirname(OUT), { recursive: true });
  const browser = await chromium.launch();
  const ctx = await browser.newContext({
    viewport: { width: W, height: H },
    deviceScaleFactor: 2,
    locale: 'zh-CN',
  });
  const page = await ctx.newPage();
  const errors = [];
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text().slice(0, 300));
  });
  page.on('pageerror', (e) => errors.push('pageerror: ' + String(e).slice(0, 300)));

  const shot = async (name) => {
    await page.screenshot({ path: `${OUT}-${name}.png` });
    console.log('shot', name);
  };

  await page.goto(URL_BASE, { waitUntil: 'domcontentloaded' });
  await sleep(6000);
  await shot('login');

  // 登录（占位文案可能是「账号」或「用户名」）
  const inputs = page.locator('input');
  const count = await inputs.count();
  if (count >= 2) {
    await inputs.nth(0).fill(USER);
    await inputs.nth(1).fill(PASS);
    await page.keyboard.press('Enter');
    await sleep(1200);
  }
  // 若还有「登录」按钮未触发
  const loginBtn = page.getByText('登录', { exact: true }).first();
  if (await loginBtn.count()) {
    try {
      await loginBtn.click({ timeout: 2000 });
    } catch {}
  }
  await sleep(5000);
  await shot('messages');

  // 进第一个会话
  const row = page.locator('text=十四').first();
  if (await row.count()) {
    await row.click();
    await sleep(2500);
    await shot('chat-empty');

    const box = page.locator('textarea, input').last();
    await box.click();
    await page.keyboard.type('在干嘛呢？');
    await sleep(400);
    // 点发送
    const send = page.getByText('发送', { exact: true }).first();
    if (await send.count()) await send.click();
    else await page.keyboard.press('Enter');
    await sleep(1500);
    await shot('chat-streaming');
    await sleep(9000);
    await shot('chat-reply');
  }

  // 生活 / 角色 / 我
  for (const [label, name] of [
    ['生活', 'life'],
    ['角色', 'cast'],
    ['我', 'me'],
  ]) {
    const tab = page.getByText(label, { exact: true }).last();
    if (await tab.count()) {
      try {
        await tab.click({ timeout: 3000 });
        await sleep(2500);
        await shot(name);
      } catch (e) {
        console.log('tab fail', label, String(e).slice(0, 120));
      }
    }
  }

  console.log('console errors:', errors.length);
  errors.slice(0, 12).forEach((e) => console.log('  -', e));
  await browser.close();
})().catch((e) => {
  console.error('FATAL', e);
  process.exit(1);
});