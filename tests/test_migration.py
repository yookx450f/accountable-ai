"""タスク④以前の保管庫DBを現在のスキーマへ移行するテスト。"""

import json
import os
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import chat, db
from app.main import app


# タスク④より前のスキーマ。新規テーブルと新規列は意図的に作らない。
LEGACY_SCHEMA = """
CREATE TABLE vaults (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    retention_policy TEXT NOT NULL,
    permission_note TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE records (
    id TEXT PRIMARY KEY,
    vault_id TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    body TEXT NOT NULL,
    source_note TEXT NOT NULL DEFAULT '',
    permission_confirmed INTEGER NOT NULL,
    permission_basis TEXT NOT NULL DEFAULT '',
    body_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TRIGGER records_no_update
BEFORE UPDATE ON records
BEGIN
    SELECT RAISE(ABORT, 'records table is immutable: UPDATE is forbidden');
END;

CREATE TRIGGER records_no_delete
BEFORE DELETE ON records
BEGIN
    SELECT RAISE(ABORT, 'records table is immutable: DELETE is forbidden');
END;

CREATE TABLE claims_candidates (
    id TEXT PRIMARY KEY,
    vault_id TEXT NOT NULL,
    claim_text TEXT NOT NULL,
    stage TEXT NOT NULL,
    record_id TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    speaker TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL
);

CREATE TABLE claims_ledger (
    id TEXT PRIMARY KEY,
    vault_id TEXT NOT NULL,
    candidate_id TEXT NOT NULL,
    claim_text TEXT NOT NULL,
    stage TEXT NOT NULL,
    record_id TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    speaker TEXT NOT NULL DEFAULT '',
    occurred_at TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL,
    confirmation TEXT NOT NULL DEFAULT '確定',
    approved_by TEXT NOT NULL,
    approved_at TEXT NOT NULL,
    edited INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE threads (
    id TEXT PRIMARY KEY,
    vault_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '新しいスレッド',
    created_at TEXT NOT NULL
);

CREATE TABLE messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL,
    vault_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    body TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TRIGGER messages_no_update
BEFORE UPDATE ON messages
BEGIN
    SELECT RAISE(ABORT, 'messages table is append-only: UPDATE is forbidden');
END;

CREATE TRIGGER messages_no_delete
BEFORE DELETE ON messages
BEGIN
    SELECT RAISE(ABORT, 'messages table is append-only: DELETE is forbidden');
END;
"""

OLD_LEDGER_COLUMNS = (
    "id",
    "vault_id",
    "candidate_id",
    "claim_text",
    "stage",
    "record_id",
    "excerpt",
    "speaker",
    "occurred_at",
    "source_type",
    "confirmation",
    "approved_by",
    "approved_at",
    "edited",
    "created_at",
)
UNCHANGED_TABLES = ("vaults", "records", "claims_candidates", "threads", "messages")


def _rows(path, table, columns=None):
    """指定した列だけを取り出して、移行前後の既存値を比較できるようにする。"""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    selected = ", ".join(columns) if columns else "*"
    rows = [
        dict(row)
        for row in conn.execute(f"SELECT {selected} FROM {table} ORDER BY id").fetchall()
    ]
    conn.close()
    return rows


