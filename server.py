# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=1.20,<2", "httpx>=0.27", "tzdata"]
# ///
"""
Intervals.icu workouts MCP server (unofficial).

Lets Claude read your training and put structured workouts on your Intervals.icu
calendar. Intervals.icu then sends them to your watch or bike computer.

You run your own copy with your own key. It only talks to Intervals.icu and to
the Claude app you connect.

Env vars (explained in README.md):
  ICU_API_KEY     required  Intervals.icu > Settings > Developer Settings
  TZ_NAME         your timezone, e.g. Europe/London (default UTC)
  ICU_ATHLETE_ID  optional  defaults to "0" = whoever owns the key
  MCP_SECRET      required when hosted: part of the URL, so only you get in
  PORT            set by the host; present = run over HTTP, absent = stdio
"""
from __future__ import annotations

import logging
import os
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

BASE = "https://intervals.icu/api/v1"
API_KEY = os.environ.get("ICU_API_KEY", "")
ATHLETE = os.environ.get("ICU_ATHLETE_ID", "0")
PUSH_WINDOW_DAYS = 7
PORT = os.environ.get("PORT")
SECRET = os.environ.get("MCP_SECRET", "")
HOSTED = bool(PORT)
TZ = ZoneInfo(os.environ.get("TZ_NAME", "UTC"))

if HOSTED and not re.fullmatch(r"[A-Za-z0-9_-]{24,}", SECRET):
    raise SystemExit("MCP_SECRET must be 24 or more letters, digits, - or _ (it becomes part of the URL)")

SYNTAX_GUIDE = """\
Intervals.icu workout text (goes in `workout_text`). One step per line, each
starting with "- ". Blank lines separate sections. A line like "4x" (or a
section header ending in "4x", e.g. "Main set 4x") repeats the steps below it
until the next blank line.

Durations:  30s, 5m, 1h, 1h30m      Distances: 400mtr, 1km, 1.5km, 100mtr (swim)
Targets:
  Ride power   - 10m 75%            (% of FTP)   - 5m 250w   - 10m Z2
  Ramp         - 10m ramp 50%-75%
  Cadence      - 5m 90% 95rpm
  Heart rate   - 20m 70% HR          - 30m Z2 HR   (% of threshold HR / HR zone)
  Run pace     - 5m 90% Pace         - 2km 4:15/km Pace   - 10m Z2 Pace
  Text after the target is shown as a cue, e.g. "- 4m 105% stay seated"

Example (Ride):
Warmup
- 10m ramp 50%-70%

Main set 4x
- 4m 105%
- 3m 55%

Cooldown
- 10m 50%

Example (Run):
Warmup
- 15m Z2 Pace

5x
- 1km 4:05/km Pace
- 2m Z1 Pace

Cooldown
- 10m Z1 Pace

Rules of thumb: always state the target type explicitly for runs (Pace or HR),
use % of threshold so zones stay correct when thresholds change, and keep the
total step count reasonable (watches cap steps per workout).
"""

mcp = FastMCP(
    "intervals-icu",
    host="0.0.0.0" if HOSTED else "127.0.0.1",
    port=int(PORT or 8000),
    streamable_http_path=f"/{SECRET}/mcp" if HOSTED else "/mcp",
    stateless_http=True,
    # Hosted copies sit behind a proxy; the secret path protects them instead.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    instructions=(
    "Plan and manage workouts on the user's Intervals.icu calendar. "
    "Before writing a workout, call get_athlete_zones and, if load matters, "
    "get_wellness / get_recent_activities. Write steps using the syntax in "
    "workout_syntax_guide. Workouts more than about 7 days ahead don't reach "
    "the user's watch until closer to the day."
))


# ---------------------------------------------------------------- helpers

def _today() -> date:
    """Today in your timezone (the server itself runs in UTC)."""
    return datetime.now(TZ).date()


_ICU: httpx.Client | None = None


def _client():
    """Intervals.icu, over one kept-open connection (a new TLS handshake per call cost ~0.1-0.3 s)."""
    global _ICU
    if not API_KEY:
        raise RuntimeError("ICU_API_KEY is not set")
    if _ICU is None:
        _ICU = httpx.Client(base_url=BASE, auth=("API_KEY", API_KEY), timeout=30)
    from contextlib import nullcontext
    return nullcontext(_ICU)


