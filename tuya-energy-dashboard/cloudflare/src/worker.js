// Tuya / Smart Life energy dashboard on Cloudflare Workers.
//
// Same API as dashboard.py, so the shared dashboard.html works unchanged:
//   GET /                 the dashboard page (HTTP Basic auth)
//   GET /api/config       {demo, endpoint, min_interval}
//   GET /api/devices      devices linked to the Tuya cloud project
//   GET /api/device?id=&cycle_day=   live snapshot + energy log summary
//   GET /api/debug?id=    raw Tuya answers, for diagnosing missing values
// A cron trigger records meter readings every 10 minutes into D1.

import DASHBOARD_HTML from "../../dashboard.html";

const MIN_FETCH_MS = 3000;
const SPEC_TTL_MS = 3600 * 1000;
const INFO_TTL_MS = 60 * 1000;
const CLOUD_RETRY_MS = 30 * 60 * 1000;
const EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";

const METER_CATEGORIES = new Set(["cz", "pc", "zndb", "dlq"]);
const FALLBACK_SPEC = {
  cur_power: { unit: "W", scale: 1 },
  cur_voltage: { unit: "V", scale: 1 },
  cur_current: { unit: "mA", scale: 0 },
  add_ele: { unit: "kWh", scale: 3 },
  forward_energy_total: { unit: "kWh", scale: 2 },
  reverse_energy_total: { unit: "kWh", scale: 2 },
};
const METRIC_CODES = {
  power: ["cur_power", "power", "active_power", "total_power", "p_tot", "power_a", "a_p", "phase_a.power"],
  voltage: ["cur_voltage", "voltage", "v", "voltage_a", "phase_a.voltage"],
  current: ["cur_current", "current", "current_a", "a_i", "phase_a.current"],
  energy: ["add_ele", "forward_energy_total", "total_forward_energy", "fwd_acc_kwh",
           "energy", "energy_forword_a", "energy_forward_a", "forward_energy_a", "a_fwd_tot"],
  energy_rev: ["reverse_energy_total", "rev_acc_kwh", "energy_reverse_a", "a_rev_tot"],
  pf: ["power_factor", "power_factor_a", "a_pf", "pf"],
  power_b: ["power_b", "b_p"],
  current_b: ["current_b", "b_i"],
  energy_b: ["energy_forword_b", "energy_forward_b", "forward_energy_b", "b_fwd_tot"],
};
const PHASE_CODES = ["phase_a", "phase_b", "phase_c"];
const SWITCH_CODES = ["switch", "switch_1"];
const COMPLETE = new Set(["cloud", "midnight"]);

const SCHEMA = [
  "CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL, expires INTEGER)",
  "CREATE TABLE IF NOT EXISTS devices (device_id TEXT PRIMARY KEY, code TEXT NOT NULL, cycle_day INTEGER NOT NULL DEFAULT 1, updated INTEGER)",
  "CREATE TABLE IF NOT EXISTS days (device_id TEXT NOT NULL, day TEXT NOT NULL, start REAL NOT NULL, start_t INTEGER NOT NULL, start_src TEXT NOT NULL, last REAL, last_t INTEGER, PRIMARY KEY (device_id, day))",
  "CREATE TABLE IF NOT EXISTS cycles (device_id TEXT NOT NULL, cycle_start TEXT NOT NULL, value REAL NOT NULL, t INTEGER NOT NULL, src TEXT NOT NULL, PRIMARY KEY (device_id, cycle_start))",
];

class TuyaError extends Error {
  constructor(message, code) {
    super(message);
    this.code = code ?? null;
  }
}

// ---------------------------------------------------------------------------
// Config
// ---------------------------------------------------------------------------

function loadConfig(env) {
  const offset = parseInt(env.TZ_OFFSET_MINUTES ?? "420", 10);
  return {
    accessId: String(env.TUYA_ACCESS_ID || "").trim(),
    accessKey: String(env.TUYA_ACCESS_KEY || "").trim(),
    endpoint: String(env.TUYA_API_ENDPOINT || "https://openapi.tuyaus.com").trim().replace(/\/+$/, ""),
    deviceIds: String(env.DEVICE_IDS || "").split(",").map((s) => s.trim()).filter(Boolean),
    user: String(env.DASHBOARD_USER || "admin").trim(),
    password: String(env.DASHBOARD_PASSWORD || "").trim(),
    tzOffsetMin: Number.isFinite(offset) ? offset : 420,
  };
}

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

