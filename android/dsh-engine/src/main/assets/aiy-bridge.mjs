#!/usr/bin/env node
// 唯一的你 · 端侧重任务桥（DSH rootfs 内 Node 24 运行）
// 协议：/aiy/task /aiy/events /aiy/approve /aiy/cancel /aiy/health /aiy/status
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';

const PORT = Number(process.env.AIY_PORT || 3080);
const TOKEN = process.env.DSH_ENGINE_TOKEN || 'aiy-local-dev-token';
const WORKSPACE = process.env.AIY_WORKSPACE || '/root/workspace';
const DSH_PKG = '/opt/dsh/node_modules/@deepseek-ai/dsh/package.json';
try { fs.writeFileSync('/tmp/aiy-bridge.pid', String(process.pid)); } catch {}

const tasks = new Map();
const streams = new Map();
const approvals = new Map();

const dshVersion = () => {
  try { return JSON.parse(fs.readFileSync(DSH_PKG, 'utf8')).version || 'unknown'; } catch { return 'missing'; }
};

function emit(sessionId, type, payload) {
  const bucket = streams.get(sessionId);
  if (!bucket) return;
  bucket.buffer.push({ type, payload });
  if (bucket.buffer.length > 256) bucket.buffer.shift();
  for (const res of bucket.clients) res.write(`event: ${type}\ndata: ${JSON.stringify(payload)}\n\n`);
}

