"""FastAPIアプリ。

APIは更新・削除の手段を提供しない（不変条件1）。
画面は static/ の素のHTML/CSS/JSを返す。
"""

import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import chat, config, db

app = FastAPI(title="責任を持つAI MVP — 保管庫と原記録保存")

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class VaultCreate(BaseModel):
    name: str
    retention_policy: str
    permission_note: str


class RecordCreate(BaseModel):
    title: str
    kind: str
    body: str
    source_note: str = ""
    permission_confirmed: bool
    permission_basis: str = ""


class CandidateCreate(BaseModel):
    claim_text: str
    stage: str
    record_id: str
    excerpt: str
    speaker: str = ""
    occurred_at: str = ""
    source_type: str


class CandidateUpdate(BaseModel):
    claim_text: str | None = None
    stage: str | None = None


class ApproveBody(BaseModel):
    # 承認前に文面・段階・確認状態を変えられる。承認者・承認日時は必ず記録する。
    claim_text: str | None = None
    stage: str | None = None
    confirmation: str = "確定"
    approver: str = db.DEFAULT_APPROVER


class RejectBody(BaseModel):
    pass


class ExcludeBody(BaseModel):
    pass


class RestoreBody(BaseModel):
    stage: str


class BulkApproveBody(BaseModel):
    # B段階のまとめて承認。チェックした候補だけ承認する。
    candidate_ids: list[str]
    confirmation: str = "確定"
    approver: str = db.DEFAULT_APPROVER


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/vaults/{vault_id}/page", include_in_schema=False)
def vault_page(vault_id: str, record_id: str = ""):
    return FileResponse(os.path.join(STATIC_DIR, "vault.html"))


@app.get("/api/vaults")
def api_list_vaults():
    return db.list_vaults()


@app.post("/api/vaults", status_code=201)
def api_create_vault(body: VaultCreate):
    return db.create_vault(body.name, body.retention_policy, body.permission_note)


@app.get("/api/vaults/{vault_id}")
def api_get_vault(vault_id: str):
    v = db.get_vault(vault_id)
    if v is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return v


@app.get("/api/vaults/{vault_id}/records")
def api_list_records(vault_id: str):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return db.list_records(vault_id)


@app.post("/api/vaults/{vault_id}/records", status_code=201)
def api_create_record(vault_id: str, body: RecordCreate):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    try:
        return db.create_record(
            vault_id,
            body.title,
            body.kind,
            body.body,
            body.source_note,
            body.permission_confirmed,
            body.permission_basis,
        )
    except PermissionError as e:
        # 不変条件4: 投入許可 unchecked は拒否し、理由を返す
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/vaults/{vault_id}/records/{record_id}")
def api_get_record(vault_id: str, record_id: str):
    r = db.get_record(vault_id, record_id)
    if r is None:
        raise HTTPException(status_code=404, detail="原記録が見つかりません")
    return r


# ---------------------------------------------------------------------------
# タスク②-a: 主張候補と主張台帳
# ---------------------------------------------------------------------------


@app.get("/api/vaults/{vault_id}/candidates")
def api_list_candidates(vault_id: str):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return db.list_claim_candidates(vault_id, status="pending")


@app.post("/api/vaults/{vault_id}/candidates", status_code=201)
def api_create_candidate(vault_id: str, body: CandidateCreate):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    try:
        return db.create_claim_candidate(
            vault_id,
            body.claim_text,
            body.stage,
            body.record_id,
            body.excerpt,
            body.speaker,
            body.occurred_at,
            body.source_type,
        )
    except ValueError as e:
        # 抜粋が本文に無ければ登録拒否。理由を返す（入力は画面側で保持する）
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/vaults/{vault_id}/candidates/{candidate_id}")
def api_get_candidate(vault_id: str, candidate_id: str):
    c = db.get_claim_candidate(vault_id, candidate_id)
    if c is None:
        raise HTTPException(status_code=404, detail="候補が見つかりません")
    return c


def _require_candidate(vault_id: str, candidate_id: str):
    """候補が存在しなければ404（他保管庫の候補は存在しないことになり404になる）。"""
    if db.get_claim_candidate(vault_id, candidate_id) is None:
        raise HTTPException(status_code=404, detail="候補が見つかりません")


