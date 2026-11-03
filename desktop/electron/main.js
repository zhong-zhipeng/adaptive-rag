const { app, BrowserWindow, dialog, shell, session } = require('electron');
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');

const PORT = 8002;
const HEALTH_URL = `http://127.0.0.1:${PORT}/api/v1/health`;
const APP_URL = `http://127.0.0.1:${PORT}/`;
const PANEL_URL = `http://127.0.0.1:${PORT}/api/v1/admin/panel`;
const RESOURCE_ROOT = path.join(process.resourcesPath, 'adaptive-rag');
const PY = path.join(RESOURCE_ROOT, 'runtime/bin/python');
const APP_SRC = path.join(RESOURCE_ROOT, 'app');
const DATA = path.join(os.homedir(), 'Library/Application Support/AdaptiveRAGDesktop');
const ENV_FILE = path.join(DATA, '.env');
const LOG = path.join(DATA, 'logs/electron-server.log');
const PIDFILE = path.join(DATA, 'server.pid');

let server = null;

function loadEnv(file) {
  const env = { ...process.env };
  if (!fs.existsSync(file)) return env;
  for (const line of fs.readFileSync(file, 'utf8').split(/\r?\n/)) {
    const s = line.trim();
    if (!s || s.startsWith('#')) continue;
    const i = s.indexOf('=');
    if (i < 0) continue;
    const key = s.slice(0, i).trim();
    let value = s.slice(i + 1).trim();
    if ((value.startsWith("'") && value.endsWith("'")) || (value.startsWith('"') && value.endsWith('"'))) {
      value = value.slice(1, -1);
    }
    env[key] = value;
  }
  return env;
}

function seedDemoData() {
  const script = path.join(APP_SRC, 'scripts/seed_demo.py');
  if (!fs.existsSync(PY) || !fs.existsSync(script)) return;
  const env = loadEnv(ENV_FILE);
  env.PYTHONPATH = APP_SRC;
  try {
    const result = spawnSync(PY, [script], {
      cwd: DATA,
      env,
      encoding: 'utf8',
      timeout: 60000,
    });
    if (result.status !== 0) {
      fs.appendFileSync(LOG, `[seed] ${result.stderr || result.stdout || 'failed'}\n`);
    }
  } catch (err) {
    fs.appendFileSync(LOG, `[seed] ${err.message}\n`);
  }
}

function prepareData() {
  fs.mkdirSync(path.join(DATA, 'logs'), { recursive: true });
  fs.mkdirSync(path.join(DATA, 'data/local'), { recursive: true });
  fs.mkdirSync(path.join(DATA, 'knowledge'), { recursive: true });
  if (!fs.existsSync(ENV_FILE)) {
    const template = path.join(RESOURCE_ROOT, 'default.env');
    if (fs.existsSync(template)) fs.copyFileSync(template, ENV_FILE);
  }
  const seeded = path.join(DATA, 'knowledge/.seeded');
  if (!fs.existsSync(seeded)) {
    const seed = path.join(RESOURCE_ROOT, 'knowledge-seed');
    if (fs.existsSync(seed)) {
      for (const name of fs.readdirSync(seed)) {
        fs.cpSync(path.join(seed, name), path.join(DATA, 'knowledge', name), { recursive: true });
      }
    }
    fs.writeFileSync(seeded, 'seeded\n');
  }
  seedDemoData();
}

function startServer() {
  if (!fs.existsSync(PY)) {
    dialog.showErrorBox('Adaptive-RAG 启动失败', '内置 Python 运行时缺失，请重新运行 build.sh。');
    app.quit();
    return;
  }
  prepareData();
  const out = fs.openSync(LOG, 'a');
  const env = loadEnv(ENV_FILE);
  env.PYTHONPATH = APP_SRC;
  env.PYTHONUNBUFFERED = '1';
  server = spawn(PY, [
    '-m', 'uvicorn', 'app.asgi:app',
    '--host', '127.0.0.1', '--port', String(PORT)
  ], {
    cwd: DATA,
    env,
    stdio: ['ignore', out, out]
  });
  try { fs.writeFileSync(PIDFILE, String(server.pid)); } catch (_) {}
  server.on('error', (err) => {
    dialog.showErrorBox('Adaptive-RAG 启动失败', String(err));
  });
}

function ping(url) {
  return new Promise((resolve) => {
    const req = http.get(url, (res) => {
      res.resume();
      resolve(res.statusCode === 200);
    });
    req.setTimeout(1500, () => { req.destroy(); resolve(false); });
    req.on('error', () => resolve(false));
  });
}

async function waitForHealth(retries = 360) {
  for (let i = 0; i < retries; i++) {
    if (await ping(HEALTH_URL)) return true;
    await new Promise((r) => setTimeout(r, 500));
  }
  return false;
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1280,
    height: 860,
    title: 'Adaptive-RAG',
    show: false,
    webPreferences: { nodeIntegration: false, contextIsolation: true }
  });
  win.once('ready-to-show', () => win.show());
  // 前端的 window.open 一律交给系统浏览器，不在 Electron 里开新窗口
  win.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url).catch((err) => fs.appendFileSync(LOG, `[open] ${err.message}\n`));
    return { action: 'deny' };
  });
  win.loadURL(APP_URL);
}

async function bootstrap() {
  if (!(await ping(HEALTH_URL))) {
    startServer();
    const ok = await waitForHealth();
    if (!ok) {
      dialog.showErrorBox('Adaptive-RAG 启动失败', `服务未在 180 秒内就绪，请查看日志：${LOG}`);
      app.quit();
      return;
    }
  }
  await session.defaultSession.clearCache();
  createWindow();
}

function stopServer() {
  if (server && !server.killed) server.kill('SIGTERM');
  try { fs.writeFileSync(PIDFILE, ''); } catch (_) {}
}

app.on('before-quit', stopServer);
app.on('window-all-closed', () => {
  stopServer();
  app.quit();
});
app.whenReady().then(bootstrap);
