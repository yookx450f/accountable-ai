"""タスク③: チャット（根拠表示付き回答）のロジック。

- 根拠の検索: 質問文からキーワードを取り出し、その保管庫の「承認済み台帳」の
  主張文と抜粋に対して部分一致で検索する。埋め込み（類似検索）は使わない。
  一致の多い順に最大5件まで選ぶ（不変条件1: 台帳の主張だけが根拠になる）。
- 回答の生成:
  - 根拠0件ならAIを呼ばずに「記録からは決められない」と答える（不変条件2）。
  - 根拠があれば、選んだ主張（主張文・確認状態・抜粋・誰が・いつ）だけを
    AIに渡す。原記録の全文や、候補・却下した主張は渡さない（不変条件4）。
  - AIの回答に付いた主張IDが渡した範囲内かをプログラムで照合する。
    範囲外のIDがある・IDが1つも無い場合は最大2回まで再生成し、
    それでも駄目なら選んだ主張を並べた定型文で答える。
"""

import json
import re
import urllib.error
import urllib.request

# 根拠に選ぶ最大件数
MAX_EVIDENCE = 5

# IDが不正だった場合の再生成の上限（2回まで）
MAX_REGENERATIONS = 2

NO_EVIDENCE_ANSWER = "記録からは決められない"

SYSTEM_PROMPT = (
    "あなたは責任を持つAIです。次の指示を守ってください。\n"
    "1. 渡した主張だけを根拠に日本語で答えること。\n"
    "2. 主張に無いことは「分からない」と言うこと。もっともらしい補完をしないこと。\n"
    "3. 未確認の主張を使う場合は、未確認だと明示すること。\n"
    "4. 矛盾する主張がある場合は両論を提示し、どちらかに決めつけないこと。\n"
    "5. 回答の最後に、使った主張のIDを「[根拠ID: ID, ID]」の形で付けること。\n"
    "6. Markdown記号（**など）を使わず、平文で答えること。"
)

# 回答末尾の根拠ID表記（英数字・ハイフン）
_ID_PATTERN = re.compile(r"\[根拠ID:\s*([^\]]*)\]")

# キーワードにしない語（短い語・ interrogative系）
_STOPWORDS = {
    "こと",
    "ため",
    "もの",
    "これ",
    "それ",
    "どれ",
    "いつ",
    "どこ",
    "誰が",
    "なぜ",
   "どう",
   "です",
   "ます",
   "した",
   "する",
   "いる",
   "ある",
   "the",
   "and",
}


class LLMError(Exception):
    """AI接続の失敗（接続失敗・時間切れ・応答不正）。"""


# ---------------------------------------------------------------------------
# AI接続層（薄い1つ）。oMLXのOpenAI互換APIへ接続する。
# Ollama等も Base URL を替えれば同じ手順で使える。
# 接続先・モデル名・APIキーは環境変数から読む（秘密をコード・DB・Gitに入れない）。
# ---------------------------------------------------------------------------


def llm_generate(
    messages: list[dict],
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    timeout: float = 60.0,
) -> str:
    """OpenAI互換の /chat/completions を呼んで回答文字列を返す。

    引数を省略した場合は環境変数（OMLX_BASE_URL / OMLX_MODEL / OMLX_API_KEY）
    から設定を読む。テストではモックに差し替える。
    """
    if base_url is None or model is None:
        from . import config as _cfg

        base_url = base_url or _cfg.OMLX_BASE_URL
        model = model or _cfg.OMLX_MODEL
    if api_key is None:
        import os

        api_key = os.environ.get("OMLX_API_KEY", "")

    url = base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LLMError(f"AI接続に失敗しました: {e}") from e
    except json.JSONDecodeError as e:
        raise LLMError("AIの応答を解析できませんでした") from e
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise LLMError("AIの応答の形式が正しくありません") from e
    if not isinstance(text, str) or not text.strip():
        raise LLMError("AIの応答が空です")
    return text


# ---------------------------------------------------------------------------
# 根拠の検索（プログラムで決定的。埋め込みは使わない）
# ---------------------------------------------------------------------------


def extract_keywords(question: str) -> list[str]:
    """質問文から検索キーワードを取り出す。

    単純なルール: 空白・記号で区切り、2文字以上の語だけを、
    現れる順に重複なしで返す。
    """
    # 空白・句読点・括弧で区切る
    tokens = re.split(r"[\s、。！？?.,;:「」『』()（）\[\]]+", question)
    keywords = []
    for t in tokens:
        t = t.strip()
        if not t:
            continue
        if len(t) >= 2 and t not in _STOPWORDS:
            if t not in keywords:
                keywords.append(t)
        # 長い語は、2文字ごとの部分文字列もキーワードに足す
        # （「予算はいくらですか」→「予算」「くら」「すか」等。
        #   部分一致の判定を単純で決定的にできる形にする）
        for i in range(0, len(t) - 1):
            sub = t[i : i + 2]
            if sub not in _STOPWORDS and sub not in keywords:
                keywords.append(sub)
    return keywords