def _req(method: str, path: str, **kw) -> Any:
    with _client() as c:
        r = c.request(method, path, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"Intervals.icu {r.status_code}: {r.text[:500]}")
        return r.json() if r.content else None


def _day(d: str) -> str:
    """Normalise YYYY-MM-DD (or 'today'/'tomorrow') to Intervals' midnight format."""
    d = d.strip().lower()
    if d == "today":
        dt = _today()
    elif d == "tomorrow":
        dt = _today() + timedelta(days=1)
    else:
        dt = datetime.fromisoformat(d[:10]).date()
    return f"{dt.isoformat()}T00:00:00"


def _window_note(day_iso: str) -> str | None:
    dt = datetime.fromisoformat(day_iso).date()
    delta = (dt - _today()).days
    if delta < 0:
        return "Date is in the past; it won't be sent to a watch."
    if delta > PUSH_WINDOW_DAYS:
        return (f"Date is {delta} days out; Intervals only sends about {PUSH_WINDOW_DAYS} "
                "days ahead, so it will reach the watch closer to the day.")
    return None


def _step_count(doc: Any) -> int:
    if not isinstance(doc, dict):
        return 0
    def count(steps):
        n = 0
        for s in steps or []:
            n += 1 + count(s.get("steps"))
        return n
    return count(doc.get("steps"))


def _summarise_event(e: dict) -> dict:
    out = {
        "id": e.get("id"),
        "date": (e.get("start_date_local") or "")[:10],
        "name": e.get("name"),
        "type": e.get("type"),
        "category": e.get("category"),
        "moving_time_min": round((e.get("moving_time") or 0) / 60) or None,
        "load": e.get("icu_training_load"),
        "description": e.get("description"),
    }
    if e.get("category") == "WORKOUT":
        out["parsed_steps"] = _step_count(e.get("workout_doc"))
    return out


# ---------------------------------------------------------------- tools

@mcp.tool()
def workout_syntax_guide() -> str:
    """Return the Intervals.icu workout text syntax. Read before writing workouts."""
    return SYNTAX_GUIDE


@mcp.tool()
def get_athlete_zones() -> dict:
    """FTP, threshold pace/HR and zones per sport, so workouts use the right targets."""
    a = _req("GET", f"/athlete/{ATHLETE}")
    sports = []
    for s in a.get("sportSettings") or []:
        sports.append({
            "types": s.get("types"),
            "ftp": s.get("ftp"),
            "lthr": s.get("lthr"),
            "max_hr": s.get("max_hr"),
            "threshold_pace": s.get("threshold_pace"),
            "pace_units": s.get("pace_units"),
            "power_zones": s.get("power_zones"),
            "hr_zones": s.get("hr_zones"),
            "pace_zones": s.get("pace_zones"),
        })
    return {"name": a.get("name"), "weight": a.get("icu_weight"), "sports": sports}


@mcp.tool()
def get_wellness(days: int = 14) -> list[dict]:
    """Daily fitness (CTL), fatigue (ATL), form, resting HR, HRV and sleep for the last N days."""
    newest = _today()
    oldest = newest - timedelta(days=days)
    rows = _req("GET", f"/athlete/{ATHLETE}/wellness",
                params={"oldest": oldest.isoformat(), "newest": newest.isoformat()})
    out = []
    for w in rows or []:
        ctl, atl = w.get("ctl"), w.get("atl")
        out.append({
            "date": w.get("id"),
            "ctl": round(ctl, 1) if ctl is not None else None,
            "atl": round(atl, 1) if atl is not None else None,
            "form": round(ctl - atl, 1) if ctl is not None and atl is not None else None,
            "resting_hr": w.get("restingHR"),
            "hrv": w.get("hrv"),
            "sleep_h": round(w["sleepSecs"] / 3600, 1) if w.get("sleepSecs") else None,
        })
    return out


