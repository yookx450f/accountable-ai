"""SQLiteアクセス層。

保管庫ごとに1つのDBファイル（vaults/<保管庫ID>/vault.db）を使う。
原記録テーブルへの UPDATE / DELETE はトリガーで禁止する（不変条件1）。
"""

import hashlib
import os
import sqlite3
import uuid
from datetime import datetime, timezone

from . import config

VALID_KINDS = ("議事録", "資料", "会話メモ", "その他")


def vault_dir(vault_id: str) -> str:
    return os.path.join(config.VAULTS_DIR, vault_id)


def db_path(vault_id: str) -> str:
    return os.path.join(vault_dir(vault_id), "vault.db")


def connect(vault_id: str) -> sqlite3.Connection:
    """保管庫のDBに接続する。存在しなければテーブルと禁止トリガーを作る。"""
    conn = sqlite3.connect(db_path(vault_id))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _init_schema(conn)
    return conn


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS vaults (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            retention_policy TEXT NOT NULL,
            permission_note TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS records (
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

        -- 不変条件1: 原記録はUPDATE・DELETEをトリガーで禁止する。
        CREATE TRIGGER IF NOT EXISTS records_no_update
        BEFORE UPDATE ON records
        BEGIN
            SELECT RAISE(ABORT, 'records table is immutable: UPDATE is forbidden');
        END;

        CREATE TRIGGER IF NOT EXISTS records_no_delete
        BEFORE DELETE ON records
        BEGIN
            SELECT RAISE(ABORT, 'records table is immutable: DELETE is forbidden');
        END;
        """
    )
    conn.commit()


def list_vaults() -> list[dict]:
    """全保管庫の一覧（メタ情報のみのDBを参照する）。"""
    index_path = os.path.join(config.VAULTS_DIR, "index.db")
    os.makedirs(config.VAULTS_DIR, exist_ok=True)
    conn = sqlite3.connect(index_path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS vaults (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            retention_policy TEXT NOT NULL,
            permission_note TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()
    # 一覧は各保管庫のDBから読む（index.dbは作成の記録用）
    vaults = []
    for entry in sorted(os.listdir(config.VAULTS_DIR)):
        p = db_path(entry)
        if os.path.exists(p):
            conn = sqlite3.connect(p)
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT * FROM vaults WHERE id = ?", (entry,)).fetchone()
            conn.close()
            if row:
                vaults.append(dict(row))
    return vaults


def create_vault(name: str, retention_policy: str, permission_note: str) -> dict:
    """保管庫を作成する。UUIDをIDとする。"""
    vault_id = str(uuid.uuid4())
    os.makedirs(vault_dir(vault_id), exist_ok=True)
    conn = connect(vault_id)
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO vaults (id, name, retention_policy, permission_note, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (vault_id, name, retention_policy, permission_note, now),
    )
    conn.commit()
    conn.close()

    # index.db にも記録を残す（存在確認用）
    index_path = os.path.join(config.VAULTS_DIR, "index.db")
    ic = sqlite3.connect(index_path)
    ic.execute(
        """
        CREATE TABLE IF NOT EXISTS vaults (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            retention_policy TEXT NOT NULL,
            permission_note TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    ic.execute(
        "INSERT OR REPLACE INTO vaults (id, name, retention_policy, permission_note, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (vault_id, name, retention_policy, permission_note, now),
    )
    ic.commit()
    ic.close()

    return {
        "id": vault_id,
        "name": name,
        "retention_policy": retention_policy,
        "permission_note": permission_note,
        "created_at": now,
    }


def get_vault(vault_id: str) -> dict | None:
    p = db_path(vault_id)
    if not os.path.exists(p):
        return None
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM vaults WHERE id = ?", (vault_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def list_records(vault_id: str) -> list[dict]:
    """保管庫内の原記録一覧。この保管庫のDBを読むため他保管庫とは混ざらない（不変条件2）。"""
    conn = connect(vault_id)
    rows = conn.execute(
        "SELECT id, title, kind, created_at, body_hash FROM records"
        " ORDER BY created_at"
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = dict(r)
        d["hash_prefix"] = d["body_hash"][:8]
        out.append(d)
    return out


def create_record(
    vault_id: str,
    title: str,
    kind: str,
    body: str,
    source_note: str,
    permission_confirmed: bool,
    permission_basis: str,
) -> dict:
    """原記録を保存する。

    不変条件4: 投入許可が確認できていない原記録は保存できない。
    ハッシュは本文のUTF-8バイト列に対するSHA-256。
    """
    if not permission_confirmed:
        raise PermissionError("投入許可が確認されていません。保存を拒否しました。")
    if not title.strip():
        raise ValueError("タイトルは必須です。")
    if kind not in VALID_KINDS:
        raise ValueError(f"種類は {VALID_KINDS} のいずれかである必要があります。")
    if not body:
        raise ValueError("本文は必須です。")

    body_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
    record_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()

    conn = connect(vault_id)
    conn.execute(
        """
        INSERT INTO records
            (id, vault_id, title, kind, body, source_note,
             permission_confirmed, permission_basis, body_hash, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            record_id,
            vault_id,
            title,
            kind,
            body,
            source_note,
            1,
            permission_basis,
            body_hash,
            now,
        ),
    )
    conn.commit()
    conn.close()

    return {
        "id": record_id,
        "vault_id": vault_id,
        "title": title,
        "kind": kind,
        "source_note": source_note,
        "permission_confirmed": True,
        "permission_basis": permission_basis,
        "body_hash": body_hash,
        "created_at": now,
    }


def get_record(vault_id: str, record_id: str) -> dict | None:
    """保管庫内の原記録詳細。body_hashの整合（再計算一致）も返す。"""
    conn = connect(vault_id)
    row = conn.execute(
        "SELECT * FROM records WHERE id = ? AND vault_id = ?",
        (record_id, vault_id),
    ).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    recomputed = hashlib.sha256(d["body"].encode("utf-8")).hexdigest()
    d["hash_matches"] = recomputed == d["body_hash"]
    return d
