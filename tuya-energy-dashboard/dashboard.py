#!/usr/bin/env python3
"""
Tuya / Smart Life energy meter dashboard - local server.

Signs requests to the Tuya Cloud OpenAPI with your Access ID / Secret and
serves dashboard.html at http://127.0.0.1:8765 . The secret never leaves
this process; the browser only talks to this local server.

Standard library only:  uv run dashboard.py   (or: python dashboard.py)
Demo data, no keys:     uv run dashboard.py --demo
"""

import argparse
import base64
import calendar
import hashlib
import hmac
import json
import math
import os
import random
import sys
import threading
import time
import uuid
import webbrowser
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

HERE = os.path.dirname(os.path.abspath(__file__))

# Smallest gap between two cloud fetches for the same device. Several browser
# tabs share one fetch, which protects the Trial API-call quota.
MIN_FETCH_SECONDS = 3
SPEC_TTL_SECONDS = 3600

# Tuya categories that usually measure power: socket, power strip,
# DIN-rail energy meter, breaker.
METER_CATEGORIES = {"cz", "pc", "zndb", "dlq"}

# Used only when the device specification can't be read.
FALLBACK_SPEC = {
    "cur_power": {"unit": "W", "scale": 1},
    "cur_voltage": {"unit": "V", "scale": 1},
    "cur_current": {"unit": "mA", "scale": 0},
    "add_ele": {"unit": "kWh", "scale": 3},
    "forward_energy_total": {"unit": "kWh", "scale": 2},
    "reverse_energy_total": {"unit": "kWh", "scale": 2},
}

METRIC_CODES = {
    "power": ["cur_power", "power", "active_power", "total_power", "p_tot",
              "power_a", "a_p", "phase_a.power"],
    "voltage": ["cur_voltage", "voltage", "v", "voltage_a", "phase_a.voltage"],
    "current": ["cur_current", "current", "current_a", "a_i", "phase_a.current"],
    "energy": ["add_ele", "forward_energy_total", "total_forward_energy", "fwd_acc_kwh",
               "energy", "energy_forword_a", "energy_forward_a", "forward_energy_a", "a_fwd_tot"],
    "energy_rev": ["reverse_energy_total", "rev_acc_kwh", "energy_reverse_a", "a_rev_tot"],
    "pf": ["power_factor", "power_factor_a", "a_pf", "pf"],
    # Second channel of dual-channel meters.
    "power_b": ["power_b", "b_p"],
    "current_b": ["current_b", "b_i"],
    "energy_b": ["energy_forword_b", "energy_forward_b", "forward_energy_b", "b_fwd_tot"],
}
PHASE_CODES = ("phase_a", "phase_b", "phase_c")
SWITCH_CODES = ("switch", "switch_1")


# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

def load_config():
    cfg = {}
    path = os.path.join(HERE, "config.json")
    if os.path.exists(path):
        # utf-8-sig: Notepad may save with a BOM.
        with open(path, encoding="utf-8-sig") as f:
            cfg = json.load(f)

    def get(key, default=None):
        return os.environ.get(key) or cfg.get(key) or default

    ids = get("DEVICE_IDS", "")
    if isinstance(ids, list):
        ids = ",".join(ids)
    return {
        "access_id": (get("TUYA_ACCESS_ID") or "").strip(),
        "access_key": (get("TUYA_ACCESS_KEY") or "").strip(),
        "endpoint": str(get("TUYA_API_ENDPOINT", "https://openapi.tuyaus.com")).strip().rstrip("/"),
        "device_ids": [d.strip() for d in str(ids).split(",") if d.strip()],
        "port": int(get("PORT", 8765)),
        "host": str(get("HOST", "127.0.0.1")).strip(),
        "user": str(get("DASHBOARD_USER", "admin")).strip(),
        "password": str(get("DASHBOARD_PASSWORD", "") or "").strip(),
        "require_password": str(get("DASHBOARD_REQUIRE_PASSWORD", "")).strip().lower() in ("1", "true", "yes"),
        # Background logging so daily totals work with no browser open.
        "log_interval_min": max(1, int(get("LOG_INTERVAL_MINUTES", 10))),
    }


def is_placeholder(value):
    return not value or value.startswith("ใส่") or value.lower().startswith("your_")


# --------------------------------------------------------------------------
# Tuya Cloud client (HMAC-SHA256 request signing)
# --------------------------------------------------------------------------

class TuyaError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


