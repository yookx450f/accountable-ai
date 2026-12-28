"""SQLiteアクセス層。

保管庫ごとに1つのDBファイル（vaults/<保管庫ID>/vault.db）を使う。
原記録テーブルへの UPDATE / DELETE はトリガーで禁止する（不変条件1）。

タスク②-a: 主張候補（claims_candidates）と主張台帳（claims_ledger）を追加する。
- 承認していない候補は台帳に入らない。
- 出典の抜粋は原記録本文に実際に含まれる文字列でなければならない（プログラムで照合）。
- 承認時の文面編集時は元の候補文面も残す。
"""

import hashlib
import os
import sqlite3
import uuid
from datetime import datetime, timezone

from . import config

VALID_KINDS = ("議事録", "資料", "会話メモ", "その他")

# 承認段階: A=1件ずつ承認 / B=まとめて承認可 / C=台帳に入れない
VALID_STAGES = ("A", "B", "C")

# 出典種別
VALID_SOURCE_TYPES = (
    "本人発言",
    "相手方発言",
    "一次資料",
    "二次資料",
    "伝聞",
    "AIの推測",
)

# 確認状態（台帳の各行）
VALID_CONFIRMATIONS = ("確定", "未確認")

# 承認者の当面の既定（項目としては持つ）
DEFAULT_APPROVER = "Yoshio"

