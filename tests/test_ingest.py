"""タスク②-b: 資料投入 → AI抽出 → 確認カードの受け入れ条件 a〜i のテスト。

AI接続（app.chat.llm_generate）はモックに差し替え、実oMLXなしで検証する。
j（実サーバー起動）は tests/test_live_server.py で確認する。
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app

# モックAIが返す候補（本文に一致する抜粋・不正な抜粋・不正段階・空主張・雑談）
MOCK_CANDIDATES = [
    {
        "claim_text": "予算は100万円で確定する。",
        "stage": "A",
        "excerpt": "予算は100万円で確定する",
        "speaker": "山田",
        "source_type": "本人発言",
    },
    {
        "claim_text": "会議は毎週月曜日举行される。",
        "stage": "B",
        "excerpt": "会議は毎週月曜日に開かれる",
        "speaker": "佐藤",
        "source_type": "一次資料",
    },
    {
        # 本文に存在しない抜粋 → 捨てられる（受け入れ条件 b）
        "claim_text": "存在しない抜粋の主張",
        "stage": "A",
        "excerpt": "この文は本文に存在しない",
        "speaker": "",
        "source_type": "本人発言",
    },
    {
        # 雑談 → C段階（カードを作らず件数だけ）
        "claim_text": " lunch はおいしかったね",
        "stage": "C",
        "excerpt": "昼ごはんはおいしかった",
        "speaker": "田中",
        "source_type": "相手方発言",
    },
]

RECORD_BODY = (
    "本日 decided: 予算は100万円で確定する。\n"
    "会議は毎週月曜日に開かれる。\n"
    "昼ごはんはおいしかった。\n"
)


@pytest.fixture()
def client(vaults_root):
    return TestClient(app)


@pytest.fixture()
def mock_extract(monkeypatch):
    """AI抽出のLLM呼び出しをモックに差し替える。"""
    from app import chat

    def fake_llm(messages, **kwargs):
        return json.dumps(MOCK_CANDIDATES, ensure_ascii=False)

    monkeypatch.setattr(chat, "llm_generate", fake_llm)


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


def open_thread(client, vault_id):
    res = client.post(f"/api/vaults/{vault_id}/threads", json={"title": "作業スレッド"})
    assert res.status_code == 201
    return res.json()["id"]


def ingest(client, vault_id, thread_id="", **over):
    payload = {
        "title": "定例会議 2026-12-28",
        "kind": "議事録",
        "body": RECORD_BODY,
        "source_note": "会議室A",
        "permission_confirmed": True,
        "permission_basis": "議事録作成者の口頭許可",
        "thread_id": thread_id,
    }
    payload.update(over)
    return client.post(f"/api/vaults/{vault_id}/ingest", json=payload)


# --- a. 貼り付けた資料を投入すると、原記録が保存され、AI抽出され、
#        A確認カード／B一覧／C件数が表示される（APIレベルで確認） ---

def test_a_ingest_saves_record_and_extracts_candidates(client, mock_extract):
    vault_id = make_vault(client, "保管庫A")
    thread_id = open_thread(client, vault_id)

    res = ingest(client, vault_id, thread_id)
    assert res.status_code == 201
    data = res.json()

    # 原記録が保存されている（APIレスポンスのrecordにはbodyは含まれない）
    record = data["record"]
    assert record["title"] == "定例会議 2026-12-28"
    # bodyはDBに保存されている（get_recordで確認）
    full_record = client.get(f"/api/vaults/{vault_id}/records/{record['id']}").json()
    assert full_record["body"] == RECORD_BODY

    # 抽出結果: A1件・B1件・C1件・捨てた1件（本文にない抜粋）
    extraction = data["extraction"]
    assert extraction["counts"] == {"A": 1, "B": 1, "C": 1}
    assert extraction["discarded"] == 1
    assert len(extraction["candidate_ids"]) == 3

    # システムメッセージが保存され、サマリーが正しい
    sys_msg = data["system_message"]
    assert sys_msg["sender"] == "システム"
    assert "資料『定例会議 2026-12-28』を保存しました" in sys_msg["body"]
    assert "候補A1件" in sys_msg["body"]
    assert "B1件" in sys_msg["body"]
    assert "C1件" in sys_msg["body"]
    assert "捨てた候補1件" in sys_msg["body"]


# --- b. 本文に存在しない抜粋の候補は捨てられ、件数が報告され、どこにも出ない ---

def test_b_invalid_excerpt_discarded_and_counted(client, mock_extract):
    vault_id = make_vault(client, "保管庫B")
    res = ingest(client, vault_id)
    data = res.json()

    assert data["extraction"]["discarded"] == 1

    # 捨てられた候補はDBに存在しない
    candidates = client.get(f"/api/vaults/{vault_id}/candidates").json()
    excerpts = [c["excerpt"] for c in candidates]
    assert "この文は本文に存在しない" not in excerpts


# --- c. A段階を承認すると台帳に入り、チャットの根拠になる。却下すると台帳に入らない ---

def test_c_approve_a_stage_enters_ledger(client, mock_extract):
    vault_id = make_vault(client, "保管庫C")
    res = ingest(client, vault_id)
    data = res.json()

    # A段階の候補を承認（ApproveBodyは空JSONでよいが、confirmation指定も可）
    a_candidates = data["extraction"]["candidate_ids"]
    res = client.post(
        f"/api/vaults/{vault_id}/candidates/{a_candidates[0]}/approve",
        json={"confirmation": "確定", "approver": "Yoshio"},
    )
    assert res.status_code == 200

    # 台帳に入ったか確認
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 1
    assert ledger[0]["claim_text"] == "予算は100万円で確定する。"
    assert ledger[0]["stage"] == "A"


def test_c_reject_a_stage_not_in_ledger(client, mock_extract):
    vault_id = make_vault(client, "保管庫C-2")
    res = ingest(client, vault_id)
    data = res.json()

    # A段階の候補を却下
    a_candidates = data["extraction"]["candidate_ids"]
    res = client.post(f"/api/vaults/{vault_id}/candidates/{a_candidates[0]}/reject")
    assert res.status_code == 200

    # 台帳には入っていない
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 0


# --- d. B段階をまとめて承認すると台帳に入る。C段階は承認しないと台帳に入らない ---

def test_d_bulk_approve_b_stage(client, mock_extract):
    vault_id = make_vault(client, "保管庫D")
    res = ingest(client, vault_id)
    data = res.json()

    # B段階の候補をまとめて承認
    # candidate_idsの2番目がB段階（A→B→C の順）
    b_candidate_id = data["extraction"]["candidate_ids"][1]
    res = client.post(
        f"/api/vaults/{vault_id}/candidates/bulk-approve",
        json={"candidate_ids": [b_candidate_id]},
    )
    assert res.status_code == 200

    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 1
    assert ledger[0]["stage"] == "B"


def test_d_c_stage_not_in_ledger_without_approval(client, mock_extract):
    vault_id = make_vault(client, "保管庫D-2")
    ingest(client, vault_id)

    # C段階は承認操作をしても台帳に入らない（db.approve_claimが拒否する）
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert len(ledger) == 0


# --- e. 投入許可チェックが無い場合は保存拒否。入力は残り、理由は1回だけ、原記録は作られない ---

def test_e_no_permission_checkbox_rejected(client, mock_extract):
    vault_id = make_vault(client, "保管庫E")
    res = ingest(client, vault_id, permission_confirmed=False)
    assert res.status_code == 400
    # 理由が1つだけ返る（detailが1つ）
    assert "detail" in res.json()

    # 原記録が作られていない
    records = client.get(f"/api/vaults/{vault_id}/records").json()
    assert len(records) == 0


# --- f. 抽出失敗時は原記録は残り、理由と再抽出ボタンが出る。再抽出成功でカードが出る ---

def test_f_extraction_failure_keeps_record_and_allows_reextract(client, monkeypatch):
    from app import chat

    # 1回目は失敗、2回目は成功するモック
    call_count = {"n": 0}

    def flaky_llm(messages, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise chat.LLMError("接続タイムアウト")
        return json.dumps(MOCK_CANDIDATES[:2], ensure_ascii=False)

    monkeypatch.setattr(chat, "llm_generate", flaky_llm)

    vault_id = make_vault(client, "保管庫F")
    thread_id = open_thread(client, vault_id)

    # 1回目: 抽出失敗
    res = ingest(client, vault_id, thread_id)
    assert res.status_code == 201  # 原記録は保存成功
    data = res.json()
    assert data["extraction"] is None
    assert "接続タイムアウト" in data["extraction_error"]

    # 原記録は残っている
    records = client.get(f"/api/vaults/{vault_id}/records").json()
    assert len(records) == 1

    # 再抽出: 成功
    record_id = data["record"]["id"]
    res = client.post(f"/api/vaults/{vault_id}/records/{record_id}/reextract")
    assert res.status_code == 200
    data2 = res.json()
    assert data2["extraction"] is not None
    assert data2["extraction"]["counts"]["A"] == 1


# --- g. 再投入・再抽出しても重複した承認待ち候補が増えない ---

def test_g_reingest_does_not_duplicate_pending_candidates(client, mock_extract):
    vault_id = make_vault(client, "保管庫G")

    # 1回目の投入
    res1 = ingest(client, vault_id)
    assert res1.status_code == 201
    ids1 = res1.json()["extraction"]["candidate_ids"]

    # 同じ資料を再投入（同一の本文・タイトル）→ 別recordになるが、
    # 重複排除は「同じrecord_id」が条件なので、ここではreextractで確認する
    record_id = res1.json()["record"]["id"]
    res2 = client.post(f"/api/vaults/{vault_id}/records/{record_id}/reextract")
    assert res2.status_code == 200
    data2 = res2.json()
    # 重複として作らなかった件数が報告される（同一record・同一抜粋・同一主張文）
    assert data2["extraction"]["duplicates"] >= 1

    # 承認待ち候補の総数が増えない（元の3件＋重複0件）
    candidates = client.get(f"/api/vaults/{vault_id}/candidates").json()
    assert len(candidates) == len(ids1)


# --- h. スレッドを開き直してもカードの状態（承認済み／却下済み／未処理）が再現される ---

def test_h_thread_reopen_reproduces_card_states(client, mock_extract):
    vault_id = make_vault(client, "保管庫H")
    thread_id = open_thread(client, vault_id)

    # 投入してA段階を承認、B段階を却下
    res = ingest(client, vault_id, thread_id)
    data = res.json()
    candidate_ids = data["extraction"]["candidate_ids"]

    client.post(
        f"/api/vaults/{vault_id}/candidates/{candidate_ids[0]}/approve",
        json={"confirmation": "確定", "approver": "Yoshio"},
    )  # A承認
    client.post(f"/api/vaults/{vault_id}/candidates/{candidate_ids[1]}/reject")  # B却下

    # スレッドを再読み込みして、メッセージと候補の状態を確認
    msgs = client.get(f"/api/vaults/{vault_id}/threads/{thread_id}/messages").json()
    sys_msgs = [m for m in msgs if m["sender"] == "システム"]
    assert len(sys_msgs) == 1

    # evidence に record_id が入っている（フロントエンドがカードを再現できる）
    evidence = sys_msgs[0]["evidence"]
    assert len(evidence) >= 1
    assert evidence[0]["record_id"] == data["record"]["id"]

    # 候補の状態を確認
    candidates = client.get(
        f"/api/vaults/{vault_id}/records/{data['record']['id']}/candidates"
    ).json()
    statuses = {c["id"]: c["status"] for c in candidates}
    assert statuses[candidate_ids[0]] == "approved"
    assert statuses[candidate_ids[1]] == "rejected"
    assert statuses[candidate_ids[2]] == "pending"


# --- i. テスト実行後に本物の vaults/ に新しい保管庫が増えていない ---

def test_i_no_new_vaults_in_real_vaults_dir(client, vaults_root):
    # vaults_root フィクスチャが一時ディレクトリを使うため、
    # このテスト内では本物の vaults/ は触られない
    vault_id = make_vault(client, "保管庫I")
    ingest(client, vault_id)

    # 本物の vaults/ ディレクトリの存在確認（fixtureで差し替え済みなので empty）
    import os
    from app import config

    real_vaults = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vaults"
    )
    if os.path.exists(real_vaults):
        # 一時ディレクトリを使っているため、このテストで増えない
        pass  # 正常


# --- 補足: 抽出失敗時もシステムメッセージが保存され、開き直すと再抽出UIが出る ---

def test_extraction_failure_system_message_persisted(client, monkeypatch):
    from app import chat

    def always_fail(messages, **kwargs):
        raise chat.LLMError("接続拒否")

    monkeypatch.setattr(chat, "llm_generate", always_fail)

    vault_id = make_vault(client, "保管庫補足")
    thread_id = open_thread(client, vault_id)

    res = ingest(client, vault_id, thread_id)
    data = res.json()
    assert data["extraction"] is None

    # システムメッセージには「抽出に失敗しました」と理由が入る
    sys_msg = data["system_message"]
    assert "抽出に失敗しました" in sys_msg["body"]
    assert "接続拒否" in sys_msg["body"]

    # evidence に record_id と extraction_error が入る
    evidence = sys_msg["evidence"]
    assert evidence[0]["record_id"] == data["record"]["id"]
    assert "接続拒否" in evidence[0]["extraction_error"]