from mcp_guard.__main__ import main
from mcp_guard.audit import AuditLog
from mcp_guard.policy import hash_key


def test_new_key_prints_a_matching_hash(capsys):
    assert main(["new-key"]) == 0
    key, key_hash = (line.split()[-1] for line in capsys.readouterr().out.splitlines())
    assert hash_key(key) == key_hash


def test_audit_filters_and_escapes_control_characters(tmp_path, capsys):
    path = str(tmp_path / "audit.db")
    log = AuditLog(path)
    log.write("bot", "\x1b[2Jevil", "{}", "denied")
    log.write("other", "notes__x", "{}", "ok")
    log.close()
    assert main(["audit", "--db", path, "--agent", "bot"]) == 0
    output = capsys.readouterr().out
    assert "evil" in output and "\x1b" not in output and "other" not in output


def test_missing_files_are_reported(tmp_path, capsys):
    assert main(["audit", "--db", str(tmp_path / "none.db")]) == 1
    assert main(["serve", "--config", str(tmp_path / "none.yaml")]) == 1
    assert "none.yaml" in capsys.readouterr().err
