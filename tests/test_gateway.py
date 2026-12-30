"""End-to-end tests: official MCP client -> HTTP -> gateway -> stdio servers."""

import asyncio
import sqlite3
import time

import httpx2
import pytest

INITIALIZE = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def text(result) -> str:
    return result.content[0].text


@pytest.mark.parametrize("header", [None, "Bearer wrong", "Bearer", "Basic abc"])
def test_requests_without_a_valid_key_get_401(guard, header):
    headers = ACCEPT | ({"Authorization": header} if header else {})
    response = httpx2.post(f"{guard.url}/mcp", json=INITIALIZE, headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_a_key_hash_is_not_a_key(guard):
    key_hash = guard.gateway.config.agents["reader"].key_hash
    headers = ACCEPT | {"Authorization": f"Bearer {key_hash}"}
    assert httpx2.post(f"{guard.url}/mcp", json=INITIALIZE, headers=headers).status_code == 401


def test_a_foreign_host_header_is_refused(guard):
    headers = ACCEPT | {"Authorization": f"Bearer {guard.keys['reader']}", "Host": "evil.example"}
    assert httpx2.post(f"{guard.url}/mcp", json=INITIALIZE, headers=headers).status_code == 421


def test_each_agent_sees_only_its_own_tools(guard):
    assert guard.tools("reader") == ["notes__list_notes", "notes__read_note"]
    assert set(guard.tools("support")) == {
        "notes__list_notes",
        "notes__read_note",
        "notes__write_note",
        "tickets__list_tickets",
        "tickets__close_ticket",
    }
    assert guard.tools("nobody") == []


def test_an_allowed_call_is_forwarded_and_logged(guard):
    result = guard.call("reader", "notes__read_note", {"title": "welcome"})
    assert not result.is_error and text(result) == "Welcome to the team."
    row = guard.last("reader")
    assert (row["tool"], row["status"]) == ("notes__read_note", "ok")
    assert row["arguments"] == '{"title": "welcome"}'
    assert row["duration_ms"] is not None


def test_a_hidden_tool_cannot_be_called_by_name(guard):
    result = guard.call("reader", "notes__delete_note", {"title": "holidays"})
    assert result.is_error and guard.last("reader")["status"] == "denied"
    assert not guard.call("reader", "notes__read_note", {"title": "holidays"}).is_error


def test_deny_wins_over_a_wildcard(guard):
    assert guard.call("support", "tickets__refund", {"ticket_id": 101, "amount": 5}).is_error
    assert guard.last("support")["status"] == "denied"


def test_missing_and_forbidden_tools_look_the_same(guard):
    answers = {
        text(guard.call("reader", name))
        for name in ("notes__delete_note", "notes__no_such_tool", "no_such_server__x", "plain")
    }
    assert len(answers) == 1


def test_a_tool_error_is_passed_on(guard):
    result = guard.call("reader", "notes__read_note", {"title": "missing"})
    assert result.is_error and "missing" in text(result)
    assert guard.last("reader")["status"] == "tool_error"


def test_secrets_reach_the_server_but_not_the_log(guard):
    secret = "sk-" + "a1" * 12
    guard.call("support", "notes__write_note", {"title": "key", "text": f"it is {secret}"})
    assert secret not in guard.last("support")["arguments"]
    assert secret in text(guard.call("support", "notes__read_note", {"title": "key"}))


def test_rate_limit_is_per_agent_and_counts_refused_calls(guard):
    async def three_calls(client):
        await client.call_tool("notes__list_notes", {})
        await client.call_tool("tickets__refund", {})
        return await client.call_tool("notes__list_notes", {})

    result = guard.run("hurried", three_calls)
    assert result.is_error and "Rate limit" in text(result)
    assert guard.last("hurried")["status"] == "rate_limited"
    assert not guard.call("reader", "notes__list_notes").is_error


def test_no_audit_log_means_no_call(guard, monkeypatch):
    def broken(*_):
        raise sqlite3.OperationalError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(guard.gateway.audit, "write", broken)
        result = guard.call("support", "notes__write_note", {"title": "unlogged", "text": "x"})
    assert result.is_error and "audit log" in text(result)
    assert guard.call("reader", "notes__read_note", {"title": "unlogged"}).is_error


def test_parallel_calls_get_their_own_answers(guard):
    async def many(client):
        await client.call_tool("notes__write_note", {"title": "other", "text": "second"})
        titles = ["welcome", "other"] * 10
        return await asyncio.gather(*(client.call_tool("notes__read_note", {"title": t}) for t in titles))

    answers = [text(result) for result in guard.run("support", many)]
    assert answers == ["Welcome to the team.", "second"] * 10


def test_health_needs_no_key_and_names_no_server(guard):
    assert httpx2.get(f"{guard.url}/healthz").json() == {"status": "ok", "servers_up": 2, "servers": 2}


def test_a_crashed_server_comes_back_and_others_keep_working(faulty):
    before = text(faulty.call("tester", "faulty__started_at"))
    result = faulty.call("tester", "faulty__crash")
    assert result.is_error and "may still have happened" in text(result)
    assert faulty.last("tester")["status"] == "unavailable"

    assert not faulty.call("tester", "notes__list_notes").is_error
    assert all(name.startswith("notes__") for name in faulty.tools("tester"))
    assert httpx2.get(f"{faulty.url}/healthz").json()["status"] == "degraded"
    assert "was not made" in text(faulty.call("tester", "faulty__ping"))

    deadline = time.monotonic() + 20
    while (result := faulty.call("tester", "faulty__started_at")).is_error:
        assert time.monotonic() < deadline, "the server was not restarted"
        time.sleep(0.3)
    assert text(result) != before


def test_a_slow_call_times_out_and_the_server_stays_usable(faulty):
    result = faulty.call("tester", "faulty__slow")
    assert result.is_error and "in time" in text(result)
    row = faulty.last("tester")
    assert row["status"] == "timeout" and 2900 <= row["duration_ms"] < 10000
    assert text(faulty.call("tester", "faulty__ping")) == "pong"


def test_servers_do_not_inherit_the_gateway_environment(tmp_path, monkeypatch, request):
    monkeypatch.setenv("GATEWAY_SECRET", "x")
    running = request.getfixturevalue("faulty")
    seen = str(running.call("tester", "faulty__environment").structured_content)
    assert "GIVEN" in seen and "GATEWAY_SECRET" not in seen
