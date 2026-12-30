// タスク③+②-b: チャット画面。
// 左にスレッド一覧（新規スレッド作成ボタン付き）、中央にメッセージの流れ、
// 下に入力欄と送信ボタン。メッセージは追記のみ（編集・削除の手段は作らない）。
// AIの回答の下には「根拠」を表示する（保存された写しから再現する）。
// タスク②-b: 「資料を貼る」投入フォーム（折りたたみ可）。投入すると原記録として
// 保存され、続けてAI抽出が走る。結果はシステムメッセージ＋確認カードとして
// スレッド内に表示する。カードの状態は候補の状態（status）から導く
// （メッセージ本文に状態を焼き込まない。開き直しても再現される）。

const pathParts = window.location.pathname.split("/");
const vaultId = decodeURIComponent(pathParts[2]);
document.getElementById("backlink").href = `/vaults/${vaultId}/page`;

let currentThreadId = null;

// カード render 用に、抽出結果ごとの候補情報を保持する
// key: record_id → { candidates: [...], extraction: {...} }
const extractionsByRecord = {};

// ---------------------------------------------------------------------------
// 日時の表示：保存値はUTC ISO-8601。表示だけ日本時間にする。
// ---------------------------------------------------------------------------
function jst(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  const jstDate = new Date(d.getTime() + 9 * 60 * 60 * 1000);
  const y = jstDate.getUTCFullYear();
  const m = String(jstDate.getUTCMonth() + 1).padStart(2, "0");
  const day = String(jstDate.getUTCDate()).padStart(2, "0");
  const hh = String(jstDate.getUTCHours()).padStart(2, "0");
  const mm = String(jstDate.getUTCMinutes()).padStart(2, "0");
  return `${y}-${m}-${day} ${hh}:${mm}`;
}

function escapeHtml(s) {
  var QUOT = String.fromCharCode(34);
  return String(s)
    .split("&").join("&")
    .split("<").join("<")
    .split(">").join(">")
    .split(QUOT).join('"');
}

async function loadVault() {
  const res = await fetch(`/api/vaults/${vaultId}`);
  if (!res.ok) {
    document.getElementById("vault-title").textContent = "保管庫が見つかりません";
    return;
  }
  const v = await res.json();
  document.getElementById("vault-title").textContent = `${v.name} — チャット`;
}

// ---------------------------------------------------------------------------
// スレッド一覧
// ---------------------------------------------------------------------------
async function loadThreads() {
  const res = await fetch(`/api/vaults/${vaultId}/threads`);
  const threads = await res.json();
  const ul = document.getElementById("thread-list");
  ul.innerHTML = "";
  for (const t of threads) {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.href = "#";
    a.textContent = `${t.title}（${jst(t.created_at)}）`;
    if (t.id === currentThreadId) a.className = "active";
    a.addEventListener("click", (e) => {
      e.preventDefault();
      openThread(t.id);
    });
    li.appendChild(a);
    ul.appendChild(li);
  }
}

document.getElementById("new-thread-btn").addEventListener("click", async () => {
  const res = await fetch(`/api/vaults/${vaultId}/threads`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: "新しいスレッド" }),
  });
  if (!res.ok) return;
  const t = await res.json();
  currentThreadId = t.id;
  await loadThreads();
  await openThread(t.id);
});

