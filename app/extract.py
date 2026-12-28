"""タスク②-b: 原記録からの主張候補の抽出。

- oMLX（タスク③の接続層 app.chat.llm_generate を再利用）に原記録本文を渡し、
  候補をJSON配列で返させる。
- AIの応答がJSONとして読めない・形式が違う場合は最大2回まで再生成する。
  それでも駄目なら ExtractError を送出し、呼び出し側で「抽出失敗」として
  理由を表示する（原記録は残るので、あとから再抽出できる）。
- プログラム側の検証（AIの申告を信じない）:
  - 出典の抜粋が原記録本文に実際に含まれる文字列かを照合する。
    含まれない候補は捨てて、捨てた件数を数える。
  - 段階（A/B/C）と出典種別は決められた値でなければならない。
  - 主張文が空でない候補は捨てる。
- 重複排除: 同じ原記録・同じ抜粋・同じ主張文の候補が既に承認待ちにある場合は
  新しく作らない（再投入・再抽出で承認待ち候補が増えない）。
"""

import json

from . import chat, config, db

# 形式不正のときの再生成の上限（2回まで）
MAX_REGENERATIONS = 2

EXTRACT_SYSTEM_PROMPT = (
    "あなたは議事録や資料から主張を抽出する装置です。次の指示を守ってください。\n"
    "1. 渡された原記録の本文に書かれている事実だけを、主張候補として抜き出してください。\n"
    "2. 本文に無いことを創作しないこと。推測はしないこと。\n"
    "3. 回答は JSON 配列だけを出力してください。説明文・コードフェンス・前置き・"
    "後置きは一切付けないこと。\n"
    "4. 各要素は次のキーを持つオブジェクトにしてください:\n"
    '   "claim_text": 主張文（本文の内容を1つの主張に直す）\n'
    '   "stage": "A" または "B" または "C"\n'
    '   "excerpt": 出典の抜粋（原記録本文に実際に含まれる原文の文字列をそのまま）\n'
    '   "speaker": 誰が言ったか（不明なら空文字列）\n'
    '   "source_type": "本人発言" / "相手方発言" / "一次資料" / "二次資料" / "伝聞" / "AIの推測"\n'
    "5. 段階の決め方:\n"
    '   A = 金額・期限・規模・決定・約束・対外的に引用する数値・矛盾する主張\n'
    '   B = 業務の流れ・用語の定義・背景\n'
    '   C = 雑談・感想・根拠のない推測\n'
    "6. excerpt は、原記録の本文に一字一句そのまま含まれる連続した文字列にしてください。"
    "要約や改変は禁物です。"
)


class ExtractError(Exception):
    """抽出の失敗（AI接続エラー・形式不正が再生成しても直らない）。"""


def _parse_candidates(text: str) -> list[dict]:
    """AIの応答をJSON配列として読み、形式を検査する。

    駄目な場合は ValueError（呼び出し側で再生成の判断に使う）。
    """
    stripped = text.strip()
    # モデルがコードフェンスを付けることがあるため、中のJSONを取り出す
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        # 最初のフェンス lines[0] と最後のフェンス lines[-1] を除く
        if len(lines) >= 2:
            inner = "\n".join(lines[1:])
            if inner.rstrip().endswith("```"):
                inner = inner.rstrip()[:-3]
            stripped = inner.strip()
    data = json.loads(stripped)  # JSONでなければ JSONDecodeError
    if not isinstance(data, list):
        raise ValueError("応答はJSON配列である必要があります。")
    for item in data:
        if not isinstance(item, dict):
            raise ValueError("各候補はJSONオブジェクトである必要があります。")
        for key in ("claim_text", "stage", "excerpt", "source_type"):
            if key not in item:
                raise ValueError(f"候補に {key} がありません。")
            if not isinstance(item[key], str):
                raise ValueError(f"{key} は文字列でなければなりません。")
        speaker = item.get("speaker", "")
        if not isinstance(speaker, str):
            raise ValueError("speaker は文字列でなければなりません。")
    return data


