#!/usr/bin/env python3
"""
fake_sensor_data.py - generate realistic fake readings for the college
noise / CO2 sensors so they look like they have been running all day.

It reproduces what the real Arduino sketch does:

  * A digital noise pin must be HIGH for more than 15 loop ticks in a row
    before `loud` flips to 1; any LOW tick resets it straight back to 0.
  * CO2 is simulated by the sketch's simulate_co2():
        quiet -> drifts down towards ~400 ppm
        loud  -> drifts up towards ~2000 ppm and hovers there
  * One reading roughly every 1.4 s (the gap seen in the real data).

On top of that, how likely the noise pin is to be HIGH depends on the location
and the time of day (see PROFILES below):

  * Ground Floor Le Cheile and Overflow Canteen are closed after 17:00
  * the real data was collected at busy times, so quieter times are modelled
    as mostly "not loud" (and CO2 therefore sits near 400 ppm)
  * weekends are very quiet

Output rows match the real table:
    id, noise (0/1), co2_ppm, location, status ('loud'/'not loud'),
    timestamp (UTC ISO-8601, e.g. 2026-11-30T10:11:54.354482+00:00)

Usage
-----
  # fill the last 7 days (real rows already in the DB are left alone and the
  # fake data joins up with them):
  python fake_sensor_data.py backfill --db sensors.db --days 7

  # fill an explicit range (local Irish time):
  python fake_sensor_data.py backfill --db sensors.db --start 2026-11-23 --end 2026-11-30

  # keep inserting new rows in real time, forever (Ctrl+C to stop):
  python fake_sensor_data.py live --db sensors.db

The table is auto-detected (any table with noise/co2_ppm/location/timestamp
columns); override with --table. If the DB or table doesn't exist it is created.
"""

import argparse
import heapq
import math
import random
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo("Europe/Dublin")
except Exception:  # tzdata missing - fall back to UTC (identical to Dublin in winter)
    LOCAL_TZ = timezone.utc

# --------------------------------------------------------------------------
# CONFIG - tweak these to taste
# --------------------------------------------------------------------------

# Probability the room is "loud" at a given local hour (hour, probability).
# Values are linearly interpolated between points. `open`/`close` are local
# hours; outside them the area is closed and only very occasionally loud
# (cleaners, a dropped tray...).
PROFILES = {
    "Le Cheile Ground Floor": dict(
        open=8, close=17,
        points=[(8, 0.10), (9, 0.25), (10, 0.50), (11, 0.60), (12, 0.85),
                (13, 0.90), (14, 0.60), (15, 0.45), (16, 0.25), (17, 0.05)],
    ),
    "Overflow Canteen": dict(
        # only really used around lunch
        open=8, close=17,
        points=[(8, 0.02), (10, 0.04), (11, 0.25), (12, 0.80), (13, 0.95),
                (14, 0.50), (15, 0.10), (17, 0.02)],
    ),
    "Le Cheile First Floor": dict(
        # not stated as closing at 5, so it stays open later (edit `close` if not)
        open=8, close=21,
        points=[(8, 0.08), (10, 0.40), (12, 0.60), (13, 0.80), (14, 0.95),
                (15, 0.90), (16, 0.65), (17, 0.35), (18, 0.20), (20, 0.10),
                (21, 0.05)],
    ),
}

CLOSED_P = 0.004          # chance-ish of noise while closed / overnight
WEEKEND_FACTOR = 0.10     # Saturday/Sunday are mostly empty
MAX_P = 0.97              # even the busiest moment has the odd quiet gap
DAY_VARIATION = 0.15      # day-to-day busyness (log-normal sigma)
HOUR_VARIATION = 0.20     # hour-to-hour busyness (log-normal sigma)

MEAN_INTERVAL = 1.4       # seconds between readings (real data median ~1.42 s)
MIN_INTERVAL = 0.8        # fastest gap seen in the real data

DEFAULT_TABLE = "readings"

# --------------------------------------------------------------------------
# Busyness model
# --------------------------------------------------------------------------


def _interp(points, h):
    if h <= points[0][0]:
        return points[0][1]
    for (h0, p0), (h1, p1) in zip(points, points[1:]):
        if h0 <= h <= h1:
            return p0 + (p1 - p0) * (h - h0) / (h1 - h0)
    return points[-1][1]


@lru_cache(maxsize=None)
def _day_factor(loc, date):
    return math.exp(random.Random(f"{loc}|{date}").gauss(0, DAY_VARIATION))