// ---------------------------------------------------------------------------
// メッセージと根拠表示
// ---------------------------------------------------------------------------
function renderEvidence(evidence) {
  // 根拠表示。保存された写し（回答した時点の主張文・抜粋・確認状態・
  // 原記録タイトル）をそのまま表示する。タスク④: 文言を
  // 「主張の確認：確認済み／未確認」に修正し、矛盾フラグを表示する。
  if (!evidence || evidence.length === 0) {
    return '<div class="evidence"><strong>根拠：なし（記録からは決められない）</strong></div>';
  }
  let html = '<div class="evidence"><strong>根拠：</strong>';
  for (const e of evidence) {
    const confLabel = e.confirmation === "確定" ? "確認済み" : "未確認";
    const contradictionBadge = e.is_contradiction
      ? ' <span class="contradiction-badge">※未決着の矛盾あり</span>'
      : "";
    html += `<div class="evidence-item">
      <div class="evidence-claim">${escapeHtml(e.claim_text)}${contradictionBadge}</div>
      <div class="evidence-meta">
        主張の確認: ${escapeHtml(confLabel)} ／
        出典: ${escapeHtml(e.record_title)} ／
        ID: <span class="hash">${escapeHtml((e.claim_id || "").slice(0, 8))}</span>
      </div>
      <div class="evidence-excerpt">抜粋: ${escapeHtml(e.excerpt)}</div>
    </div>`;
  }
  html += "</div>";
  return html;
}

// ---------------------------------------------------------------------------
// タスク④: 矛盾カード（未決着の矛盾をスレッドに表示し、人が解決する）
// AIは自動で解決しない。人の決定（置き換える／両方残す／新しい方を却下する）
// だけをAPIに送る。
// ---------------------------------------------------------------------------
async function fetchAllContradictions() {
  try {
    const res = await fetch(`/api/vaults/${vaultId}/contradictions`);
    if (!res.ok) return [];
    return await res.json();
  } catch (e) {
    return [];
  }
}

function renderContradictionCard(link, container) {
  // link: {id, claim_id_a, claim_id_b, claim_a_text, claim_b_text, status, reason}
  const div = document.createElement("div");
  div.className = "contradiction-card";
  div.dataset.contradictionId = link.id;
  const resolved = link.status === "決着済み";
  div.innerHTML =
    `<div class="claim-card-header">矛盾の発見（${resolved ? "決着済み" : "未決着"}）</div>` +
    `<div class="contradiction-claims">` +
    `<div class="contradiction-claim">A: ${escapeHtml(link.claim_a_text || "(取得できませんでした)")}</div>` +
    `<div class="contradiction-claim">B: ${escapeHtml(link.claim_b_text || "(取得できませんでした)")}</div>` +
    `</div>` +
    (link.reason ? `<div class="contradiction-reason">AIの指摘: ${escapeHtml(link.reason)}</div>` : "") +
    (resolved
      ? `<div class="contradiction-result decision-made">決着済み: ${escapeHtml(link.decided_by || "")} が ${escapeHtml(link.decided_at || "")} に解決しました。</div>`
      : "") +
    `<div class="contradiction-actions">` +
    `<button type="button" data-action="replace">置き換える</button>` +
    `<button type="button" data-action="keep_both">両方残す</button>` +
    `<button type="button" data-action="reject_new">新しい方を却下する</button>` +
    `</div>` +
    `<div class="contradiction-result" hidden></div>`;

  const actions = div.querySelector(".contradiction-actions");
  const resultBox = div.querySelector(".contradiction-result");

  // 受け入れ条件i: スレッドを開き直しても決着済みの状態が再現され、
  // 二重に決着できない（決着済みカードはボタンを出さない）。
  if (resolved) {
    actions.hidden = true;
  }

  actions.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      actions.querySelectorAll("button").forEach((b) => (b.disabled = true));
      const res = await fetch(
        `/api/vaults/${vaultId}/contradictions/${link.id}/resolve`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ decision: btn.dataset.action }),
        }
      );
      if (res.ok) {
        const data = await res.json();
        actions.hidden = true;
        resultBox.hidden = false;
        let msg = "決着済み（人が選びました）";
        if (data.decision === "replace") {
          msg += "：古い主張は置き換え済みになり、新しい主張が有効です。";
          if (data.affected_answers && data.affected_answers.length > 0) {
            msg += ` 過去の回答 ${data.affected_answers.length} 件が要再確認です（バックオフィス：台帳 → 要再確認）。`;
          }
        } else if (data.decision === "keep_both") {
          msg += "：両方の主張を有効のまま残します。";
        } else {
          msg += "：新しい方を却下しました。";
        }
        resultBox.textContent = msg;
        resultBox.className = "contradiction-result decision-made";
      } else {
        const data = await res.json().catch(() => null);
        resultBox.hidden = false;
        resultBox.className = "contradiction-result error";
        resultBox.textContent = "解決に失敗しました: " + ((data && data.detail) || res.status);
        actions.querySelectorAll("button").forEach((b) => (b.disabled = false));
      }
    });
  });

  container.appendChild(div);
}

