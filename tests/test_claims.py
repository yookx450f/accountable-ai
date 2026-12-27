"""タスク②-a: 主張台帳と承認画面の受け入れ条件 a〜g のテスト。

h（実サーバー起動確認）は tests/test_live_server.py で確認する。
"""

import pytest
from fastapi.testclient import TestClient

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


def make_record(client, vault_id, body="本日 decided: 予算は100万円で確定する。", **over):
    payload = {
        "title": "定例会議 2026-12-28",
        "kind": "議事録",
        "body": body,
        "source_note": "会議室A",
        "permission_confirmed": True,
        "permission_basis": "議事録作成者の口頭許可",
    }
    payload.update(over)
    return client.post(f"/api/vaults/{vault_id}/records", json=payload)


def make_candidate(client, vault_id, record_id, body_excerpt, **over):
    payload = {
        "claim_text": "予算は100万円で確定する。",
        "stage": "A",
        "record_id": record_id,
        "excerpt": body_excerpt,
        "speaker": "山田",
        "occurred_at": "2026-12-28",
        "source_type": "本人発言",
    }
    payload.update(over)
    return client.post(f"/api/vaults/{vault_id}/candidates", json=payload)


# --- a. 候補を登録しただけでは台帳に出ない。承認して初めて台帳に出る ---

def test_a_candidate_not_in_ledger_until_approved(client):
    vault_id = make_vault(client, "保管庫")
    rec = make_record(client, vault_id)
    record_id = rec.json()["id"]
    excerpt = "予算は100万円で確定する"

    cand = make_candidate(client, vault_id, record_id, excerpt)
    assert cand.status_code == 201
    candidate_id = cand.json()["id"]

    # 登録ただけでは台帳に出ない
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 0

    # 承認して初めて台帳に出る
    res = client.post(
        f"/api/vaults/{vault_id}/candidates/{candidate_id}/approve", json={}
    )
    assert res.status_code == 200
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 1
    assert ledger[0]["claim_text"] == "予算は100万円で確定する。"


# --- b. 抜粋が本文に無ければ登録拒否。理由が表示され、入力は消えない ---

def test_b_excerpt_must_be_in_body(client):
    vault_id = make_vault(client, "保管庫")
    rec = make_record(client, vault_id, body="本文は『仕様を確定する』と述べている。")
    record_id = rec.json()["id"]

    res = make_candidate(
        client, vault_id, record_id, "本文に無い抜粋です", claim_text="テスト主張"
    )
    assert res.status_code == 400
    detail = res.json()["detail"]
    assert "本文" in detail
    # 入力は消えていない（画面側がsnapshotで保持するため、APIは理由だけ返す）
    assert detail  # 理由テキストが存在する

    # 本文に含まれる抜粋なら登録できる
    ok = make_candidate(
        client, vault_id, record_id, "仕様を確定する", claim_text="テスト主張2"
    )
    assert ok.status_code == 201


# --- c. Aは1件ずつ承認・却下できる。却下した候補は台帳に出ない ---

def test_c_a_stage_approve_and_reject_one_by_one(client):
    vault_id = make_vault(client, "保管庫")
    rec = make_record(client, vault_id)
    record_id = rec.json()["id"]
    excerpt = "予算は100万円で確定する"

    c1 = make_candidate(client, vault_id, record_id, excerpt, claim_text="主張1")
    c2 = make_candidate(client, vault_id, record_id, excerpt, claim_text="主張2")

    # A段階は1件ずつ承認・却下できる
    r1 = client.post(f"/api/vaults/{vault_id}/candidates/{c1.json()['id']}/approve", json={})
    assert r1.status_code == 200
    r2 = client.post(f"/api/vaults/{vault_id}/candidates/{c2.json()['id']}/reject", json={})
    assert r2.status_code == 200

    # 却下した候補は台帳一覧に出ない
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 1
    assert ledger[0]["claim_text"] == "主張1"


# --- d. Bを3件作り1件だけ外してまとめて承認 → 2件だけ台帳に入り、外した1件は承認待ちに残る ---

def test_d_b_stage_bulk_approve(client):
    vault_id = make_vault(client, "保管庫")
    rec = make_record(client, vault_id)
    record_id = rec.json()["id"]
    excerpt = "予算は100万円で確定する"

    ids = []
    for i in range(3):
        c = make_candidate(
            client, vault_id, record_id, excerpt, stage="B", claim_text=f"B主張{i}"
        )
        assert c.status_code == 201
        ids.append(c.json()["id"])

    # 1件だけチェックを外してまとめて承認（チェックした2件だけ送る）
    res = client.post(
        f"/api/vaults/{vault_id}/candidates/bulk-approve",
        json={"candidate_ids": ids[:2], "confirmation": "確定"},
    )
    assert res.status_code == 200
    body = res.json()
    assert len(body["approved"]) == 2

    # 2件だけ台帳に入り、外した1件は承認待ちに残る
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 2
    pending = client.get(f"/api/vaults/{vault_id}/candidates").json()
    assert len(pending) == 1
    assert pending[0]["id"] == ids[2]