# 保存する日時はUTCのISO-8601（一意に定まる形）。表示時だけ日本時間にする。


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

        -- タスク②-a: 主張候補。status: pending（承認待ち）/ approved（承認済み）/ rejected（却下）/ excluded（除外・C）
        CREATE TABLE IF NOT EXISTS claims_candidates (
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

        -- タスク②-a: 主張台帳。承認済みの主張だけが入る（不変条件）。
        CREATE TABLE IF NOT EXISTS claims_ledger (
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
            -- タスク③: スレッド（保管庫に属する）。メッセージは追記のみ。
            CREATE TABLE IF NOT EXISTS threads (
                id TEXT PRIMARY KEY,
                vault_id TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '新しいスレッド',
                created_at TEXT NOT NULL
            );

            -- タスク③: メッセージ。発言者（Yoshio／AI）、本文、送信日時。
            -- 根拠は回答した時点の写しとしてJSONで保存する（後から台帳が変わっても
            -- 過去の回答の根拠表示は書き換わらない）。
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                vault_id TEXT NOT NULL,
                sender TEXT NOT NULL,
                body TEXT NOT NULL,
                evidence_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL
            );

            -- 不変条件5: メッセージは追記のみ。UPDATE・DELETEをトリガーで禁止する。
            CREATE TRIGGER IF NOT EXISTS messages_no_update
            BEFORE UPDATE ON messages
            BEGIN
                SELECT RAISE(ABORT, 'messages table is append-only: UPDATE is forbidden');
            END;

            CREATE TRIGGER IF NOT EXISTS messages_no_delete
            BEFORE DELETE ON messages
            BEGIN
                SELECT RAISE(ABORT, 'messages table is append-only: DELETE is forbidden');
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


# ---------------------------------------------------------------------------
# タスク②-a: 主張候補と主張台帳
# ---------------------------------------------------------------------------


def now_iso() -> str:
    """保存する日時はUTCのISO-8601とする（一意に定まる形）。"""
    return datetime.now(timezone.utc).isoformat()


def _attach_record_title(vault_id: str, d: dict) -> dict:
    rec = get_record(vault_id, d["record_id"])
    d["record_title"] = rec["title"] if rec else "（不明）"
    return d


def create_claim_candidate(
    vault_id: str,
    claim_text: str,
    stage: str,
    record_id: str,
    excerpt: str,
    speaker: str,
    occurred_at: str,
    source_type: str,
) -> dict:
    """主張候補を登録する。

    不変条件: 出典の抜粋は、出典の原記録の本文に実際に含まれる文字列でなければならない。
    本文に無い抜粋を持つ候補は登録できない（プログラムで照合する）。
    """
    if not claim_text.strip():
        raise ValueError("主張文は必須です。")
    if stage not in VALID_STAGES:
        raise ValueError(f"段階は {VALID_STAGES} のいずれかである必要があります。")
    if source_type not in VALID_SOURCE_TYPES:
        raise ValueError(f"出典種別は {VALID_SOURCE_TYPES} のいずれかである必要があります。")

    record = get_record(vault_id, record_id)
    if record is None:
        raise ValueError("出典の原記録がこの保管庫に見つかりません。")
    if not excerpt:
        raise ValueError("出典の抜粋は必須です。")
    # 抜粋が本文に実際に含まれるかをプログラムで照合する（言語モデルに判断させない）
    if excerpt not in record["body"]:
        raise ValueError(
            "出典の抜粋が原記録の本文に含まれていません。本文に実際に含まれる文字列を抜粋してください。"
        )

    candidate_id = str(uuid.uuid4())
    conn = connect(vault_id)
    conn.execute(
        """
        INSERT INTO claims_candidates
            (id, vault_id, claim_text, stage, record_id, excerpt,
             speaker, occurred_at, source_type, status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            candidate_id,
            vault_id,
            claim_text,
            stage,
            record_id,
            excerpt,
            speaker,
            occurred_at,
            source_type,
            now_iso(),
        ),
    )
    conn.commit()
    conn.close()
    return _attach_record_title(vault_id, get_claim_candidate(vault_id, candidate_id))


def get_claim_candidate(vault_id: str, candidate_id: str) -> dict | None:
    conn = connect(vault_id)
    row = conn.execute(
        "SELECT * FROM claims_candidates WHERE id = ? AND vault_id = ?",
        (candidate_id, vault_id),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def list_claim_candidates(vault_id: str, status: str = "pending") -> list[dict]:
    """保管庫内の主張候補一覧（既定は承認待ち）。"""
    conn = connect(vault_id)
    rows = conn.execute(
        "SELECT * FROM claims_candidates WHERE vault_id = ? AND status = ?"
        " ORDER BY created_at",
        (vault_id, status),
    ).fetchall()
    conn.close()
    return [_attach_record_title(vault_id, dict(r)) for r in rows]


def list_all_claim_candidates_for_record(vault_id: str, record_id: str) -> list[dict]:
    """特定原記録に属する全状態の候補（重複排除用。タスク②-b）。"""
    conn = connect(vault_id)
    rows = conn.execute(
        "SELECT * FROM claims_candidates WHERE vault_id = ? AND record_id = ?"
        " ORDER BY created_at",
        (vault_id, record_id),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_claim_candidate(
    vault_id: str,
    candidate_id: str,
    claim_text: str | None = None,
    stage: str | None = None,
) -> dict:
    """候補の文面・段階を承認前に更新する（承認待ち以外の候補は不可）。"""
    cand = get_claim_candidate(vault_id, candidate_id)
    if cand is None:
        raise ValueError("候補が見つかりません。")
    if cand["status"] != "pending":
        raise ValueError("承認待ち以外の候補は変更できません。")
    if stage is not None and stage not in VALID_STAGES:
        raise ValueError(f"段階は {VALID_STAGES} のいずれかである必要があります。")
    new_text = claim_text if claim_text is not None else cand["claim_text"]
    new_stage = stage if stage is not None else cand["stage"]
    if not new_text.strip():
        raise ValueError("主張文は必須です。")

    conn = connect(vault_id)
    conn.execute(
        "UPDATE claims_candidates SET claim_text = ?, stage = ? WHERE id = ?",
        (new_text, new_stage, candidate_id),
    )
    conn.commit()
    conn.close()
    return _attach_record_title(vault_id, get_claim_candidate(vault_id, candidate_id))


def approve_claim(
    vault_id: str,
    candidate_id: str,
    claim_text: str | None = None,
    stage: str | None = None,
    confirmation: str = "確定",
    approver: str = DEFAULT_APPROVER,
) -> dict:
    """候補を承認して台帳に入れる。

    - 承認していない候補は台帳に入らない（この関数で承認したものだけが台帳に入る）。
    - 文面を直した場合、承認後の文面が台帳に入り、edited=1 かつ candidate_id を
      通じて元の候補文面もたどれる。
    - 承認者と承認日時は必ず記録する。
    """
    cand = get_claim_candidate(vault_id, candidate_id)
    if cand is None:
        raise ValueError("候補が見つかりません。")
    if cand["status"] != "pending":
        raise ValueError("承認待ち以外の候補は承認できません。")
    if confirmation not in VALID_CONFIRMATIONS:
        raise ValueError(f"確認状態は {VALID_CONFIRMATIONS} のいずれかである必要があります。")

    final_text = claim_text if claim_text is not None and claim_text.strip() else cand["claim_text"]
    final_stage = stage if stage in VALID_STAGES else cand["stage"]
    if final_stage == "C":
        raise ValueError("C（雑談・感想・根拠のない推測）は台帳に入れられません。")

    edited = 1 if (claim_text is not None and claim_text != cand["claim_text"]) else 0
    approved_at = now_iso()
    ledger_id = str(uuid.uuid4())

    conn = connect(vault_id)
    conn.execute(
        """
        INSERT INTO claims_ledger
            (id, vault_id, candidate_id, claim_text, stage, record_id, excerpt,
             speaker, occurred_at, source_type, confirmation,
             approved_by, approved_at, edited, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ledger_id,
            vault_id,
            candidate_id,
            final_text,
            final_stage,
            cand["record_id"],
            cand["excerpt"],
            cand["speaker"],
            cand["occurred_at"],
            cand["source_type"],
            confirmation,
            approver,
            approved_at,
            edited,
            approved_at,
        ),
    )
    conn.execute(
        "UPDATE claims_candidates SET status = 'approved' WHERE id = ?",
        (candidate_id,),
    )
    conn.commit()
    conn.close()

    entry = _attach_record_title(vault_id, get_ledger_entry(vault_id, ledger_id))
    entry["original_candidate_text"] = cand["claim_text"]
    return entry


def reject_claim(vault_id: str, candidate_id: str) -> dict:
    """候補を却下する。却下した候補は台帳に入らない。"""
    cand = get_claim_candidate(vault_id, candidate_id)
    if cand is None:
        raise ValueError("候補が見つかりません。")
    if cand["status"] != "pending":
        raise ValueError("承認待ち以外の候補は却下できません。")
    conn = connect(vault_id)
    conn.execute(
        "UPDATE claims_candidates SET status = 'rejected' WHERE id = ?",
        (candidate_id,),
    )
    conn.commit()
    conn.close()
    return _attach_record_title(vault_id, get_claim_candidate(vault_id, candidate_id))


def exclude_claim(vault_id: str, candidate_id: str) -> dict:
    """C段階の候補を「台帳に入れない」として除外する。

    除外した候補は台帳一覧に出ないが、候補の記録としては残る。
    """
    cand = get_claim_candidate(vault_id, candidate_id)
    if cand is None:
        raise ValueError("候補が見つかりません。")
    if cand["status"] != "pending":
        raise ValueError("承認待ち以外の候補は除外できません。")
    conn = connect(vault_id)
    conn.execute(
        "UPDATE claims_candidates SET status = 'excluded' WHERE id = ?",
        (candidate_id,),
    )
    conn.commit()
    conn.close()
    return _attach_record_title(vault_id, get_claim_candidate(vault_id, candidate_id))


def restore_claim(vault_id: str, candidate_id: str, stage: str) -> dict:
    """除外した候補を、段階をA/Bに変えて承認待ちに戻す。"""
    if stage not in ("A", "B"):
        raise ValueError("stageはAまたはBを指定してください（Cには戻せません）。")
    cand = get_claim_candidate(vault_id, candidate_id)
    if cand is None:
        raise ValueError("候補が見つかりません。")
    if cand["status"] != "excluded":
        raise ValueError("除外済みの候補だけ、承認待ちに戻せます。")
    conn = connect(vault_id)
    conn.execute(
        "UPDATE claims_candidates SET status = 'pending', stage = ? WHERE id = ?",
        (stage, candidate_id),
    )
    conn.commit()
    conn.close()
    return _attach_record_title(vault_id, get_claim_candidate(vault_id, candidate_id))


def list_ledger(vault_id: str) -> list[dict]:
    """台帳一覧。承認済みの主張だけを返す（不変条件）。"""
    conn = connect(vault_id)
    rows = conn.execute(
        "SELECT * FROM claims_ledger WHERE vault_id = ? ORDER BY approved_at",
        (vault_id,),
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        d = _attach_record_title(vault_id, dict(r))
        # 元の候補文面（編集前の文面）も確認できるようにする
        cand = get_claim_candidate(vault_id, d["candidate_id"])
        d["original_candidate_text"] = cand["claim_text"] if cand else None
        out.append(d)
    return out


def get_ledger_entry(vault_id: str, ledger_id: str) -> dict | None:
    conn = connect(vault_id)
    row = conn.execute(
        "SELECT * FROM claims_ledger WHERE id = ? AND vault_id = ?",
        (ledger_id, vault_id),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# タスク③: スレッドとメッセージ（追記のみ。編集・削除の手段は作らない）
# ---------------------------------------------------------------------------


def create_thread(vault_id: str, title: str = "新しいスレッド") -> dict:
    """スレッドを作成する（保管庫に属する）。"""
    if get_vault(vault_id) is None:
        raise ValueError("保管庫が見つかりません。")
    thread_id = str(uuid.uuid4())
    conn = connect(vault_id)
    conn.execute(
        "INSERT INTO threads (id, vault_id, title, created_at) VALUES (?, ?, ?, ?)",
        (thread_id, vault_id, title.strip() or "新しいスレッド", now_iso()),
    )
    conn.commit()
    conn.close()
    return get_thread(vault_id, thread_id)


def get_thread(vault_id: str, thread_id: str) -> dict | None:
    conn = connect(vault_id)
    row = conn.execute(
        "SELECT * FROM threads WHERE id = ? AND vault_id = ?",
        (thread_id, vault_id),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def list_threads(vault_id: str) -> list[dict]:
    """保管庫内のスレッド一覧（新しい順）。"""
    conn = connect(vault_id)
    rows = conn.execute(
        "SELECT * FROM threads WHERE vault_id = ? ORDER BY created_at DESC",
        (vault_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def append_message(
    vault_id: str,
    thread_id: str,
    sender: str,
    body: str,
    evidence: list[dict] | None = None,
) -> dict:
    """メッセージを追記する。編集・削除の手段は意図的に持たない（不変条件5）。

    AIの回答メッセージには、根拠（主張ID・主張文・抜粋・確認状態・
    原記録タイトル）の写しを一緒に保存する。後で台帳が変わっても、
    この写しから根拠表示が再現される。
    """
    import json

    if sender not in ("Yoshio", "AI", "システム"):
        raise ValueError("発言者は Yoshio、AI、システム のいずれかである必要があります。")
    if get_thread(vault_id, thread_id) is None:
        raise ValueError("スレッドが見つかりません。")

    message_id = str(uuid.uuid4())
    conn = connect(vault_id)
    conn.execute(
        """
        INSERT INTO messages (id, thread_id, vault_id, sender, body, evidence_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            message_id,
            thread_id,
            vault_id,
            sender,
            body,
            json.dumps(evidence or [], ensure_ascii=False),
            now_iso(),
        ),
    )
    conn.commit()
    conn.close()
    return get_message(vault_id, message_id)


def get_message(vault_id: str, message_id: str) -> dict | None:
    conn = connect(vault_id)
    row = conn.execute(
        "SELECT * FROM messages WHERE id = ? AND vault_id = ?",
        (message_id, vault_id),
    ).fetchone()
    conn.close()
    if not row:
        return None
    d = dict(row)
    import json

    d["evidence"] = json.loads(d.pop("evidence_json"))
    return d


def list_messages(vault_id: str, thread_id: str) -> list[dict]:
    """スレッド内のメッセージ（古い順）。保存された根拠の写しを含む。"""
    conn = connect(vault_id)
    rows = conn.execute(
        "SELECT * FROM messages WHERE vault_id = ? AND thread_id = ? ORDER BY created_at, id",
        (vault_id, thread_id),
    ).fetchall()
    conn.close()
    out = []
    import json

    for r in rows:
        d = dict(r)
        d["evidence"] = json.loads(d.pop("evidence_json"))
        out.append(d)
    return out