@lru_cache(maxsize=None)
def _hour_factor(loc, date, hour):
    return math.exp(random.Random(f"{loc}|{date}|{hour}").gauss(0, HOUR_VARIATION))


def loud_probability(loc, utc_dt):
    """Long-run fraction of time this location is loud at this moment."""
    local = utc_dt.astimezone(LOCAL_TZ)
    cfg = PROFILES[loc]
    h = local.hour + local.minute / 60
    if h < cfg["open"] or h >= cfg["close"]:
        return CLOSED_P
    p = _interp(cfg["points"], h)
    p *= _day_factor(loc, local.date()) * _hour_factor(loc, local.date(), local.hour)
    if local.weekday() >= 5:
        p *= WEEKEND_FACTOR
    return min(MAX_P, max(CLOSED_P, p))


# --------------------------------------------------------------------------
# Sensor simulation (mirrors the Arduino sketch)
# --------------------------------------------------------------------------


class Sensor:
    def __init__(self, name, rng, co2=400, loud=0):
        self.name = name
        self.rng = rng
        self.co2 = co2
        self.loud = loud
        self.pin_high = bool(loud)
        self.counter = 16 if loud else 0

    def _simulate_co2(self):
        # Arduino random(a, b) is [a, b) -> randrange(a, b)
        r, c, loud = self.rng, self.co2, self.loud
        if c <= 400 and not loud:
            c += r.randrange(0, 20)
        elif c <= 2000 and loud:
            c += r.randrange(-20, 50)
        elif c >= 400 and not loud:
            c += r.randrange(-40, 20)
        elif c >= 2000 and loud:
            c -= r.randrange(0, 20)
        self.co2 = c

    def step(self, p, dt):
        """Advance one loop tick. p = target loud fraction, dt = seconds."""
        # Noise bursts: loud stretches are long when it's busy and short when
        # it's quiet. Mean loud length L and mean quiet length Q are chosen so
        # that the long-run loud fraction is ~p. Switching is a per-tick hazard
        # so changes in p through the day take effect immediately.
        L = 30 + 600 * p * p
        Q = L * (1 - p) / p
        mean = L if self.pin_high else Q
        if self.rng.random() < 1 - math.exp(-dt / mean):
            self.pin_high = not self.pin_high

        # --- sketch's loop() ---
        if self.pin_high:
            self.counter += 1
        else:
            self.counter = 0
            self.loud = 0
        if self.counter > 15:
            self.loud = 1
        self._simulate_co2()
        return self.loud, self.co2

    def sync(self, co2, loud):
        """Continue seamlessly from a real reading."""
        self.co2, self.loud = co2, loud
        self.pin_high = bool(loud)
        self.counter = 16 if loud else 0


def next_interval(rng):
    return max(MIN_INTERVAL, rng.lognormvariate(math.log(MEAN_INTERVAL), 0.3))


# --------------------------------------------------------------------------
# Database helpers
# --------------------------------------------------------------------------


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def open_db(path, table):
    conn = sqlite3.connect(path)
    if table is None:
        for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{name}")')}
            if {"noise", "co2_ppm", "location", "timestamp"} <= cols:
                table = name
                break
        else:
            table = DEFAULT_TABLE
    conn.execute(
        f'''CREATE TABLE IF NOT EXISTS "{table}" (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                noise INTEGER, co2_ppm INTEGER, location TEXT,
                status TEXT, timestamp TEXT)'''
    )
    return conn, table


def insert_rows(conn, table, rows):
    conn.executemany(
        f'INSERT INTO "{table}" (noise, co2_ppm, location, status, timestamp) VALUES (?,?,?,?,?)',
        rows,
    )
    conn.commit()


def make_row(loc, loud, co2, dt):
    return (loud, co2, loc, "loud" if loud else "not loud", iso(dt))


def real_blocks(conn, table, loc, start, end, gap=60):
    """Existing rows merged into (start, end, last_noise, last_co2) blocks so
    fake data never overlaps real data."""
    rows = conn.execute(
        f'SELECT timestamp, noise, co2_ppm FROM "{table}" '
        "WHERE location=? AND timestamp>=? AND timestamp<=? ORDER BY timestamp",
        (loc, iso(start), iso(end)),
    ).fetchall()
    blocks = []
    for ts, noise, co2 in rows:
        t = datetime.fromisoformat(ts)
        if blocks and (t - blocks[-1][1]).total_seconds() <= gap:
            blocks[-1][1], blocks[-1][2], blocks[-1][3] = t, noise, co2
        else:
            blocks.append([t, t, noise, co2])
    return blocks


