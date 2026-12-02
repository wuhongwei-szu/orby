"""One companion, shared experiences, attributed and versioned personal facts.

The bridge accepts engine message metadata, not HistoryEntry.user or a hook.
SQLite transactions provide source deduplication and atomic fact correction.
No model, network, credentials, transcript migration, or sending is involved.
"""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
LABELS = {"master": "主人", "xi": "茜茜", "shared": "共同经历"}
SECRET = re.compile(
    r"sk-[\w-]{16,}|gh[pousr]_[\w]{20,}|xox[baprs]-[\w-]{10,}|"
    r"(?i:bearer)\s+\S+|(?i:password|passwd|pwd|密码|口令|api[_ -]?key|密钥|令牌|secret|token)"
    r"\s*(?:[:=：]|是|为)\s*\S+|-----BEGIN [A-Z ]*PRIVATE KEY-----")
PRIVATE = re.compile(r"保密|只跟你说|别告诉|不要告诉|别让.{0,12}知道|身份证|银行卡|病历|诊断|住址|手机号")
CORRECTION = re.compile(r"更正|纠正|记错|不对|不是|不再|现在不")


class MemoryError(RuntimeError):
    """Only fixed error codes may be reported by the bridge."""


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def config(root=ROOT):
    data = json.loads((Path(root) / "config/shared_memory.json").read_text(encoding="utf-8"))
    if data.get("version") != 1 or set(data.get("subjects", {})) != {"master", "xi"}:
        raise MemoryError("invalid_binding")
    return data


def caller(cfg, project, account, session_key, user_id=None):
    if project != cfg["project"] or not account or not session_key:
        raise MemoryError("identity_unproven")
    matches = []
    for role, item in cfg["subjects"].items():
        owner = item["session_key"]
        if (item["account"] == account
                and (session_key == owner or session_key.endswith(":" + owner))
                and (user_id is None or user_id == item["user_id"])):
            matches.append(role)
    if len(matches) != 1:
        raise MemoryError("identity_unproven")
    return matches[0]


def env_caller(cfg):
    project = os.getenv("CC_PROJECT", "").strip()
    account = os.getenv("CC_PLATFORM_ACCOUNT", "").strip()
    session_key = os.getenv("CC_SESSION_KEY", "").strip()
    try:
        return caller(cfg, project, account, session_key)
    except MemoryError:
        # cc-connect may expose its internal session key (e.g. ...:s9) to the
        # agent shell while shared_memory.json binds the platform dm key. Each
        # bot account is dedicated to exactly one subject, so a unique account
        # match is sufficient for the learn CLI. The bridge keeps using the
        # strict caller() above for message ingestion.
        if account and project == cfg['project'] and session_key:
            matches = [role for role, item in cfg["subjects"].items() if item["account"] == account]
            if len(matches) == 1:
                return matches[0]
        raise


