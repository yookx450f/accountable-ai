"""タスク④: 矛盾検出。

A段階候補が承認されるとき、その主張とキーワードが重なる有効な既存主張
（最大5件）を集め、AI（タスク③の接続層）に「食い違う可能性があるか」を
判定させる。判定はJSONで受け、形式検証と再生成は最大2回。

不変条件2: AIは自動で矛盾を解決しない。候補が上がっても、
人が「置き換える／両方残す／新しい方を却下する」を選ぶまで未決着のまま残る。
"""

import json

from . import db
from .chat import LLMError, extract_keywords, llm_generate

# 判定候補にする既存主張の最大件数（キーワード重なり順）
MAX_PARTNERS = 5

# AIの回答の再生成の上限（2回まで）
MAX_REGENERATIONS = 2

# 形式不正時の再生成に渡すヒント
_RETRY_HINT = (
    "前の回答はJSONではありませんでした。"
    '次の形式のJSONだけを返してください: '
    '{"contradictions": [{"claim_id_a": "...", "claim_id_b": "...", "reason": "..."}]}'
)

_DETECTION_PROMPT = (
    "あなたは責任を持つAIです。次の2つの主張が食い違う（同じ事柄について"
    "両立しないことを述べている）可能性があるか、JSONだけで判定してください。\n"
    "食い違う可能性があるなら claim_id_a, claim_id_b, reason（食い違いの理由）を、"
    "無いなら空の配列を返してください。説明や前置きは不要です。\n"
    '形式: {"contradictions": [{"claim_id_a": "...", "claim_id_b": "...", "reason": "..."}]}'
)


def _validate_verdict(text: str, valid_ids: set[str]) -> list[dict] | None:
    """AIの回答をJSONとして検証する。

    形式が正しければ判定リスト（各要素は
    {"claim_id_a", "claim_id_b", "reason"}）を返す。
    形式不正なら None（=再生成する）。
    """
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    items = data.get("contradictions")
    if not isinstance(items, list):
        return None
    out = []
    for item in items:
        if not isinstance(item, dict):
            return None
        a = item.get("claim_id_a")
        b = item.get("claim_id_b")
        reason = item.get("reason")
        if not isinstance(a, str) or not isinstance(b, str) or not isinstance(reason, str):
            return None
        if a not in valid_ids or b not in valid_ids:
            # 範囲外IDが返されたら形式不正として扱う（再生成）
            return None
        out.append({"claim_id_a": a, "claim_id_b": b, "reason": reason})
    return out


def detect_contradictions(vault_id: str, ledger_id: str) -> list[dict]:
    """台帳の新しい主張について、既存の有効主張との矛盾候補を判定する。

    返り値: 作成された矛盾リンクのリスト（すべて未決着）。
    キーワード重なりやAIの判定が無い場合は空リスト。
    """
    entry = db.get_ledger_entry(vault_id, ledger_id)
    if entry is None or entry.get("status") != "有効":
        raise ValueError("判定する主張が台帳に見つかりません。")

    # 判定対象は「主張文」（抜粋は原記録の写しであり発話ではないため使わない）
    text = entry.get("claim_text") or ""
    keywords = extract_keywords(text)
    if not keywords:
        return []

    # キーワードが重なる有効な既存主張（自分以外）を最大5件集める
    partners = []
    for other in db.list_ledger(vault_id):
        if other["id"] == ledger_id:
            continue
        other_text = (other.get("claim_text") or "")
        if any(kw in other_text for kw in keywords):
            partners.append(other)
        if len(partners) >= MAX_PARTNERS:
            break
    if not partners:
        return []

    # AIに判定させる（タスク③の接続層）。形式検証と再生成は最大2回。
    valid_ids = {ledger_id} | {p["id"] for p in partners}
    blocks = [f"- ID: {ledger_id}\n  主張: {entry['claim_text']}"]
    for p in partners:
        blocks.append(f"- ID: {p['id']}\n  主張: {p['claim_text']}")
    user_prompt = "-new\n\n" + "\n".join(blocks) + "\n"

    verdict: list[dict] | None = None
    hint: str | None = None
    for _attempt in range(MAX_REGENERATIONS + 1):
        messages = [{"role": "system", "content": _DETECTION_PROMPT}]
        if hint:
            messages.append({"role": "user", "content": hint})
        messages.append({"role": "user", "content": user_prompt})
        try:
            raw = llm_generate(messages)
        except LLMError:
            # AI接続の失敗は自動で矛盾を作らない（人が確認するまで未判定のまま）
            # 不変条件3: 矛盾判定AIが失敗しても承認は成立させるが、
            # 失敗したことは画面・応答に明示する。黙って「矛盾なし」にしない。
            # 例外を送出して、呼び出し側で contradiction_check_failed フラグを立てる
            raise
        verdict = _validate_verdict(raw, valid_ids)
        if verdict is not None:
            break
        hint = _RETRY_HINT

    if verdict is None:
        # 再生成しても形式が直らなかった場合、矛盾候補は作らない（推測で埋めない）
        return []

    # 判定結果を未決着の矛盾リンクとして保存する（既に同じ組があれば作らない）
    # 不変条件1: claim_id_a = 古い（既存の）主張、claim_id_b = 新しい主張
    # AI判定の返答順に依存せず、プログラム側で向きの正規化を行う
    created = []
    existing_pairs = {
        (r["claim_id_a"], r["claim_id_b"])
        for r in db.list_contradictions(vault_id)  # 全件（決着済み含む）
    }
    for item in verdict:
        # 向きの正規化: ledger_id と一致する方が新しい主張（claim_id_b）
        # もう一方が古い主張（claim_id_a）
        if item["claim_id_a"] == ledger_id:
            # AIが新しい方を claim_id_a として返した場合
            old_id = item["claim_id_b"]
            new_id = item["claim_id_a"]
        elif item["claim_id_b"] == ledger_id:
            # AIが古い方を claim_id_b として返した場合（正しい向き）
            old_id = item["claim_id_a"]
            new_id = item["claim_id_b"]
        else:
            # どちらにも ledger_id が含まれない組は保存しない
            continue
        
        # 重複チェック（正規化後の向きで比較）
        pair = (old_id, new_id)
        if pair in existing_pairs:
            continue
        
        link = db.create_contradiction(
            vault_id, old_id, new_id, item["reason"]
        )
        existing_pairs.add(pair)
        created.append(link)
    return created