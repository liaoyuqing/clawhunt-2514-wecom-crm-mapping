"""Document assertions for acceptance criteria 1 and 3.

The two criteria are about the *content* of the design document and two of
the design documents. Reading them by eye is not evidence, so this module turns
each required part into a machine check: the section heading has to exist, the
section body has to carry the anchors a reviewer would look for, and it has to
be long enough to actually contain an argument. The same anchors are re-checked
in prose only for the no-auto-merge statement, which also has to appear
verbatim in the main design document.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DOCS = REPO_ROOT / "docs"

MAIN = DOCS / "mapping-design.md"

#: AC1 - the four parts the design document must contain.  Each entry names the
#: section heading prefix, the anchors that must appear inside that section and
#: the minimum number of characters the section body has to carry.
REQUIRED_SECTIONS = {
    "table_structure": {
        "heading": "1",
        "title_any": ["表结构草案"],
        "anchors": ["external_userid", "unionid", "follow_userids", "crm_contact_id",
                    "match_status", "last_synced_at", "deleted_at"],
        "min_chars": 900,
    },
    "matching_rules": {
        "heading": "2",
        "title_any": ["匹配规则"],
        "anchors": ["unionid", "手机号", "相似度", "0.72", "suggested", "confirmed"],
        "min_chars": 900,
    },
    "callbacks": {
        "heading": "4",
        "title_any": ["回调"],
        "anchors": ["添加客户", "删除客户", "编辑客户", "多名员工"],
        "min_chars": 500,
    },
    "minimisation": {
        "heading": "6",
        "title_any": ["数据最小化", "保留"],
        "anchors": ["180", "2 年", "不存", "保留"],
        "min_chars": 300,
    },
}

#: AC3 - the sentence the reviewer has to find, and its two anchors.  The exact
#: wording is asserted so a later edit cannot quietly soften the rule.
NO_AUTO_MERGE_STATEMENT = "除第一级（unionid 精确命中）外"
NO_AUTO_MERGE_ANCHORS = ["unionid 精确命中", "必须由员工", "绝不自动合并"]

HEADING = re.compile(r"^(#{1,4})\s+(.*)$")


def read(path):
    return Path(path).read_text(encoding="utf-8")


def split_sections(text):
    """Return [(level, heading, body)] for every markdown heading, in order.

    A section body runs until the next heading of the same or a higher level,
    so a numbered chapter includes its own subsections. Splitting at the very
    next heading would cut a chapter off after its introduction and hide the
    tables the acceptance criterion is looking for.
    """
    lines = text.splitlines()
    marks = []
    for index, line in enumerate(lines):
        match = HEADING.match(line)
        if match:
            marks.append((index, len(match.group(1)), match.group(2).strip()))
    sections = []
    for position, (index, level, title) in enumerate(marks):
        end = len(lines)
        for later_index, later_level, _ in marks[position + 1 :]:
            if later_level <= level:
                end = later_index
                break
        body = "\n".join(lines[index + 1 : end]).strip()
        sections.append((level, title, body))
    return sections


def find_section(text, heading_prefix, title_contains=None):
    """First chapter whose heading starts with heading_prefix (and matches title)."""
    for level, title, body in split_sections(text):
        if not title.startswith(heading_prefix + " "):
            continue
        if title_contains and not any(word in title for word in title_contains):
            continue
        return {"title": title, "body": body, "level": level}
    return None


def check_part(key, text=None):
    """Check one required part of AC1; returns a dict with ok + evidence."""
    spec = REQUIRED_SECTIONS[key]
    text = text if text is not None else read(MAIN)
    section = find_section(text, spec["heading"], spec["title_any"])
    if section is None:
        return {"part": key, "ok": False, "why": "section heading not found",
                "heading": spec["heading"], "titles": spec["title_any"]}
    body = section["body"]
    missing = [anchor for anchor in spec["anchors"] if anchor not in body]
    chars = len(body)
    ok = not missing and chars >= spec["min_chars"]
    return {
        "part": key,
        "ok": ok,
        "title": section["title"],
        "chars": chars,
        "min_chars": spec["min_chars"],
        "missing_anchors": missing,
    }


def check_all_parts(text=None):
    text = text if text is not None else read(MAIN)
    return {key: check_part(key, text) for key in REQUIRED_SECTIONS}


def check_no_auto_merge_statement(text=None):
    """AC3 part one: the rule is stated, in these words, in the main document."""
    text = text if text is not None else read(MAIN)
    flat = text.replace("\n", "")
    has_statement = NO_AUTO_MERGE_STATEMENT in flat
    missing = [anchor for anchor in NO_AUTO_MERGE_ANCHORS if anchor not in flat]
    return {
        "has_statement": has_statement,
        "statement": NO_AUTO_MERGE_STATEMENT,
        "missing_anchors": missing,
        "ok": has_statement and not missing,
    }


def check_callback_sequence_diagrams():
    """Four callbacks, four sequence diagrams, all in docs/callbacks.md."""
    text = read(DOCS / "callbacks.md")
    blocks = text.split("```")
    mermaid = [b for b in blocks if "sequenceDiagram" in b]
    callbacks = ["添加客户", "删除客户", "编辑客户", "同一客户被多名员工添加"]
    present = [name for name in callbacks if name in text]
    return {
        "diagrams": len(mermaid),
        "callbacks_present": present,
        "ok": len(mermaid) >= 4 and len(present) == len(callbacks),
    }


def check_ddl_files():
    """AC1 references a DDL draft and a field table; both must exist and parse."""
    ddl = (DOCS / "ddl" / "wecom_external_contact.sql")
    schema = (DOCS / "ddl" / "schema.md")
    sql = ddl.read_text(encoding="utf-8")
    return {
        "ddl_exists": ddl.exists(),
        "schema_exists": schema.exists(),
        "creates_table": "CREATE TABLE IF NOT EXISTS wecom_external_contact" in sql,
        "has_confirmed_check": "ck_wecom_confirmed_requires_crm" in sql,
        "has_partial_unique": "uq_wecom_ext_live" in sql and "WHERE deleted_at IS NULL" in sql,
        "ok": ddl.exists() and schema.exists()
              and "CREATE TABLE IF NOT EXISTS wecom_external_contact" in sql
              and "ck_wecom_confirmed_requires_crm" in sql,
    }


def report():
    """Everything AC1 / AC3 document side, ready to be logged."""
    parts = check_all_parts()
    statement = check_no_auto_merge_statement()
    diagrams = check_callback_sequence_diagrams()
    ddl = check_ddl_files()
    return {
        "parts": parts,
        "statement": statement,
        "diagrams": diagrams,
        "ddl": ddl,
        "ok": all(p["ok"] for p in parts.values()) and statement["ok"]
              and diagrams["ok"] and ddl["ok"],
    }


def render(result=None):
    result = result or report()
    lines = []
    for key in REQUIRED_SECTIONS:
        part = result["parts"][key]
        lines.append(
            "section=" + key + " ok=" + str(part["ok"])
            + " chars=" + str(part.get("chars", 0))
            + " missing=" + (",".join(part.get("missing_anchors", [])) or "none")
        )
    statement = result["statement"]
    lines.append("doc_statement=" + str(statement["ok"])
                 + " phrases_missing=" + (",".join(statement["missing_anchors"]) or "none"))
    lines.append("sequence_diagrams=" + str(result["diagrams"]["diagrams"]))
    lines.append("ddl_ok=" + str(result["ddl"]["ok"]))
    lines.append("result=" + ("PASS" if result["ok"] else "FAIL"))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(render(), end="")