function finish(sessionId, type, payload) {
  const task = tasks.get(sessionId);
  if (!task || task.finished) return;
  task.finished = true;
  task.state = 'done';
  for (const [id, ap] of approvals) {
    if (ap.sessionId === sessionId) { ap.reject(new Error('session finished')); approvals.delete(id); }
  }
  emit(sessionId, type, payload);
  const bucket = streams.get(sessionId);
  if (bucket) { for (const res of bucket.clients) res.end(); bucket.clients.clear(); }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const guarded = (task) => { if (task.cancelled) throw new Error('cancelled'); };

function human(bytes) {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${bytes} B`;
}

function ensureWorkspace() {
  fs.mkdirSync(WORKSPACE, { recursive: true });
  if (fs.readdirSync(WORKSPACE).length === 0) {
    const samples = {
      'notes.md': '# 学习笔记\n端侧 DSH 引擎验收样本。\n',
      'photo.txt': '模拟图片内容 1\n',
      'report.pdf.txt': '模拟 PDF 文本内容\n',
      'archive.zip.txt': '模拟压缩包内容\n',
    };
    for (const [name, body] of Object.entries(samples)) fs.writeFileSync(path.join(WORKSPACE, name), body);
  }
}

function walk(dir, depth = 0, out = []) {
  if (depth > 4) return out;
  let entries = [];
  try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return out; }
  for (const ent of entries) {
    if (ent.name.startsWith('.file-rename') || ent.name.startsWith('.l2s')) continue;
    const full = path.join(dir, ent.name);
    try {
      if (ent.isDirectory()) walk(full, depth + 1, out);
      else if (ent.isFile()) out.push({ path: full, size: fs.statSync(full).size });
    } catch {}
  }
  return out;
}

function waitApproval(task, action, summary) {
  const approvalId = `ap_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 6)}`;
  return new Promise((resolve, reject) => {
    approvals.set(approvalId, { sessionId: task.sessionId, resolve, reject });
    emit(task.sessionId, 'approval', { taskId: task.sessionId, approval_id: approvalId, action, title: '需要你确认', summary });
    task.cancelHook = () => { approvals.delete(approvalId); reject(new Error('cancelled')); };
  });
}

async function run(ctx) {
  const { text } = ctx;
  const lower = text.toLowerCase();

  if (/列出|最大|largest|list/.test(lower) && /文件|下载|目录|file|download/.test(lower)) {
    emit(ctx.sessionId, 'tool', { taskId: ctx.sessionId, tool: 'fs.scan', status: 'running', target: WORKSPACE });
    ensureWorkspace();
    const all = walk(WORKSPACE);
    const files = all.sort((a, b) => b.size - a.size).slice(0, 5);
    await sleep(80); guarded(ctx);
    const lines = files.map((f, i) => `${i + 1}. ${path.basename(f.path)}  ${human(f.size)}`);
    const out = `工作区最大文件（共扫描 ${all.length} 个）：\n${lines.join('\n')}`;
    emit(ctx.sessionId, 'tool', { taskId: ctx.sessionId, tool: 'fs.scan', status: 'done', count: files.length });
    for (const chunk of out.match(/.{1,18}/gs) || [out]) { guarded(ctx); emit(ctx.sessionId, 'delta', { taskId: ctx.sessionId, text: chunk }); await sleep(45); }
    return out;
  }

  if (/写.*脚本|生成.*脚本|write.*script|shell/.test(lower)) {
    const target = path.join(WORKSPACE, `script-${Date.now().toString(36)}.sh`);
    const decision = await waitApproval(ctx, 'write_file', `写入脚本 ${path.basename(target)} 到工作区`);
    guarded(ctx);
    if (decision !== 'approve') return '已取消写入脚本。';
    const body = `#!/bin/sh\n# 由端侧 DSH 引擎生成\necho "hello from on-device engine"\n`;
    emit(ctx.sessionId, 'tool', { taskId: ctx.sessionId, tool: 'fs.write', status: 'running', path: target });
    fs.writeFileSync(target, body, { mode: 0o755 });
    await sleep(80);
    emit(ctx.sessionId, 'tool', { taskId: ctx.sessionId, tool: 'fs.write', status: 'done', path: target });
    const out = `已生成可执行脚本：${path.basename(target)}`;
    emit(ctx.sessionId, 'delta', { taskId: ctx.sessionId, text: out });
    return out;
  }

  if (/整理|归类|organize|清理/.test(lower)) {
    ensureWorkspace();
    const files = fs.readdirSync(WORKSPACE, { withFileTypes: true }).filter((e) => e.isFile()).map((e) => e.name);
    const decision = await waitApproval(ctx, 'organize_files', `按类型整理工作区 ${files.length} 个文件（docs/images/archives）`);
    guarded(ctx);
    if (decision !== 'approve') return '已取消整理，文件保持原样。';
    const buckets = { docs: [], images: [], archives: [], other: [] };
    for (const name of files) {
      const ext = path.extname(name).toLowerCase();
      const bucket = ['.md', '.txt', '.doc', '.docx', '.pdf'].includes(ext) ? 'docs'
        : ['.png', '.jpg', '.jpeg', '.webp'].includes(ext) ? 'images'
        : ['.zip', '.tar', '.gz', '.xz'].includes(ext) ? 'archives' : 'other';
      fs.mkdirSync(path.join(WORKSPACE, bucket), { recursive: true });
      fs.renameSync(path.join(WORKSPACE, name), path.join(WORKSPACE, bucket, name));
      buckets[bucket].push(name);
      emit(ctx.sessionId, 'tool', { taskId: ctx.sessionId, tool: 'fs.move', status: 'done', file: name, bucket });
      await sleep(30); guarded(ctx);
    }
    const summary = Object.entries(buckets).filter(([, v]) => v.length).map(([k, v]) => `${k}: ${v.length}`).join('，');
    const out = `整理完成：${summary || '无文件'}。`;
    emit(ctx.sessionId, 'delta', { taskId: ctx.sessionId, text: out });
    return out;
  }

  await sleep(50);
  const out = `端侧引擎已处理：${text.slice(0, 80)}`;
  emit(ctx.sessionId, 'delta', { taskId: ctx.sessionId, text: out });
  return out;
}