class TuyaClient:
    def __init__(self, access_id, access_key, endpoint):
        self.access_id = access_id
        self.access_key = access_key
        self.endpoint = endpoint
        self._token = None
        self._token_exp = 0.0
        self._lock = threading.Lock()

    def _headers(self, method, url_path, body, token):
        t = str(int(time.time() * 1000))
        nonce = uuid.uuid4().hex
        string_to_sign = "\n".join([method, hashlib.sha256(body).hexdigest(), "", url_path])
        message = self.access_id + (token or "") + t + nonce + string_to_sign
        sign = hmac.new(self.access_key.encode(), message.encode(), hashlib.sha256).hexdigest().upper()
        headers = {
            "client_id": self.access_id,
            "sign": sign,
            "t": t,
            "nonce": nonce,
            "sign_method": "HMAC-SHA256",
            "Content-Type": "application/json",
        }
        if token:
            headers["access_token"] = token
        return headers

    def _raw(self, method, path, query, token):
        url_path = path
        if query:
            url_path += "?" + "&".join(f"{k}={query[k]}" for k in sorted(query))
        body = b""
        req = Request(self.endpoint + url_path, data=body or None, method=method,
                      headers=self._headers(method, url_path, body, token))
        try:
            with urlopen(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as e:
            text = e.read().decode("utf-8", "replace")[:300]
            raise TuyaError(f"HTTP {e.code} จาก Tuya: {text}")
        except URLError as e:
            raise TuyaError(f"เชื่อมต่อ {self.endpoint} ไม่ได้: {e.reason}")

    def token(self, force=False):
        with self._lock:
            if not force and self._token and time.time() < self._token_exp - 60:
                return self._token
            data = self._raw("GET", "/v1.0/token", {"grant_type": "1"}, None)
            if not data.get("success"):
                raise TuyaError(
                    f"ขอ token ไม่สำเร็จ: {data.get('msg')} (code {data.get('code')}) "
                    "- ตรวจ Access ID / Secret และ TUYA_API_ENDPOINT ว่าตรงกับ Data Center",
                    data.get("code"))
            result = data["result"]
            self._token = result["access_token"]
            self._token_exp = time.time() + int(result.get("expire_time", 7200))
            return self._token

    def get(self, path, query=None):
        for attempt in range(2):
            data = self._raw("GET", path, query, self.token(force=attempt == 1))
            if data.get("success"):
                return data.get("result")
            # 1010/1011: token invalid or expired - refresh once and retry.
            if data.get("code") in (1010, 1011) and attempt == 0:
                continue
            raise TuyaError(f"{data.get('msg')} (code {data.get('code')}) at {path}", data.get("code"))
        raise TuyaError("token ใช้ไม่ได้")


def first_ok(client, calls):
    last = None
    for path, query in calls:
        try:
            return client.get(path, query)
        except TuyaError as e:
            last = e
    raise last


# --------------------------------------------------------------------------
# Data shaping
# --------------------------------------------------------------------------

def norm_device(d):
    did = d.get("id") or d.get("device_id") or ""
    category = d.get("category") or ""
    online = d.get("online")
    if online is None:
        online = d.get("isOnline")
    return {
        "id": did,
        "name": d.get("name") or d.get("customName") or did,
        "category": category,
        "product_name": d.get("product_name") or d.get("productName") or "",
        "online": bool(online),
        "meter_like": category in METER_CATEGORIES,
    }


def parse_spec(spec):
    out = {}
    if not isinstance(spec, dict):
        return out
    for item in (spec.get("status") or []) + (spec.get("functions") or []):
        code = item.get("code")
        if not code or code in out:
            continue
        values = item.get("values") or {}
        if isinstance(values, str):
            try:
                values = json.loads(values)
            except ValueError:
                values = {}
        try:
            scale = int(values.get("scale") or 0)
        except (TypeError, ValueError):
            scale = 0
        out[code] = {"type": item.get("type", ""), "unit": values.get("unit", "") or "",
                     "scale": scale, "name": item.get("name", "") or ""}
    return out


def parse_model(result):
    """Thing model (v2.0) -> same shape as parse_spec. Used when specifications are empty."""
    out = {}
    model = (result or {}).get("model") if isinstance(result, dict) else None
    if isinstance(model, str):
        try:
            model = json.loads(model)
        except ValueError:
            return out
    for service in (model or {}).get("services") or []:
        for prop in service.get("properties") or []:
            code, ts = prop.get("code"), prop.get("typeSpec") or {}
            if not code or code in out:
                continue
            try:
                scale = int(ts.get("scale") or 0)
            except (TypeError, ValueError):
                scale = 0
            out[code] = {"type": ts.get("type", ""), "unit": ts.get("unit", "") or "",
                         "scale": scale, "name": prop.get("name", "") or ""}
    return out


def normalize_unit(value, unit):
    """Bring current to A, power to W; leave the rest alone."""
    u = (unit or "").strip().lower()
    if u == "ma":
        return value / 1000.0, "A"
    if u == "kw":
        return value * 1000.0, "W"
    if u in ("kwh", "kw.h", "kw·h"):
        return value, "kWh"
    if u in ("v", "w", "a"):
        return value, u.upper()
    return value, unit or ""


def decode_phase(raw_b64):
    """DIN-rail meters (zndb) report phase_x as base64: V(2B)/10, A(3B)/1000, kW(3B)/1000."""
    try:
        raw = base64.b64decode(raw_b64)
    except (ValueError, TypeError):
        return None
    if len(raw) < 8:
        return None
    return {
        "voltage": int.from_bytes(raw[0:2], "big") / 10.0,
        "current": int.from_bytes(raw[2:5], "big") / 1000.0,
        "power": float(int.from_bytes(raw[5:8], "big")),  # kW/1000 == W
    }


def build_snapshot(info, spec_map, status):
    rows, values = [], {}
    for item in status or []:
        code, raw = item.get("code"), item.get("value")
        meta = spec_map.get(code) or FALLBACK_SPEC.get(code) or {}
        unit, scale = meta.get("unit", ""), meta.get("scale", 0)
        value, shown = raw, raw

        if code in PHASE_CODES and isinstance(raw, str):
            phase = decode_phase(raw)
            if phase:
                for k, v in phase.items():
                    values[f"{code}.{k}"] = (v, {"voltage": "V", "current": "A", "power": "W"}[k], code)
                shown = f"{phase['voltage']:.1f} V · {phase['current']:.3f} A · {phase['power']:.0f} W"
                unit = ""
        elif isinstance(raw, bool):
            shown = "เปิด" if raw else "ปิด"
        elif isinstance(raw, (int, float)):
            value = raw / (10 ** scale) if scale else raw
            value, unit = normalize_unit(value, unit)
            values[code] = (value, unit, code)
            shown = value

        rows.append({"code": code, "name": meta.get("name", ""), "value": shown,
                     "unit": unit, "raw": raw})

    metrics = {}
    for metric, codes in METRIC_CODES.items():
        for code in codes:
            if code in values:
                v, unit, src = values[code]
                metrics[metric] = {"value": v, "unit": unit, "code": src}
                break
    for code in SWITCH_CODES:
        hit = next((r for r in rows if r["code"] == code and isinstance(r["raw"], bool)), None)
        if hit:
            metrics["switch"] = {"value": hit["raw"], "code": code}
            break

    return {"device": norm_device(info or {}), "metrics": metrics, "status": rows,
            "fetched_at": int(time.time() * 1000)}


# --------------------------------------------------------------------------
# Backends
# --------------------------------------------------------------------------

# --------------------------------------------------------------------------
# Daily energy log (for the electricity-cost panel)
# --------------------------------------------------------------------------

COMPLETE_SOURCES = ("cloud", "midnight")


def midnight_ms(d):
    return int(datetime(d.year, d.month, d.day).timestamp() * 1000)


def _clamp_day(y, m, day):
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def cycle_start(d, cycle_day):
    """First day of the billing cycle that contains d (meter read on cycle_day each month)."""
    start = _clamp_day(d.year, d.month, cycle_day)
    if d < start:
        y, m = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
        start = _clamp_day(y, m, cycle_day)
    return start


def next_cycle_start(start, cycle_day):
    y, m = (start.year, start.month + 1) if start.month < 12 else (start.year + 1, 1)
    return _clamp_day(y, m, cycle_day)


class EnergyLog:
    """
    Remembers the cumulative energy reading at the start of each day, so the
    page can show kWh per day and per month. A day's start is "midnight" when
    the dashboard was running at midnight, "cloud" when read back from Tuya's
    report logs, otherwise "local" (first reading seen that day: partial day).
    """

    def __init__(self, path, baseline_fn=None):
        self.path = path
        self.baseline_fn = baseline_fn
        self.data = {}
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except (OSError, ValueError):
                self.data = {}
        self._lock = threading.Lock()
        self._last_save = 0.0
        self._tried = {}

    def _save(self, force=False):
        if not self.path or (not force and time.monotonic() - self._last_save < 60):
            return
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)
            self._last_save = time.monotonic()
        except OSError:
            pass

    def _cloud_value(self, did, code, at_ms, key):
        """Ask Tuya for the reading just before at_ms; retry at most every 30 min."""
        if not self.baseline_fn:
            return None
        last = self._tried.get((did, key))
        if last and time.monotonic() - last < 1800:
            return None
        self._tried[(did, key)] = time.monotonic()
        try:
            return self.baseline_fn(did, code, at_ms)
        except Exception:
            return None

    def record(self, did, code, value, cycle_day=1):
        with self._lock:
            now = datetime.now()
            today = now.date()
            now_ms = int(now.timestamp() * 1000)
            key = today.isoformat()
            dev = self.data.get(did)
            if not dev or dev.get("code") != code:
                dev = self.data[did] = {"code": code, "days": {}, "cycles": {}}
            dev["cycle_day"] = cycle_day
            days = dev["days"]
            new_day = key not in days

            if new_day:
                near_midnight = now_ms - midnight_ms(today) < 15 * 60 * 1000
                days[key] = {"start": value, "start_t": now_ms,
                             "start_src": "midnight" if near_midnight else "local"}
            day = days[key]
            if value < day["start"]:  # meter was cleared
                day.update(start=value, start_t=now_ms, start_src="local")
            day.update(last=value, last_t=now_ms)

            if day["start_src"] == "local":
                v = self._cloud_value(did, code, midnight_ms(today), "day:" + key)
                if v is not None and v <= value:
                    day.update(start=v, start_t=midnight_ms(today), start_src="cloud")

            # Billing-cycle baseline.
            first = cycle_start(today, cycle_day)
            mkey = first.isoformat()
            months = dev.setdefault("cycles", {})
            mstart = months.get(mkey)
            first_day = days.get(first.isoformat())
            if first_day and first_day["start_src"] in COMPLETE_SOURCES:
                mstart = {"value": first_day["start"], "t": first_day["start_t"], "src": first_day["start_src"]}
            elif not mstart or mstart.get("src") not in COMPLETE_SOURCES:
                v = self._cloud_value(did, code, midnight_ms(first), "cycle:" + mkey)
                if v is not None and v <= value:
                    mstart = {"value": v, "t": midnight_ms(first), "src": "cloud"}
                else:
                    in_month = sorted(k for k in days if k >= first.isoformat())
                    d0 = days[in_month[0]]
                    src = d0["start_src"] if in_month[0] == first.isoformat() else "local"
                    mstart = {"value": d0["start"], "t": d0["start_t"], "src": src}
            months[mkey] = mstart

            # Keep about 13 months.
            cutoff = (today - timedelta(days=400)).isoformat()
            for k in [k for k in days if k < cutoff]:
                del days[k]

            self._save(force=new_day)
            return self.summary(did, value, today, cycle_day)

    def summary(self, did, value, today, cycle_day):
        dev = self.data[did]
        days = dev["days"]
        day = days[today.isoformat()]
        first = cycle_start(today, cycle_day)
        mstart = dev["cycles"][first.isoformat()]
        hist = []
        for k in sorted(days)[-35:]:
            d = days[k]
            nxt = days.get((date.fromisoformat(k) + timedelta(days=1)).isoformat())
            is_today = k == today.isoformat()
            if is_today:
                kwh, complete = value - d["start"], False
            elif nxt and nxt["start_src"] in COMPLETE_SOURCES:
                kwh, complete = nxt["start"] - d["start"], d["start_src"] in COMPLETE_SOURCES
            else:
                kwh, complete = d.get("last", d["start"]) - d["start"], False
            hist.append({"date": k, "kwh": round(max(0.0, kwh), 4), "complete": complete, "today": is_today})
        return {
            "code": dev["code"],
            "today": {"kwh": round(max(0.0, value - day["start"]), 4), "since": day["start_t"],
                      "complete": day["start_src"] in COMPLETE_SOURCES, "src": day["start_src"]},
            "cycle": {"kwh": round(max(0.0, value - mstart["value"]), 4), "since": mstart["t"],
                      "complete": mstart["src"] in COMPLETE_SOURCES, "src": mstart["src"],
                      "start": first.isoformat(), "next": next_cycle_start(first, cycle_day).isoformat(),
                      "cycle_day": cycle_day},
            "days": hist,
        }