@app.patch("/api/vaults/{vault_id}/candidates/{candidate_id}")
def api_update_candidate(vault_id: str, candidate_id: str, body: CandidateUpdate):
    _require_candidate(vault_id, candidate_id)
    try:
        return db.update_claim_candidate(
            vault_id, candidate_id, claim_text=body.claim_text, stage=body.stage
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vaults/{vault_id}/candidates/{candidate_id}/approve")
def api_approve_candidate(vault_id: str, candidate_id: str, body: ApproveBody):
    _require_candidate(vault_id, candidate_id)
    try:
        return db.approve_claim(
            vault_id,
            candidate_id,
            claim_text=body.claim_text,
            stage=body.stage,
            confirmation=body.confirmation,
            approver=body.approver,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vaults/{vault_id}/candidates/{candidate_id}/reject")
def api_reject_candidate(vault_id: str, candidate_id: str):
    _require_candidate(vault_id, candidate_id)
    try:
        return db.reject_claim(vault_id, candidate_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vaults/{vault_id}/candidates/{candidate_id}/exclude")
def api_exclude_candidate(vault_id: str, candidate_id: str):
    _require_candidate(vault_id, candidate_id)
    try:
        return db.exclude_claim(vault_id, candidate_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vaults/{vault_id}/candidates/{candidate_id}/restore")
def api_restore_candidate(vault_id: str, candidate_id: str, body: RestoreBody):
    _require_candidate(vault_id, candidate_id)
    try:
        return db.restore_claim(vault_id, candidate_id, body.stage)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/vaults/{vault_id}/candidates/bulk-approve")
def api_bulk_approve(vault_id: str, body: BulkApproveBody):
    """B段階の候補をまとめて承認する。チェックした候補だけを承認する。"""
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    approved = []
    errors = []
    for cid in body.candidate_ids:
        try:
            approved.append(
                db.approve_claim(
                    vault_id,
                    cid,
                    confirmation=body.confirmation,
                    approver=body.approver,
                )
            )
        except ValueError as e:
            # 外した候補・失敗した候補は承認待ちのまま残る（入力を消さない）
            errors.append({"candidate_id": cid, "detail": str(e)})
    return {"approved": approved, "errors": errors}


@app.get("/api/vaults/{vault_id}/ledger")
def api_list_ledger(vault_id: str):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return db.list_ledger(vault_id)


@app.get("/api/vaults/{vault_id}/ledger/{ledger_id}")
def api_get_ledger_entry(vault_id: str, ledger_id: str):
    e = db.get_ledger_entry(vault_id, ledger_id)
    if e is None:
        raise HTTPException(status_code=404, detail="台帳の項目が見つかりません")
    cand = db.get_claim_candidate(vault_id, e["candidate_id"])
    e["original_candidate_text"] = cand["claim_text"] if cand else None
    return e


# ---------------------------------------------------------------------------
# タスク③: チャット（スレッド・メッセージ・根拠表示付き回答）
# メッセージは追記のみ。編集・削除のAPIは意図的に持たない（不変条件5）。
# ---------------------------------------------------------------------------


class ThreadCreate(BaseModel):
    title: str = "新しいスレッド"


class ChatSend(BaseModel):
    question: str


@app.get("/vaults/{vault_id}/chat", include_in_schema=False)
def chat_page(vault_id: str):
    return FileResponse(os.path.join(STATIC_DIR, "chat.html"))


@app.get("/api/vaults/{vault_id}/threads")
def api_list_threads(vault_id: str):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return db.list_threads(vault_id)


@app.post("/api/vaults/{vault_id}/threads", status_code=201)
def api_create_thread(vault_id: str, body: ThreadCreate):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return db.create_thread(vault_id, body.title)


@app.get("/api/vaults/{vault_id}/threads/{thread_id}/messages")
def api_list_messages(vault_id: str, thread_id: str):
    if db.get_thread(vault_id, thread_id) is None:
        raise HTTPException(status_code=404, detail="スレッドが見つかりません")
    return db.list_messages(vault_id, thread_id)


@app.post("/api/vaults/{vault_id}/threads/{thread_id}/messages", status_code=201)
def api_send_message(vault_id: str, thread_id: str, body: ChatSend):
    """質問を送り、AIの回答（根拠の写し付き）までを保存して返す。

    失敗時（AI接続エラー）はYoshioのメッセージも保存せず、
    400と理由を返す。画面側で質問の入力を消さない。
    """
    if db.get_thread(vault_id, thread_id) is None:
        raise HTTPException(status_code=404, detail="スレッドが見つかりません")
    question = body.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="質問は必須です。")

    try:
        result = chat.answer_question(vault_id, question)
    except chat.LLMError as e:
        # AI接続の失敗。質問を保存せず、理由を返す（入力は画面で保持する）
        raise HTTPException(status_code=502, detail=str(e))

    user_msg = db.append_message(vault_id, thread_id, "Yoshio", question)
    ai_msg = db.append_message(
        vault_id, thread_id, "AI", result["answer_text"], evidence=result["evidence"]
    )
    return {
        "user_message": user_msg,
        "ai_message": ai_msg,
        "status": result["status"],
    }
