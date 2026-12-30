import pytest

from mcp_guard.config import AgentConfig, ConfigError, RateLimit, load_config
from mcp_guard.policy import TokenBucket, hash_key, is_allowed, new_key
from mcp_guard.redact import MASK, redact, redacted_json

HASH = hash_key("x")


@pytest.mark.parametrize(
    ("allow", "deny", "tool", "expected"),
    [
        ([], [], "notes__read", False),
        (["notes__read"], [], "notes__read", True),
        (["notes__read"], [], "notes__read_all", False),
        (["notes__*"], [], "tickets__read", False),
        (["notes__*"], [], "NOTES__read", False),
        (["*"], ["notes__delete"], "notes__delete", False),
        (["notes__delete"], ["*__delete"], "notes__delete", False),
    ],
)
def test_allow_list(allow, deny, tool, expected):
    assert is_allowed(AgentConfig(key_hash=HASH, allow=allow, deny=deny), tool) is expected


def test_token_bucket_blocks_after_the_burst_and_refills():
    now = [0.0]
    bucket = TokenBucket(RateLimit(per_minute=60, burst=2), clock=lambda: now[0])
    assert [bucket.take(), bucket.take()] == [0, 0]
    assert bucket.take() == pytest.approx(1)
    now[0] += 1
    assert bucket.take() == 0
    now[0] += 3600  # a long pause refills to the burst, not beyond it
    assert [bucket.take() == 0 for _ in range(3)] == [True, True, False]


def test_keys_are_unique_and_only_the_hash_is_needed():
    first, second = new_key(), new_key()
    assert first != second and len(first) > 40
    assert first not in hash_key(first)


@pytest.mark.parametrize("name", ["password", "apiKey", "API-Key", "access_token", "client.secret", "pin"])
def test_secret_names_are_masked(name):
    assert redact({"outer": [{name: "value"}]}) == {"outer": [{name: MASK}]}


# Built from parts so that secret scanners do not flag this file.
@pytest.mark.parametrize(
    "secret",
    [
        "sk-" + "a1" * 12,
        "gh" + "p_" + "a1" * 18,
        "AI" + "za" + "a1" * 17,
        "AK" + "IA" + "A1" * 8,
        "ey" + "Jhbdc.abcdef.ghijkl",
        "Bearer " + "abcdef123456",
        "mcpg_" + "a1" * 20,
    ],
)
def test_secret_values_are_masked_inside_text(secret):
    assert secret not in redacted_json({"note": f"use {secret} please"})


def test_password_in_a_url_is_masked():
    assert redact("postgres://user:hunter2@db/app") == f"postgres://{MASK}@db/app"


def test_ordinary_arguments_stay_readable():
    arguments = {"title": "pinned task-list", "amount": 12.5, "ids": [1, 2], "author": "Sam"}
    assert redact(arguments) == arguments


def test_a_secret_across_the_cut_is_not_half_logged():
    secret = "sk-" + "a1" * 20
    assert "sk-a1" not in redact("x " * 247 + secret)


def test_long_arguments_are_shortened():
    assert len(redacted_json({str(n): "x" * 400 for n in range(100)})) < 4100


def write(tmp_path, text):
    path = tmp_path / "guard.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_config_reads_secrets_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("NOTES_TOKEN", "from-env")
    path = write(
        tmp_path,
        "servers: {notes: {url: 'http://x', headers: {Authorization: 'Bearer ${NOTES_TOKEN}'}}}\nagents: {}",
    )
    assert load_config(path).servers["notes"].headers["Authorization"] == "Bearer from-env"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty"),
        ("servers: [", "not valid YAML"),
        ("servers: {a: {command: x, env: {T: '${NOT_SET_ANYWHERE}'}}}\nagents: {}", "NOT_SET_ANYWHERE"),
        ("servers: {a: {}}\nagents: {}", "exactly one"),
        ("servers: {a__b: {command: x}}\nagents: {}", "a__b"),
        ("servers: {}\nagents: {bot: {key_hash: 'plain-key'}}", "key_hash"),
        (f"servers: {{}}\nagents: {{bot: {{key_hash: '{HASH}', alow: ['*']}}}}", "alow"),
        (f"servers: {{}}\nagents: {{a: {{key_hash: '{HASH}'}}, b: {{key_hash: '{HASH}'}}}}", "share"),
    ],
)
def test_bad_config_is_refused(tmp_path, text, message):
    with pytest.raises(ConfigError, match=message):
        load_config(write(tmp_path, text))


def test_config_errors_do_not_print_values(tmp_path):
    text = "servers: {}\nagents: {bot: {key_hash: 'mcpg_pasted_by_mistake'}}"
    with pytest.raises(ConfigError) as error:
        load_config(write(tmp_path, text))
    assert "pasted_by_mistake" not in str(error.value)