@mcp.tool()
def get_recent_activities(days: int = 14) -> list[dict]:
    """Completed activities for the last N days (type, duration, distance, load)."""
    newest = _today()
    oldest = newest - timedelta(days=days)
    rows = _req("GET", f"/athlete/{ATHLETE}/activities",
                params={"oldest": oldest.isoformat(), "newest": newest.isoformat()})
    return [{
        "date": (a.get("start_date_local") or "")[:10],
        "name": a.get("name"),
        "type": a.get("type"),
        "moving_time_min": round((a.get("moving_time") or 0) / 60),
        "distance_km": round((a.get("distance") or 0) / 1000, 2),
        "load": a.get("icu_training_load"),
        "avg_hr": a.get("average_heartrate"),
    } for a in rows or []]


# Full, unrounded workouts. Read-only.

def _pick(a: dict, *keys: str) -> Any:
    return next((a[k] for k in keys if a.get(k) is not None), None)


def _log_row(a: dict) -> dict:
    r1 = lambda v, n=1: round(float(v), n) if isinstance(v, (int, float)) else None
    row = {"id": str(a.get("id")), "start": (a.get("start_date_local") or "")[:19], "name": a.get("name"),
           "type": a.get("type"), "distance_m": r1(a.get("distance")), "moving_s": a.get("moving_time"),
           "avg_hr": r1(a.get("average_heartrate")), "max_hr": a.get("max_heartrate"),
           "avg_watts": r1(_pick(a, "icu_average_watts", "average_watts")), "np_watts": r1(a.get("icu_weighted_avg_watts")),
           "device_watts": a.get("device_watts"), "ftp": a.get("icu_ftp"), "load": a.get("icu_training_load"),
           "climb_m": r1(a.get("total_elevation_gain")), "cadence": r1(a.get("average_cadence")),
           "kcal": a.get("calories"), "weather_c": r1(a.get("average_weather_temp")), "snow": a.get("max_snow") or None,
           "rain": a.get("max_rain") or None, "source": a.get("source")}
    return {k: v for k, v in row.items() if v is not None}


@mcp.tool()
def get_training_log(oldest: str, newest: str = "today") -> dict:
    """Completed workouts between two dates (YYYY-MM-DD) in full: exact distance/time, HR, power, FTP, climb, load."""
    o, n = _day(oldest)[:10], _day(newest)[:10]
    rows = _req("GET", f"/athlete/{ATHLETE}/activities", params={"oldest": o, "newest": f"{n}T23:59:59"}) or []
    # Workouts Intervals only knows through Strava come back as empty stubs: leave them out, but say how many.
    ok = [a for a in rows if a.get("type") and a.get("moving_time")]
    return {"oldest": o, "newest": n, "activities": [_log_row(a) for a in ok], "left_out": len(rows) - len(ok)}


@mcp.tool()
def get_workout_detail(activity_id: str, points: int = 220) -> dict:
    """One completed workout's route, laps and HR / speed / power / cadence / height over time, thinned to about `points` samples.
    A run's cadence is counted on one leg, as in get_training_log: double it for steps a minute."""
    aid = str(activity_id).strip()
    if not aid.isalnum():
        raise ValueError("activity_id must be an id from get_training_log")
    points = max(20, min(int(points), 1000))
    raw = _req("GET", f"/activity/{aid}/streams.json",
               params={"types": "time,heartrate,velocity_smooth,watts,cadence,altitude,latlng"}) or []
    got = {s.get("type"): s for s in raw if isinstance(s, dict)}
    size = max((len(s.get("data") or []) for s in got.values()), default=0)
    idx = sorted({round(i * (size - 1) / (points - 1)) for i in range(points)}) if size > 1 else []
    thin = lambda v: [v[i] if i < len(v) else None for i in idx]
    out: dict[str, Any] = {"id": aid}
    for kind, name in (("time", "time_s"), ("heartrate", "hr"), ("velocity_smooth", "speed_ms"), ("watts", "watts"), ("cadence", "cadence"), ("altitude", "height_m")):
        v = (got.get(kind) or {}).get("data") or []
        if any(x for x in v):
            out[name] = thin(v)
    ll = got.get("latlng") or {}
    lat, lng = ll.get("data") or [], ll.get("data2") or []
    pairs = list(zip(lat, lng)) if lng else [p for p in lat if isinstance(p, (list, tuple)) and len(p) == 2]
    if len(pairs) > 1:
        pts = [pairs[i] for i in sorted({round(k * (len(pairs) - 1) / (points - 1)) for k in range(points)})]
        out["route"] = [[round(a, 5), round(b, 5)] for a, b in pts if a is not None and b is not None]
    try:
        iv = (_req("GET", f"/activity/{aid}/intervals") or {}).get("icu_intervals") or []
    except RuntimeError:
        iv = []   # no laps is no reason to lose the graphs
    out["laps"] = [{k: v for k, v in {"label": x.get("label"), "kind": x.get("type"), "distance_m": x.get("distance"),
                    "moving_s": x.get("moving_time"), "avg_hr": x.get("average_heartrate"),
                    "avg_watts": x.get("average_watts")}.items() if v is not None} for x in iv[:60]]
    return out