const enc = (s) => new TextEncoder().encode(s);
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");

async function hmacSha256Hex(key, message) {
  const k = await crypto.subtle.importKey("raw", enc(key), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", k, enc(message)));
}

function constantTimeEqual(a, b) {
  const x = enc(a), y = enc(b);
  let diff = x.length ^ y.length;
  for (let i = 0; i < Math.max(x.length, y.length); i++) diff |= (x[i] ?? 0) ^ (y[i] ?? 0);
  return diff === 0;
}

const pad = (n) => String(n).padStart(2, "0");
const isoFromParts = (y, m, d) => `${y}-${pad(m)}-${pad(d)}`;
const parseIso = (iso) => iso.split("-").map(Number);

function localIsoDate(ms, offsetMin) {
  const d = new Date(ms + offsetMin * 60000);
  return isoFromParts(d.getUTCFullYear(), d.getUTCMonth() + 1, d.getUTCDate());
}
function midnightMs(iso, offsetMin) {
  const [y, m, d] = parseIso(iso);
  return Date.UTC(y, m - 1, d) - offsetMin * 60000;
}
function addDays(iso, n) {
  const [y, m, d] = parseIso(iso);
  const t = new Date(Date.UTC(y, m - 1, d + n));
  return isoFromParts(t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate());
}
const daysInMonth = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate();
const clampDay = (y, m, day) => isoFromParts(y, m, Math.min(day, daysInMonth(y, m)));

function cycleStart(iso, cycleDay) {
  const [y, m] = parseIso(iso);
  let start = clampDay(y, m, cycleDay);
  if (iso < start) {
    const [py, pm] = m > 1 ? [y, m - 1] : [y - 1, 12];
    start = clampDay(py, pm, cycleDay);
  }
  return start;
}
function nextCycleStart(start, cycleDay) {
  const [y, m] = parseIso(start);
  const [ny, nm] = m < 12 ? [y, m + 1] : [y + 1, 1];
  return clampDay(ny, nm, cycleDay);
}

const round4 = (v) => Math.round(v * 10000) / 10000;

// ---------------------------------------------------------------------------
// Storage (D1)
// ---------------------------------------------------------------------------

let schemaReady = null;
function ensureSchema(db) {
  if (!schemaReady) {
    schemaReady = db.batch(SCHEMA.map((sql) => db.prepare(sql))).catch((e) => {
      schemaReady = null;
      throw e;
    });
  }
  return schemaReady;
}

class Store {
  constructor(db) {
    this.db = db;
  }
  async get(key) {
    const row = await this.db.prepare("SELECT value, expires FROM kv WHERE key = ?").bind(key).first();
    if (!row || (row.expires && row.expires < Date.now())) return null;
    try {
      return JSON.parse(row.value);
    } catch {
      return null;
    }
  }
  async set(key, value, ttlMs) {
    await this.db
      .prepare("INSERT INTO kv (key, value, expires) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, expires = excluded.expires")
      .bind(key, JSON.stringify(value), ttlMs ? Date.now() + ttlMs : null)
      .run();
  }
}

// ---------------------------------------------------------------------------
// Tuya Cloud client (HMAC-SHA256 request signing)
// ---------------------------------------------------------------------------

class TuyaClient {
  constructor(cfg, store) {
    this.cfg = cfg;
    this.store = store;
    this.cached = null;
  }

  async raw(method, path, query, token) {
    let urlPath = path;
    if (query) urlPath += "?" + Object.keys(query).sort().map((k) => `${k}=${query[k]}`).join("&");
    const t = String(Date.now());
    const nonce = crypto.randomUUID().replace(/-/g, "");
    const stringToSign = [method, EMPTY_SHA256, "", urlPath].join("\n");
    const sign = (await hmacSha256Hex(this.cfg.accessKey, this.cfg.accessId + (token || "") + t + nonce + stringToSign)).toUpperCase();
    const headers = {
      client_id: this.cfg.accessId,
      sign,
      t,
      nonce,
      sign_method: "HMAC-SHA256",
      "Content-Type": "application/json",
    };
    if (token) headers.access_token = token;
    let resp;
    try {
      resp = await fetch(this.cfg.endpoint + urlPath, { method, headers });
    } catch (e) {
      throw new TuyaError(`เชื่อมต่อ ${this.cfg.endpoint} ไม่ได้: ${e.message}`);
    }
    const text = await resp.text();
    if (!resp.ok) throw new TuyaError(`HTTP ${resp.status} จาก Tuya: ${text.slice(0, 300)}`);
    try {
      return JSON.parse(text);
    } catch {
      throw new TuyaError("Tuya ตอบกลับไม่ใช่ JSON");
    }
  }

  async token(force = false) {
    if (!force) {
      if (this.cached && this.cached.exp > Date.now() + 60000) return this.cached.token;
      const stored = await this.store.get("tuya_token");
      if (stored && stored.id === this.cfg.accessId && stored.exp > Date.now() + 60000) {
        this.cached = stored;
        return stored.token;
      }
    }
    const data = await this.raw("GET", "/v1.0/token", { grant_type: "1" }, null);
    if (!data.success) {
      throw new TuyaError(
        `ขอ token ไม่สำเร็จ: ${data.msg} (code ${data.code}) - ตรวจ Access ID / Secret และ TUYA_API_ENDPOINT ว่าตรงกับ Data Center`,
        data.code,
      );
    }
    const ttl = Number(data.result.expire_time || 7200) * 1000;
    this.cached = { id: this.cfg.accessId, token: data.result.access_token, exp: Date.now() + ttl };
    await this.store.set("tuya_token", this.cached, ttl);
    return this.cached.token;
  }

  async get(path, query) {
    for (let attempt = 0; attempt < 2; attempt++) {
      const data = await this.raw("GET", path, query, await this.token(attempt === 1));
      if (data.success) return data.result;
      // 1010/1011: token invalid or expired - refresh once and retry.
      if ((data.code === 1010 || data.code === 1011) && attempt === 0) continue;
      throw new TuyaError(`${data.msg} (code ${data.code}) at ${path}`, data.code);
    }
    throw new TuyaError("token ใช้ไม่ได้");
  }

  async firstOk(calls) {
    let last;
    for (const [path, query] of calls) {
      try {
        return await this.get(path, query);
      } catch (e) {
        if (!(e instanceof TuyaError)) throw e;
        last = e;
      }
    }
    throw last;
  }
}

// ---------------------------------------------------------------------------
// Data shaping (same rules as dashboard.py)
// ---------------------------------------------------------------------------

function normDevice(d) {
  const id = d.id || d.device_id || "";
  const category = d.category || "";
  const online = d.online ?? d.isOnline;
  return {
    id,
    name: d.name || d.customName || id,
    category,
    product_name: d.product_name || d.productName || "",
    online: Boolean(online),
    meter_like: METER_CATEGORIES.has(category),
  };
}

function toInt(v) {
  const n = parseInt(v ?? 0, 10);
  return Number.isFinite(n) ? n : 0;
}

function parseSpec(spec) {
  const out = {};
  if (!spec || typeof spec !== "object") return out;
  for (const item of [...(spec.status || []), ...(spec.functions || [])]) {
    const code = item.code;
    if (!code || out[code]) continue;
    let values = item.values || {};
    if (typeof values === "string") {
      try {
        values = JSON.parse(values);
      } catch {
        values = {};
      }
    }
    out[code] = { type: item.type || "", unit: values.unit || "", scale: toInt(values.scale), name: item.name || "" };
  }
  return out;
}

function parseModel(result) {
  const out = {};
  let model = result && typeof result === "object" ? result.model : null;
  if (typeof model === "string") {
    try {
      model = JSON.parse(model);
    } catch {
      return out;
    }
  }
  for (const service of (model && model.services) || []) {
    for (const prop of service.properties || []) {
      const ts = prop.typeSpec || {};
      if (!prop.code || out[prop.code]) continue;
      out[prop.code] = { type: ts.type || "", unit: ts.unit || "", scale: toInt(ts.scale), name: prop.name || "" };
    }
  }
  return out;
}

function normalizeUnit(value, unit) {
  const u = String(unit || "").trim().toLowerCase();
  if (u === "ma") return [value / 1000, "A"];
  if (u === "kw") return [value * 1000, "W"];
  if (u === "kwh" || u === "kw.h" || u === "kw·h") return [value, "kWh"];
  if (u === "v" || u === "w" || u === "a") return [value, u.toUpperCase()];
  return [value, unit || ""];
}

function decodePhase(b64) {
  let bytes;
  try {
    bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  } catch {
    return null;
  }
  if (bytes.length < 8) return null;
  const int = (a, b) => bytes.slice(a, b).reduce((acc, x) => acc * 256 + x, 0);
  return { voltage: int(0, 2) / 10, current: int(2, 5) / 1000, power: int(5, 8) };
}

function buildSnapshot(info, specMap, status) {
  const rows = [];
  const values = {};
  for (const item of status || []) {
    const code = item.code;
    const raw = item.value;
    const meta = specMap[code] || FALLBACK_SPEC[code] || {};
    let unit = meta.unit || "";
    const scale = meta.scale || 0;
    let shown = raw;

    if (PHASE_CODES.includes(code) && typeof raw === "string") {
      const phase = decodePhase(raw);
      if (phase) {
        const units = { voltage: "V", current: "A", power: "W" };
        for (const [k, v] of Object.entries(phase)) values[`${code}.${k}`] = [v, units[k], code];
        shown = `${phase.voltage.toFixed(1)} V · ${phase.current.toFixed(3)} A · ${phase.power.toFixed(0)} W`;
        unit = "";
      }
    } else if (typeof raw === "boolean") {
      shown = raw ? "เปิด" : "ปิด";
    } else if (typeof raw === "number") {
      let value = scale ? raw / 10 ** scale : raw;
      [value, unit] = normalizeUnit(value, unit);
      values[code] = [value, unit, code];
      shown = value;
    }
    rows.push({ code, name: meta.name || "", value: shown, unit, raw });
  }

  const metrics = {};
  for (const [metric, codes] of Object.entries(METRIC_CODES)) {
    const hit = codes.find((c) => c in values);
    if (hit) {
      const [value, unit, code] = values[hit];
      metrics[metric] = { value, unit, code };
    }
  }
  for (const code of SWITCH_CODES) {
    const hit = rows.find((r) => r.code === code && typeof r.raw === "boolean");
    if (hit) {
      metrics.switch = { value: hit.raw, code };
      break;
    }
  }
  return { device: normDevice(info || {}), metrics, status: rows, fetched_at: Date.now() };
}

// ---------------------------------------------------------------------------
// App: Tuya calls + energy log
// ---------------------------------------------------------------------------

const snapshotCache = new Map(); // per isolate: "did|cycle" -> [ms, snapshot]

class App {
  constructor(env) {
    this.env = env;
    this.cfg = loadConfig(env);
    this.db = env.DB;
    this.store = new Store(env.DB);
    this.client = new TuyaClient(this.cfg, this.store);
  }

  checkKeys() {
    const missing = (v) => !v || v.startsWith("ใส่") || v.toLowerCase().startsWith("your_");
    if (missing(this.cfg.accessId) || missing(this.cfg.accessKey)) {
      throw new TuyaError("ยังไม่ได้ตั้ง TUYA_ACCESS_ID / TUYA_ACCESS_KEY (ใช้คำสั่ง npx wrangler secret put)");
    }
  }

  async deviceInfo(did) {
    const key = `info:${did}`;
    const cached = await this.store.get(key);
    if (cached) return cached;
    const info = await this.client.firstOk([[`/v1.0/devices/${did}`], [`/v1.0/iot-03/devices/${did}`]]);
    await this.store.set(key, info, INFO_TTL_MS);
    return info;
  }

  async listDevices() {
    this.checkKeys();
    if (this.cfg.deviceIds.length) {
      const out = [];
      for (const did of this.cfg.deviceIds) {
        try {
          out.push(normDevice(await this.deviceInfo(did)));
        } catch {
          out.push(normDevice({ id: did }));
        }
      }
      return out;
    }
    const errors = [];
    try {
      let devices = [];
      let last = null;
      for (let i = 0; i < 20; i++) {
        const q = { size: "100" };
        if (last) q.last_row_key = last;
        const r = (await this.client.get("/v1.0/iot-01/associated-users/devices", q)) || {};
        devices = devices.concat(r.devices || []);
        last = r.last_row_key;
        if (!r.has_more || !last) break;
      }
      if (devices.length) return dedupe(devices.map(normDevice));
      errors.push("associated-users: ไม่พบอุปกรณ์");
    } catch (e) {
      if (!(e instanceof TuyaError)) throw e;
      errors.push(e.message);
    }
    try {
      let devices = [];
      let lastId = null;
      for (let i = 0; i < 20; i++) {
        const q = { page_size: "20" };
        if (lastId) q.last_id = lastId;
        const r = await this.client.get("/v2.0/cloud/thing/device", q);
        const batch = Array.isArray(r) ? r : (r && (r.list || r.devices)) || [];
        devices = devices.concat(batch);
        if (batch.length < 20) break;
        lastId = batch[batch.length - 1].id;
      }
      if (devices.length) return dedupe(devices.map(normDevice));
      errors.push("cloud/thing: ไม่พบอุปกรณ์");
    } catch (e) {
      if (!(e instanceof TuyaError)) throw e;
      errors.push(e.message);
    }
    throw new TuyaError(`ดึงรายการอุปกรณ์ไม่ได้ (${errors.join(" | ")}) - ลองตั้ง DEVICE_IDS ใน wrangler.toml`);
  }

  async specMap(did) {
    const key = `spec:${did}`;
    const cached = await this.store.get(key);
    if (cached) return cached;
    let spec = {};
    try {
      spec = parseSpec(await this.client.firstOk([[`/v1.0/devices/${did}/specifications`], [`/v1.0/iot-03/devices/${did}/specification`]]));
    } catch (e) {
      if (!(e instanceof TuyaError)) throw e;
    }
    try {
      // Non-standard devices have an empty specification; the thing model has unit/scale.
      const model = parseModel(await this.client.get(`/v2.0/cloud/thing/${did}/model`));
      for (const [code, meta] of Object.entries(model)) if (!spec[code]) spec[code] = meta;
    } catch (e) {
      if (!(e instanceof TuyaError)) throw e;
    }
    await this.store.set(key, spec, SPEC_TTL_MS);
    return spec;
  }

  async status(did, info) {
    const shadowOnly = await this.store.get(`shadow_only:${did}`);
    let status = null;
    if (!shadowOnly) {
      try {
        status = await this.client.firstOk([[`/v1.0/devices/${did}/status`], [`/v1.0/iot-03/devices/${did}/status`]]);
      } catch (e) {
        if (!(e instanceof TuyaError)) throw e;
      }
    }
    if (!status || !status.length) {
      // Standard status is empty for devices whose DPs aren't mapped; shadow properties have them.
      try {
        const shadow = (await this.client.get(`/v2.0/cloud/thing/${did}/shadow/properties`)) || {};
        status = (shadow.properties || []).filter((p) => p.code).map((p) => ({ code: p.code, value: p.value }));
        if (status.length && !shadowOnly) await this.store.set(`shadow_only:${did}`, true);
      } catch (e) {
        if (!(e instanceof TuyaError)) throw e;
      }
    }
    if ((!status || !status.length) && info && Array.isArray(info.status)) status = info.status;
    return status || [];
  }

  async readingBefore(did, code, atMs) {
    const meta = (await this.specMap(did))[code] || FALLBACK_SPEC[code] || {};
    const q = { codes: code, start_time: String(atMs - 6 * 3600 * 1000), end_time: String(atMs), size: "100" };
    for (const [path, extra] of [[`/v2.0/cloud/thing/${did}/report-logs`, {}], [`/v1.0/devices/${did}/logs`, { type: "7" }]]) {
      let r;
      try {
        r = await this.client.get(path, { ...q, ...extra });
      } catch (e) {
        if (!(e instanceof TuyaError)) throw e;
        continue;
      }
      const logs = Array.isArray(r) ? r : (r && r.logs) || [];
      const vals = logs.filter((l) => l.code === code).map((l) => parseFloat(l.value)).filter(Number.isFinite);
      if (vals.length) {
        const raw = Math.max(...vals); // cumulative counter: largest = last before atMs
        const scale = meta.scale || 0;
        return normalizeUnit(scale ? raw / 10 ** scale : raw, meta.unit)[0];
      }
    }
    return null;
  }

  async cloudValue(did, code, atMs, key) {
    const triedKey = `tried:${did}:${key}`;
    if (await this.store.get(triedKey)) return null;
    await this.store.set(triedKey, true, CLOUD_RETRY_MS);
    try {
      return await this.readingBefore(did, code, atMs);
    } catch {
      return null;
    }
  }

  // --- energy log ---------------------------------------------------------
  async record(did, code, value, cycleDay) {
    const db = this.db;
    const off = this.cfg.tzOffsetMin;
    const now = Date.now();
    const today = localIsoDate(now, off);

    const dev = await db.prepare("SELECT code FROM devices WHERE device_id = ?").bind(did).first();
    if (dev && dev.code !== code) {
      await db.batch([
        db.prepare("DELETE FROM days WHERE device_id = ?").bind(did),
        db.prepare("DELETE FROM cycles WHERE device_id = ?").bind(did),
      ]);
    }
    await db
      .prepare("INSERT INTO devices (device_id, code, cycle_day, updated) VALUES (?, ?, ?, ?) ON CONFLICT(device_id) DO UPDATE SET code = excluded.code, cycle_day = excluded.cycle_day, updated = excluded.updated")
      .bind(did, code, cycleDay, now)
      .run();

    let day = await db.prepare("SELECT * FROM days WHERE device_id = ? AND day = ?").bind(did, today).first();
    const newDay = !day;
    if (newDay) {
      const nearMidnight = now - midnightMs(today, off) < 15 * 60 * 1000;
      day = { start: value, start_t: now, start_src: nearMidnight ? "midnight" : "local" };
    }
    if (value < day.start) Object.assign(day, { start: value, start_t: now, start_src: "local" }); // meter cleared
    Object.assign(day, { last: value, last_t: now });
    if (day.start_src === "local") {
      const v = await this.cloudValue(did, code, midnightMs(today, off), `day:${today}`);
      if (v !== null && v <= value) Object.assign(day, { start: v, start_t: midnightMs(today, off), start_src: "cloud" });
    }
    await db
      .prepare("INSERT INTO days (device_id, day, start, start_t, start_src, last, last_t) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(device_id, day) DO UPDATE SET start = excluded.start, start_t = excluded.start_t, start_src = excluded.start_src, last = excluded.last, last_t = excluded.last_t")
      .bind(did, today, day.start, day.start_t, day.start_src, day.last, day.last_t)
      .run();

    // Billing-cycle baseline.
    const first = cycleStart(today, cycleDay);
    let cstart = await db.prepare("SELECT value, t, src FROM cycles WHERE device_id = ? AND cycle_start = ?").bind(did, first).first();
    const firstDay = first === today ? day : await db.prepare("SELECT * FROM days WHERE device_id = ? AND day = ?").bind(did, first).first();
    if (firstDay && COMPLETE.has(firstDay.start_src)) {
      cstart = { value: firstDay.start, t: firstDay.start_t, src: firstDay.start_src };
    } else if (!cstart || !COMPLETE.has(cstart.src)) {
      const v = await this.cloudValue(did, code, midnightMs(first, off), `cycle:${first}`);
      if (v !== null && v <= value) {
        cstart = { value: v, t: midnightMs(first, off), src: "cloud" };
      } else {
        const d0 = await db.prepare("SELECT * FROM days WHERE device_id = ? AND day >= ? ORDER BY day LIMIT 1").bind(did, first).first();
        cstart = { value: d0.start, t: d0.start_t, src: d0.day === first ? d0.start_src : "local" };
      }
    }
    await db
      .prepare("INSERT INTO cycles (device_id, cycle_start, value, t, src) VALUES (?, ?, ?, ?, ?) ON CONFLICT(device_id, cycle_start) DO UPDATE SET value = excluded.value, t = excluded.t, src = excluded.src")
      .bind(did, first, cstart.value, cstart.t, cstart.src)
      .run();

    if (newDay) {
      await db.prepare("DELETE FROM days WHERE device_id = ? AND day < ?").bind(did, addDays(today, -400)).run();
    }

    // Summary.
    const { results } = await db.prepare("SELECT day, start, start_t, start_src, last FROM days WHERE device_id = ? ORDER BY day DESC LIMIT 36").bind(did).all();
    const rows = results.reverse();
    const byDay = Object.fromEntries(rows.map((r) => [r.day, r]));
    const hist = rows.slice(-35).map((d) => {
      const nxt = byDay[addDays(d.day, 1)];
      const isToday = d.day === today;
      let kwh, complete;
      if (isToday) [kwh, complete] = [value - d.start, false];
      else if (nxt && COMPLETE.has(nxt.start_src)) [kwh, complete] = [nxt.start - d.start, COMPLETE.has(d.start_src)];
      else [kwh, complete] = [(d.last ?? d.start) - d.start, false];
      return { date: d.day, kwh: round4(Math.max(0, kwh)), complete, today: isToday };
    });
    return {
      code,
      today: { kwh: round4(Math.max(0, value - day.start)), since: day.start_t, complete: COMPLETE.has(day.start_src), src: day.start_src },
      cycle: {
        kwh: round4(Math.max(0, value - cstart.value)),
        since: cstart.t,
        complete: COMPLETE.has(cstart.src),
        src: cstart.src,
        start: first,
        next: nextCycleStart(first, cycleDay),
        cycle_day: cycleDay,
      },
      days: hist,
    };
  }

  async snapshot(did, cycleDay) {
    this.checkKeys();
    const cacheKey = `${did}|${cycleDay}`;
    const cached = snapshotCache.get(cacheKey);
    if (cached && Date.now() - cached[0] < MIN_FETCH_MS) return cached[1];
    const info = await this.deviceInfo(did);
    const snap = buildSnapshot(info, await this.specMap(did), await this.status(did, info));
    const energy = snap.metrics.energy;
    if (!energy) snap.energy_log = { error: "อุปกรณ์นี้ไม่รายงานพลังงานสะสม" };
    else if (energy.code === "add_ele") snap.energy_log = { error: "อุปกรณ์รายงาน add_ele ซึ่งอาจไม่ใช่ยอดสะสม จึงคำนวณรายวันไม่ได้" };
    else snap.energy_log = await this.record(did, energy.code, energy.value, cycleDay);
    snapshotCache.set(cacheKey, [Date.now(), snap]);
    return snap;
  }

  async debug(did) {
    this.checkKeys();
    const calls = [
      ["info", `/v1.0/devices/${did}`],
      ["status", `/v1.0/devices/${did}/status`],
      ["status_iot03", `/v1.0/iot-03/devices/${did}/status`],
      ["shadow", `/v2.0/cloud/thing/${did}/shadow/properties`],
      ["spec", `/v1.0/devices/${did}/specifications`],
      ["model", `/v2.0/cloud/thing/${did}/model`],
    ];
    const out = {};
    for (const [name, path] of calls) {
      try {
        out[name] = { path, ok: true, result: await this.client.get(path) };
      } catch (e) {
        if (!(e instanceof TuyaError)) throw e;
        out[name] = { path, ok: false, error: e.message };
      }
    }
    if (out.info.ok && out.info.result) {
      for (const k of ["local_key", "ip", "lat", "lon", "uid", "owner_id"]) delete out.info.result[k];
    }
    return out;
  }

  async trackedDevices() {
    const ids = new Map(this.cfg.deviceIds.map((d) => [d, 1]));
    const { results } = await this.db.prepare("SELECT device_id, cycle_day FROM devices").all();
    for (const r of results) ids.set(r.device_id, r.cycle_day || 1);
    return [...ids.entries()];
  }
}

function dedupe(devices) {
  const seen = new Set();
  return devices.filter((d) => d.id && !seen.has(d.id) && seen.add(d.id));
}

// ---------------------------------------------------------------------------
// HTTP
// ---------------------------------------------------------------------------

const JSON_HEADERS = { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" };
const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: JSON_HEADERS });