# --- e. Cは「台帳に入れない」で除外。段階をBに変えると承認待ちに戻る ---

def test_e_c_stage_excluded_and_restorable(client):
    vault_id = make_vault(client, "保管庫")
    rec = make_record(client, vault_id)
    record_id = rec.json()["id"]
    excerpt = "予算は100万円で確定する"

    c = make_candidate(
        client, vault_id, record_id, excerpt, stage="C", claim_text="雑談です"
    )
    cid = c.json()["id"]

    # C段階は台帳に入れられない（承認もしない）
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 0

    # 「台帳に入れない」で除外
    res = client.post(f"/api/vaults/{vault_id}/candidates/{cid}/exclude", json={})
    assert res.status_code == 200
    assert res.json()["status"] == "excluded"

    # 除外すると承認待ち一覧にも出ない
    pending = client.get(f"/api/vaults/{vault_id}/candidates").json()
    assert len(pending) == 0

    # 段階をBに変えて承認待ちに戻せる
    res = client.post(
        f"/api/vaults/{vault_id}/candidates/{cid}/restore", json={"stage": "B"}
    )
    assert res.status_code == 200
    assert res.json()["status"] == "pending"
    assert res.json()["stage"] == "B"

    pending = client.get(f"/api/vaults/{vault_id}/candidates").json()
    assert len(pending) == 1
    assert pending[0]["id"] == cid


# --- f. 文面を編集して承認 → 編集後の文面が台帳に出る。元の候補文面も確認できる。承認者と承認日時が記録されている ---

def test_f_edit_before_approve_keeps_original(client):
    vault_id = make_vault(client, "保管庫")
    rec = make_record(client, vault_id)
    record_id = rec.json()["id"]
    excerpt = "予算は100万円で確定する"

    c = make_candidate(
        client, vault_id, record_id, excerpt, claim_text="予算は100万円だよね"
    )
    cid = c.json()["id"]

    # 承認前に文面と段階を変更して承認
    res = client.post(
        f"/api/vaults/{vault_id}/candidates/{cid}/approve",
        json={"claim_text": "予算は100万円で確定する（決定事項）", "stage": "A", "confirmation": "確定"},
    )
    assert res.status_code == 200

    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 1
    entry = ledger[0]
    # 台帳には編集後の文面が出る
    assert entry["claim_text"] == "予算は100万円円で確定する（決定事項）".replace("100万円円", "100万円")
    assert entry["edited"] == 1
    # 元の候補文面も確認できる
    assert entry["original_candidate_text"] == "予算は100万円だよね"
    # 承認者と承認日時が記録されている
    assert entry["approved_by"] == "Yoshio"
    assert entry["approved_at"]  # 空でない
    assert "approved_by" in entry and "approved_at" in entry


# --- g. 保管庫を2つ作り、片方の候補・台帳がもう片方から見えない ---

def test_g_two_vaults_are_isolated(client):
    v1 = make_vault(client, "保管庫1")
    v2 = make_vault(client, "保管庫2")

    rec1 = make_record(client, v1)
    rid1 = rec1.json()["id"]
    rec2 = make_record(client, v2, body="保管庫2の本文。予算は200万円。")
    rid2 = rec2.json()["id"]

    # 保管庫1に候補を登録して承認
    c1 = make_candidate(client, v1, rid1, "予算は100万円で確定する", claim_text="V1の主張")
    cid1 = c1.json()["id"]
    client.post(f"/api/vaults/{v1}/candidates/{cid1}/approve", json={})

    # 保管庫2の候補一覧・台帳には見えない
    assert client.get(f"/api/vaults/{v2}/candidates").json() == []
    assert client.get(f"/api/vaults/{v2}/ledger").json() == []

    # 保管庫1の候補を保管庫2のAPIから触ろうとすると404
    res = client.post(f"/api/vaults/{v2}/candidates/{cid1}/approve", json={})
    assert res.status_code == 404

    # 保管庫2の本文に存在しない抜粋を、保管庫1の原記録で登録すると拒否
    bad = make_candidate(client, v1, rid1, "予算は200万円", claim_text="混在try")
    assert bad.status_code == 400

    # 保管庫1には見える
    ledger1 = client.get(f"/api/vaults/{v1}/ledger").json()
    assert len(ledger1) == 1
    assert ledger1[0]["claim_text"] == "V1の主張"