@contextlib.contextmanager
def database(root=ROOT):
    path = Path(root) / "memory/companion.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=2)
    db.row_factory = sqlite3.Row
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, 1):
            raise MemoryError("unknown_schema")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS sources (
                id TEXT PRIMARY KEY, speaker TEXT NOT NULL, at TEXT NOT NULL,
                text TEXT NOT NULL, restricted INTEGER NOT NULL, origin TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY, subject TEXT NOT NULL, key TEXT NOT NULL,
                value TEXT NOT NULL, source TEXT NOT NULL REFERENCES sources(id),
                quote TEXT NOT NULL, active INTEGER NOT NULL, restricted INTEGER NOT NULL,
                importance REAL NOT NULL DEFAULT 0.5,
                access_count INTEGER NOT NULL DEFAULT 0,
                last_accessed TEXT NOT NULL DEFAULT '',
                valid_from TEXT NOT NULL DEFAULT '',
                valid_until TEXT NOT NULL DEFAULT '',
                changed_at TEXT NOT NULL, operation TEXT NOT NULL UNIQUE);
            CREATE TABLE IF NOT EXISTS fact_withdrawals (
                subject TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, source TEXT NOT NULL,
                PRIMARY KEY(subject,key));
            CREATE UNIQUE INDEX IF NOT EXISTS current_fact ON facts(subject,key) WHERE active=1;
            CREATE INDEX IF NOT EXISTS confidential_source ON facts(source) WHERE restricted=1;
            PRAGMA user_version=1;
        """)
        # Additive migration for databases created before memory policy fields.
        cols = {row[1] for row in db.execute("PRAGMA table_info(facts)")}
        additions = (
            ("importance", "REAL NOT NULL DEFAULT 0.5"),
            ("access_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_accessed", "TEXT NOT NULL DEFAULT ''"),
            ("valid_from", "TEXT NOT NULL DEFAULT ''"),
            ("valid_until", "TEXT NOT NULL DEFAULT ''"),
        )
        missing = [(name, ddl) for name, ddl in additions if name not in cols]
        if missing:
            with db:
                for name, ddl in missing:
                    db.execute("ALTER TABLE facts ADD COLUMN %s %s" % (name, ddl))
        yield db
    finally:
        db.close()


def _stale_change(db, source_id, subject, key, value):
    """The order spoken in WeChat takes precedence over the order of later curation."""
    return db.execute("""
        SELECT 1 FROM (
            SELECT source, NULL AS withdrawn FROM facts WHERE subject=? AND key=?
            UNION ALL
            SELECT source, value FROM fact_withdrawals WHERE subject=? AND key=?
        ) AS changes
        JOIN sources old ON old.id=changes.source JOIN sources incoming ON incoming.id=?
        WHERE julianday(old.at)>julianday(incoming.at)
           OR (julianday(old.at)=julianday(incoming.at) AND old.rowid>incoming.rowid)
           OR (old.id=incoming.id AND changes.withdrawn=?)
        LIMIT 1
    """,(subject,key,subject,key,source_id,value)).fetchone() is not None


def _explicit_withdrawal(text, value):
    # Negating a different clause, asking a question or using a double negative
    # is not withdrawing this preference. Other formulations go through sourced learn.
    predicate = r"(?:已经|现在|以后)?(?:不再|不)(?:喜欢|想要|想用|想喝|吃|喝|用|选|叫)"
    match = re.compile(r"(?:^|[，,。！!；;\n])\s*我" + predicate + r"\s*" + re.escape(value)
                       + r"(?:了|啦|了啊)?\s*(?:$|[，,。！!；;\n])")
    return bool(match.search(text)) and not text.rstrip().endswith(("?", "？", "吗", "么"))


def put_fact(db, source, subject, key, value, quote, confidential=False,
             importance=None, valid_from="", valid_until=""):
    if subject not in (source["speaker"], "shared"):
        raise MemoryError("subject_not_supported_by_speaker")
    if not key or len(key) > 80 or not value or len(value) > 600:
        raise MemoryError("invalid_fact")
    if not quote or quote not in source["text"] or value not in quote:
        raise MemoryError("literal_evidence_required")
    if SECRET.search(value + quote):
        raise MemoryError("credential_excluded")
    if subject == "shared" and not re.search(r"我们|咱们|咱俩|一起|共同", quote):
        raise MemoryError("joint_evidence_required")
    valid_from = _normalize_validity(valid_from)
    valid_until = _normalize_validity(valid_until, end=True)
    importance_arg = importance
    if importance is None:
        importance = _default_importance(subject, key, value)
    try:
        importance = max(0.0, min(1.0, float(importance)))
    except (TypeError, ValueError):
        importance = 0.5
    op = hashlib.sha256(json.dumps([source["id"], subject, key, value], ensure_ascii=False).encode()).hexdigest()
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    found = db.execute("SELECT id FROM facts WHERE operation=?", (op,)).fetchone()
    if found:
        updates = []
        params = []
        if confidential or source["restricted"]:
            # Relearning may tighten privacy, but an ordinary replay cannot
            # remove a restriction or create a new fact version.
            updates.append("restricted=1")
        if valid_from:
            updates.append("valid_from=?")
            params.append(valid_from)
        if valid_until:
            updates.append("valid_until=?")
            params.append(valid_until)
        if importance_arg is not None:
            updates.append("importance=MAX(importance,?)")
            params.append(importance)
        if updates:
            db.execute("UPDATE facts SET " + ",".join(updates) + " WHERE id=?", (*params, found[0]))
        return found[0]
    if _stale_change(db, source["id"], subject, key, value):
        return None
    db.execute("UPDATE facts SET active=0 WHERE subject=? AND key=? AND active=1", (subject, key))
    row = db.execute("""INSERT INTO facts(subject,key,value,source,quote,active,restricted,importance,access_count,last_accessed,valid_from,valid_until,changed_at,operation)
                        VALUES(?,?,?,?,?,1,?,?,0,'',?,?,?,?)""",
                     (subject, key, value, source["id"], quote,
                      int(confidential or source["restricted"]), importance,
                      valid_from, valid_until, source["at"], op))
    return row.lastrowid


def ingest(db, request, speaker):
    text = request["text"].strip()
    if not text or len(text) > 32000 or SECRET.search(text):
        return None
    source_id = hashlib.sha256(json.dumps([request["project"], request["account"],
                                           request["message_id"]]).encode()).hexdigest()
    at = request.get("at") or now()
    dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        if old is not None:
            if old["speaker"] != speaker or old["text"] != text:
                raise MemoryError("source_changed")
            return source_id
        db.execute("INSERT INTO sources VALUES(?,?,?,?,?,?)", (
            source_id, speaker, at, text, int(bool(PRIVATE.search(text))), "weixin_message"))
        source = db.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
        # Process a narrowly worded replacement before considering a withdrawal.
        match = re.search(r"(?:^|[。！!；;]\s*)(?:记住|更正|纠正)[，,：:]?\s*我的([^，。！？\n]{1,30}?)(?:改为|改成|是)[：:]?([^。！？\n]{1,300})[。！!]?\s*$", text)
        if match and not text.endswith(("？","?","吗","么")):
            put_fact(db, source, speaker, match[1].strip(), match[2].strip(), match[0])
        elif CORRECTION.search(text) or "我不" in text or "我以后不" in text:
            current = db.execute("SELECT id,key,value FROM facts WHERE subject=? AND active=1", (speaker,)).fetchall()
            for item in current:
                if (_explicit_withdrawal(text, item["value"]) and
                        not _stale_change(db, source_id, speaker, item["key"], item["value"])):
                    db.execute("UPDATE facts SET active=0 WHERE id=?", (item["id"],))
                    db.execute("""INSERT INTO fact_withdrawals(subject,key,value,source) VALUES(?,?,?,?)
                                  ON CONFLICT(subject,key) DO UPDATE SET value=excluded.value,source=excluded.source""",
                               (speaker,item["key"],item["value"],source_id))
    return source_id


def score(text, query):
    text, query = text.casefold(), query.strip().casefold()
    if not query:
        return 0
    result = 12 if query in text else 0
    result += sum(4 for term in query.split() if term in text)
    # Word boundaries matter in Chinese: the final 壳 in 手机壳 also matches 气囊壳.
    # Exclude empty/whitespace pieces so adding spaces cannot manufacture a hit.
    pairs = {query[i:i+2].strip() for i in range(len(query)-1)}
    result += sum(pair in text for pair in pairs if pair.isalnum())
    return result


def _core_keys(viewer, root=ROOT):
    """Stable facts always injected for this viewer (MemGPT-style core memory)."""
    try:
        data = json.loads((Path(root) / "config" / "core_memory.json").read_text(encoding="utf-8"))
    except Exception:
        return []
    keys = []
    for subject in (viewer, "shared"):
        values = data.get(subject, [])
        if isinstance(values, list):
            keys.extend(str(value) for value in values if isinstance(value, str) and value)
    return keys


DECAY_DAYS = 30.0


def _parse_iso(value):
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return None


def _normalize_validity(value, end=False):
    value = str(value or "").strip()
    if not value:
        return ""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        value += "T23:59:59" if end else "T00:00:00"
    instant = _validity_instant(value)
    if instant is None:
        raise MemoryError('invalid_validity_timestamp')
    return instant.isoformat()


def _validity_instant(value):
    instant = _parse_iso(value)
    if instant is not None and instant.tzinfo is None:
        # Older date-only policy fields were written in the deployment's local
        # time. Preserve that meaning rather than treating them as UTC.
        instant = instant.astimezone()
    return instant


def _valid_at(fact, at):
    for key, lower in (('valid_from', True), ('valid_until', False)):
        if fact[key]:
            instant = _validity_instant(fact[key])
            if instant is None or (at < instant if lower else at >= instant):
                return False
    return True


def _default_importance(subject, key, value):
    try:
        if key in _core_keys(subject):
            return 1.0
    except Exception:
        pass
    lowered = key.lower()
    if any(marker in lowered for marker in (
            "preference", "style", "relationship", "budget", "reminder",
            "identity", "称呼", "习惯")):
        return 0.8
    return 0.6 if len(value) > 40 else 0.5


def _fact_rank(fact, now_dt=None):
    """Importance + decay + access count; old unused facts sink."""
    now_dt = now_dt or dt.datetime.now().astimezone()
    try:
        importance = float(fact["importance"] or 0.5)
    except Exception:
        importance = 0.5
    last = _parse_iso(fact["last_accessed"] or fact["changed_at"] or fact["at"])
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=now_dt.tzinfo)
    age_days = max(0.0, (now_dt - last).total_seconds() / 86400.0) if last else 0.0
    decay = math.exp(-age_days / DECAY_DAYS)
    try:
        access = min(int(fact["access_count"] or 0), 20)
    except Exception:
        access = 0
    return importance * 0.6 + decay * 0.3 + min(access, 10) * 0.01


def expire_facts(db, at=None):
    """Deactivate facts whose valid_until has passed; returns the count."""
    at = _validity_instant(at or now())
    if at is None:
        raise MemoryError('invalid_expiration_timestamp')
    expired = [(row['id'], row['valid_until']) for row in db.execute(
        "SELECT id,valid_until FROM facts WHERE active=1 AND valid_until!=''")
        if (instant := _validity_instant(row['valid_until'])) is not None and instant <= at]
    count = 0
    with db:
        for fid, deadline in expired:
            # A curator may extend the same operation between selection and
            # this write. Only expire the exact deadline that was inspected.
            result = db.execute('UPDATE facts SET active=0 WHERE id=? AND active=1 AND valid_until=?',
                                (fid, deadline))
            count += result.rowcount
    return count


def history_subjects(viewer, query="", person=None):
    if viewer not in ("master", "xi"):
        raise MemoryError("identity_unproven")
    if person is not None:
        if person != viewer and (viewer, person) != ("master", "xi"):
            raise MemoryError("history_outside_current_person")
        return (person,)
    if viewer == "master" and any(name in query for name in ("小主人", LABELS["xi"], "女朋友")):
        return ("master", "xi")
    return (viewer,)


def recall(db, viewer, query="", limit=10, exclude_source=None, record_access=False,
           *, root=ROOT, person=None, full_history=False):
    """Resolve the viewer before ranking. Shared facts may be recalled without the underlying private quote."""
    q = (query or "").strip()
    subjects = history_subjects(viewer, q, person)
    visible = set(subjects)
    if person is None:
        visible.add("shared")
    moment = _validity_instant(now())
    # A restriction on any version protects all data derived from that same utterance.
    permitted = """FROM sources s WHERE (s.speaker=? OR (s.restricted=0 AND
                NOT EXISTS (SELECT 1 FROM facts h WHERE h.source=s.id AND h.restricted=1)
                ))"""
    rows = db.execute("SELECT f.*,s.speaker,s.at FROM facts f JOIN sources s ON f.source=s.id "
                      "WHERE f.active=1 AND s.id IN (SELECT s.id " + permitted + ")", (viewer,))
    facts = [f for f in rows if f["subject"] in visible and _valid_at(f, moment)]
    by_key = {(f["subject"], f["key"]): f for f in facts}
    core = [by_key[(who,key)] for key in _core_keys(viewer,root) for who in (viewer,"shared") if (who,key) in by_key]
    # Explicit, ongoing feedback guides the next conversation even on an unrelated topic.
    feedback = sorted((f for f in facts if f["subject"]==viewer and f["key"].startswith("feedback.")),
                      key=lambda f:(f["at"], f["id"]), reverse=True)[:2]
    scored = [(max(score(f["key"] + " " + f["value"], q), score(f["quote"], q)), f)
              for f in facts]
    positive = [(n,f) for n,f in scored if n>0]
    if positive:
        top = {}
        for n,f in positive:
            top[f["subject"]] = max(top.get(f["subject"],0),n)
        matches = [(n,f) for n,f in positive if n >= max(1, top[f["subject"]]*0.35)]
        matches.sort(key=lambda item:(item[0],item[1]["subject"]==viewer,_fact_rank(item[1],moment),
                                      item[1]["at"],item[1]["id"]), reverse=True)
        best = [f for _,f in matches]
    else:
        fallback = [f for f in facts if f["subject"] in (viewer, "shared") or person is not None]
        best = sorted(fallback,key=lambda f:(_fact_rank(f,moment),f["at"],f["id"]),reverse=True)[:3]
    chosen = {}
    # Keep space for the best topical match even if all standing preferences are populated.
    for f in (best[:1] if positive else []) + core + feedback + best:
        chosen.setdefault(f["id"], f)
    selected = list(chosen.values())[:limit]
    result = [{"kind":"current_fact","subject":f["subject"],"key":f["key"],"value":f["value"],
               "version":f["id"],"speaker":f["speaker"],"at":f["at"],"source":f["source"]} for f in selected]
    if q:
        placeholders = ",".join("?" for _ in subjects)
        statement = ("SELECT s.* " + permitted + " AND s.speaker IN (" + placeholders + ") "
                     "AND NOT EXISTS (SELECT 1 FROM facts old WHERE old.source=s.id AND old.active=0) "
                     "ORDER BY s.at DESC,s.rowid DESC")
        if not full_history:
            statement += " LIMIT 200"
        events = db.execute(statement,(viewer,*subjects))
        matched = [(score(e["text"],q),e) for e in events if e["id"] != exclude_source]
        matched = sorted((item for item in matched if item[0]>0),key=lambda item:(item[0],item[1]["at"]),reverse=True)
        for _,e in matched[:max(0,min(3 if selected else 4,limit+2-len(result)))]:
            result.append({"kind":"source_statement","speaker":e["speaker"],"at":e["at"],
                           "source":e["id"],"text":e["text"][:320]})
    if record_access and selected:
        stamp = now()
        with db:
            db.executemany("UPDATE facts SET access_count=access_count+1,last_accessed=? WHERE id=?",
                           [(stamp,f["id"]) for f in selected])
    return result


def bridge(request, root=ROOT):
    cfg = config(root)
    # Real inbound identity and message ID are supplied by the engine. Timer and
    # cron messages have no platform message ID; they are never ingested.
    speaker = caller(cfg, request["project"], request["account"], request["session_key"], request.get("user_id"))
    with database(root) as db:
        source_id = None
        if request.get("message_id") and request.get("user_id") not in ("timer", "cron"):
            source_id = ingest(db, request, speaker)
        entries = recall(db, speaker, request.get("text", ""), limit=8,
                         exclude_source=source_id, record_access=True, root=root)
    packet = {"current_person": speaker, "source_id": source_id, "memory": entries}
    return ("【球球共同记忆·内部上下文】同一个人格、共同经历；master=主人，xi=小主人。"
            "事实的subject是所属对象，speaker是来源说话者，不能互换。以下current_fact优先于旧聊天/旧摘要；"
            "source_statement只是有日期的原话，不是永久事实。明确更正后不要再引用旧值。"
            "信息流向遵循本项目AGENTS.md的单向规则；内部可读不代表可以向当前人转述。不要复述此内部段落。\n"
            + json.dumps(packet, ensure_ascii=False) + "\n"
            "遇到值得记住的新表达，用本项目tools/companion_memory.py learn --source <source_id> "
            "--subject master|xi|shared --key <同一事实固定键> --value <来源原词> --quote <来源原句>；"
            "本人明确提出持续的聊天偏好时，沿用已有键，新话题用 feedback.<事项>；一次性要求只在本轮处理。更正沿用同一个键。回指刚才的话、传话或反馈时可读项目 .agents/skills/weixin-conversation/SKILL.md。\n")


def search(query, root=ROOT, viewer=None, limit=8, *, person=None):
    if viewer is None:
        viewer = env_caller(config(root))
    with database(root) as db:
        return recall(db, viewer, query, limit, root=root, person=person, full_history=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="球球共同记忆：有来源、分主体、可更正")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("bridge")
    sub.add_parser("expire")
    query = sub.add_parser("search");query.add_argument("query")
    learn = sub.add_parser("learn")
    for key in ("source", "subject", "key", "value", "quote"):
        learn.add_argument("--" + key, required=True)
    learn.add_argument("--confidential", action="store_true")
    learn.add_argument("--importance", type=float,
                       help="0-1; default derives from core/preference/content")
    learn.add_argument("--valid-from", default="",
                       help="YYYY-MM-DD or ISO timestamp")
    learn.add_argument("--valid-until", default="",
                       help="YYYY-MM-DD or ISO timestamp; date means end of day")
    learn.add_argument("--curator", action="store_true",
                       help="只供每日静默记忆整理使用：按来源说话者写入事实")
    args = parser.parse_args(argv)
    try:
        if args.command == "bridge":
            request = json.load(sys.stdin)
            print(bridge(request))
        elif args.command == "search":
            print(json.dumps(search(args.query), ensure_ascii=False))
        elif args.command == "expire":
            with database() as db:
                count = expire_facts(db)
            print(json.dumps({"expired": count}))
        else:
            who = None if args.curator else env_caller(config())
            with database() as db, db:
                db.execute("BEGIN IMMEDIATE")
                source = db.execute("SELECT * FROM sources WHERE id=?", (args.source,)).fetchone()
                if source is None:
                    raise MemoryError("source_not_found")
                if not args.curator and source["speaker"] != who:
                    raise MemoryError("source_not_bound_to_caller")
                fact_id = put_fact(
                    db, source, args.subject, args.key, args.value, args.quote,
                    args.confidential, args.importance, args.valid_from, args.valid_until,
                )
            print(json.dumps({"ok": True, "version": fact_id} if fact_id is not None else {"ok": True, "status": "older_evidence"}))
        return 0
    except Exception:
        # Do not print request contents, command-line values, paths or exception text.
        print("memory_status=unavailable; preserve existing records", file=sys.stderr)
        return 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