function renderMessage(m) {
  const div = document.createElement("div");
  div.className = `message message-${m.sender === "AI" ? "ai" : "user"}`;
  let html = `<div class="message-sender">${escapeHtml(m.sender)}</div>`;
  html += `<pre class="message-body">${escapeHtml(m.body)}</pre>`;
  if (m.sender === "AI") {
    html += renderEvidence(m.evidence || []);
  }
  html += `<div class="message-time">${escapeHtml(jst(m.created_at))}</div>`;
  div.innerHTML = html;
  return div;
}

// ---------------------------------------------------------------------------
// タスク②-b: システムメッセージ（保存・抽出結果の報告）
// ---------------------------------------------------------------------------
function renderSystemMessage(text) {
  const div = document.createElement("div");
  div.className = "message message-system";
  div.innerHTML =
    `<div class="message-sender">システム</div>` +
    `<pre class="message-body">${escapeHtml(text)}</pre>`;
  return div;
}

// ---------------------------------------------------------------------------
// タスク②-b: 確認カード
// カードの状態（承認済み／却下済み／承認待ち）は候補の status から導く。
// メッセージ本文に状態を焼き込まないため、スレッドを開き直しても
// 正しく再現され、二重に押せない。
// ---------------------------------------------------------------------------
async function fetchCandidateStatuses(candidateIds) {
  // 各候補の状態を都度APIから読む（開き直した後の状態再現に使う）
  const out = {};
  for (const id of candidateIds) {
    try {
      const res = await fetch(`/api/vaults/${vaultId}/candidates/${id}`);
      if (res.ok) {
        const c = await res.json();
        out[id] = c.status;
      } else {
        out[id] = "missing";
      }
    } catch (e) {
      out[id] = "missing";
    }
  }
  return out;
}

