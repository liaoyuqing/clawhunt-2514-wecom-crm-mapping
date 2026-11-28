"""Execute the draft DDL on a real PostgreSQL 16 and assert its semantics.

The design document claims two things a reader cannot check by reading: that
the DDL runs, and that the constraints really reject the rows the
specification forbids. This module proves both against a throw-away schema, so
the acceptance evidence is a program run rather than a sentence.

The connection string comes from env WC_PG_DSN. When no server answers,
verify() returns available=False and the test module skips rather than
pretending the constraints were checked.
"""

from __future__ import annotations

import io
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import envfile

REPO_ROOT = Path(__file__).resolve().parents[1]
DDL_PATH = REPO_ROOT / "docs" / "ddl" / "wecom_external_contact.sql"

#: The cluster address is never committed: it is read from the environment, or
#: from a local .env that git ignores. Without one, a reviewer sees a visible
#: skip instead of a silent connection to something they did not configure.
DEFAULT_DSN = ""

EXPECTED_COLUMNS = [
    "id", "org_id", "site_id", "external_userid", "unionid", "follow_userids",
    "corp_name", "remark", "tag_ids", "first_add_time", "crm_contact_id",
    "match_status", "last_synced_at", "created_at", "created_by", "updated_at",
    "deleted_at",
]

EXPECTED_INDEXES = [
    "uq_wecom_ext_live", "ix_wecom_ext_status", "ix_wecom_ext_unionid",
    "ix_wecom_ext_crm_contact", "ix_wecom_ext_last_synced",
    "ix_wecom_ext_follow_users",
]


def dsn():
    """The connection string: environment first, then a local env file."""
    return envfile.get("WC_PG_DSN")[0] or DEFAULT_DSN


def dsn_origin():
    """Where the connection string came from: environment / file:<name> / unset."""
    return envfile.get("WC_PG_DSN")[1]


def _driver_installed():
    try:
        import psycopg  # noqa: F401
    except ImportError:
        return False
    return True


def available():
    """True when a connection string is configured and a server answers on it."""
    if not dsn() or not _driver_installed():
        return False
    try:
        import psycopg

        with psycopg.connect(dsn(), connect_timeout=5) as conn:
            with conn.cursor() as cur:
                cur.execute("select 1")
        return True
    except Exception:
        return False


@contextmanager
def scratch_schema(conn, name=None):
    """Create an empty schema, put it on the search path, drop it on the way out."""
    schema = name or ("wc_verify_" + uuid.uuid4().hex[:10])
    with conn.cursor() as cur:
        cur.execute("CREATE SCHEMA " + schema)
        cur.execute("SET search_path TO " + schema + ", public")
    try:
        yield schema
    finally:
        with conn.cursor() as cur:
            cur.execute("SET search_path TO public")
            cur.execute("DROP SCHEMA IF EXISTS " + schema + " CASCADE")


def apply_ddl(conn, path=None):
    """Run the DDL file verbatim; returns the number of semicolons sent."""
    src = Path(path) if path else DDL_PATH
    text = src.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(text)
    return text.count(";")


def _sqlstate(exc):
    return getattr(exc, "sqlstate", None) or getattr(exc, "pgcode", None)


def _expect_reject(conn, statement, params, expected_state, label):
    """Run a statement that must be rejected with one specific SQLSTATE."""
    try:
        with conn.cursor() as cur:
            cur.execute(statement, params)
    except Exception as exc:
        state = _sqlstate(exc)
        conn.rollback()
        return {
            "check": label,
            "expected_state": expected_state,
            "actual_state": state,
            "ok": state == expected_state,
            "detail": str(exc).strip().splitlines()[0][:160],
        }
    conn.rollback()
    return {
        "check": label,
        "expected_state": expected_state,
        "actual_state": None,
        "ok": False,
        "detail": "statement was accepted but should have been rejected",
    }

def _insert_crm(conn, **overrides):
    values = {
        "org_id": str(uuid.uuid4()),
        "site_id": str(uuid.uuid4()),
        "name": "样例联系人",
        "phone": None,
        "unionid": None,
        "corp_name": None,
    }
    values.update(overrides)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO crm_contact (org_id, site_id, name, phone, unionid, corp_name)"
            " VALUES (%(org_id)s::uuid, %(site_id)s::uuid, %(name)s, %(phone)s,"
            " %(unionid)s, %(corp_name)s) RETURNING id",
            values,
        )
        return str(cur.fetchone()[0])


