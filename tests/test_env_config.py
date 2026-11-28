"""Configuration comes from the environment; committed files never carry it.

These six tests are the regression net under the safety review finding: the
deliverable must not ask anyone to paste a connection string into a shell, and
no log committed to this repository may contain one.
"""

from __future__ import annotations

import re

import pytest

from mapping import ddl_verify, envfile


DSN = "host=db.example port=5432 user=alice secret=s3cret dbname=crm"


def write_env(tmp_path, body, name=".env"):
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_env_file_yields_only_the_allowed_key_and_lasts_line_wins(tmp_path, monkeypatch):
    path = write_env(tmp_path, "\n".join([
        "# local development only",
        "",
        "export WC_PG_DSN=\"host=a dbname=first\"",
        "SOMETHING_ELSE=must-not-be-read",
        "WC_PG_DSN=host=b dbname=second",
    ]))
    values = envfile.parse_env_file(path)
    assert list(values) == ["WC_PG_DSN"]
    assert values["WC_PG_DSN"] == "host=b dbname=second"


def test_environment_variable_wins_over_env_file(tmp_path, monkeypatch):
    path = write_env(tmp_path, "WC_PG_DSN=host=from-file\n")
    monkeypatch.setenv("WC_PG_DSN", "host=from-environment")
    monkeypatch.setenv("WC_PG_ENV_FILE", str(path))
    value, origin = envfile.get("WC_PG_DSN")
    assert value == "host=from-environment"
    assert origin == "environment"
    assert envfile.get("WC_PG_DSN") == ("host=from-environment", "environment")


def test_env_file_is_used_only_when_the_environment_is_silent(tmp_path, monkeypatch):
    path = write_env(tmp_path, "WC_PG_DSN=host=from-file\n")
    monkeypatch.delenv("WC_PG_DSN", raising=False)
    monkeypatch.setenv("WC_PG_ENV_FILE", str(path))
    value, origin = envfile.get("WC_PG_DSN")
    assert value == "host=from-file"
    assert origin == "file:" + path.name
    assert ddl_verify.dsn() == "host=from-file"


def test_explicitly_named_env_file_must_exist(tmp_path, monkeypatch):
    monkeypatch.delenv("WC_PG_DSN", raising=False)
    monkeypatch.setenv("WC_PG_ENV_FILE", str(tmp_path / "absent.env"))
    with pytest.raises(FileNotFoundError):
        envfile.get("WC_PG_DSN")


def test_rendered_report_masks_every_part_of_the_connection_string(monkeypatch):
    monkeypatch.setenv("WC_PG_DSN", DSN)
    redacted = ddl_verify.redacted_dsn()
    assert redacted == "host=<redacted> port=<redacted> user=<redacted>" \
                       " secret=<redacted> dbname=crm"
    for secret in ("db.example", "5432", "alice", "s3cret"):
        assert secret not in redacted
    skipped = ddl_verify.skip_reason()
    assert DSN not in skipped and "s3cret" not in skipped


def test_committed_evidence_logs_carry_no_connection_string():
    """docs/checks/*.log ships to the buyer: no address, user or credential inside."""
    logs = sorted((ddl_verify.REPO_ROOT / "docs" / "checks").glob("*.log"))
    assert logs, "the evidence logs must exist before this test can vouch for them"
    pattern = re.compile(r"(postgresql://|postgres://|secret=|dbname=[^\s]+ user=)", re.I)
    for log in logs:
        # pytest traces console output in the locale encoding on Windows, so the
        # guard reads with replacement rather than demanding a uniform codec.
        text = log.read_text(encoding="utf-8", errors="replace")
        assert not pattern.search(text), log.name + " contains a connection string"
        assert "wc_verify_" not in text or "schema=wc_verify_" in text

def test_docs_never_tell_a_reader_to_export_a_connection_string():
    """The fix has to survive documentation edits, not just code edits."""
    pattern = re.compile(r"^\\s*(export|set)\\s+WC_PG_DSN\\s*=", re.M)
    for name in ("README.md", "docs/mapping-design.md"):
        text = (ddl_verify.REPO_ROOT / name).read_text(encoding="utf-8")
        assert not pattern.search(text), name + " still asks for a shell export"


def test_design_document_states_the_three_level_priority():
    text = (ddl_verify.REPO_ROOT / "docs" / "mapping-design.md").read_text(encoding="utf-8")
    section = text.split("## 9 ", 1)[1]
    for needle in ("WC_PG_DSN", "WC_PG_ENV_FILE", ".env", "ALLOWED_KEYS", "redacted_dsn"):
        assert needle in section, needle + " missing from the configuration section"