function renderCandidateCard(c) {
  // c: {id, claim_text, stage, excerpt, speaker, source_type, status}
  const div = document.createElement("div");
  div.className = "claim-card";
  div.dataset.candidateId = c.id;

  const who = c.speaker || "（不明）";
  div.innerHTML =
    `<div class="claim-card-header">A段階の確認（候補ID: ${escapeHtml(c.id.slice(0, 8))}）</div>` +
    `<div class="claim-card-claim" data-field="claim">${escapeHtml(c.claim_text)}</div>` +
    `<div class="claim-card-meta">抜粋: 「${escapeHtml(c.excerpt)}」 ／ 誰が: ${escapeHtml(who)} ／ 出典種別: ${escapeHtml(c.source_type)}</div>` +
    `<label class="claim-card-edit">主張文を修正:
      <textarea rows="2" data-field="edit-text">${escapeHtml(c.claim_text)}</textarea>
    </label>` +
    `<label class="claim-card-stage">段階:
      <select data-field="stage">
        <option value="A"${c.stage === "A" ? " selected" : ""}>A</option>
        <option value="B"${c.stage === "B" ? " selected" : ""}>B</option>
        <option value="C"${c.stage === "C" ? " selected" : ""}>C</option>
      </select>
    </label>` +
    `<div class="claim-card-actions">
      <button type="button" data-action="approve">承認</button>
      <button type="button" data-action="reject">却下</button>
    </div>` +
    `<div class="claim-card-result" hidden></div>`;

  const actions = div.querySelector(".claim-card-actions");
  const resultBox = div.querySelector(".claim-card-result");
  const editText = div.querySelector('[data-field="edit-text"]');
  const stageSel = div.querySelector('[data-field="stage"]');

  function setDecisionLabel(label) {
    // 承認済み／却下済み表示に差し替え、ボタンを無効化（二重に押せない）
    actions.hidden = true;
    editText.disabled = true;
    stageSel.disabled = true;
    resultBox.hidden = false;
    resultBox.textContent = label;
    resultBox.className = "claim-card-result " +
      (label.indexOf("承認済み") === 0 ? "decision-approved" : "decision-rejected");
  }

  div._setStatus = function (status) {
    if (status === "approved") setDecisionLabel("承認済み（台帳に入りました）");
    else if (status === "rejected") setDecisionLabel("却下済み（台帳には入りません）");
    // pending のときは何もしない（操作可能なまま）
  };

  actions.querySelector('[data-action="approve"]').addEventListener("click", async () => {
    const btn = actions.querySelector('[data-action="approve"]');
    btn.disabled = true;
    const res = await fetch(
      `/api/vaults/${vaultId}/candidates/${c.id}/approve`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          claim_text: editText.value,
          stage: stageSel.value,
        }),
      }
    );
    if (res.ok) {
      const data = await res.json().catch(() => null);
      setDecisionLabel("承認済み（台帳に入りました）");
      // タスク④: A段階承認で矛盾が検出された場合、矛盾カードをスレッドに表示する
      if (data && data.contradictions_created && data.contradictions_created.length > 0) {
        const box = document.getElementById("messages");
        for (const link of data.contradictions_created) {
          renderContradictionCard(link, box);
        }
        box.scrollTop = box.scrollHeight;
      }
      // タスク④（受け入れ条件g）: 矛盾検出AIの失敗は承認を取り消さないが、
      // 「矛盾確認ができなかった」ことを表示する。
      if (data && data.contradiction_check_failed) {
        resultBox.hidden = false;
        resultBox.className = "claim-card-result warning";
        resultBox.textContent =
          "※ 矛盾確認ができませんでした（AI接続の失敗）。承認は完了しています。";
      }
    } else {
      const data = await res.json().catch(() => null);
      resultBox.hidden = false;
      resultBox.className = "claim-card-result error";
      resultBox.textContent = "承認に失敗しました: " + ((data && data.detail) || res.status);
      btn.disabled = false;
    }
  });

  actions.querySelector('[data-action="reject"]').addEventListener("click", async () => {
    const btn = actions.querySelector('[data-action="reject"]');
    btn.disabled = true;
    const res = await fetch(
      `/api/vaults/${vaultId}/candidates/${c.id}/reject`,
      { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }
    );
    if (res.ok) {
      setDecisionLabel("却下済み（台帳には入りません）");
    } else {
      const data = await res.json().catch(() => null);
      resultBox.hidden = false;
      resultBox.className = "claim-card-result error";
      resultBox.textContent = "却下に失敗しました: " + ((data && data.detail) || res.status);
      btn.disabled = false;
    }
  });

  return div;
}