@pytest.fixture()
def legacy_vault(vaults_root):
    """タスク④以前のスキーマと、既存の原記録・台帳・メッセージを持つDBを作る。"""
    vault_id = "legacy-vault"
    os.makedirs(db.vault_dir(vault_id), exist_ok=True)
    path = db.db_path(vault_id)
    conn = sqlite3.connect(path)
    conn.executescript(LEGACY_SCHEMA)
    created_at = "2026-12-28T00:00:00+00:00"
    conn.execute(
        "INSERT INTO vaults (id, name, retention_policy, permission_note, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (vault_id, "旧保管庫", "永久保持", "関係者の同意済み", created_at),
    )
    conn.execute(
        """
        INSERT INTO records
            (id, vault_id, title, kind, body, source_note, permission_confirmed,
             permission_basis, body_hash, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "record-1",
            vault_id,
            "定例会議",
            "議事録",
            "予算は100万円だと決定した。",
            "旧テスト資料",
            1,
            "自動テスト",
            "a" * 64,
            created_at,
        ),
    )
    conn.execute(
        """
        INSERT INTO claims_candidates
            (id, vault_id, claim_text, stage, record_id, excerpt, speaker,
             occurred_at, source_type, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "candidate-1",
            vault_id,
            "予算は100万円だと決定した",
            "A",
            "record-1",
            "予算は100万円だと決定した。",
            "Yoshio",
            "2026-12-28",
            "本人発言",
            "approved",
            created_at,
        ),
    )
    conn.execute(
        """
        INSERT INTO claims_ledger
            (id, vault_id, candidate_id, claim_text, stage, record_id, excerpt,
             speaker, occurred_at, source_type, confirmation, approved_by,
             approved_at, edited, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "ledger-1",
            vault_id,
            "candidate-1",
            "予算は100万円だと決定した",
            "A",
            "record-1",
            "予算は100万円だと決定した。",
            "Yoshio",
            "2026-12-28",
            "本人発言",
            "確定",
            "Yoshio",
            created_at,
            0,
            created_at,
        ),
    )
    conn.execute(
        "INSERT INTO threads (id, vault_id, title, created_at) VALUES (?, ?, ?, ?)",
        ("thread-1", vault_id, "旧スレッド", created_at),
    )
    evidence = [
        {
            "claim_id": "ledger-1",
            "claim_text": "予算は100万円だと決定した",
            "excerpt": "予算は100万円だと決定した。",
            "confirmation": "確定",
            "record_title": "定例会議",
        }
    ]
    conn.execute(
        """
        INSERT INTO messages
            (id, thread_id, vault_id, sender, body, evidence_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        ("message-1", "thread-1", vault_id, "Yoshio", "予算はいくらですか", "[]", created_at),
    )
    conn.execute(
        """
        INSERT INTO messages
            (id, thread_id, vault_id, sender, body, evidence_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "message-2",
            "thread-1",
            vault_id,
            "AI",
            "予算は100万円です。",
            json.dumps(evidence, ensure_ascii=False),
            created_at,
        ),
    )
    conn.commit()
    conn.close()

    before = {table: _rows(path, table) for table in UNCHANGED_TABLES}
    before["claims_ledger"] = _rows(path, "claims_ledger", OLD_LEDGER_COLUMNS)
    return {"vault_id": vault_id, "path": path, "before": before}


def test_legacy_ledger_is_returned_as_active(legacy_vault):
    """a. アプリ経路で開くと、既存台帳主張が「有効」として返る。"""
    entries = db.list_ledger(legacy_vault["vault_id"])
    assert len(entries) == 1
    assert entries[0]["id"] == "ledger-1"
    assert entries[0]["status"] == "有効"
    assert entries[0]["superseded_by_claim_id"] is None
    assert entries[0]["superseded_reason"] is None
    assert entries[0]["superseded_by"] is None
    assert entries[0]["superseded_at"] is None

    conn = sqlite3.connect(legacy_vault["path"])
    ledger_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(claims_ledger)").fetchall()
    }
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    conn.close()
    assert {
        "status",
        "superseded_by_claim_id",
        "superseded_reason",
        "superseded_by",
        "superseded_at",
    } <= ledger_columns
    assert {"contradictions", "recheck_marks"} <= tables


def test_legacy_vault_chat_path(legacy_vault, monkeypatch):
    """b. 旧DBでも search_evidence を含むチャット回答経路が動く。"""
    vault_id = legacy_vault["vault_id"]
    evidence = chat.search_evidence(vault_id, "予算はいくらですか")
    assert len(evidence) == 1
    assert evidence[0]["claim_id"] == "ledger-1"

    def fake_llm(messages, **kwargs):
        return "予算は100万円です。[根拠ID: ledger-1]"

    monkeypatch.setattr(chat, "llm_generate", fake_llm)
    client = TestClient(app)
    response = client.post(
        f"/api/vaults/{vault_id}/threads/thread-1/messages",
        json={"question": "予算はいくらですか"},
    )
    assert response.status_code == 201
    data = response.json()
    assert data["status"] == "answered"
    assert data["ai_message"]["body"] == "予算は100万円です。"
    assert data["ai_message"]["evidence"][0]["claim_id"] == "ledger-1"


def test_migration_is_idempotent(legacy_vault):
    """c. 移行を繰り返してもエラーにならず、既存データは変わらない。"""
    conn = db.connect(legacy_vault["vault_id"])
    db._migrate_schema(conn)
    db._migrate_schema(conn)
    conn.commit()
    conn.close()

    # 現在のスキーマになったDBを、通常の接続経路でもう一度開く。
    assert len(db.list_ledger(legacy_vault["vault_id"])) == 1
    for table in UNCHANGED_TABLES:
        assert _rows(legacy_vault["path"], table) == legacy_vault["before"][table]
    assert (
        _rows(legacy_vault["path"], "claims_ledger", OLD_LEDGER_COLUMNS)
        == legacy_vault["before"]["claims_ledger"]
    )
    assert _rows(legacy_vault["path"], "contradictions") == []
    assert _rows(legacy_vault["path"], "recheck_marks") == []


def test_current_schema_migration_is_safe(vaults_root):
    """現在のスキーマのDBに再実行しても壊れないことを確認する。"""
    vault_id = db.create_vault("新規保管庫", "永久保持", "関係者の同意済み")["id"]
    conn = db.connect(vault_id)
    db._migrate_schema(conn)
    db._migrate_schema(conn)
    conn.commit()
    conn.close()
    assert db.list_ledger(vault_id) == []


def test_migration_preserves_existing_data(legacy_vault):
    """d. 原記録・候補・台帳・スレッド・メッセージ・根拠の写しは不変。"""
    db.list_ledger(legacy_vault["vault_id"])
    conn = db.connect(legacy_vault["vault_id"])
    conn.close()

    for table in UNCHANGED_TABLES:
        assert _rows(legacy_vault["path"], table) == legacy_vault["before"][table]
    assert (
        _rows(legacy_vault["path"], "claims_ledger", OLD_LEDGER_COLUMNS)
        == legacy_vault["before"]["claims_ledger"]
    )
    messages = _rows(legacy_vault["path"], "messages")
    assert json.loads(messages[1]["evidence_json"])[0]["claim_id"] == "ledger-1"
