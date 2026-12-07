import { createServer, request } from "node:http";
import { connect } from "node:net";
import { readFile } from "node:fs/promises";
import { extname, join, resolve } from "node:path";
import { current, getManifest, isAssetPath, isVersion } from "./release.mjs";

const LOOPBACK = "127.0.0.1";
const hopHeaders = new Set(["connection", "keep-alive", "proxy-connection", "proxy-authorization",
  "proxy-authenticate", "te", "trailer", "transfer-encoding", "upgrade"]);
const types = {
  ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8",
  ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
  ".svg": "image/svg+xml", ".ico": "image/x-icon", ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf",
  ".wasm": "application/wasm", ".json": "application/json", ".webmanifest": "application/manifest+json",
};

function endToEnd(headers) {
  const connection = new Set(String(headers.connection ?? "").toLowerCase().split(",").map(value => value.trim()));
  return Object.fromEntries(Object.entries(headers).filter(([name]) => !hopHeaders.has(name) && !connection.has(name)));
}

function upstreamHeaders(req) {
  const headers = endToEnd(req.headers);
  for (const name of Object.keys(headers)) {
    if (name === "forwarded" || name.startsWith("x-forwarded-")) delete headers[name];
  }
  // Keep Host and Origin intact so the upstream continues to enforce the same-origin checks.
  return { ...headers, host: req.headers.host, "x-forwarded-proto": "http" };
}

function respond(res, status, body) {
  res.writeHead(status, { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" });
  res.end(body);
}

function forwardHttp(req, res, pathname, upstreamPort) {
  const upstream = request({ hostname: LOOPBACK, port: upstreamPort, method: req.method,
    path: pathname, headers: upstreamHeaders(req) }, reply => {
    res.writeHead(reply.statusCode, endToEnd(reply.headers));
    reply.on("error", () => res.destroy());
    reply.pipe(res);
  });
  upstream.on("error", () => {
    if (res.headersSent) res.destroy();
    else respond(res, 502, "Local PAPER upstream unavailable");
  });
  req.on("error", () => upstream.destroy());
  res.on("close", () => { if (!res.writableFinished) upstream.destroy(); });
  req.pipe(upstream);
}

function forwardWebSocket(req, socket, head, upstreamPort) {
  socket.pause();
  const upstream = connect(upstreamPort, LOOPBACK, () => {
    const headers = { ...upstreamHeaders(req), connection: "Upgrade", upgrade: "websocket" };
    const requestText = [`GET ${req.url} HTTP/1.1`, ...Object.entries(headers).map(([key, value]) => `${key}: ${value}`)].join("\r\n");
    upstream.write(requestText + "\r\n\r\n");
    if (head.length) upstream.write(head);
    socket.pipe(upstream).pipe(socket);
    socket.resume();
  });
  socket.on("error", () => upstream.destroy());
  socket.on("close", () => upstream.destroy());
  upstream.on("error", () => socket.destroy());
  upstream.on("close", () => { if (!socket.writableEnded) socket.end(); });
}

const securityHeaders = {
  "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
};

function pagePolicy(host) {
  return "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
    `img-src 'self' data:; font-src 'self'; connect-src 'self' ws://${host}; frame-ancestors 'none'`;
}

async function staticResponse(req, res, path, store) {
  if (req.method !== "GET" && req.method !== "HEAD") return respond(res, 405, "Method not allowed");
  const entry = path === "/";
  const match = path.match(/^\/ui-assets\/([a-f0-9]{20})\/(.+)$/);
  if (!entry && (!match || !isAssetPath(match[2]))) return respond(res, 404, "Not found");
  const version = entry ? (await current(store)).active : match[1];
  if (!isVersion(version)) return respond(res, 503, "No active frontend version");
  const manifest = await getManifest(store, version);
  const name = entry ? "index.html" : match[2];
  if (!entry && !Object.hasOwn(manifest.assets, name)) return respond(res, 404, "Not found");
  const body = await readFile(join(store, "releases", version, name));
  const headers = { ...securityHeaders, "Content-Length": body.length, "X-Workbench-Frontend-Version": version };
  if (entry) {
    headers["Content-Type"] = "text/html; charset=utf-8";
    headers["Content-Security-Policy"] = pagePolicy(req.headers.host);
    headers["Cache-Control"] = "no-store";
  } else {
    headers["Content-Type"] = types[extname(name).toLowerCase()] ?? "application/octet-stream";
    headers["Cache-Control"] = "public, max-age=31536000, immutable";
  }
  res.writeHead(200, headers);
  res.end(req.method === "HEAD" ? undefined : body);
}

const [directory, listenText, upstreamText, ...extra] = process.argv.slice(2);
const listenPort = Number(listenText), upstreamPort = Number(upstreamText);
if (!directory || extra.length || !/^\d+$/.test(listenText ?? "") || !/^\d+$/.test(upstreamText ?? "") ||
    listenPort < 0 || listenPort > 65535 || upstreamPort < 1 || upstreamPort > 65535 || listenPort === upstreamPort) {
  throw new Error("Usage: node gateway.mjs STORE LISTEN_PORT UPSTREAM_PORT (same machine, loopback only)");
}
const store = resolve(directory);
await getManifest(store, (await current(store)).active);
const server = createServer((req, res) => {
  if (!validHost(req.headers.host)) return respond(res, 403, "Invalid local host");
  if (!req.url?.startsWith("/") || req.url.startsWith("//")) return respond(res, 400, "Invalid request target");
  const path = req.url.split("?", 1)[0];
  if (path.startsWith("/v1/") || path === "/health/live" || path === "/health/ready") {
    forwardHttp(req, res, req.url, upstreamPort);
    return;
  }
  staticResponse(req, res, path, store).catch(error => {
    if (error.code === "ENOENT" && path !== "/") respond(res, 404, "Not found");
    else respond(res, 503, "Frontend artifact unavailable");
  });
});
function validHost(host) {
  const port = server.address()?.port;
  return host === `${LOOPBACK}:${port}` || host === `localhost:${port}`;
}
server.on("upgrade", (req, socket, head) => {
  const pathname = new URL(req.url, "http://localhost").pathname;
  if (!validHost(req.headers.host) || req.method !== "GET" || pathname !== "/v1/stream" ||
      req.headers.upgrade?.toLowerCase() !== "websocket") {
    socket.end("HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
    return;
  }
  forwardWebSocket(req, socket, head, upstreamPort);
});
server.listen(listenPort, LOOPBACK, () => console.log(`http://${LOOPBACK}:${server.address().port}`));