function renderStageBList(candidates) {
  // B段階: 件数と一覧をまとめて表示し、「まとめて承認」ボタンを1つ置く
  const div = document.createElement("div");
  div.className = "claim-card claim-card-batch";
  div.dataset.recordId = candidates[0] ? candidates[0].record_id : "";
  const ids = candidates.map((c) => c.id);
  div.innerHTML =
    `<div class="claim-card-header">B段階の確認（${candidates.length}件）</div>` +
    `<ul class="claim-batch-list">` +
    candidates
      .map(
        (c) =>
          `<li data-candidate-id="${escapeHtml(c.id)}">${escapeHtml(c.claim_text)}（抜粋: 「${escapeHtml(c.excerpt)}」）</li>`
      )
      .join("") +
    `</ul>` +
    `<div class="claim-card-actions"><button type="button" data-action="approve-all">まとめて承認</button></div>` +
    `<div class="claim-card-result" hidden></div>`;

  const actions = div.querySelector(".claim-card-actions");
  const resultBox = div.querySelector(".claim-card-result");
  div._setStatus = function (status) {
    if (status === "approved") {
      actions.hidden = true;
      resultBox.hidden = false;
      resultBox.className = "claim-card-result decision-approved";
      resultBox.textContent = "まとめて承認済み（全件が台帳に入りました）";
    }
  };

  actions.querySelector('[data-action="approve-all"]').addEventListener("click", async () => {
    const btn = actions.querySelector('[data-action="approve-all"]');
    btn.disabled = true;
    const res = await fetch(`/api/vaults/${vaultId}/candidates/bulk-approve`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ candidate_ids: ids }),
    });
    if (res.ok) {
      const data = await res.json();
      resultBox.hidden = false;
      resultBox.className = "claim-card-result decision-approved";
      resultBox.textContent = `${data.approved.length}件をまとめて承認しました。`;
      // 各項目の状態表示も更新
      for (const li of div.querySelectorAll("li[data-candidate-id]")) {
        li.classList.add("batch-approved");
      }
    } else {
      const data = await res.json().catch(() => null);
      resultBox.hidden = false;
      resultBox.className = "claim-card-result error";
      resultBox.textContent = "まとめて承認に失敗しました: " + ((data && data.detail) || res.status);
      btn.disabled = false;
    }
  });

  return div;
}

async function renderExtractionInto(box, recordId, extraction, extractionError) {
  // 抽出結果から候補を読み、カードを並べる。
  // 開き直した場合（extraction が null）は、原記録に紐づく候補をAPIから読み、
  // 候補の status から状態を導いて描き直す（メッセージ本文に状態を焼き込まない）。
  let candidates = [];
  if (extraction && extraction.candidate_ids && extraction.candidate_ids.length > 0) {
    for (const id of extraction.candidate_ids) {
      try {
        const res = await fetch(`/api/vaults/${vaultId}/candidates/${id}`);
        if (res.ok) candidates.push(await res.json());
      } catch (e) {
        // 候補が読めない場合はスキップ
      }
    }
  } else {
    // 開き直し: 原記録に属する全状態の候補を読む
    try {
      const res = await fetch(`/api/vaults/${vaultId}/records/${recordId}/candidates`);
      if (res.ok) candidates = await res.json();
    } catch (e) {
      // 候補が読めない場合はカードを描かない
    }
    // 候補が1件も無く、抽出失敗の理由があれば「再抽出」UIを出す（原記録は残っている）
    if (candidates.length === 0 && extractionError) {
      const errDiv = document.createElement("div");
      errDiv.className = "claim-card extraction-error";
      errDiv.innerHTML =
        `<div class="claim-card-header">抽出に失敗しました</div>` +
        `<div class="error">${escapeHtml(extractionError)}</div>` +
        `<div class="claim-card-actions"><button type="button" data-action="reextract">再抽出</button></div>`;
      errDiv.querySelector('[data-action="reextract"]').addEventListener("click", async () => {
        const b = errDiv.querySelector('[data-action="reextract"]');
        b.disabled = true;
        const status = document.getElementById("chat-status");
        status.textContent = "抽出中…";
        const r2 = await fetch(
          `/api/vaults/${vaultId}/records/${recordId}/reextract`,
          { method: "POST" }
        );
        status.textContent = "";
        b.disabled = false;
        const d2 = await r2.json().catch(() => null);
        if (r2.ok && d2 && d2.extraction) {
          errDiv.remove();
          await renderExtractionInto(box, recordId, d2.extraction, null);
        } else if (d2 && d2.extraction_error) {
          errDiv.querySelector(".error").textContent = d2.extraction_error;
        }
      });
      box.appendChild(errDiv);
      return;
    }
  }
  if (candidates.length === 0) {
    return;
  }
  const aList = candidates.filter((c) => c.stage === "A");
  const bList = candidates.filter((c) => c.stage === "B");
  const cList = candidates.filter((c) => c.stage === "C");

  for (const c of aList) {
    const card = renderCandidateCard(c);
    box.appendChild(card);
    card._setStatus(c.status);
  }
  if (bList.length > 0) {
    const batch = renderStageBList(bList);
    box.appendChild(batch);
    // 全部承認済みなら、開き直した時も「まとめ承認済み」表示にする
    if (bList.every((c) => c.status === "approved")) {
      batch._setStatus("approved");
    }
  }
  if (cList.length > 0) {
    // C段階は件数だけ表示（カードは作らない・承認操作もない）
    const div = document.createElement("div");
    div.className = "claim-card claim-card-c-count";
    div.innerHTML =
      `<div class="claim-card-header">C段階（${cList.length}件）</div>` +
      `<div class="note">雑談・感想・根拠のない推測は、確認カードを作りません（台帳にも入りません）。</div>`;
    box.appendChild(div);
  }
  box.scrollTop = box.scrollHeight;
}