def _insert_ext(conn, **overrides):
    """Insert one draft row with sane defaults; returns the new id."""
    values = {
        "org_id": str(uuid.uuid4()),
        "site_id": str(uuid.uuid4()),
        "external_userid": "wm" + uuid.uuid4().hex[:18],
        "unionid": None,
        "follow_userids": ["zhangsan"],
        "corp_name": None,
        "remark": None,
        "tag_ids": [11, 12],
        "crm_contact_id": None,
        "match_status": "unmatched",
    }
    values.update(overrides)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO wecom_external_contact"
            " (org_id, site_id, external_userid, unionid, follow_userids, corp_name,"
            "  remark, tag_ids, crm_contact_id, match_status, first_add_time)"
            " VALUES (%(org_id)s::uuid, %(site_id)s::uuid, %(external_userid)s,"
            "  %(unionid)s, %(follow_userids)s, %(corp_name)s, %(remark)s, %(tag_ids)s,"
            "  %(crm_contact_id)s::uuid, %(match_status)s, now()) RETURNING id",
            values,
        )
        return str(cur.fetchone()[0])


def _columns(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'wecom_external_contact'"
            "   AND table_schema = current_schema() ORDER BY ordinal_position"
        )
        return [row[0] for row in cur.fetchall()]


def _indexes(conn):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT indexname FROM pg_indexes"
            " WHERE tablename = 'wecom_external_contact' AND schemaname = current_schema()"
        )
        return sorted(row[0] for row in cur.fetchall())


