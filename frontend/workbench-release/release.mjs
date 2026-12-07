import { createHash, randomUUID } from "node:crypto";
import { mkdir, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { dirname, join, posix, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const sourceRoot = fileURLToPath(new URL("../../src/ai_quant_factors/bitget/web_terminal/", import.meta.url));
const versionPattern = /^[a-f0-9]{20}$/;
const pathPattern = /^(?:[a-zA-Z0-9_][\w.-]*\/)*[a-zA-Z0-9_][\w.-]*$/;
const htmlAssets = /<(?:script|link|img|source)\b[^>]*>/gi;
const htmlUrl = /\b(src|href)=(["'])([^"']+)\2/gi;
const cssUrls = /url\(\s*(?:"([^"]+)"|'([^']+)'|([^)'"]+))\s*\)|@import\s+(?:"([^"]+)"|'([^']+)')/gi;
const hash = data => createHash("sha256").update(data).digest("hex");

export function isAssetPath(name) {
  return pathPattern.test(name);
}

export function isVersion(name) {
  return versionPattern.test(name);
}

function assetReference(value, from = "index.html") {
  if (/^(?:#|data:)/i.test(value)) return null;
  const [name] = value.split(/[?#]/, 1);
  const target = posix.join(name.startsWith("/") ? "" : posix.dirname(from), name.replace(/^\//, ""));
  if (!isAssetPath(target) || /^(?:[a-z][\w+.-]*:|\/\/)/i.test(value)) {
    throw new Error(`Unsupported hosted asset in ${from}: ${value}`);
  }
  return target;
}

export async function build(store, source = sourceRoot) {
  const files = new Map();
  const index = (await readFile(join(source, "index.html"), "utf8"))
    .replace(/<meta\b[^>]*http-equiv=["']Content-Security-Policy["'][^>]*>\r?\n?/gi, "");
  const pending = [];
  for (const [tag] of index.matchAll(htmlAssets)) {
    for (const reference of tag.matchAll(htmlUrl)) {
      const asset = assetReference(reference[3]);
      if (asset) pending.push(asset);
    }
  }
  while (pending.length) {
    const name = pending.pop();
    if (files.has(name)) continue;
    let body;
    try {
      body = await readFile(join(source, name));
    } catch (error) {
      throw new Error(`Missing hosted asset: ${name}`, { cause: error });
    }
    if (name.endsWith(".css")) {
      body = Buffer.from(body.toString("utf8").replace(cssUrls, (match, ...groups) => {
        const reference = groups.slice(0, 5).find(Boolean).trim();
        const asset = assetReference(reference, name);
        if (!asset) return match;
        pending.push(asset);
        if (!reference.startsWith("/")) return match;
        const suffix = reference.match(/[?#].*$/)?.[0] ?? "";
        return match.replace(reference, posix.relative(posix.dirname(name), asset) + suffix);
      }));
    }
    files.set(name, body);
  }
  const fingerprints = [...files].map(([name, body]) => [name, hash(body)]).sort(([a], [b]) => a.localeCompare(b));
  const version = hash(JSON.stringify(["workbench-v1", hash(index), fingerprints])).slice(0, 20);
  const entry = index.replace(htmlAssets, tag => tag.replace(htmlUrl, (match, key, quote, value) => {
    const asset = assetReference(value);
    if (!asset) return match;
    return `${key}=${quote}/ui-assets/${version}/${asset}${value.match(/[?#].*$/)?.[0] ?? ""}${quote}`;
  }));
  const manifest = { version, entry: hash(entry), assets: Object.fromEntries(fingerprints) };
  const releases = join(store, "releases");
  await mkdir(releases, { recursive: true });
  const stage = await mkdtemp(join(releases, ".building-"));
  try {
    for (const [name, body] of files) {
      const target = join(stage, name);
      await mkdir(dirname(target), { recursive: true });
      await writeFile(target, body);
    }
    await writeFile(join(stage, "index.html"), entry);
    await writeFile(join(stage, "manifest.json"), JSON.stringify(manifest, null, 2) + "\n");
    try {
      await rename(stage, join(releases, version));
    } catch (error) {
      if (!["EEXIST", "ENOTEMPTY", "EPERM"].includes(error.code)) throw error;
      const existing = await getManifest(store, version, true);
      if (JSON.stringify(existing) !== JSON.stringify(manifest)) throw error;
    }
    return version;
  } finally {
    await rm(stage, { recursive: true, force: true });
  }
}

export async function getManifest(store, version, verify = false) {
  if (!isVersion(version)) throw new Error("Invalid frontend version");
  const folder = join(store, "releases", version);
  const manifest = JSON.parse(await readFile(join(folder, "manifest.json"), "utf8"));
  if (manifest.version !== version) throw new Error("Frontend version does not match its manifest");
  if (verify) {
    for (const [name, sha] of [["index.html", manifest.entry], ...Object.entries(manifest.assets)]) {
      if (!isAssetPath(name) || hash(await readFile(join(folder, name))) !== sha) {
        throw new Error(`Frontend artifact failed validation: ${name}`);
      }
    }
  }
  return manifest;
}

export async function current(store) {
  try {
    return JSON.parse(await readFile(join(store, "current.json"), "utf8"));
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    return { active: null, previous: null };
  }
}

export async function switchRelease(store, version = null) {
  await mkdir(store, { recursive: true });
  const lock = join(store, ".switching");
  await mkdir(lock);
  try {
    const old = await current(store);
    const active = version ?? old.previous;
    if (!active) throw new Error("There is no previous frontend version");
    await getManifest(store, active, true);
    if (active === old.active) return old;
    const updated = { active, previous: old.active };
    const temp = join(lock, randomUUID() + ".json");
    await writeFile(temp, JSON.stringify(updated) + "\n");
    await rename(temp, join(store, "current.json"));
    return updated;
  } finally {
    await rm(lock, { recursive: true, force: true });
  }
}

async function main([action, directory, argument, ...extra]) {
  if (!directory || extra.length ||
      !(action === "build" || action === "activate" && argument ||
        (action === "rollback" || action === "status") && !argument)) {
    throw new Error("Usage: node release.mjs build STORE [SOURCE] | activate STORE VERSION | rollback STORE | status STORE");
  }
  const store = resolve(directory);
  if (action === "build") return { version: await build(store, argument && resolve(argument)) };
  if (action === "status") return current(store);
  return switchRelease(store, argument);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  main(process.argv.slice(2)).then(result => console.log(JSON.stringify(result))).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