def search_evidence(vault_id: str, question: str) -> list[dict]:
    """その保管庫の承認済み台帳から、質問に関係する主張を最大5件選ぶ。

    承認済み台帳（claims_ledger）で status='有効' のものだけを検索する。
    置き換え済みの主張は根拠に使わない（不変条件5）。
    台帳の主張文と抜粋に対してキーワードの部分一致を行い、
    一致の多い順に並べ替える（同点は台帳の登録順）。
    """
    from . import db

    keywords = extract_keywords(question)
    if not keywords:
        return []

    # list_ledgerは有効な主張だけを返す（include_superseded=False）
    entries = db.list_ledger(vault_id)
    scored = []
    for order, entry in enumerate(entries):
        text = (entry.get("claim_text") or "") + "\n" + (entry.get("excerpt") or "")
        hits = sum(text.count(kw) for kw in keywords)
        if hits > 0:
            rec = db.get_record(vault_id, entry["record_id"])
            item = {
                "claim_id": entry["id"],
                "claim_text": entry["claim_text"],
                "excerpt": entry["excerpt"],
                "confirmation": entry["confirmation"],
                "record_title": rec["title"] if rec else "（不明）",
                "speaker": entry.get("speaker") or "",
                "occurred_at": entry.get("occurred_at") or "",
                "record_id": entry["record_id"],
            }
            scored.append((hits, order, item))
    # 一致の多い順、同点は台帳の登録順
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [item for _, _, item in scored[:MAX_EVIDENCE]]


# ---------------------------------------------------------------------------
# 回答の生成
# ---------------------------------------------------------------------------


def _extract_answer_ids(answer: str) -> set[str]:
    """回答に付いた主張IDを取り出す（[根拠ID: a, b] 形式）。"""
    ids = set()
    for group in _ID_PATTERN.findall(answer):
        for part in group.split(","):
            p = part.strip()
            if p:
                ids.add(p)
    return ids


def _strip_id_annotation(answer: str) -> str:
    return _ID_PATTERN.sub("", answer).rstrip()


def _fallback_answer(evidence: list[dict]) -> str:
    """定型文: 選んだ主張をそのまま並べる（推測で埋めない）。"""
    lines = ["AIの回答を確定できませんでした。以下の台帳の主張をそのまま示します。"]
    for i, e in enumerate(evidence, start=1):
        conf = "未確認" if e["confirmation"] == "未確認" else "確定"
        who = e["speaker"] or "不明"
        when = e["occurred_at"] or "不明"
        lines.append(
            f"{i}. [{e['claim_id']}]（{conf}）{e['claim_text']}（{who}・{when}）"
        )
    return "\n".join(lines)


def _evidence_prompt_block(evidence: list[dict]) -> str:
    """AIに渡す主張のブロック。選んだ主張だけを渡す（原記録全文は渡さない）。

    タスク④: is_contradiction フラグが付いた主張には、
    「未決着の矛盾がある」旨を注記する。
    """
    lines = []
    for e in evidence:
        conf_label = "確認済み" if e["confirmation"] == "確定" else "未確認"
        contradiction_note = ""
        if e.get("is_contradiction"):
            contradiction_note = "（※この主張には未決着の矛盾があります。決めつけず、相手側の主張も提示してください。）"

        lines.append(
            f"- ID: {e['claim_id']}\n"
            f"  主張: {e['claim_text']}\n"
            f"  主張の確認: {conf_label}{contradiction_note}\n"
            f"  出典の抜粋: {e['excerpt']}\n"
            f"  誰が: {e['speaker'] or '不明'}／いつ: {e['occurred_at'] or '不明'}"
        )
    return "\n".join(lines)