def attach_energy_log(snap, log, did, cycle_day=1):
    energy = snap["metrics"].get("energy")
    if not energy:
        snap["energy_log"] = {"error": "อุปกรณ์นี้ไม่รายงานพลังงานสะสม"}
    elif energy["code"] == "add_ele":
        snap["energy_log"] = {"error": "อุปกรณ์รายงาน add_ele ซึ่งอาจไม่ใช่ยอดสะสม จึงคำนวณรายวันไม่ได้"}
    else:
        snap["energy_log"] = log.record(did, energy["code"], energy["value"], cycle_day)
    return snap


class CloudBackend:
    demo = False

    def __init__(self, cfg):
        self.cfg = cfg
        self.client = TuyaClient(cfg["access_id"], cfg["access_key"], cfg["endpoint"])
        self._spec = {}   # device id -> (expires, spec_map)
        self._snap = {}   # device id -> (fetched_monotonic, snapshot)
        self._lock = threading.Lock()
        self._info = {}          # device id -> (fetched_monotonic, info)
        self._shadow_only = set()  # devices whose standard status is always empty
        self.energy = EnergyLog(os.path.join(HERE, "energy_log.json"), self.reading_before)

    # --- background logger -------------------------------------------------
    def tracked_devices(self):
        """Devices that have been opened at least once, plus DEVICE_IDS."""
        ids = list(self.cfg["device_ids"])
        for did, dev in list(self.energy.data.items()):
            if did not in ids:
                ids.append(did)
        return ids

    def start_background(self):
        interval = self.cfg["log_interval_min"] * 60

        def next_wake():
            now = datetime.now()
            nxt = now + timedelta(seconds=interval)
            midnight = datetime(now.year, now.month, now.day) + timedelta(days=1, seconds=30)
            return min(nxt, midnight)  # always read right after midnight

        def loop():
            time.sleep(5)
            while True:
                for did in self.tracked_devices():
                    cycle_day = (self.energy.data.get(did) or {}).get("cycle_day", 1)
                    try:
                        self.snapshot(did, cycle_day)
                    except Exception as e:
                        sys.stderr.write(f"[background] {did}: {e}\n")
                time.sleep(max(5.0, (next_wake() - datetime.now()).total_seconds()))

        threading.Thread(target=loop, name="energy-logger", daemon=True).start()
        print(f"จดเลขมิเตอร์อัตโนมัติทุก {self.cfg['log_interval_min']} นาที และหลังเที่ยงคืนทุกวัน")

    def reading_before(self, did, code, at_ms):
        """Latest cumulative reading in the 6 hours before at_ms, from Tuya report logs."""
        meta = self._spec_map(did).get(code) or FALLBACK_SPEC.get(code) or {}
        q = {"codes": code, "start_time": str(at_ms - 6 * 3600 * 1000), "end_time": str(at_ms), "size": "100"}
        for path, extra in ((f"/v2.0/cloud/thing/{did}/report-logs", {}),
                            (f"/v1.0/devices/{did}/logs", {"type": "7"})):
            try:
                r = self.client.get(path, {**q, **extra})
            except TuyaError:
                continue
            logs = r if isinstance(r, list) else ((r or {}).get("logs") or [])
            vals = []
            for item in logs:
                if item.get("code") == code:
                    try:
                        vals.append(float(item.get("value")))
                    except (TypeError, ValueError):
                        pass
            if vals:
                # Cumulative counter: the largest value is the last one before at_ms.
                raw = max(vals)
                scale = meta.get("scale", 0)
                return normalize_unit(raw / (10 ** scale) if scale else raw, meta.get("unit", ""))[0]
        return None

    def device_info(self, did, max_age=60):
        cached = self._info.get(did)
        if cached and time.monotonic() - cached[0] < max_age:
            return cached[1]
        info = first_ok(self.client, [(f"/v1.0/devices/{did}", None),
                                      (f"/v1.0/iot-03/devices/{did}", None)])
        self._info[did] = (time.monotonic(), info)
        return info

    def list_devices(self):
        if self.cfg["device_ids"]:
            out = []
            for did in self.cfg["device_ids"]:
                try:
                    out.append(norm_device(self.device_info(did)))
                except TuyaError:
                    out.append(norm_device({"id": did}))
            return out

        errors = []
        try:
            devices, last = [], None
            for _ in range(20):
                q = {"size": "100"}
                if last:
                    q["last_row_key"] = last
                r = self.client.get("/v1.0/iot-01/associated-users/devices", q) or {}
                devices += r.get("devices") or []
                last = r.get("last_row_key")
                if not r.get("has_more") or not last:
                    break
            if devices:
                return dedupe([norm_device(d) for d in devices])
            errors.append("associated-users: ไม่พบอุปกรณ์")
        except TuyaError as e:
            errors.append(str(e))

        try:
            devices, last_id = [], None
            for _ in range(20):
                q = {"page_size": "20"}
                if last_id:
                    q["last_id"] = last_id
                r = self.client.get("/v2.0/cloud/thing/device", q)
                batch = r if isinstance(r, list) else ((r or {}).get("list") or (r or {}).get("devices") or [])
                devices += batch
                if len(batch) < 20:
                    break
                last_id = batch[-1].get("id")
            if devices:
                return dedupe([norm_device(d) for d in devices])
            errors.append("cloud/thing: ไม่พบอุปกรณ์")
        except TuyaError as e:
            errors.append(str(e))

        raise TuyaError("ดึงรายการอุปกรณ์ไม่ได้ (" + " | ".join(errors) +
                        ") - ลองใส่ DEVICE_IDS ใน config.json")

    def _spec_map(self, did):
        now = time.time()
        cached = self._spec.get(did)
        if cached and cached[0] > now:
            return cached[1]
        try:
            spec = first_ok(self.client, [(f"/v1.0/devices/{did}/specifications", None),
                                          (f"/v1.0/iot-03/devices/{did}/specification", None)])
            spec_map = parse_spec(spec)
        except TuyaError:
            spec_map = {}
        try:
            # Non-standard devices often have an empty specification; the thing
            # model still carries unit and scale for every DP.
            for code, meta in parse_model(self.client.get(f"/v2.0/cloud/thing/{did}/model")).items():
                spec_map.setdefault(code, meta)
        except TuyaError:
            pass
        self._spec[did] = (now + SPEC_TTL_SECONDS, spec_map)
        return spec_map

    def _status(self, did, info):
        status = None
        if did not in self._shadow_only:
            try:
                status = first_ok(self.client, [(f"/v1.0/devices/{did}/status", None),
                                                (f"/v1.0/iot-03/devices/{did}/status", None)])
            except TuyaError:
                status = None
        if not status:
            # Standard-instruction status is empty for devices whose DPs aren't
            # mapped; shadow properties return the raw DP codes instead.
            try:
                shadow = self.client.get(f"/v2.0/cloud/thing/{did}/shadow/properties") or {}
                status = [{"code": p.get("code"), "value": p.get("value")}
                          for p in shadow.get("properties") or [] if p.get("code")]
                if status:
                    self._shadow_only.add(did)  # skip the empty call next time (saves quota)
            except TuyaError:
                status = None
        if not status and isinstance((info or {}).get("status"), list):
            status = info["status"]
        return status or []

    def debug(self, did):
        """Raw answers from every endpoint, to diagnose missing values."""
        calls = [
            ("info", f"/v1.0/devices/{did}"),
            ("status", f"/v1.0/devices/{did}/status"),
            ("status_iot03", f"/v1.0/iot-03/devices/{did}/status"),
            ("shadow", f"/v2.0/cloud/thing/{did}/shadow/properties"),
            ("spec", f"/v1.0/devices/{did}/specifications"),
            ("model", f"/v2.0/cloud/thing/{did}/model"),
        ]
        out = {}
        for name, path in calls:
            try:
                out[name] = {"path": path, "ok": True, "result": self.client.get(path)}
            except TuyaError as e:
                out[name] = {"path": path, "ok": False, "error": str(e)}
        info = (out["info"].get("result") or {}) if out["info"]["ok"] else {}
        for k in ("local_key", "ip", "lat", "lon", "uid", "owner_id"):
            info.pop(k, None)  # not needed for diagnosis
        return out

    def snapshot(self, did, cycle_day=1):
        with self._lock:
            cached = self._snap.get((did, cycle_day))
            if cached and time.monotonic() - cached[0] < MIN_FETCH_SECONDS:
                return cached[1]
            info = self.device_info(did)
            snap = build_snapshot(info, self._spec_map(did), self._status(did, info))
            attach_energy_log(snap, self.energy, did, cycle_day)
            self._snap[(did, cycle_day)] = (time.monotonic(), snap)
            return snap


