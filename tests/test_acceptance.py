"""受け入れ条件 a〜f のテスト。

g（実サーバー起動確認）は tests/test_live_server.py と
READMEの手動手順で確認する。
"""

import hashlib
import sqlite3
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.main import app


@pytest.fixture()
def client(vaults_root):
    return TestClient(app)


def make_vault(client, name):
    res = client.post(
        "/api/vaults",
        json={
            "name": name,
            "retention_policy": "永久保持",
            "permission_note": "関係者の同意済み",
        },
    )
    assert res.status_code == 201
    return res.json()["id"]


def make_record(client, vault_id, **over):
    payload = {
        "title": "定例会議 2026-12-28",
        "kind": "議事録",
        "body": "本日 decided: 仕样を確定する。",
        "source_note": "会議室A",
        "permission_confirmed": True,
        "permission_basis": "議事録作成者の口頭許可",
    }
    payload.update(over)
    return client.post(f"/api/vaults/{vault_id}/records", json=payload)


# --- a. 保管庫間の分離 ---

def test_a_vaults_are_isolated(client):
    vault1 = make_vault(client, "保管庫1")
    vault2 = make_vault(client, "保管庫2")

    res = make_record(client, vault1)
    assert res.status_code == 201
    record_id = res.json()["id"]

    # 保管庫2の一覧には出ない
    records2 = client.get(f"/api/vaults/{vault2}/records").json()
    assert all(r["id"] != record_id for r in records2)
    assert len(records2) == 0

    # 保管庫2の詳細APIからも見えない
    res2 = client.get(f"/api/vaults/{vault2}/records/{record_id}")
    assert res2.status_code == 404

    # 保管庫1の自分には見える
    records1 = client.get(f"/api/vaults/{vault1}/records").json()
    assert [r["id"] for r in records1] == [record_id]


# --- b. ハッシュ一致 ---

def test_b_hash_matches_sha256_of_body(client):
    vault_id = make_vault(client, "保管庫")
    body = "本文のUTF-8テキスト。🍣 絵文字も可。"
    res = make_record(client, vault_id, body=body)
    assert res.status_code == 201
    saved_hash = res.json()["body_hash"]
    expected = hashlib.sha256(body.encode("utf-8")).hexdigest()
    assert saved_hash == expected

    # 詳細表示時の再計算でも一致する
    detail = client.get(
        f"/api/vaults/{vault_id}/records/{res.json()['id']}"
    ).json()
    assert detail["hash_matches"] is True
    assert detail["body_hash"] == expected


# --- c. DB側でのUPDATE/DELETE禁止トリガー ---

def test_c_db_triggers_forbid_update_and_delete(vaults_root):
    import os

    vault_id = str(__import__("uuid").uuid4())
    os.makedirs(os.path.join(vaults_root, vault_id), exist_ok=True)
    conn = db.connect(vault_id)
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT INTO records
            (id, vault_id, title, kind, body, source_note,
             permission_confirmed, permission_basis, body_hash, created_at)
        VALUES ('r1', ?, 't', '資料', 'b', '', 1, '', 'h', ?)
        """,
        (vault_id, now),
    )
    conn.commit()

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE records SET title = 'x' WHERE id = 'r1'")

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM records WHERE id = 'r1'")

    # 読み取りはできる
    row = conn.execute("SELECT title FROM records WHERE id = 'r1'").fetchone()
    assert row["title"] == "t"
    conn.close()


# --- d. 投入許可チェック無しでは拒否 ---

def test_d_rejected_without_permission(client):
    vault_id = make_vault(client, "保管庫")
    res = make_record(client, vault_id, permission_confirmed=False)
    assert res.status_code == 400
    assert "許可" in res.json()["detail"]

    # 保存されていないこと
    records = client.get(f"/api/vaults/{vault_id}/records").json()
    assert len(records) == 0


# --- e. 待ち受け設定が 127.0.0.1 ---

def test_e_server_binds_to_localhost_only():
    assert config.HOST == "127.0.0.1"

    # run.py の内容を検査（0.0.0.0 を書いていないこと）
    import os

    run_py = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run.py"
    )
    src = open(run_py).read()
    assert "0.0.0.0" not in src
    assert config.HOST in src


# --- f. 再起動（DBを開き直し）してもデータが残る ---

def test_f_data_persists_across_reopen(client, vaults_root):
    vault_id = make_vault(client, "永続保管庫")
    res = make_record(client, vault_id)
    record_id = res.json()["id"]

    # 「再起動」＝新しいコネクションで開き直す（テストクライアントは作り直さないが、
    # db.connect を直接呼んでDBファイルを開き直すことで代用する）
    conn = db.connect(vault_id)
    rows = conn.execute("SELECT id FROM records").fetchall()
    assert [r["id"] for r in rows] == [record_id]
    vault_row = conn.execute("SELECT name FROM vaults WHERE id = ?", (vault_id,)).fetchone()
    assert vault_row["name"] == "永続保管庫"
    conn.close()

    # DBファイルが実際にディスク上に存在する
    import os

    assert os.path.exists(db.db_path(vault_id))