async function openThread(threadId) {
  currentThreadId = threadId;
  await loadThreads();
  const res = await fetch(`/api/vaults/${vaultId}/threads/${threadId}/messages`);
  const messages = await res.json();
  const box = document.getElementById("messages");
  box.innerHTML = "";

  // タスク④: 未決着の矛盾カードをスレッドに表示する（人が選ぶまで未決着のまま）。
  // 受け入れ条件i: 決着済みのカードも状態を再現して表示する（二重決着は
  // サーバー側で拒否され、決着済みカードにはボタンが無い）。
  const links = await fetchAllContradictions();
  for (const link of links) {
    renderContradictionCard(link, box);
  }

  for (const m of messages) {
    if (m.sender === "システム") {
      // システムメッセージを表示
      box.appendChild(renderSystemMessage(m.body));

      // evidence に record_id が含まれていれば、確認カードを再現する
      // （カードの状態は候補の status から導く。メッセージ本文に状態は焼き込まない）
      if (m.evidence && m.evidence.length > 0 && m.evidence[0].record_id) {
        const recordId = m.evidence[0].record_id;
        const extractionError = m.evidence[0].extraction_error || null;
        await renderExtractionInto(box, recordId, null, extractionError);
      }
    } else {
      box.appendChild(renderMessage(m));
    }
  }
  box.scrollTop = box.scrollHeight;
}

