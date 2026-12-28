"""タスク③: チャット画面と根拠表示の受け入れ条件 a〜g のテスト。

AI接続（app.chat.llm_generate）はすべてモックに差し替え、実oMLXなしで確認する。
h（実サーバー起動確認）は tests/test_live_server.py で確認する。
"""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import chat, db
from app.main import app


@pytest.fixture()
def client(vaults_root):
    return TestClient(app)


@pytest.fixture()
def mock_llm(monkeypatch):
    """AI接続をモックに差し替える。呼ばれたら失敗（デフォルトは呼ばれてはいけない）。"""
    state = {"calls": [], "responses": [], "error": None}

    def fake_llm(messages, **kwargs):
        state["calls"].append(messages)
        if state["error"] is not None:
            raise chat.LLMError(state["error"])
        if state["responses"]:
            return state["responses"].pop(0)
        raise AssertionError("AIが呼ばれてはいけない（根拠0件の質問など）")

    monkeypatch.setattr(chat, "llm_generate", fake_llm)
    return state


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


def make_record(client, vault_id, title="定例会議 2026-12-28", body="予算は100万円だと決定した。"):
    res = client.post(
        f"/api/vaults/{vault_id}/records",
        json={
            "title": title,
            "kind": "議事録",
            "body": body,
            "source_note": "テスト",
            "permission_confirmed": True,
            "permission_basis": "自動テスト",
        },
    )
    assert res.status_code == 201
    return res.json()["id"]


def make_approved_claim(client, vault_id, record_id, claim_text="予算は100万円だと決定した", excerpt=None):
    if excerpt is None:
        excerpt = "予算は100万円だと決定した。"
    res = client.post(
        f"/api/vaults/{vault_id}/candidates",
        json={
            "claim_text": claim_text,
            "stage": "A",
            "record_id": record_id,
            "excerpt": excerpt,
            "speaker": "Yoshio",
            "occurred_at": "2026-12-28",
            "source_type": "本人発言",
        },
    )
    assert res.status_code == 201
    cid = res.json()["id"]
    res = client.post(f"/api/vaults/{vault_id}/candidates/{cid}/approve", json={})
    assert res.status_code == 200
    return res.json()  # 台帳の項目


def open_thread(client, vault_id):
    res = client.post(f"/api/vaults/{vault_id}/threads", json={})
    assert res.status_code == 201
    return res.json()["id"]


def ask(client, vault_id, thread_id, question):
    return client.post(
        f"/api/vaults/{vault_id}/threads/{thread_id}/messages",
        json={"question": question},
    )


# ---------------------------------------------------------------------------
# a. 承認済み主張がある状態で関係する質問 → 回答＋根拠表示
# ---------------------------------------------------------------------------
def test_a_approved_claim_is_used_as_evidence(client, mock_llm):
    vault_id = make_vault(client, "保管庫A")
    record_id = make_record(client, vault_id)
    entry = make_approved_claim(client, vault_id, record_id)
    thread_id = open_thread(client, vault_id)

    ledger_id = entry["id"]
    mock_llm["responses"] = [f"予算は100万円です。[根拠ID: {ledger_id}]"]

    res = ask(client, vault_id, thread_id, "予算はいくらですか")
    assert res.status_code == 201
    data = res.json()
    ai_msg = data["ai_message"]
    assert ai_msg["body"] == "予算は100万円です。"
    # 根拠表示の写し: 主張文・抜粋・確認状態・原記録タイトル
    assert len(ai_msg["evidence"]) == 1
    ev = ai_msg["evidence"][0]
    assert ev["claim_id"] == ledger_id
    assert ev["claim_text"] == "予算は100万円だと決定した"
    assert ev["excerpt"] == "予算は100万円だと決定した。"
    assert ev["confirmation"] == "確定"
    assert ev["record_title"] == "定例会議 2026-12-28"
    # AIには選んだ主張だけが渡っている（原記録全文は渡さない）
    sent = mock_llm["calls"][0]
    joined = "\n".join(m["content"] for m in sent)
    assert "予算は100万円だと決定した" in joined
    # AIは台帳に書き込めない（読むだけ）。メッセージはchat/completionsのみ。
    assert len(mock_llm["calls"]) == 1


# ---------------------------------------------------------------------------
# b. 台帳に無い事項 → 「記録からは決められない」・根拠なし・AIは呼ばれない
# ---------------------------------------------------------------------------
def test_b_no_evidence_does_not_call_llm(client, mock_llm):
    vault_id = make_vault(client, "保管庫B")
    make_record(client, vault_id)
    thread_id = open_thread(client, vault_id)

    res = ask(client, vault_id, thread_id, "月曜の営業開始は何時ですか")
    assert res.status_code == 201
    data = res.json()
    assert data["ai_message"]["body"] == "記録からは決められない"
    assert data["ai_message"]["evidence"] == []
    assert data["status"] == "no_evidence"
    # AIは呼ばれていない
    assert mock_llm["calls"] == []


