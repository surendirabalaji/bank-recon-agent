"""Skill decisions in the append-only audit log (D35).

The version files (skills/<name>/v<N>.json, kept in git) stay the durable record. Each decision in
them (approve, reject, and supersede when a newer version is approved) is also written to the audit
log: at decision time by `python -m app.skills approve|reject`, and on every import so that a fresh
log (make demo resets it) shows the skill history too. The same decision always has the same
source_hash, so it is never logged twice.
"""

import hashlib
import json
from pathlib import Path

from app import db

SKILLS_DIR = Path("skills")


def payload(name, version, decision, at, reason=None):
    key = f"{name}|{version}|{decision}|{at}"
    return {"skill": name, "version": version, "decision": decision, "decided_at": at, "reason": reason,
            "source": f"skills/{name}/v{version}.json",
            "source_hash": hashlib.sha256(key.encode()).hexdigest()[:16]}


def record(conn, name, version, decision, by, at, reason=None):
    """Append one skill decision unless it is already in the log. Returns True if added."""
    p = payload(name, version, decision, at, reason)
    ledger_id = f"skill:{name}"
    if db.has_source(conn, ledger_id, "skill_decision", p["source_hash"]):
        return False
    db.append(conn, ledger_id, "skill_decision", by, p)
    return True


def decisions(skills_dir=SKILLS_DIR):
    """Every decision recorded in the version files, oldest first: (name, version, decision, by, at, reason)."""
    files = {}
    for path in Path(skills_dir).glob("*/v*.json"):
        s = json.loads(path.read_text())
        files[(s["name"], s["version"])] = s
    out = []
    for (name, version), s in files.items():
        if s.get("rejected_by"):
            out.append((name, version, "reject", s["rejected_by"], s["rejected_at"], s.get("rejection_reason")))
        if s.get("approved_by"):
            out.append((name, version, "approve", s["approved_by"], s["approved_at"], None))
        if s.get("superseded_by"):
            newer = files.get((name, s["superseded_by"]), {})
            out.append((name, version, "supersede", newer.get("approved_by", "unknown"), s["superseded_at"],
                        f"superseded by v{s['superseded_by']}"))
    return sorted(out, key=lambda d: (d[4], d[2] != "approve"))  # an approval before what it supersedes


def import_decisions(conn, skills_dir=SKILLS_DIR):
    """Log every skill decision from the version files that is not in the log yet. Returns how many."""
    return sum(record(conn, *d) for d in decisions(skills_dir))
