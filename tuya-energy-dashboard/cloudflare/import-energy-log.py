#!/usr/bin/env python3
"""
Turn energy_log.json from the PC version into SQL for the Cloudflare D1 database.

    uv run import-energy-log.py ..\\energy_log.json import.sql
    npx wrangler d1 execute tuya-dashboard --remote --file=import.sql
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def q(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return repr(v)
    return "'" + str(v).replace("'", "''") + "'"


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "energy_log.json")
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    with open(os.path.join(HERE, "schema.sql"), encoding="utf-8") as f:
        out = [f.read().strip()]
    for did, dev in data.items():
        out.append("INSERT OR REPLACE INTO devices (device_id, code, cycle_day, updated) VALUES "
                   f"({q(did)}, {q(dev['code'])}, {q(int(dev.get('cycle_day', 1)))}, NULL);")
        for day, d in sorted(dev.get("days", {}).items()):
            out.append("INSERT OR REPLACE INTO days (device_id, day, start, start_t, start_src, last, last_t) VALUES "
                       f"({q(did)}, {q(day)}, {q(d['start'])}, {q(d['start_t'])}, {q(d['start_src'])}, "
                       f"{q(d.get('last'))}, {q(d.get('last_t'))});")
        for start, c in sorted(dev.get("cycles", {}).items()):
            out.append("INSERT OR REPLACE INTO cycles (device_id, cycle_start, value, t, src) VALUES "
                       f"({q(did)}, {q(start)}, {q(c['value'])}, {q(c['t'])}, {q(c['src'])});")
    text = "\n".join(out) + "\n"
    if len(sys.argv) > 2:
        # Write UTF-8 directly: PowerShell's ">" would save UTF-16, which wrangler can't read.
        with open(sys.argv[2], "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print(f"เขียน {sys.argv[2]} แล้ว ({len(out) - 1} คำสั่ง)")
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