@mcp.tool()
def list_planned(oldest: str = "today", newest: str | None = None) -> list[dict]:
    """Planned workouts/events between two dates (YYYY-MM-DD or 'today'). Defaults to the next 7 days."""
    o = _day(oldest)[:10]
    n = _day(newest)[:10] if newest else (date.fromisoformat(o) + timedelta(days=7)).isoformat()
    rows = _req("GET", f"/athlete/{ATHLETE}/events", params={"oldest": o, "newest": n})
    return [_summarise_event(e) for e in rows or []]


@mcp.tool()
def create_workout(day: str, sport: str, name: str, workout_text: str) -> dict:
    """
    Create a structured workout on the calendar.

    day: YYYY-MM-DD, 'today' or 'tomorrow'.
    sport: Intervals type, e.g. Run, Ride, VirtualRide, Swim, WeightTraining.
    workout_text: steps in Intervals.icu syntax (see workout_syntax_guide).
    Returns the created event, including how many steps Intervals parsed.
    If parsed_steps is 0 the text was not understood and the watch will get an empty workout.
    """
    day_iso = _day(day)
    e = _req("POST", f"/athlete/{ATHLETE}/events", json={
        "category": "WORKOUT",
        "start_date_local": day_iso,
        "type": sport,
        "name": name,
        "description": workout_text,
    })
    out = _summarise_event(e)
    notes = [n for n in [_window_note(day_iso)] if n]
    if out.get("parsed_steps") == 0:
        notes.append("Intervals parsed 0 steps: fix the workout text and update.")
    out["notes"] = notes
    return out


@mcp.tool()
def update_workout(event_id: int, day: str | None = None, name: str | None = None,
                   workout_text: str | None = None, sport: str | None = None) -> dict:
    """Change an existing planned workout. Only the fields you pass are updated."""
    body: dict[str, Any] = {}
    if day:
        body["start_date_local"] = _day(day)
    if name:
        body["name"] = name
    if workout_text:
        body["description"] = workout_text
    if sport:
        body["type"] = sport
    if not body:
        raise ValueError("Nothing to update")
    e = _req("PUT", f"/athlete/{ATHLETE}/events/{event_id}", json=body)
    out = _summarise_event(e)
    if out.get("parsed_steps") == 0:
        out["notes"] = ["Intervals parsed 0 steps: fix the workout text."]
    return out


@mcp.tool()
def delete_workout(event_id: int) -> str:
    """Delete a planned workout/event from the calendar (a copy already sent to a watch may stay there)."""
    _req("DELETE", f"/athlete/{ATHLETE}/events/{event_id}")
    return f"Deleted event {event_id}"




class _HideSecret(logging.Filter):
    """The hosted MCP address has the secret in its path; keep it out of access logs."""
    def filter(self, record: logging.LogRecord) -> bool:
        if SECRET and isinstance(record.args, tuple):
            record.args = tuple(a.replace(SECRET, "***") if isinstance(a, str) else a for a in record.args)
        if SECRET and isinstance(record.msg, str) and SECRET in record.msg:
            record.msg = record.msg.replace(SECRET, "***")
        return True


if __name__ == "__main__":
    for name in ("uvicorn.access", "uvicorn.error", "uvicorn", "mcp", "httpx"):
        logging.getLogger(name).addFilter(_HideSecret())
    mcp.run(transport="streamable-http" if HOSTED else "stdio")