# ---------------------------------------------------------------------------
# c. 承認待ち候補・却下・C除外の主張しか無い → 根拠0件
# ---------------------------------------------------------------------------
def test_c_pending_rejected_excluded_not_used(client, mock_llm):
    vault_id = make_vault(client, "保管庫C")
    record_id = make_record(client, vault_id, body="会議は金曜日に変更になった。")

    def make_candidate(claim_text):
        res = client.post(
            f"/api/vaults/{vault_id}/candidates",
            json={
                "claim_text": claim_text,
                "stage": "A",
                "record_id": record_id,
                "excerpt": "会議は金曜日に変更になった。",
                "speaker": "Yoshio",
                "occurred_at": "2026-12-28",
                "source_type": "本人発言",
            },
        )
        assert res.status_code == 201
        return res.json()["id"]

    pending_id = make_candidate("会議は金曜日に変更された（承認待ち）")
    rejected_id = make_candidate("会議は金曜日に変更された（却下）")
    excluded_id = make_candidate("会議は金曜日に変更された（C除外）")

    assert client.post(
        f"/api/vaults/{vault_id}/candidates/{rejected_id}/reject", json={}
    ).status_code == 200
    assert client.post(
        f"/api/vaults/{vault_id}/candidates/{excluded_id}/exclude", json={}
    ).status_code == 200

    thread_id = open_thread(client, vault_id)
    res = ask(client, vault_id, thread_id, "会議は曜日が変更されましたか")
    assert res.status_code == 201
    data = res.json()
    assert data["ai_message"]["body"] == "記録からは決められない"
    assert data["ai_message"]["evidence"] == []
    assert mock_llm["calls"] == []
    # 承認待ち候補は台帳に残っていない
    assert db.get_ledger_entry(vault_id, pending_id) is None


# ---------------------------------------------------------------------------
# d. 別保管庫にだけある事項 → 根拠0件
# ---------------------------------------------------------------------------
def test_d_other_vault_claim_not_used(client, mock_llm):
    vault_a = make_vault(client, "保管庫A")
    vault_b = make_vault(client, "保管庫B")
    record_b = make_record(client, vault_b, body="経費精算は月末締めのようだ。")
    make_approved_claim(client, vault_b, record_b, "経費精算は月末締めのようだ", excerpt="経費精算は月末締めのようだ。")

    thread_id = open_thread(client, vault_a)
    res = ask(client, vault_a, thread_id, "経費精算の締日はいつですか")
    assert res.status_code == 201
    data = res.json()
    assert data["ai_message"]["body"] == "記録からは決められない"
    assert data["ai_message"]["evidence"] == []
    assert mock_llm["calls"] == []


# ---------------------------------------------------------------------------
# e. 範囲外の主張ID → 再生成 → それでも駄目なら定型文
# ---------------------------------------------------------------------------
def test_e_out_of_scope_ids_regenerate_then_fallback(client, mock_llm):
    vault_id = make_vault(client, "保管庫E")
    record_id = make_record(client, vault_id)
    entry = make_approved_claim(client, vault_id, record_id)
    ledger_id = entry["id"]
    thread_id = open_thread(client, vault_id)

    # 3回とも範囲外のID（初期1回＋再生成2回）→ 定型文に落ちる
    mock_llm["responses"] = [
        "予算は100万円です。[根拠ID: fake-id-001]",
        "予算は100万円です。[根拠ID: fake-id-001]",
        "予算は100万円です。[根拠ID: fake-id-001]",
    ]
    res = ask(client, vault_id, thread_id, "予算はいくらですか")
    assert res.status_code == 201
    data = res.json()
    assert data["status"] == "fallback"
    # 定型文は選んだ主張をそのまま並べたもの（範囲外のIDは出ない）
    assert "fake-id-001" not in data["ai_message"]["body"]
    assert ledger_id in data["ai_message"]["body"]
    assert "予算は100万円だと決定した" in data["ai_message"]["body"]
    # 初期1回＋再生成2回の計3回呼ばれている
    assert len(mock_llm["calls"]) == 3
    # 範囲外のIDは根拠表示に出ない（根拠は渡した主張だけ）
    ev_ids = {e["claim_id"] for e in data["ai_message"]["evidence"]}
    assert ev_ids == {ledger_id}


def test_e_regenerate_with_valid_id_succeeds(client, mock_llm):
    vault_id = make_vault(client, "保管庫E2")
    record_id = make_record(client, vault_id)
    entry = make_approved_claim(client, vault_id, record_id)
    ledger_id = entry["id"]
    thread_id = open_thread(client, vault_id)

    # 1回目は範囲外ID → 2回目は正しいID → 受け入れる
    mock_llm["responses"] = [
        "予算は100万円です。[根拠ID: fake-id-001]",
        f"予算は100万円です。[根拠ID: {ledger_id}]",
    ]
    res = ask(client, vault_id, thread_id, "予算はいくらですか")
    assert res.status_code == 201
    data = res.json()
    assert data["status"] == "answered"
    assert data["ai_message"]["body"] == "予算は100万円です。"
    assert len(mock_llm["calls"]) == 2


