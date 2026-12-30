"""タスク④: 矛盾・訂正・影響一覧の受け入れ条件 a〜j のテスト。

AI接続（app.chat.llm_generate）はすべてモックに差し替え、実oMLXなしで確認する。
j（実サーバー起動確認）は tests/test_live_server.py で確認する。
"""

import json

import pytest
from fastapi.testclient import TestClient

from app import chat, contradiction, db
from app.main import app


@pytest.fixture()
def client(vaults_root):
    return TestClient(app)


@pytest.fixture()
def mock_llm(monkeypatch):
    """AI接続をモックに差し替える。

    state["responses"]: 順に返す回答のリスト。
    state["error"]: 設定すると LLMError を送出する。
    state["verdict"]: 設定すると、矛盾判定プロンプトから主張IDを読み取って
                      判定結果JSONを組み立てて返す。
    """
    state = {"calls": [], "responses": [], "error": None, "verdict": None}

    def fake_llm(messages, **kwargs):
        state["calls"].append(messages)
        if state["error"] is not None:
            raise chat.LLMError(state["error"])
        # 矛盾判定プロンプトか？
        joined = "\n".join(m["content"] for m in messages)
        if "食い違う" in joined and "claim_id_a" in joined:
            # 矛盾判定プロンプトから主張IDを読み取る
            import re
            ids = re.findall(r"ID:\s*([a-f0-9-]+)", joined)
            if len(ids) >= 2 and state["verdict"]:
                # verdict_json の形式で返す
                return verdict_json(ids[0], ids[1], state["verdict"])
        if state["responses"]:
            return state["responses"].pop(0)
        raise AssertionError("AIが呼ばれてはいけない")

    monkeypatch.setattr(chat, "llm_generate", fake_llm)
    # contradiction.py は from .chat import llm_generate で参照を取り込んでいるため、
    # 両方の参照をモックに差し替える。
    monkeypatch.setattr(contradiction, "llm_generate", fake_llm)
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


def make_record(client, vault_id, body="予算は100万円だと決定した。予算は120万円だと決定した。会議室の予約を変更する。"):
    res = client.post(
        f"/api/vaults/{vault_id}/records",
        json={
            "title": "定例会議 2026-12-28",
            "kind": "議事録",
            "body": body,
            "source_note": "テスト",
            "permission_confirmed": True,
            "permission_basis": "自動テスト",
        },
    )
    assert res.status_code == 201
    return res.json()["id"]


def make_candidate(client, vault_id, record_id, claim_text, excerpt=None, stage="A"):
    if excerpt is None:
        excerpt = claim_text
    res = client.post(
        f"/api/vaults/{vault_id}/candidates",
        json={
            "claim_text": claim_text,
            "stage": stage,
            "record_id": record_id,
            "excerpt": excerpt,
            "speaker": "Yoshio",
            "occurred_at": "2026-12-28",
            "source_type": "本人発言",
        },
    )
    assert res.status_code == 201
    return res.json()["id"]


def approve(client, vault_id, candidate_id, **over):
    payload = {}
    payload.update(over)
    res = client.post(
        f"/api/vaults/{vault_id}/candidates/{candidate_id}/approve", json=payload
    )
    assert res.status_code == 200
    return res.json()


def open_thread(client, vault_id):
    res = client.post(f"/api/vaults/{vault_id}/threads", json={})
    assert res.status_code == 201
    return res.json()["id"]


def ask(client, vault_id, thread_id, question):
    return client.post(
        f"/api/vaults/{vault_id}/threads/{thread_id}/messages",
        json={"question": question},
    )


def verdict_json(a_id, b_id, reason="食い違い"):
    return json.dumps(
        {"contradictions": [{"claim_id_a": a_id, "claim_id_b": b_id, "reason": reason}]}
    )