class DemoBackend:
    """Fake meter and plug so the page can be tried without keys."""
    demo = True

    def __init__(self):
        self._energy = {"demo-meter": 1234.567, "demo-plug": 12.345}
        self._last = {}
        self.energy = EnergyLog(None)
        # Two weeks of fake history so the cost chart has something to show.
        today = date.today()
        for did, per_day in (("demo-meter", 14.0), ("demo-plug", 1.6)):
            days, reading = {}, self._energy[did] - per_day * 41
            for n in range(40, 0, -1):
                d = today - timedelta(days=n)
                days[d.isoformat()] = {"start": round(reading, 3), "start_t": midnight_ms(d), "start_src": "midnight"}
                reading += per_day * random.uniform(0.7, 1.3)
            self._energy[did] = reading + per_day * 0.4
            days[today.isoformat()] = {"start": round(reading, 3), "start_t": midnight_ms(today), "start_src": "midnight"}
            self.energy.data[did] = {"code": "forward_energy_total" if did == "demo-meter" else "demo_total",
                                     "days": days, "cycles": {}}

    def list_devices(self):
        return [
            {"id": "demo-meter", "name": "มิเตอร์ไฟบ้าน (สาธิต)", "category": "zndb",
             "product_name": "Demo DIN-rail meter", "online": True, "meter_like": True},
            {"id": "demo-plug", "name": "ปลั๊กตู้เย็น (สาธิต)", "category": "cz",
             "product_name": "Demo smart plug", "online": True, "meter_like": True},
        ]

    def snapshot(self, did, cycle_day=1):
        now = time.time()
        base = 850 if did == "demo-meter" else 95
        swing = 420 if did == "demo-meter" else 60
        power = max(0.0, base + swing * math.sin(now / 90) + random.gauss(0, base * 0.04))
        if did == "demo-meter" and random.random() < 0.08:
            power += random.uniform(800, 1600)  # kettle / microwave burst
        voltage = 229 + 2.5 * math.sin(now / 300) + random.gauss(0, 0.6)
        current = power / voltage
        self._energy[did] += power * (now - self._last.get(did, now)) / 3_600_000
        self._last[did] = now
        if did == "demo-meter":
            status = [
                {"code": "forward_energy_total", "value": int(self._energy[did] * 100)},
                {"code": "phase_a", "value": base64.b64encode(
                    int(voltage * 10).to_bytes(2, "big") + int(current * 1000).to_bytes(3, "big")
                    + int(power).to_bytes(3, "big")).decode()},
                {"code": "switch", "value": True},
            ]
            spec = {"forward_energy_total": {"unit": "kWh", "scale": 2, "name": "Total forward energy"}}
        else:
            status = [
                {"code": "switch_1", "value": True},
                {"code": "cur_power", "value": int(power * 10)},
                {"code": "cur_voltage", "value": int(voltage * 10)},
                {"code": "cur_current", "value": int(current * 1000)},
                {"code": "add_ele", "value": int(self._energy[did] * 1000)},
                {"code": "countdown_1", "value": 0},
            ]
            spec = {}
            # A cumulative counter so the plug demo also gets the cost panel.
            status.append({"code": "demo_total", "value": int(self._energy[did] * 1000)})
            spec = {"demo_total": {"unit": "kWh", "scale": 3, "name": "Demo cumulative energy"}}
        info = next(d for d in self.list_devices() if d["id"] == did)
        snap = build_snapshot(info, spec, status)
        if did == "demo-plug":
            e = snap["metrics"]["energy"]
            snap["metrics"]["energy"] = {**e, "value": self._energy[did], "code": "demo_total"}
        return attach_energy_log(snap, self.energy, did, cycle_day)


