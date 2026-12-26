"""Offline tests: no key and no network needed. Run with: python -m pytest"""
import asyncio
import importlib.util
import os
import sys
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parent.parent / "server.py"


@pytest.fixture
def load(monkeypatch):
    def _load(**env):
        for k in ("PORT", "MCP_SECRET", "ICU_API_KEY"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        spec = importlib.util.spec_from_file_location("server_under_test", SERVER)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m
    return _load


def test_tools_and_missing_key(load):
    m = load()
    assert {t.name for t in asyncio.run(m.mcp.list_tools())} == {
        "workout_syntax_guide", "get_athlete_zones", "get_wellness", "get_recent_activities",
        "get_training_log", "get_workout_detail", "list_planned", "create_workout",
        "update_workout", "delete_workout"}
    with pytest.raises(RuntimeError, match="ICU_API_KEY"):
        m.get_athlete_zones()


@pytest.mark.parametrize("secret", ["", "short", "a" * 30 + "/", "a" * 30 + "="])
def test_hosted_refuses_weak_or_unusable_secret(load, secret):
    with pytest.raises(SystemExit):
        load(PORT="8000", MCP_SECRET=secret)


def test_create_update_delete_send_the_right_requests(load):
    m, calls = load(ICU_API_KEY="x"), []

    def fake(method, path, **kw):
        calls.append((method, path, kw.get("json")))
        return {"id": 7, "category": "WORKOUT", "workout_doc": {"steps": [{"steps": [{}, {}]}]}}
    m._req = fake
    out = m.create_workout("2020-01-01", "Run", "Easy", "- 40m Z2 Pace")
    assert out["parsed_steps"] == 3 and "past" in out["notes"][0]
    m.update_workout(7, name="Easier")
    m.delete_workout(7)
    assert calls[0][2]["start_date_local"] == "2020-01-01T00:00:00"
    assert calls[1] == ("PUT", "/athlete/0/events/7", {"name": "Easier"})
    assert calls[2][:2] == ("DELETE", "/athlete/0/events/7")


def test_warns_when_nothing_parsed(load):
    m = load(ICU_API_KEY="x")
    m._req = lambda *a, **k: {"id": 1, "category": "WORKOUT", "workout_doc": {}}
    assert "0 steps" in m.create_workout("today", "Run", "Easy", "nonsense")["notes"][0]


def test_stdio_answers_a_real_client():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def go():
        env = {k: v for k, v in os.environ.items() if k != "PORT"}
        p = StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)
        async with stdio_client(p) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            return await s.call_tool("workout_syntax_guide", {})
    assert "Warmup" in asyncio.run(go()).content[0].text