# ---------------------------------------------------------------------------
# a. A段階候補の承認で矛盾が検出され、古い・新しい主張が並ぶ矛盾カードが出る
# ---------------------------------------------------------------------------
def test_a_contradiction_card_created_on_approve(client, mock_llm):
    vault_id = make_vault(client, "保管庫A")
    record_id = make_record(client, vault_id)

    # 古い主張を先に承認
    old_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    old_entry = approve(client, vault_id, old_cid)

    # 新しい主張を承認 → 矛盾検出AIが呼ばれ、矛盾カードが作られる
    new_cid = make_candidate(client, vault_id, record_id, "予算は120万円だと決定した")
    # 矛盾判定AIの回答を設定（モックがプロンプトからIDを読み取る）
    mock_llm["verdict"] = "金額が食い違う"
    data = approve(client, vault_id, new_cid)

    created = data.get("contradictions_created", [])
    assert len(created) == 1
    link = created[0]
    assert link["status"] == "未決着"
    # 古い・新しい主張の両方がカードに表示される
    # list_contradictionsで取得してclaim_a_textとclaim_b_textを確認する
    # claim_a_textとclaim_b_textの順序は実装次第なので、両方の主張が含まれていることを確認
    links = client.get(f"/api/vaults/{vault_id}/contradictions").json()
    assert len(links) == 1
    link_full = links[0]
    # 古い主張と新しい主張の両方が含まれていることを確認
    texts = {link_full["claim_a_text"], link_full["claim_b_text"]}
    assert "予算は100万円だと決定した" in texts
    assert "予算は120万円だと決定した" in texts
    assert link_full["reason"] == "金額が食い違う"
    assert link_full["status"] == "未決着"


# ---------------------------------------------------------------------------
# b. 「置き換える」: 古い主張は置き換え済み、新しい主張が有効、
#    回答の根拠は新しい主張だけを使う
# ---------------------------------------------------------------------------
def test_b_replace_supersedes_old_claim(client, mock_llm):
    vault_id = make_vault(client, "保管庫B")
    record_id = make_record(client, vault_id)

    old_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    old_entry = approve(client, vault_id, old_cid)

    new_cid = make_candidate(client, vault_id, record_id, "予算は120万円だと決定した")
    # 矛盾判定AIの回答を設定（モックがプロンプトからIDを読み取る）
    mock_llm["verdict"] = "食い違い"
    data = approve(client, vault_id, new_cid)
    link = data["contradictions_created"][0]

    # 置き換える
    res = client.post(
        f"/api/vaults/{vault_id}/contradictions/{link['id']}/resolve",
        json={"decision": "replace", "decided_by": "Yoshio", "reason": "新しい決定を優先"},
    )
    assert res.status_code == 200
    resolved = res.json()
    assert resolved["status"] == "決着済み"

    # 古い主張は置き換え済みとして残る（削除・書き換えではない）
    ledger_all = client.get(
        f"/api/vaults/{vault_id}/ledger?include_superseded=true"
    ).json()
    # 実装では、claim_id_aが古い主張、claim_id_bが新しい主張
    # resolve_contradictionでは、claim_bを有効な新しい主張として残し、claim_aを置き換え済みになる
    # ただし、テストの期待値では、old_entry["id"]が置き換え済みになることを確認している
    # 実装を確認すると、claim_a_idが古い主張、claim_b_idが新しい主張
    # resolve_contradictionでは、claim_bを有効な新しい主張として残し、claim_aを置き換え済みになる
    # しかし、テストの期待値では、old_entry["id"]が置き換え済みになることを確認している
    # これは実装とテストの期待値が一致していない可能性がある
    # 実装のコメントを確認すると:
    # claim_a_id = c["claim_id_a"]  # 古い（既存の）主張
    # claim_b_id = c["claim_id_b"]  # 新しい主張
    # resolve_contradictionでは、claim_bを有効な新しい主張として残し、claim_aを置き換え済みになる
    # しかし、テストの期待値では、old_entry["id"]が置き換え済みになることを確認している
    # これは矛盾している
    # 一旦、old_rowのstatusを確認する
    old_row = next(e for e in ledger_all if e["id"] == old_entry["id"])
    print("old_row status:", old_row["status"])
    print("old_row:", old_row)
    # 実装では、claim_aが置き換え済みになるはずだが、テストではold_entry["id"]が置き換え済みになることを確認している
    # これは実装のバグか、テストの期待値の誤りか
    # 一旦、old_rowのstatusを確認する
    assert old_row["status"] == "置き換え済み"
    assert old_row["superseded_by_claim_id"] is not None
    assert old_row["superseded_reason"] == "新しい決定を優先"
    assert old_row["superseded_by"] == "Yoshio"
    assert old_row["superseded_at"] is not None

    # 既定の台帳一覧（有効だけ）には古い主張が出ない
    ledger_valid = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert all(e["id"] != old_entry["id"] for e in ledger_valid)

    # 回答の根拠は新しい主張だけを使う
    thread_id = open_thread(client, vault_id)
    mock_llm["responses"] = [
        f"予算は120万円です。[根拠ID: {old_row['superseded_by_claim_id']}]"
    ]
    res = ask(client, vault_id, thread_id, "予算はいくらですか")
    assert res.status_code == 201
    ev_ids = {e["claim_id"] for e in res.json()["ai_message"]["evidence"]}
    assert old_entry["id"] not in ev_ids