# ---------------------------------------------------------------------------
# f. スレッドを開き直しても会話と根拠表示が再現される。編集・削除手段が無い
# ---------------------------------------------------------------------------
def test_f_thread_reopens_with_saved_evidence(client, mock_llm):
    vault_id = make_vault(client, "保管庫F")
    record_id = make_record(client, vault_id)
    entry = make_approved_claim(client, vault_id, record_id)
    ledger_id = entry["id"]
    thread_id = open_thread(client, vault_id)

    mock_llm["responses"] = [f"予算は100万円です。[根拠ID: {ledger_id}]"]
    assert ask(client, vault_id, thread_id, "予算はいくらですか").status_code == 201

    # 台帳を書き換えても、過去の回答の根拠表示（写し）は書き換わらない
    conn = db.connect(vault_id)
    conn.execute(
        "UPDATE claims_ledger SET claim_text = '予算は90万円决定的' WHERE id = ?",
        (ledger_id,),
    )
    conn.commit()
    conn.close()

    # スレッドを開き直す（メッセージ一覧を取得）
    res = client.get(f"/api/vaults/{vault_id}/threads/{thread_id}/messages")
    assert res.status_code == 200
    messages = res.json()
    assert len(messages) == 2
    assert messages[0]["sender"] == "Yoshio"
    assert messages[0]["body"] == "予算はいくらですか"
    assert messages[1]["sender"] == "AI"
    assert messages[1]["body"] == "予算は100万円です。"
    # 保存された時点の写しがそのまま再現される（台帳変更後も古い表示のまま）
    ev = messages[1]["evidence"][0]
    assert ev["claim_text"] == "予算は100万円だと決定した"

    # メッセージの編集・削除の手段がAPIに無い（404）
    msg_id = messages[1]["id"]
    assert client.patch(
        f"/api/vaults/{vault_id}/messages/{msg_id}", json={"body": "x"}
    ).status_code == 404
    assert client.delete(
        f"/api/vaults/{vault_id}/messages/{msg_id}"
    ).status_code == 404
    assert client.put(
        f"/api/vaults/{vault_id}/messages/{msg_id}", json={"body": "x"}
    ).status_code == 404


def test_f_messages_are_append_only_at_db_level(vaults_root):
    vault_id = make_vault_client = None  # 使わない
    client = TestClient(app)
    vault_id = make_vault(client, "保管庫F2")
    thread_id = open_thread(client, vault_id)
    msg = db.append_message(vault_id, thread_id, "Yoshio", "質問")

    conn = sqlite3.connect(db.db_path(vault_id))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE messages SET body = 'x' WHERE id = ?", (msg["id"],))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM messages WHERE id = ?", (msg["id"],))
    conn.close()


# ---------------------------------------------------------------------------
# g. AI接続が失敗した場合、質問が消えず理由が表示される
# ---------------------------------------------------------------------------
def test_g_llm_failure_returns_reason(client, mock_llm):
    vault_id = make_vault(client, "保管庫G")
    record_id = make_record(client, vault_id)
    entry = make_approved_claim(client, vault_id, record_id)
    ledger_id = entry["id"]
    thread_id = open_thread(client, vault_id)

    mock_llm["error"] = "接続失敗: connection refused"
    res = ask(client, vault_id, thread_id, "予算はいくらですか")
    assert res.status_code == 502
    assert "接続失敗" in res.json()["detail"]
    # 質問は保存されていない（画面で入力が消えない＝サーバー側に残さない）
    messages = client.get(
        f"/api/vaults/{vault_id}/threads/{thread_id}/messages"
    ).json()
    assert messages == []


# ---------------------------------------------------------------------------
# チャット画面がHTTP 200で返る（受け入れ条件hの一部）
# ---------------------------------------------------------------------------
def test_chat_page_returns_200(client):
    vault_id = make_vault(client, "保管庫H")
    res = client.get(f"/vaults/{vault_id}/chat")
    assert res.status_code == 200


# ---------------------------------------------------------------------------
# 根拠の検索は決定的（埋め込みを使わない）
# ---------------------------------------------------------------------------
def test_search_is_deterministic_keyword_based(vaults_root):
    client = TestClient(app)
    vault_id = make_vault(client, "保管庫I")
    record_id = make_record(client, vault_id, body="予算は100万円だと決定した。会議は金曜日。")
    make_approved_claim(client, vault_id, record_id, "予算は100万円だと決定した")

    ev = chat.search_evidence(vault_id, "予算はいくらですか")
    assert len(ev) == 1
    assert ev[0]["claim_text"] == "予算は100万円だと決定した"

    ev = chat.search_evidence(vault_id, "関係のない無関係な質問")
    assert ev == []