// ---------------------------------------------------------------------------
// 送信。失敗時は入力が消えず、理由が表示される。
// ---------------------------------------------------------------------------
document.getElementById("chat-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const status = document.getElementById("chat-status");
  const err = document.getElementById("chat-error");
  err.textContent = "";
  if (!currentThreadId) {
    err.textContent = "先にスレッドを作成してください。";
    return;
  }
  const input = document.getElementById("chat-input");
  const question = input.value; // 失敗時用に控える（消さない）
  if (!question.trim()) return;

  const sendBtn = document.getElementById("chat-send-btn");
  sendBtn.disabled = true;
  status.textContent = "考え中…";

  try {
    const res = await fetch(`/api/vaults/${vaultId}/threads/${currentThreadId}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => null);
      err.textContent = "送信に失敗しました: " + ((data && data.detail) || res.status);
      return; // 入力は消さない
    }
    const data = await res.json();
    // 質問と回答をメッセージ欄に追記する（保存された内容そのまま）
    const box = document.getElementById("messages");
    box.appendChild(renderMessage(data.user_message));
    box.appendChild(renderMessage(data.ai_message));
    box.scrollTop = box.scrollHeight;
    input.value = ""; // 成功した場合のみ入力を消す
  } catch (netErr) {
    err.textContent = "送信に失敗しました: " + netErr.message;
  } finally {
    status.textContent = "";
    sendBtn.disabled = false;
  }
});

// ---------------------------------------------------------------------------
// タスク②-b: 資料投入フォーム（折りたたみ可）。投入 → 保存 → AI抽出 →
// システムメッセージ＋確認カードをスレッド内に表示する。
// 拒否されたら入力は全部画面に残り、理由が1回だけ表示される。
// 成功したときだけフォームが空になる。
// ---------------------------------------------------------------------------
document.getElementById("ingest-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = document.getElementById("ingest-msg");
  msg.textContent = "";

  if (!currentThreadId) {
    msg.textContent = "先にスレッドを作成してください（投入先のスレッドがありません）。";
    return;
  }

  // 拒否時用にまず値を控える（入力は消さない）
  const payload = {
    title: document.getElementById("i-title").value,
    kind: document.getElementById("i-kind").value,
    body: document.getElementById("i-body").value,
    source_note: "",
    permission_confirmed: document.getElementById("i-permission").checked,
    permission_basis: document.getElementById("i-basis").value,
    thread_id: currentThreadId,  // システムメッセージ保存用
  };

  const btn = document.getElementById("ingest-btn");
  btn.disabled = true;
  const status = document.getElementById("chat-status");
  status.textContent = "保存しました。抽出中…";

  let res;
  let data = null;
  try {
    res = await fetch(`/api/vaults/${vaultId}/ingest`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    data = await res.json().catch(() => null);
  } catch (networkErr) {
    msg.textContent = "投入に失敗しました（サーバーとの通信に失敗）: " + networkErr;
    status.textContent = "";
    btn.disabled = false;
    return;
  }

  status.textContent = "";
  btn.disabled = false;

  if (!res.ok) {
    // 保存拒否（投入許可 unchecked など）: 入力は全部残し、理由は1回だけ表示
    const reason = (data && data.detail) || `サーバーが拒否しました（HTTP ${res.status}）`;
    msg.textContent = reason;
    return;
  }

  // 成功: フォームを空にする（このときだけ）
  e.target.reset();
  msg.textContent = "";

  const record = data.record;
  const extraction = data.extraction;
  const box = document.getElementById("messages");

  // システムメッセージはサーバー側で保存されているので、そのまま描画する
  if (data.system_message) {
    box.appendChild(renderSystemMessage(data.system_message.body));
  }

  if (extraction && extraction.candidate_ids.length > 0) {
    await renderExtractionInto(box, record.id, extraction);
  } else if (data.extraction_error) {
    // 抽出失敗: 原記録は残っている。理由と再抽出ボタンを出す
    const errDiv = document.createElement("div");
    errDiv.className = "claim-card extraction-error";
    errDiv.innerHTML =
      `<div class="claim-card-header">抽出に失敗しました</div>` +
      `<div class="error">${escapeHtml(data.extraction_error)}</div>` +
      `<div class="claim-card-actions"><button type="button" data-action="reextract">再抽出</button></div>`;
    errDiv.querySelector('[data-action="reextract"]').addEventListener("click", async () => {
      const b = errDiv.querySelector('[data-action="reextract"]');
      b.disabled = true;
      status.textContent = "抽出中…";
      const r2 = await fetch(
        `/api/vaults/${vaultId}/records/${record.id}/reextract`,
        { method: "POST" }
      );
      status.textContent = "";
      b.disabled = false;
      const d2 = await r2.json().catch(() => null);
      if (r2.ok && d2 && d2.extraction) {
        errDiv.remove();
        await renderExtractionInto(box, record.id, d2.extraction);
      } else if (d2 && d2.extraction_error) {
        errDiv.querySelector(".error").textContent = d2.extraction_error;
      }
    });
    box.appendChild(errDiv);
  }
  box.scrollTop = box.scrollHeight;
});

(async function init() {
  await loadVault();
  await loadThreads();
})();