def dedupe(devices):
    seen, out = set(), []
    for d in devices:
        if d["id"] and d["id"] not in seen:
            seen.add(d["id"])
            out.append(d)
    return out


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------

def make_handler(backend, cfg):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body, ctype):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

        def _authorized(self):
            if not cfg["password"]:
                return True
            header = self.headers.get("Authorization", "")
            if header.startswith("Basic "):
                try:
                    user, _, pw = base64.b64decode(header[6:]).decode("utf-8").partition(":")
                except (ValueError, UnicodeDecodeError):
                    user, pw = "", ""
                ok_user = hmac.compare_digest(user.encode(), cfg["user"].encode())
                ok_pw = hmac.compare_digest(pw.encode(), cfg["password"].encode())
                if ok_user and ok_pw:
                    return True
                time.sleep(1)  # slow down guessing
            body = "ต้องใส่ชื่อผู้ใช้และรหัสผ่าน".encode("utf-8")
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Energy dashboard", charset="UTF-8"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return False

        def do_GET(self):
            if not self._authorized():
                return
            url = urlparse(self.path)
            try:
                if url.path in ("/", "/index.html", "/dashboard.html"):
                    with open(os.path.join(HERE, "dashboard.html"), "rb") as f:
                        self._send(200, f.read(), "text/html; charset=utf-8")
                elif url.path == "/api/config":
                    self._json(200, {"demo": backend.demo,
                                     "endpoint": None if backend.demo else cfg["endpoint"],
                                     "min_interval": MIN_FETCH_SECONDS})
                elif url.path == "/api/devices":
                    self._json(200, {"devices": backend.list_devices()})
                elif url.path == "/api/debug":
                    did = (parse_qs(url.query).get("id") or [""])[0].strip()
                    if backend.demo or not did:
                        self._json(400, {"error": "ใช้ได้เฉพาะโหมดข้อมูลจริง และต้องระบุ ?id=<device id>"})
                    else:
                        self._send(200, json.dumps(backend.debug(did), ensure_ascii=False, indent=2),
                                   "application/json; charset=utf-8")
                elif url.path == "/api/device":
                    qs = parse_qs(url.query)
                    did = (qs.get("id") or [""])[0].strip()
                    try:
                        cycle_day = min(31, max(1, int((qs.get("cycle_day") or ["1"])[0])))
                    except ValueError:
                        cycle_day = 1
                    if not did:
                        self._json(400, {"error": "ต้องระบุ id"})
                    else:
                        self._json(200, backend.snapshot(did, cycle_day))
                else:
                    self._json(404, {"error": "not found"})
            except TuyaError as e:
                self._json(502, {"error": str(e), "code": e.code})
            except Exception as e:  # keep the server alive, report to the page
                self._json(500, {"error": f"{type(e).__name__}: {e}"})

        def log_message(self, fmt, *args):
            if len(args) > 1 and str(args[1])[:1] in ("4", "5"):
                sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    return Handler