# --------------------------------------------------------------------------
# Modes
# --------------------------------------------------------------------------


def backfill(conn, table, start, end, seed=None):
    total = 0
    for loc in PROFILES:
        rng = random.Random(f"{seed}|{loc}" if seed is not None else None)
        sensor = Sensor(loc, rng)
        blocks = real_blocks(conn, table, loc, start, end)
        bi = 0
        t, batch, count = start, [], 0
        last_minute, p = None, CLOSED_P

        while t < end:
            # jump over any stretch where real data already exists
            while bi < len(blocks) and blocks[bi][1] < t:
                bi += 1
            if bi < len(blocks) and blocks[bi][0] <= t:
                b = blocks[bi]
                sensor.sync(b[3], b[2])
                t = b[1] + timedelta(seconds=next_interval(rng))
                bi += 1
                continue

            minute = int(t.timestamp() // 60)
            if minute != last_minute:
                p, last_minute = loud_probability(loc, t), minute

            dt = next_interval(rng)
            loud, co2 = sensor.step(p, dt)
            batch.append(make_row(loc, loud, co2, t))
            t += timedelta(seconds=dt)

            if len(batch) >= 20000:
                insert_rows(conn, table, batch)
                count += len(batch)
                batch = []
        if batch:
            insert_rows(conn, table, batch)
            count += len(batch)
        print(f"{loc}: inserted {count:,} rows")
        total += count
    print(f"Done - {total:,} rows added to '{table}'.")


def live(conn, table):
    rng = random.Random()
    sensors, heap = {}, []
    now = time.time()
    now_utc = datetime.now(timezone.utc)
    for i, loc in enumerate(PROFILES):
        p_now = loud_probability(loc, now_utc)
        last = conn.execute(
            f'SELECT noise, co2_ppm, timestamp FROM "{table}" WHERE location=? ORDER BY id DESC LIMIT 1',
            (loc,),
        ).fetchone()
        recent = False
        if last and last[2]:
            try:
                age_s = (now_utc - datetime.fromisoformat(last[2])).total_seconds()
                recent = 0 <= age_s <= 120
            except ValueError:
                recent = False
        if recent:
            sensors[loc] = Sensor(loc, rng)
            sensors[loc].sync(last[1], last[0])
        else:
            init_loud = 1 if rng.random() < p_now else 0
            init_co2 = round(420 + p_now * 900 + rng.uniform(-20, 40))
            sensors[loc] = Sensor(loc, rng, co2=max(400, init_co2), loud=init_loud)
        heapq.heappush(heap, (now + i * 0.4, loc))  # stagger the three sensors
    print("Inserting live fake readings - Ctrl+C to stop.")
    try:
        while True:
            due, loc = heapq.heappop(heap)
            time.sleep(max(0, due - time.time()))
            dt = next_interval(rng)
            ts = datetime.now(timezone.utc)
            loud, co2 = sensors[loc].step(loud_probability(loc, ts), dt)
            insert_rows(conn, table, [make_row(loc, loud, co2, ts)])
            heapq.heappush(heap, (due + dt, loc))
    except KeyboardInterrupt:
        print("Stopped.")


def parse_local(s):
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    return dt.astimezone(timezone.utc)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["backfill", "live"])
    ap.add_argument("--db", required=True, help="path to the SQLite database")
    ap.add_argument("--table", help="table name (auto-detected by default)")
    ap.add_argument("--days", type=float, help="backfill the last N days up to now")
    ap.add_argument("--start", help="backfill start, local time e.g. 2026-11-23 or 2026-11-23T08:00")
    ap.add_argument("--end", help="backfill end, local time (default: now)")
    ap.add_argument("--seed", type=int, help="make the backfill reproducible")
    args = ap.parse_args()

    conn, table = open_db(args.db, args.table)
    if args.mode == "live":
        live(conn, table)
        return

    end = parse_local(args.end) if args.end else datetime.now(timezone.utc)
    if args.start:
        start = parse_local(args.start)
    elif args.days:
        start = end - timedelta(days=args.days)
    else:
        ap.error("backfill needs --days or --start")
    print(f"Backfilling {start.astimezone(LOCAL_TZ):%Y-%m-%d %H:%M} -> {end.astimezone(LOCAL_TZ):%Y-%m-%d %H:%M} into '{table}'")
    backfill(conn, table, start, end, args.seed)


if __name__ == "__main__":
    main()