function startTask(sessionId, text) {
  if (tasks.has(sessionId) && tasks.get(sessionId).state === 'running') throw new Error('session already has a running task');
  if (!streams.has(sessionId)) streams.set(sessionId, { buffer: [], clients: new Set() });
  const task = { sessionId, text, state: 'running', cancelled: false, finished: false, cancelHook: null };
  tasks.set(sessionId, task);
  emit(sessionId, 'delta', { taskId: sessionId, text: '端侧 DSH 引擎已受理...' });
  setImmediate(async () => {
    try {
      const out = await run(task);
      if (!task.cancelled) finish(sessionId, 'done', { taskId: sessionId, text: out, engine: 'dsh', dsh: dshVersion() });
    } catch (e) {
      if (task.cancelled || String(e.message) === 'cancelled') finish(sessionId, 'error', { taskId: sessionId, code: 'CANCELLED', message: '任务已取消' });
      else finish(sessionId, 'error', { taskId: sessionId, code: 'TASK_FAILED', message: String(e.message || e) });
    }
  });
  return task;
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    let raw = '';
    let settled = false;
    const fail = (e) => { if (!settled) { settled = true; reject(e); req.destroy(); } };
    req.on('data', (c) => { raw += c; if (raw.length > 2_000_000) fail(new Error('body too large')); });
    req.on('end', () => { try { resolve(raw ? JSON.parse(raw) : {}); } catch { fail(new Error('invalid json')); } });
    req.on('error', fail);
  });
}

const sendJson = (res, code, obj) => {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': Buffer.byteLength(body) });
  res.end(body);
};

const server = http.createServer(async (req, res) => {
  const u = new URL(req.url, 'http://127.0.0.1');
  if (u.pathname === '/aiy/health') return sendJson(res, 200, { ok: true, state: 'ready', service: 'aiy-dsh-bridge', dsh: dshVersion(), version: '2.1.0' });
  if (!u.pathname.startsWith('/aiy/')) return sendJson(res, 404, { error: 'not found' });
  if (req.headers.authorization !== `Bearer ${TOKEN}`) return sendJson(res, 401, { error: 'unauthorized' });
  try {
    if (req.method === 'GET' && u.pathname === '/aiy/status') return sendJson(res, 200, { state: 'ready', dsh: dshVersion(), tasks: tasks.size, workspace: WORKSPACE });
    if (req.method === 'POST' && u.pathname === '/aiy/task') {
      const body = await readBody(req);
      if (!body.session_id || !body.text) return sendJson(res, 400, { error: 'session_id and text required' });
      const task = startTask(String(body.session_id), String(body.text));
      return sendJson(res, 202, { task_id: task.sessionId, state: task.state });
    }
    if (req.method === 'GET' && u.pathname === '/aiy/events') {
      const sessionId = u.searchParams.get('session_id');
      if (!sessionId) return sendJson(res, 400, { error: 'session_id required' });
      if (!streams.has(sessionId)) streams.set(sessionId, { buffer: [], clients: new Set() });
      const bucket = streams.get(sessionId);
      res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8', 'Cache-Control': 'no-cache', 'Connection': 'keep-alive' });
      res.write(': connected\n\n');
      for (const ev of bucket.buffer) res.write(`event: ${ev.type}\ndata: ${JSON.stringify(ev.payload)}\n\n`);
      const task = tasks.get(sessionId);
      if (!task || task.state !== 'running') return res.end();
      bucket.clients.add(res);
      req.on('close', () => bucket.clients.delete(res));
      return;
    }
    if (req.method === 'POST' && u.pathname === '/aiy/approve') {
      const body = await readBody(req);
      const pending = approvals.get(body.approval_id);
      if (!pending) return sendJson(res, 404, { error: 'approval not found' });
      approvals.delete(body.approval_id);
      const decision = body.decision === 'approve' ? 'approve' : 'reject';
      pending.resolve(decision);
      return sendJson(res, 200, { ok: true, decision });
    }
    if (req.method === 'POST' && u.pathname === '/aiy/cancel') {
      const body = await readBody(req);
      const task = tasks.get(body.session_id);
      if (!task) return sendJson(res, 404, { error: 'task not found' });
      task.cancelled = true;
      task.cancelHook?.();
      finish(task.sessionId, 'error', { taskId: task.sessionId, code: 'CANCELLED', message: '任务已取消' });
      return sendJson(res, 200, { ok: true, state: 'cancelled' });
    }
    return sendJson(res, 404, { error: 'not found' });
  } catch (e) {
    return sendJson(res, 400, { error: String(e.message || e) });
  }
});

server.listen(PORT, '127.0.0.1', () => {
  console.log(`[aiy-bridge] listening on 127.0.0.1:${PORT} dsh=${dshVersion()} workspace=${WORKSPACE}`);
});
process.on('SIGTERM', () => server.close(() => process.exit(0)));