def main():
    ap = argparse.ArgumentParser(description="Tuya energy meter dashboard")
    ap.add_argument("--demo", action="store_true", help="ใช้ข้อมูลสาธิต ไม่ต้องมีคีย์")
    ap.add_argument("--port", type=int, help="พอร์ต (ค่าเริ่มต้น 8765)")
    ap.add_argument("--no-browser", action="store_true", help="ไม่ต้องเปิดเบราว์เซอร์อัตโนมัติ")
    args = ap.parse_args()

    cfg = load_config()
    if args.port:
        cfg["port"] = args.port

    if args.demo:
        backend = DemoBackend()
        print("โหมดสาธิต: ใช้ข้อมูลจำลอง")
    else:
        if is_placeholder(cfg["access_id"]) or is_placeholder(cfg["access_key"]):
            print("ยังไม่ได้ใส่ TUYA_ACCESS_ID / TUYA_ACCESS_KEY ใน config.json\n"
                  "  1) คัดลอก config.example.json เป็น config.json\n"
                  "  2) ใส่ Access ID / Access Secret จาก Tuya Developer Platform\n"
                  "  หรือรันด้วย --demo เพื่อดูหน้าตาก่อน")
            sys.exit(1)
        backend = CloudBackend(cfg)
        print(f"Tuya endpoint: {cfg['endpoint']}")

    public = cfg["host"] not in ("127.0.0.1", "localhost", "::1")
    if (public or cfg["require_password"]) and not args.demo:
        if is_placeholder(cfg["password"]) or len(cfg["password"]) < 8:
            print("ต้องตั้ง DASHBOARD_PASSWORD (อย่างน้อย 8 ตัวอักษร) ใน config.json ก่อนเปิดให้เข้าจากภายนอก")
            sys.exit(1)

    if isinstance(backend, CloudBackend):
        backend.start_background()

    url = f"http://127.0.0.1:{cfg['port']}/"
    server = ThreadingHTTPServer((cfg["host"], cfg["port"]), make_handler(backend, cfg))
    print(f"แดชบอร์ดพร้อมแล้วที่ {url}  (กด Ctrl+C เพื่อหยุด)"
          + ("  · ต้องใส่รหัสผ่าน" if cfg["password"] else ""))
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nหยุดแล้ว")


if __name__ == "__main__":
    main()
