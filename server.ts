import { spawn, type ChildProcess } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';
import dotenv from 'dotenv';

dotenv.config();

const PORT = Number(process.env.PORT || 3000);
const STREAMLIT_HOST = '127.0.0.1';
const STREAMLIT_PORT = 8501;

function resolveStreamlitBinary(): string {
  const venvBin = path.resolve(process.cwd(), '.venv', 'bin', 'streamlit');
  if (fs.existsSync(venvBin)) {
    return venvBin;
  }
  return 'streamlit';
}

let streamlitReady = false;
let readyPromise: Promise<boolean> | null = null;

function checkStreamlitHealth(): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get(
      {
        hostname: STREAMLIT_HOST,
        port: STREAMLIT_PORT,
        path: '/_stcore/health',
        timeout: 1000,
      },
      (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      }
    );
    req.on('error', () => resolve(false));
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
  });
}

async function waitForStreamlit(timeoutMs = 20000): Promise<boolean> {
  if (streamlitReady) {
    return true;
  }
  if (readyPromise) {
    return readyPromise;
  }
  readyPromise = (async () => {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      if (await checkStreamlitHealth()) {
        streamlitReady = true;
        return true;
      }
      await new Promise((r) => setTimeout(r, 200));
    }
    readyPromise = null;
    return false;
  })();
  return readyPromise;
}

function startStreamlit(): ChildProcess {
  const bin = resolveStreamlitBinary();
  const child = spawn(
    bin,
    [
      'run',
      'app.py',
      `--server.port=${STREAMLIT_PORT}`,
      `--server.address=${STREAMLIT_HOST}`,
      '--server.headless=true',
      '--server.enableCORS=false',
      '--server.enableXsrfProtection=false',
      '--server.enableWebsocketCompression=false',
      '--server.fileWatcherType=none',
      '--server.maxUploadSize=200',
      '--browser.gatherUsageStats=false',
    ],
    {
      stdio: 'inherit',
      env: { ...process.env },
    }
  );

  child.on('exit', (code) => {
    streamlitReady = false;
    readyPromise = null;
    if (code !== null && code !== 0) {
      console.error(`Streamlit process exited with code ${code}`);
    }
  });

  return child;
}

const streamlitProcess = startStreamlit();
// Begin polling immediately in background so readyPromise resolves as soon as Streamlit boots.
void waitForStreamlit();

const HOP_BY_HOP_HEADERS = new Set([
  'connection',
  'keep-alive',
  'proxy-connection',
  'te',
  'trailer',
  'upgrade',
]);

function buildUpstreamHttpHeaders(req: http.IncomingMessage): http.OutgoingHttpHeaders {
  const headers: http.OutgoingHttpHeaders = {};
  for (const [key, value] of Object.entries(req.headers)) {
    const lower = key.toLowerCase();
    if (HOP_BY_HOP_HEADERS.has(lower) || value === undefined) {
      continue;
    }
    headers[key] = value;
  }
  headers.host = `${STREAMLIT_HOST}:${STREAMLIT_PORT}`;
  return headers;
}

const server = http.createServer(async (req, res) => {
  const ready = await waitForStreamlit();
  if (!ready) {
    res.writeHead(503, { 'Content-Type': 'text/plain; charset=utf-8' });
    res.end('Streamlit backend did not become ready in time.');
    return;
  }

  const proxyReq = http.request(
    {
      hostname: STREAMLIT_HOST,
      port: STREAMLIT_PORT,
      path: req.url,
      method: req.method,
      headers: buildUpstreamHttpHeaders(req),
    },
    (proxyRes) => {
      const headers = { ...proxyRes.headers };
      // Allow embedding inside AI Studio preview iframe
      delete headers['x-frame-options'];
      const status = proxyRes.statusCode || 502;
      if (status >= 400 && req.url?.includes('/_stcore/upload_file')) {
        console.error(`Upload proxy response ${status} for ${req.method} ${req.url}`);
      }
      res.writeHead(status, headers);
      proxyRes.pipe(res, { end: true });
      proxyRes.on('error', () => {
        if (!res.destroyed) {
          res.destroy();
        }
      });
    }
  );

  proxyReq.on('continue', () => {
    if (!res.headersSent) {
      res.writeContinue();
    }
  });

  proxyReq.on('error', () => {
    if (!res.headersSent) {
      res.writeHead(502, { 'Content-Type': 'text/plain; charset=utf-8' });
      res.end('Upstream Streamlit connection failed.');
    } else if (!res.destroyed) {
      res.destroy();
    }
  });

  req.on('aborted', () => {
    if (!proxyReq.destroyed) {
      proxyReq.destroy();
    }
  });

  req.on('error', () => {
    if (!proxyReq.destroyed) {
      proxyReq.destroy();
    }
  });

  res.on('close', () => {
    if (!res.writableEnded && !proxyReq.destroyed) {
      proxyReq.destroy();
    }
  });

  req.pipe(proxyReq, { end: true });
});

// Keep WebSocket and long-lived HTTP connections alive without premature Node timeouts.
server.requestTimeout = 0;
server.keepAliveTimeout = 65000;
server.headersTimeout = 70000;

server.on('upgrade', async (req, socket, head) => {
  socket.pause();
  if (socket instanceof net.Socket) {
    socket.setTimeout(0);
    socket.setNoDelay(true);
    socket.setKeepAlive(true, 15000);
  }

  const ready = await waitForStreamlit();
  if (!ready) {
    socket.destroy();
    return;
  }

  const target = net.connect(STREAMLIT_PORT, STREAMLIT_HOST, () => {
    target.setTimeout(0);
    target.setNoDelay(true);
    target.setKeepAlive(true, 15000);

    const headerLines: string[] = [];
    for (let i = 0; i < req.rawHeaders.length; i += 2) {
      const key = req.rawHeaders[i];
      const val = req.rawHeaders[i + 1];
      if (key.toLowerCase() === 'host') {
        headerLines.push(`${key}: ${STREAMLIT_HOST}:${STREAMLIT_PORT}`);
      } else {
        headerLines.push(`${key}: ${val}`);
      }
    }

    target.write(`${req.method} ${req.url} HTTP/${req.httpVersion}\r\n${headerLines.join('\r\n')}\r\n\r\n`);
    if (head && head.length > 0) {
      target.write(head);
    }

    socket.pipe(target);
    target.pipe(socket);
    socket.resume();
  });

  target.on('error', () => {
    if (!socket.destroyed) {
      socket.destroy();
    }
  });
  socket.on('error', () => {
    if (!target.destroyed) {
      target.destroy();
    }
  });
});

server.listen(PORT, '0.0.0.0', () => {
  console.log(`InvoiceIQ proxy listening on http://0.0.0.0:${PORT} -> Streamlit :${STREAMLIT_PORT}`);
});

function shutdown() {
  streamlitProcess.kill('SIGTERM');
  server.close(() => process.exit(0));
}

process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
