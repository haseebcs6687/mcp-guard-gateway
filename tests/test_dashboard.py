"""The dashboard: who can open it, what it shows, and what it never shows."""

import json

import httpx2
import pytest
from conftest import RunningGateway, stdio

from mcp_guard.config import GatewayConfig
from mcp_guard.policy import hash_key, new_key

ADMIN = new_key()


@pytest.fixture(scope="module")
def running(tmp_path_factory):
    servers = {
        "notes": stdio("demo_servers/notes.py", env={"TOKEN": "server-secret"}),
        "broken": {"command": "no-such-program"},
    }
    agents = {
        "reader": {"allow": ["notes__read_note"], "rate_limit": {"per_minute": 1, "burst": 3}},
        "idle": {},
    }
    database = str(tmp_path_factory.mktemp("dashboard") / "audit.db")
    with RunningGateway(servers, agents, database, admin_key_hash=hash_key(ADMIN)) as gateway:
        gateway.call("reader", "notes__read_note", {"title": "welcome"})
        gateway.call("reader", "notes__delete_note", {"password": "hunter2"})
        yield gateway


def read(running, key=ADMIN, **filters):
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return httpx2.get(f"{running.url}/dashboard/data", headers=headers, params=filters)


def test_data_needs_the_admin_key(running):
    assert read(running, key=None).status_code == 401
    assert read(running, key=new_key()).status_code == 401
    assert read(running, key=running.keys["reader"]).status_code == 401
    assert read(running).status_code == 200


def test_the_admin_key_cannot_call_tools(running):
    response = httpx2.post(f"{running.url}/mcp", headers={"Authorization": f"Bearer {ADMIN}"}, json={})
    assert response.status_code == 401


def test_it_shows_servers_policies_and_counts(running):
    data = read(running).json()
    assert {s["name"]: s["connected"] for s in data["servers"]} == {"notes": True, "broken": False}
    agents = {agent["name"]: agent for agent in data["agents"]}
    assert agents["reader"]["allowed"] == ["notes__read_note"] and agents["idle"]["allowed"] == []
    assert "notes__delete_note" in data["tools"]
    assert agents["reader"]["burst"] == 3 and agents["reader"]["available"] == 1
    counted = {(row["tool"], row["status"]): row["calls"] for row in data["counts"]}
    assert counted == {("notes__read_note", "ok"): 1, ("notes__delete_note", "denied"): 1}


def test_looking_does_not_use_up_the_rate_limit(running):
    before = [agent["available"] for agent in read(running).json()["agents"]]
    assert [agent["available"] for agent in read(running).json()["agents"]] == before


def test_the_log_can_be_filtered(running):
    assert [c["status"] for c in read(running, status="denied").json()["calls"]] == ["denied"]
    assert read(running, agent="idle").json()["calls"] == []


def test_nothing_secret_is_shown(running):
    text = json.dumps(read(running).json())
    for secret in ("sha256:", "hunter2", "server-secret", "no-such-program", ADMIN, running.keys["reader"]):
        assert secret not in text


def test_the_page_is_open_but_empty_and_locked_down(running):
    for file, kind in (
        ("", "text/html"),
        ("/dashboard.js", "text/javascript"),
        ("/dashboard.css", "text/css"),
    ):
        response = httpx2.get(f"{running.url}/dashboard{file}")
        assert response.status_code == 200 and response.headers["content-type"].startswith(kind)
        assert "default-src 'none'" in response.headers["content-security-policy"]
        assert "reader" not in response.text
    assert httpx2.get(f"{running.url}/dashboard/..%2f..%2fconfig.py").status_code in (401, 404)


def test_it_does_not_exist_without_an_admin_key(guard):
    assert httpx2.get(f"{guard.url}/dashboard").status_code == 401
    assert httpx2.get(f"{guard.url}/dashboard/data").status_code == 401


def test_an_agent_key_cannot_be_the_admin_key():
    shared = hash_key(new_key())
    with pytest.raises(ValueError, match="admin_key_hash"):
        GatewayConfig(servers={}, agents={"a": {"key_hash": shared}}, admin_key_hash=shared)