def _constraint_source(conn):
    """The CHECK / UNIQUE definitions exactly as PostgreSQL stored them."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conrelid = 'wecom_external_contact'::regclass ORDER BY conname"
        )
        return {row[0]: row[1] for row in cur.fetchall()}

def verify(path=None):
    """Run the full DDL contract and return a structured report.

    Keys: available, ddl_ok, columns_ok, indexes_ok, checks (one dict per
    assertion), constraints (name -> definition), accepted (rows that must be
    accepted), confirmed_without_crm, passed.
    """
    report = {
        "available": available(),
        "dsn_origin": dsn_origin(),
        "ddl_ok": False,
        "columns_ok": False,
        "indexes_ok": False,
        "checks": [],
        "accepted": [],
        "constraints": {},
        "passed": False,
    }
    if not report["available"]:
        return report

    import psycopg

    with psycopg.connect(dsn(), autocommit=True, connect_timeout=10) as conn:
        with scratch_schema(conn) as schema:
            report["schema"] = schema
            try:
                report["statements"] = apply_ddl(conn, path)
                report["ddl_ok"] = True
            except Exception as exc:
                report["ddl_error"] = str(exc).strip().splitlines()[0][:300]
                return report

            cols = _columns(conn)
            report["columns"] = cols
            report["columns_ok"] = cols == EXPECTED_COLUMNS

            idx = _indexes(conn)
            report["indexes"] = idx
            report["indexes_ok"] = all(name in idx for name in EXPECTED_INDEXES)

            report["constraints"] = _constraint_source(conn)

            org = str(uuid.uuid4())
            site = str(uuid.uuid4())

            insert_ext = (
                "INSERT INTO wecom_external_contact (org_id, site_id, external_userid, %s)"
                " VALUES (%%s::uuid, %%s::uuid, %%s%s)"
            )

            report["checks"].append(_expect_reject(
                conn,
                insert_ext % ("match_status", ", %s"),
                (org, site, "wm-bogus-status", "merged"),
                "23514",
                "match_status outside the five allowed values is rejected",
            ))

            report["checks"].append(_expect_reject(
                conn,
                insert_ext % ("match_status", ", %s"),
                (org, site, "wm-confirmed-no-crm", "confirmed"),
                "23514",
                "confirmed without crm_contact_id is rejected",
            ))

            report["checks"].append(_expect_reject(
                conn,
                insert_ext % ("unionid", ", %s"),
                (org, site, "wm-short-unionid", "unionid-too-short"),
                "23514",
                "unionid whose length is not 28 is rejected",
            ))

            report["checks"].append(_expect_reject(
                conn,
                insert_ext % ("crm_contact_id, match_status", ", %s::uuid, %s"),
                (org, site, "wm-dangling-fk", str(uuid.uuid4()), "confirmed"),
                "23503",
                "crm_contact_id pointing at no CRM row is rejected",
            ))

            crm_id = _insert_crm(conn, org_id=org, site_id=site, name="样例联系人")
            accepted = []
            row_id = _insert_ext(
                conn, org_id=org, site_id=site, external_userid="wm-live-one",
                unionid="u" * 24 + "0000", match_status="suggested",
            )
            accepted.append({"row": "suggested without crm_contact_id", "id": row_id})

            report["checks"].append(_expect_reject(
                conn,
                "INSERT INTO wecom_external_contact (org_id, site_id, external_userid)"
                " VALUES (%s::uuid, %s::uuid, %s)",
                (org, site, "wm-live-one"),
                "23505",
                "a second live row for the same external_userid is rejected",
            ))

            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE wecom_external_contact SET deleted_at = now() WHERE id = %s::uuid",
                    (row_id,),
                )
            revived = _insert_ext(
                conn, org_id=org, site_id=site, external_userid="wm-live-one",
                match_status="unmatched",
            )
            accepted.append({"row": "re-add after soft delete", "id": revived})

            confirmed_id = _insert_ext(
                conn, org_id=org, site_id=site, external_userid="wm-confirmed-ok",
                crm_contact_id=crm_id, match_status="confirmed",
            )
            accepted.append({"row": "confirmed with a real crm_contact_id", "id": confirmed_id})

            with conn.cursor() as cur:
                cur.execute(
                    "SELECT updated_at FROM wecom_external_contact WHERE id = %s::uuid",
                    (confirmed_id,),
                )
                before = cur.fetchone()[0]
                cur.execute(
                    "UPDATE wecom_external_contact SET remark = %s WHERE id = %s::uuid",
                    ("备注更新", confirmed_id),
                )
                cur.execute(
                    "SELECT updated_at, remark FROM wecom_external_contact WHERE id = %s::uuid",
                    (confirmed_id,),
                )
                after, remark = cur.fetchone()
            report["checks"].append({
                "check": "the trigger moves updated_at on UPDATE",
                "expected_state": "moved",
                "actual_state": "moved" if after > before else "unchanged",
                "ok": bool(after > before) and remark == "备注更新",
                "detail": "before=" + before.isoformat() + " after=" + after.isoformat(),
            })

            with conn.cursor() as cur:
                cur.execute(
                    "SELECT count(*) FROM wecom_external_contact"
                    " WHERE match_status = 'confirmed' AND crm_contact_id IS NULL"
                )
                report["confirmed_without_crm"] = cur.fetchone()[0]

            report["accepted"] = accepted

    report["passed"] = bool(
        report["ddl_ok"]
        and report["columns_ok"]
        and report["indexes_ok"]
        and report["checks"]
        and all(check["ok"] for check in report["checks"])
        and report.get("confirmed_without_crm") == 0
    )
    return report


def skip_reason():
    """Why the DDL assertions did not run, in words the log can print verbatim.

    Never contains the connection string itself: an unset or broken
    configuration must not leak more than the name of the variable to set.
    """
    origin = dsn_origin()
    if origin == "unset":
        return ("no database configured - set the WC_PG_DSN environment variable, or put"
                " WC_PG_DSN in a .env file next to this repository (.env is git-ignored)")
    if not _driver_installed():
        return "psycopg is not installed - run: pip install -r requirements.txt"
    return "the configured server did not answer - check the WC_PG_DSN value in " + origin


def redacted_dsn():
    """The connection string with everything but the database name masked.

    Whitelist rather than blacklist: a keyword libpq adds later cannot leak by
    being unknown to this function, which is the failure mode a blacklist has.
    """
    parts = []
    for chunk in dsn().split():
        key = chunk.split("=", 1)[0]
        parts.append(chunk if key == "dbname" else key + "=<redacted>")
    return " ".join(parts)


def render(report):
    """One line per assertion: the exact text written to docs/checks/*.log."""
    out = io.StringIO()
    out.write("postgres_driver=psycopg3 dsn=" + redacted_dsn()
              + " origin=" + str(report.get("dsn_origin", "unset")) + "\n")
    out.write("available=" + str(report["available"]) + "\n")
    if not report["available"]:
        out.write("result=SKIPPED " + skip_reason() + "\n")
        return out.getvalue()
    out.write("schema=" + str(report.get("schema", "")) + "\n")
    out.write("statements_parsed=" + str(report.get("statements", 0)) + "\n")
    out.write("ddl_executes ok=" + str(report["ddl_ok"]) + "\n")
    out.write("columns_ok=" + str(report["columns_ok"])
              + " count=" + str(len(report.get("columns", []))) + "\n")
    out.write("indexes_ok=" + str(report["indexes_ok"])
              + " count=" + str(len(report.get("indexes", []))) + "\n")
    for check in report["checks"]:
        out.write(
            "check=" + check["check"] + " ok=" + str(check["ok"])
            + " expected_state=" + str(check["expected_state"])
            + " actual_state=" + str(check["actual_state"]) + "\n"
        )
    for row in report.get("accepted", []):
        out.write("accepted=" + row["row"] + " ok=True\n")
    out.write("confirmed_without_crm=" + str(report.get("confirmed_without_crm")) + "\n")
    out.write("result=" + ("PASS" if report.get("passed") else "FAIL") + "\n")
    return out.getvalue()


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="verify the draft DDL on PostgreSQL")
    parser.add_argument("--log", help="write the rendered report to this path")
    args = parser.parse_args(argv)
    report = verify()
    text = render(report)
    if args.log:
        target = Path(args.log)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    print(text, end="")
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