def _validate_candidate(item: dict, body: str) -> tuple[bool, str]:
    """1候補のプログラム検証。通ったら (True, "")、捨てたら (False, 理由)。"""
    claim_text = item["claim_text"]
    stage = item["stage"]
    excerpt = item["excerpt"]
    source_type = item["source_type"]

    if not claim_text.strip():
        return False, "主張文が空"
    if stage not in db.VALID_STAGES:
        return False, f"段階が不正（{stage}）"
    if source_type not in db.VALID_SOURCE_TYPES:
        return False, f"出典種別が不正（{source_type}）"
    # 不変条件: 抜粋が本文に実際に含まれるかをプログラムで照合する（AIの申告を信じない）
    if not excerpt or excerpt not in body:
        return False, "抜粋が本文に含まれない"
    return True, ""


def _call_llm_for_candidates(body: str, retry_hint: str | None = None) -> list[dict]:
    """LLMを呼んで候補のJSON配列を取得する。形式不正は最大2回まで再生成。"""
    messages = [
        {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
        {"role": "user", "content": f"原記録の本文:\n\n{body}\n"},
    ]
    if retry_hint:
        messages.append({"role": "user", "content": retry_hint})

    last_error = ""
    for _attempt in range(MAX_REGENERATIONS + 1):
        try:
            raw = chat.llm_generate(messages)
        except chat.LLMError as e:
            # 接続失敗は再生成せず、そのまま失敗として送出する
            raise ExtractError(str(e)) from e
        try:
            return _parse_candidates(raw)
        except (json.JSONDecodeError, ValueError) as e:
            last_error = str(e)
            # 形式不正 → 再生成（最大2回）。ヒントを付けて再依頼する。
            messages.append({"role": "assistant", "content": raw})
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "前の回答はJSONとして読めないか形式が違いました"
                        f"（理由: {last_error}）。"
                        "JSON配列だけを出力し直してください。"
                    ),
                }
            )
    raise ExtractError(
        f"AIの応答をJSONとして解釈できませんでした（{MAX_REGENERATIONS}回の再生成でも直りません）。"
        f"最後の理由: {last_error}"
    )


def extract_from_record(vault_id: str, record: dict) -> dict:
    """原記録から候補を抽出して保存する。

    返り値: {
      "record_id": ..., "title": ...,
      "counts": {"A": n, "B": n, "C": n},   # 保存した候補の段階別件数
      "discarded": n,                        # 検証で捨てた件数
      "duplicates": n,                       # 重複として作らなかった件数
      "candidate_ids": [...]                 # 作成した候補のID
    }

    AI接続エラー・形式不正は ExtractError を送出する。
    その場合も原記録は残るので、あとから再抽出できる。
    """
    body = record["body"]
    raw_candidates = _call_llm_for_candidates(body)

    counts = {"A": 0, "B": 0, "C": 0}
    discarded = 0
    duplicates = 0
    created_ids: list[str] = []

    # 重複排除のため、この原記録の既存候補（全状態）を先に読む
    existing = db.list_all_claim_candidates_for_record(vault_id, record["id"])
    pending_keys = {
        (c["record_id"], c["excerpt"], c["claim_text"])
        for c in existing
        if c["status"] == "pending"
    }
    seen_in_batch: set[tuple[str, str, str]] = set()

    for item in raw_candidates:
        ok, _reason = _validate_candidate(item, body)
        if not ok:
            discarded += 1
            continue
        key = (record["id"], item["excerpt"], item["claim_text"])
        if key in pending_keys or key in seen_in_batch:
            duplicates += 1
            continue
        seen_in_batch.add(key)
        candidate = db.create_claim_candidate(
            vault_id,
            claim_text=item["claim_text"],
            stage=item["stage"],
            record_id=record["id"],
            excerpt=item["excerpt"],
            speaker=item.get("speaker", "") or "",
            occurred_at="",  # 抽出は occurred_at の根拠を本文から拾わない（捏造防止）
            source_type=item["source_type"],
        )
        counts[item["stage"]] += 1
        created_ids.append(candidate["id"])

    return {
        "record_id": record["id"],
        "title": record["title"],
        "counts": counts,
        "discarded": discarded,
        "duplicates": duplicates,
        "candidate_ids": created_ids,
    }