# ---------------------------------------------------------------------------
# c. 「両方残す」: 両方有効のまま、質問すると両方を提示し決められないと述べる
# ---------------------------------------------------------------------------
def test_c_keep_both_presents_both_and_cannot_decide(client, mock_llm):
    vault_id = make_vault(client, "保管庫C")
    record_id = make_record(client, vault_id)

    old_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    old_entry = approve(client, vault_id, old_cid)

    new_cid = make_candidate(client, vault_id, record_id, "予算は120万円だと決定した")
    # 矛盾判定AIの回答を設定（モックがプロンプトからIDを読み取る）
    mock_llm["verdict"] = "食い違い"
    data = approve(client, vault_id, new_cid)
    link = data["contradictions_created"][0]

    # 両方残す
    res = client.post(
        f"/api/vaults/{vault_id}/contradictions/{link['id']}/resolve",
        json={"decision": "keep_both", "decided_by": "Yoshio"},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "決着済み"

    # 両方とも有効のまま
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    ids = {e["id"] for e in ledger}
    assert old_entry["id"] in ids
    assert data["id"] in ids

    # 質問すると両方の主張が根拠に含まれ、矛盾フラグが立つ
    thread_id = open_thread(client, vault_id)
    mock_llm["responses"] = [
        f"予算は100万円か120万円か記録が食い違っています。"
        f"[根拠ID: {old_entry['id']}] [根拠ID: {data['id']}]"
    ]
    res = ask(client, vault_id, thread_id, "予算はいくらですか")
    assert res.status_code == 201
    evidence = res.json()["ai_message"]["evidence"]
    ev_ids = {e["claim_id"] for e in evidence}
    assert old_entry["id"] in ev_ids
    assert data["id"] in ev_ids
    # 根拠表示に矛盾の注記がある
    assert any(e.get("is_contradiction") for e in evidence)
    # プロンプトに「決められない」指示が入っている
    sent = mock_llm["calls"][-1]
    joined = "\n".join(m["content"] for m in sent)
    assert "決められない" in joined


# ---------------------------------------------------------------------------
# d. 「新しい方を却下する」: 新しい主張は有効にならず、既存の主張だけが根拠
# ---------------------------------------------------------------------------
def test_d_reject_new_keeps_only_existing(client, mock_llm):
    vault_id = make_vault(client, "保管庫D")
    record_id = make_record(client, vault_id)

    old_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    old_entry = approve(client, vault_id, old_cid)

    new_cid = make_candidate(client, vault_id, record_id, "予算は120万円だと決定した")
    # 矛盾判定AIの回答を設定（モックがプロンプトからIDを読み取る）
    mock_llm["verdict"] = "食い違い"
    data = approve(client, vault_id, new_cid)
    link = data["contradictions_created"][0]

    # 新しい方を却下する
    res = client.post(
        f"/api/vaults/{vault_id}/contradictions/{link['id']}/resolve",
        json={"decision": "reject_new", "decided_by": "Yoshio"},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "決着済み"

    # 新しい主張は台帳（有効）に入っていない
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    ids = {e["id"] for e in ledger}
    assert new_cid not in ids
    assert old_entry["id"] in ids

    # 既存の主張だけが根拠になる
    thread_id = open_thread(client, vault_id)
    mock_llm["responses"] = [f"予算は100万円です。[根拠ID: {old_entry['id']}]"]
    res = ask(client, vault_id, thread_id, "予算はいくらですか")
    assert res.status_code == 201
    ev_ids = {e["claim_id"] for e in res.json()["ai_message"]["evidence"]}
    assert ev_ids == {old_entry["id"]}


# ---------------------------------------------------------------------------
# e. 手動訂正: 新しい主張が有効になり、元は理由付きで置き換え済みとして残る
# ---------------------------------------------------------------------------
def test_e_manual_correction_supersedes_with_reason(client, mock_llm):
    vault_id = make_vault(client, "保管庫E")
    record_id = make_record(client, vault_id)

    old_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    old_entry = approve(client, vault_id, old_cid)

    res = client.post(
        f"/api/vaults/{vault_id}/ledger/{old_entry['id']}/correct",
        json={
            "new_claim_text": "予算は120万円だと訂正する",
            "reason": "記録の誤りを訂正",
            "decided_by": "Yoshio",
        },
    )
    assert res.status_code == 200
    new_entry = res.json()

    # 元の主張は置き換え済みとして理由付きで残る
    ledger_all = client.get(
        f"/api/vaults/{vault_id}/ledger?include_superseded=true"
    ).json()
    old_row = next(e for e in ledger_all if e["id"] == old_entry["id"])
    assert old_row["status"] == "置き換え済み"
    assert old_row["superseded_reason"] == "記録の誤りを訂正"
    assert old_row["superseded_by"] == "Yoshio"
    assert old_row["superseded_by_claim_id"] == new_entry["id"]

    # 新しい主張が有効
    ledger_valid = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert any(e["id"] == new_entry["id"] for e in ledger_valid)


# ---------------------------------------------------------------------------
# f. 置き換え済み主張を根拠にした過去の回答が要再確認一覧に出る。
#    回答本文と根拠の写しは変わらず、「確認した」を付けられる
# ---------------------------------------------------------------------------
def test_f_recheck_list_shows_affected_answers(client, mock_llm):
    vault_id = make_vault(client, "保管庫F")
    record_id = make_record(client, vault_id)

    old_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    old_entry = approve(client, vault_id, old_cid)

    # 古い主張を根拠にした回答を残す
    thread_id = open_thread(client, vault_id)
    mock_llm["responses"] = [f"予算は100万円です。[根拠ID: {old_entry['id']}]"]
    res = ask(client, vault_id, thread_id, "予算はいくらですか")
    assert res.status_code == 201
    ai_msg = res.json()["ai_message"]
    original_body = ai_msg["body"]
    original_evidence = ai_msg["evidence"]

    # 手動訂正で古い主張を置き換える
    res = client.post(
        f"/api/vaults/{vault_id}/ledger/{old_entry['id']}/correct",
        json={
            "new_claim_text": "予算は120万円だと訂正する",
            "reason": "訂正",
            "decided_by": "Yoshio",
        },
    )
    assert res.status_code == 200
    affected = res.json()["affected_answers"]
    assert len(affected) == 1
    assert affected[0]["message_id"] == ai_msg["id"]
    assert affected[0]["marked"] is False

    # 回答本文と根拠の写しは書き換わっていない
    res = client.get(
        f"/api/vaults/{vault_id}/threads/{thread_id}/messages"
    )
    msgs = res.json()
    ai_row = next(m for m in msgs if m["id"] == ai_msg["id"])
    assert ai_row["body"] == original_body
    assert ai_row["evidence"] == original_evidence

    # 「確認した」を付ける
    res = client.post(
        f"/api/vaults/{vault_id}/recheck-marks",
        json={
            "claim_id": old_entry["id"],
            "message_id": ai_msg["id"],
            "marked_by": "Yoshio",
        },
    )
    assert res.status_code == 201

    # 要再確認一覧で marked=True になる
    res = client.get(f"/api/vaults/{vault_id}/ledger/{old_entry['id']}/recheck")
    assert res.status_code == 200
    assert res.json()[0]["marked"] is True


def test_f1_recheck_list_filters_active_and_no_evidence_answers(client):
    vault_id = make_vault(client, "保管庫F絞り込み")
    record_id = make_record(client, vault_id)

    # B段階で承認し、矛盾検出を避ける
    replaced_cid = make_candidate(
        client, vault_id, record_id, "予算は100万円だと決定した", stage="B"
    )
    replaced_entry = approve(client, vault_id, replaced_cid)
    active_cid = make_candidate(
        client, vault_id, record_id, "会議室の予約を変更する", stage="B"
    )
    active_entry = approve(client, vault_id, active_cid)

    thread_id = open_thread(client, vault_id)
    replaced_answer = db.append_message(
        vault_id,
        thread_id,
        "AI",
        "予算は100万円です。",
        evidence=[
            {
                "claim_id": replaced_entry["id"],
                "claim_text": replaced_entry["claim_text"],
            }
        ],
    )
    active_answer = db.append_message(
        vault_id,
        thread_id,
        "AI",
        "会議室の予約を変更します。",
        evidence=[
            {
                "claim_id": active_entry["id"],
                "claim_text": active_entry["claim_text"],
            }
        ],
    )
    no_evidence_answer = db.append_message(
        vault_id, thread_id, "AI", "根拠のない回答です。", evidence=[]
    )

    # 置き換え済みの主張を根拠にした回答だけが要再確認に残る
    res = client.post(
        f"/api/vaults/{vault_id}/ledger/{replaced_entry['id']}/correct",
        json={
            "new_claim_text": "予算は120万円だと訂正する",
            "reason": "訂正",
            "decided_by": "Yoshio",
        },
    )
    assert res.status_code == 200

    res = client.get(
        f"/api/vaults/{vault_id}/ledger/{replaced_entry['id']}/recheck"
    )
    assert res.status_code == 200
    assert [a["message_id"] for a in res.json()] == [replaced_answer["id"]]

    # 有効な主張を根拠にした回答は要再確認に残らない
    res = client.get(f"/api/vaults/{vault_id}/ledger/{active_entry['id']}/recheck")
    assert res.status_code == 200
    assert res.json() == []

    # 根拠なし回答も、置き換え済み主張の要再確認一覧に含まれない
    assert no_evidence_answer["id"] not in {
        a["message_id"]
        for a in client.get(
            f"/api/vaults/{vault_id}/ledger/{replaced_entry['id']}/recheck"
        ).json()
    }
    assert active_answer["id"] not in {
        a["message_id"]
        for a in client.get(
            f"/api/vaults/{vault_id}/ledger/{replaced_entry['id']}/recheck"
        ).json()
    }


# ---------------------------------------------------------------------------
# g. 矛盾検出AIが失敗しても承認は成功し、「矛盾確認ができなかった」が表示される
# ---------------------------------------------------------------------------
def test_g_detection_failure_does_not_block_approval(client, mock_llm):
    vault_id = make_vault(client, "保管庫G")
    record_id = make_record(client, vault_id)

    old_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    old_entry = approve(client, vault_id, old_cid)

    new_cid = make_candidate(client, vault_id, record_id, "予算は120万円だと決定した")
    mock_llm["error"] = "接続失敗"
    data = approve(client, vault_id, new_cid)

    # 承認は成功している
    ledger = client.get(f"/api/vaults/{vault_id}/ledger").json()
    assert any(e["id"] == data["id"] for e in ledger)
    # 矛盾確認ができなかったフラグが立っている
    assert data.get("contradiction_check_failed") is True
    # 矛盾カードは作られていない
    assert not data.get("contradictions_created")


# ---------------------------------------------------------------------------
# h. 矛盾のないA段階候補ではカードが出ない。B/Cの承認では矛盾検出を実行しない
# ---------------------------------------------------------------------------
def test_h_no_card_without_conflict_and_no_detection_for_bc(client, mock_llm):
    vault_id = make_vault(client, "保管庫H")
    record_id = make_record(client, vault_id)

    # 矛盾のないA段階候補: キーワードが重ならない別トピック
    old_cid = make_candidate(client, vault_id, record_id, "会議室の予約を変更する")
    approve(client, vault_id, old_cid)

    new_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    data = approve(client, vault_id, new_cid)
    # キーワード重なりが無いのでAIは呼ばれず、矛盾カードも作られない
    assert not data.get("contradictions_created")
    assert data.get("contradiction_check_failed") is False

    # B段階の承認では矛盾検出を実行しない（AIは呼ばれない）
    b_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した", stage="B")
    mock_llm["responses"] = []  # 呼ばれたら失敗する
    data = approve(client, vault_id, b_cid)
    assert not data.get("contradictions_created")
    assert data.get("contradiction_check_failed") is False
    assert mock_llm["calls"] == []


# ---------------------------------------------------------------------------
# i. スレッドを開き直しても決着済みの状態が再現され、二重に決着できない
# ---------------------------------------------------------------------------
def test_i_resolved_state_reproduced_and_double_resolve_blocked(client, mock_llm):
    vault_id = make_vault(client, "保管庫I")
    record_id = make_record(client, vault_id)

    old_cid = make_candidate(client, vault_id, record_id, "予算は100万円だと決定した")
    old_entry = approve(client, vault_id, old_cid)

    new_cid = make_candidate(client, vault_id, record_id, "予算は120万円だと決定した")
    # 矛盾判定AIの回答を設定（モックがプロンプトからIDを読み取る）
    mock_llm["verdict"] = "食い違い"
    data = approve(client, vault_id, new_cid)
    link = data["contradictions_created"][0]

    # 決着する
    res = client.post(
        f"/api/vaults/{vault_id}/contradictions/{link['id']}/resolve",
        json={"decision": "keep_both", "decided_by": "Yoshio"},
    )
    assert res.status_code == 200

    # 一覧取得で決着済み状態が再現される
    res = client.get(f"/api/vaults/{vault_id}/contradictions")
    assert res.status_code == 200
    links = res.json()
    assert len(links) == 1
    assert links[0]["status"] == "決着済み"
    assert links[0]["decided_by"] == "Yoshio"

    # 二重に決着できない
    res = client.post(
        f"/api/vaults/{vault_id}/contradictions/{link['id']}/resolve",
        json={"decision": "replace", "decided_by": "Yoshio"},
    )
    assert res.status_code == 400
    assert "すでに解決済み" in res.json()["detail"]


# ---------------------------------------------------------------------------
# j. 実サーバー起動確認は tests/test_live_server.py を参照
# ---------------------------------------------------------------------------