def answer_question(vault_id: str, question: str) -> dict:
    """質問に答える。返り値: {answer_text, evidence, status}。

    - evidence: 根拠表示に使う写し（回答した時点の主張文・抜粋・確認状態・
      原記録タイトルをそのまま持つ。後で台帳が変わっても書き換わらない）。
    - status: "answered"（AI回答）/ "fallback"（定型文）/ "no_evidence"（根拠なし）。

    AI接続の失敗は LLMError を送出する（呼び出し側で画面に理由を表示する）。
    """
    from . import db
    
    evidence = search_evidence(vault_id, question)

    # 不変条件2: 根拠が0件ならAIを呼ばずに「記録からは決められない」と答える
    if not evidence:
        return {
            "answer_text": NO_EVIDENCE_ANSWER,
            "evidence": [],
            "status": "no_evidence",
        }

    # タスク④: 矛盾チェック。未決着のリンク、および keep_both で両方の主張が
    # 有効のまま残されている決着済みリンクを対象にする
    # 矛盾がある場合、相手側の主張も根拠に含める（不変条件3）
    has_contradiction = False
    contradiction_claim_ids = set()

    conn = db.connect(vault_id)
    rows = conn.execute(
        """
        SELECT c.claim_id_a, c.claim_id_b
        FROM contradictions AS c
        LEFT JOIN claims_ledger AS a ON a.id = c.claim_id_a
        LEFT JOIN claims_ledger AS b ON b.id = c.claim_id_b
        WHERE c.vault_id = ?
          AND (
              c.status = '未決着'
              OR (c.status = '決着済み' AND a.status = '有効' AND b.status = '有効')
          )
        """,
        (vault_id,),
    ).fetchall()
    conn.close()
    contradiction_pairs = {(r["claim_id_a"], r["claim_id_b"]) for r in rows}

    if contradiction_pairs:
        ev_ids = {e["claim_id"] for e in evidence}
        for a, b in contradiction_pairs:
            if a in ev_ids or b in ev_ids:
                has_contradiction = True
                # 根拠に含まれていない側（相手側）をフラグ対象に加える
                if a in ev_ids:
                    contradiction_claim_ids.add(a)
                    contradiction_claim_ids.add(b)
                if b in ev_ids:
                    contradiction_claim_ids.add(b)
                    contradiction_claim_ids.add(a)

        # 根拠候補のうち、置き換え済みでない有効な主張だけを相手側として追加する
        existing_ids = {e["claim_id"] for e in evidence}
        for claim_id in contradiction_claim_ids:
            if claim_id not in existing_ids:
                partner_entry = db.get_ledger_entry(vault_id, claim_id)
                if partner_entry and partner_entry.get("status") == "有効":
                    rec = db.get_record(vault_id, partner_entry["record_id"])
                    evidence.append({
                        "claim_id": partner_entry["id"],
                        "claim_text": partner_entry["claim_text"],
                        "excerpt": partner_entry["excerpt"],
                        "confirmation": partner_entry["confirmation"],
                        "record_title": rec["title"] if rec else "（不明）",
                        "speaker": partner_entry.get("speaker") or "",
                        "occurred_at": partner_entry.get("occurred_at") or "",
                        "record_id": partner_entry["record_id"],
                        # 矛盾であることを示すフラグ
                        "is_contradiction": True,
                    })

    # 矛盾リンクを持つ根拠すべてに矛盾フラグを追加
    if has_contradiction:
        for e in evidence:
            if e["claim_id"] in contradiction_claim_ids:
                e["is_contradiction"] = True

    valid_ids = {e["claim_id"] for e in evidence}
    
    # システムプロンプトの調整: 矛盾がある場合の指示
    system_prompt = SYSTEM_PROMPT
    if has_contradiction:
        system_prompt += "\n7. 矛盾がある主張がある場合は、両方の主張と出典を提示し、どちらとも決められないことを明示してください。片方だけを根拠に断定しないこと。"
    
    user_prompt = (
        f"質問: {question}\n\n"
        "次の台帳の主張だけが根拠です。この主張以外的の情報を使って回答しないでください。\n\n"
        f"{_evidence_prompt_block(evidence)}\n"
    )
    
    if has_contradiction:
        user_prompt += "\n注意: 矛盾があります。両方の主張を提示し、決められないことを述べてください。\n"

    for _attempt in range(MAX_REGENERATIONS + 1):
        # 再生成時は、「渡した範囲のIDを付けよ」旨を追加指示する
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        if _attempt > 0:
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "前の回答は、渡した主張の範囲外のIDか、IDが付きませんでした。"
                        f"渡した主張のID（{', '.join(sorted(valid_ids))}）だけを"
                        "「[根拠ID: ...]」の形で付けた上で、回答し直してください。"
                    ),
                }
            )
        try:
            raw = llm_generate(messages)
        except LLMError:
            # 接続失敗は再生成せず、そのまま送出する（画面に理由を表示する）
            raise

        ids = _extract_answer_ids(raw)
        if ids and ids.issubset(valid_ids):
            # 範囲内のIDが付いている → 受け入れる
            answer = _strip_id_annotation(raw)
            used_ids = ids
            return {
                "answer_text": answer,
                "evidence": evidence,
                "status": "answered",
                "used_ids": sorted(used_ids),
            }
        # 範囲外・IDなし → 再生成（最大2回）
        pass

    # 再生成しても駄目なら、選んだ主張を並べた定型文で答える（推測で埋めない）
    return {
        "answer_text": _fallback_answer(evidence),
        "evidence": evidence,
        "status": "fallback",
    }