function unauthorized() {
  return new Response("ต้องใส่ชื่อผู้ใช้และรหัสผ่าน", {
    status: 401,
    headers: {
      "WWW-Authenticate": 'Basic realm="Energy dashboard", charset="UTF-8"',
      "Content-Type": "text/plain; charset=utf-8",
    },
  });
}

async function authorized(request, cfg) {
  const header = request.headers.get("Authorization") || "";
  if (!header.startsWith("Basic ")) return false;
  let decoded;
  try {
    decoded = new TextDecoder().decode(Uint8Array.from(atob(header.slice(6)), (c) => c.charCodeAt(0)));
  } catch {
    return false;
  }
  const i = decoded.indexOf(":");
  const user = i >= 0 ? decoded.slice(0, i) : decoded;
  const pw = i >= 0 ? decoded.slice(i + 1) : "";
  const ok = constantTimeEqual(user, cfg.user) & constantTimeEqual(pw, cfg.password);
  if (!ok) await new Promise((r) => setTimeout(r, 1000)); // slow down guessing
  return Boolean(ok);
}

async function handle(request, env) {
  const cfg = loadConfig(env);
  if (cfg.password.length < 8) {
    return new Response("ยังไม่ได้ตั้ง DASHBOARD_PASSWORD (อย่างน้อย 8 ตัวอักษร): npx wrangler secret put DASHBOARD_PASSWORD", {
      status: 500,
      headers: { "Content-Type": "text/plain; charset=utf-8" },
    });
  }
  if (!(await authorized(request, cfg))) return unauthorized();
  if (request.method !== "GET") return json({ error: "method not allowed" }, 405);

  const url = new URL(request.url);
  if (["/", "/index.html", "/dashboard.html"].includes(url.pathname)) {
    return new Response(DASHBOARD_HTML, {
      headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "X-Frame-Options": "DENY" },
    });
  }

  await ensureSchema(env.DB);
  const app = new App(env);
  try {
    if (url.pathname === "/api/config") {
      return json({ demo: false, endpoint: cfg.endpoint, min_interval: MIN_FETCH_MS / 1000 });
    }
    if (url.pathname === "/api/devices") {
      return json({ devices: await app.listDevices() });
    }
    if (url.pathname === "/api/device") {
      const did = (url.searchParams.get("id") || "").trim();
      const cd = parseInt(url.searchParams.get("cycle_day") || "1", 10);
      const cycleDay = Math.min(31, Math.max(1, Number.isFinite(cd) ? cd : 1));
      if (!did) return json({ error: "ต้องระบุ id" }, 400);
      return json(await app.snapshot(did, cycleDay));
    }
    if (url.pathname === "/api/debug") {
      const did = (url.searchParams.get("id") || "").trim();
      if (!did) return json({ error: "ต้องระบุ ?id=<device id>" }, 400);
      return new Response(JSON.stringify(await app.debug(did), null, 2), { headers: JSON_HEADERS });
    }
    return json({ error: "not found" }, 404);
  } catch (e) {
    if (e instanceof TuyaError) return json({ error: e.message, code: e.code }, 502);
    return json({ error: `${e.name}: ${e.message}` }, 500);
  }
}

async function runLogger(env) {
  await ensureSchema(env.DB);
  const app = new App(env);
  for (const [did, cycleDay] of await app.trackedDevices()) {
    try {
      await app.snapshot(did, cycleDay);
    } catch (e) {
      console.error(`[logger] ${did}: ${e.message}`);
    }
  }
}

export default {
  fetch: (request, env) => handle(request, env),
  scheduled: (event, env, ctx) => ctx.waitUntil(runLogger(env)),
};
