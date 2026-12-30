"""FastAPIアプリ。

APIは更新・削除の手段を提供しない（不変条件1）。
画面は static/ の素のHTML/CSS/JSを返す。
"""

import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import chat, config, contradiction, db, extract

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


class ContradictionResolveBody(BaseModel):
    # タスク④: 人が矛盾を解決する。decision: replace / keep_both / reject_new
    decision: str
    decided_by: str = db.DEFAULT_APPROVER
    reason: str | None = None


class CorrectionBody(BaseModel):
    # タスク④: 手動訂正。元の主張を置き換え、新しい主張を作る。
    new_claim_text: str
    reason: str
    decided_by: str = db.DEFAULT_APPROVER
    new_record_id: str | None = None


class RecheckMarkBody(BaseModel):
    # タスク④: 要再確認の印。回答本文は書き換えない。
    claim_id: str
    message_id: str
    marked_by: str = db.DEFAULT_APPROVER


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
        entry = db.approve_claim(
            vault_id,
            candidate_id,
            claim_text=body.claim_text,
            stage=body.stage,
            confirmation=body.confirmation,
            approver=body.approver,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # タスク④: A段階候補の承認時に、既存の有効主張との矛盾を検出する。
    # AIの自動解決はしない（不変条件2）。検出された場合のみ未決着の
    # 矛盾リンクを作り、返答に contradiction_checks を含める。
    candidate = db.get_claim_candidate(vault_id, candidate_id)
    stage = entry.get("stage") or (candidate["stage"] if candidate else "")
    contradictions_created = []
    contradiction_check_failed = False
    if stage == "A":
        try:
            contradictions_created = contradiction.detect_contradictions(
                vault_id, entry["id"]
            )
        except (ValueError, chat.LLMError):
            # 検出の失敗は承認を取り消さない。ただし「矛盾確認ができなかった」
            # ことを画面に伝えるためのフラグを立てる（受け入れ条件g）。
            contradiction_check_failed = True
    if contradictions_created:
        entry["contradictions_created"] = contradictions_created
    entry["contradiction_check_failed"] = contradiction_check_failed
    return entry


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
def api_list_ledger(vault_id: str, include_superseded: bool = False):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    # include_superseded=true で置き換え済み（履歴）も見えるようにする
    return db.list_ledger(vault_id, include_superseded=include_superseded)


@app.get("/api/vaults/{vault_id}/ledger/{ledger_id}")
def api_get_ledger_entry(vault_id: str, ledger_id: str):
    e = db.get_ledger_entry(vault_id, ledger_id)
    if e is None:
        raise HTTPException(status_code=404, detail="台帳の項目が見つかりません")
    cand = db.get_claim_candidate(vault_id, e["candidate_id"])
    e["original_candidate_text"] = cand["claim_text"] if cand else None
    return e


# ---------------------------------------------------------------------------
# タスク②-b: 資料投入 → AI抽出 → 確認カード（チャットスレッド内）
# 投入はタスク①の保存ゲート（投入許可チェック）を通らないと保存されない。
# 抽出失敗時は原記録が残るので、再抽出できる。
# ---------------------------------------------------------------------------


class IngestBody(RecordCreate):
    # 資料投入 + 自動抽出。RecordCreate（タスク①）と同じ項目を持つ。
    thread_id: str = ""  # スレッドID（指定するとシステムメッセージと確認カードを保存）


@app.post("/api/vaults/{vault_id}/ingest", status_code=201)
def api_ingest(vault_id: str, body: IngestBody):
    """資料を原記録として保存し、続けてAI抽出まで行う。

    - 投入許可が確認できていない場合は保存せず400（タスク①のゲートを弱めない）。
      拒否された場合、入力は画面側に残る（サーバーは何も保存しない）。
    - 保存成功後、AI抽出を走らせる。抽出が失敗しても原記録は残り、
      応答に extraction_error を入れて201を返す（画面は再抽出ボタンを出す）。
    - thread_id が指定された場合、スレッドにシステムメッセージを保存し、
      確認カードの状態を候補のstatusから再現できるようにする。
    """
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    try:
        record = db.create_record(
            vault_id,
            body.title,
            body.kind,
            body.body,
            body.source_note,
            body.permission_confirmed,
            body.permission_basis,
        )
    except PermissionError as e:
        # 不変条件: 投入許可 unchecked は拒否し、理由を1つだけ返す
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # 保存成功。続けてAI抽出（extractは本文が必要なので、bodyを含むrecordを使う）
    record_for_extract = {**record, "body": body.body}
    try:
        result = extract.extract_from_record(vault_id, record_for_extract)
    except extract.ExtractError as e:
        # 抽出失敗: 原記録は残る。理由を返し、再抽出できるようにする
        result = None
        extraction_error = str(e)
    else:
        extraction_error = None

    # スレッドIDが指定されている場合、システムメッセージを保存
    system_message = None
    if body.thread_id and db.get_thread(vault_id, body.thread_id) is not None:
        if result:
            summary = (
                f"資料『{record['title']}』を保存しました。"
                f"候補A{result['counts']['A']}件／B{result['counts']['B']}件／C{result['counts']['C']}件"
                f"（捨てた候補{result['discarded']}件）"
            )
            if result.get("duplicates", 0) > 0:
                summary += f"（重複として作らなかった候補{result['duplicates']}件）"
        else:
            # 抽出失敗: 原記録は残っているので、あとから再抽出できる
            summary = f"資料『{record['title']}』を保存しました。抽出に失敗しました: {extraction_error}"

        # evidence に record_id を保存して、開き直した時に確認カード（または
        # 再抽出ボタン）を再現できるようにする。抽出失敗時も record_id を保存する。
        evidence_payload = [{"record_id": record["id"], "extraction_error": extraction_error}]
        system_message = db.append_message(
            vault_id, body.thread_id, "システム", summary, evidence=evidence_payload
        )

    return {
        "record": record,
        "extraction": result,
        "extraction_error": extraction_error,
        "system_message": system_message,
    }


@app.post("/api/vaults/{vault_id}/records/{record_id}/reextract", status_code=200)
def api_reextract(vault_id: str, record_id: str):
    """原記録を変えずに、抽出だけやり直す。

    原記録は書き換え・削除できない（タスク①のまま）。失敗しても原記録は残り、
    何度でも再抽出できる。同じ原記録・同じ抜粋・同じ主張文の承認待ち候補が
    既にあれば重複として作らない（承認待ちが増えない）。
    """
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    record = db.get_record(vault_id, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="原記録が見つかりません")
    try:
        result = extract.extract_from_record(vault_id, record)
    except extract.ExtractError as e:
        return {"extraction": None, "extraction_error": str(e)}
    return {"extraction": result, "extraction_error": None}


@app.get("/api/vaults/{vault_id}/records/{record_id}/candidates")
def api_list_record_candidates(vault_id: str, record_id: str):
    """特定原記録に属する全状態の候補を返す（確認カードの状態再現用）。"""
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    record = db.get_record(vault_id, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="原記録が見つかりません")
    return db.list_all_claim_candidates_for_record(vault_id, record_id)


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


# ---------------------------------------------------------------------------
# タスク④: 矛盾の表示と解決・手動訂正・要再確認（インパクトリスト）
# AIは自動で矛盾を解決しない。人の決定だけを記録する。
# ---------------------------------------------------------------------------


@app.get("/api/vaults/{vault_id}/contradictions")
def api_list_contradictions(vault_id: str, status: str | None = None):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    if status is not None and status not in ("未決着", "決着済み"):
        raise HTTPException(status_code=400, detail="statusは未決着または決着済みです")
    return db.list_contradictions(vault_id, status=status)


@app.post("/api/vaults/{vault_id}/contradictions/{contradiction_id}/resolve")
def api_resolve_contradiction(
    vault_id: str, contradiction_id: str, body: ContradictionResolveBody
):
    """矛盾を人が解決する。decision: replace / keep_both / reject_new。

    解決後、置き換わった主張を根拠にした過去の回答を要再確認として
    一覧化できるようにする（回答本文は書き換えない）。
    """
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    try:
        resolved = db.resolve_contradiction(
            vault_id, contradiction_id, body.decision, body.decided_by, body.reason
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # 置き換えた場合、古い主張への再確認マーク用の影響リストを返す
    affected = []
    if body.decision == "replace":
        old_claim_id = None
        for c in db.list_contradictions(vault_id):
            if c["id"] == contradiction_id:
                old_claim_id = c["claim_id_a"]
                break
        if old_claim_id:
            affected = db.list_recheck_messages(vault_id, old_claim_id)
    resolved["affected_answers"] = affected
    return resolved


@app.get("/api/vaults/{vault_id}/ledger/{ledger_id}/recheck")
def api_list_recheck_for_claim(vault_id: str, ledger_id: str):
    """指定された主張を根拠にした過去のAI回答（要再確認）の一覧。"""
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    if db.get_ledger_entry(vault_id, ledger_id) is None:
        raise HTTPException(status_code=404, detail="台帳の項目が見つかりません")
    return db.list_recheck_messages(vault_id, ledger_id)


@app.post("/api/vaults/{vault_id}/recheck-marks", status_code=201)
def api_mark_recheck(vault_id: str, body: RecheckMarkBody):
    """要再確認の印を付ける。回答本文と根拠の写しは変えない。"""
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return db.mark_recheck(vault_id, body.claim_id, body.message_id, body.marked_by)


@app.get("/api/vaults/{vault_id}/recheck-marks")
def api_list_recheck_marks(vault_id: str):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return db.list_recheck_marks(vault_id)


@app.post("/api/vaults/{vault_id}/ledger/{ledger_id}/correct")
def api_manual_correction(vault_id: str, ledger_id: str, body: CorrectionBody):
    """手動訂正: 元の主張を置き換え、新しい主張を作る。

    不変条件1: 元の主張は消さず・書き換えず、置き換え済みとして残す。
    """
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    try:
        new_entry = db.manual_correction(
            vault_id,
            ledger_id,
            body.new_claim_text,
            body.reason,
            body.decided_by,
            new_record_id=body.new_record_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    # 訂正された元主张を根拠にした過去の回答を「要再確認」として返す
    affected = db.list_recheck_messages(vault_id, ledger_id)
    new_entry["affected_answers"] = affected
    return new_entry
