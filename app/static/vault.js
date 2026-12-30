const pathParts = window.location.pathname.split("/");
const vaultId = decodeURIComponent(pathParts[2]);

// ---------------------------------------------------------------------------
// 日時の表示：保存値はUTC ISO-8601（一意に定まる形）。表示だけ日本時間にする。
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

async function loadVault() {
  const res = await fetch(`/api/vaults/${vaultId}`);
  if (!res.ok) {
    document.getElementById("vault-title").textContent = "保管庫が見つかりません";
    return;
  }
  const v = await res.json();
  document.getElementById("vault-title").textContent = v.name;
}

async function loadRecords() {
  const res = await fetch(`/api/vaults/${vaultId}/records`);
  const records = await res.json();
  const tbody = document.getElementById("record-list");
  tbody.innerHTML = "";
  for (const r of records) {
    const tr = document.createElement("tr");
    const tdTitle = document.createElement("td");
    const a = document.createElement("a");
    a.href = "#";
    a.textContent = r.title;
    a.addEventListener("click", (e) => {
      e.preventDefault();
      showDetail(r.id);
    });
    tdTitle.appendChild(a);
    tr.appendChild(tdTitle);
    tr.insertAdjacentHTML(
      "beforeend",
      `<td>${r.kind}</td><td>${jst(r.created_at)}</td><td class="hash">${r.hash_prefix}</td>`
    );
    tbody.appendChild(tr);
  }
  // 候補登録フォームの原記録セレクトも更新する
  const sel = document.getElementById("c-record");
  sel.innerHTML = '<option value="">（選択してください）</option>';
  for (const r of records) {
    const opt = document.createElement("option");
    opt.value = r.id;
    opt.textContent = r.title;
    sel.appendChild(opt);
  }
}

async function showDetail(recordId) {
  const res = await fetch(`/api/vaults/${vaultId}/records/${recordId}`);
  if (!res.ok) return;
  const r = await res.json();
  const section = document.getElementById("record-detail-section");
  const detail = document.getElementById("record-detail");
  const match = r.hash_matches ? "一致 ✅" : "不一致 ❌";
  detail.innerHTML = `
    <h3>${escapeHtml(r.title)}（${escapeHtml(r.kind)}）</h3>
    <p>投入日時: ${escapeHtml(jst(r.created_at))}</p>
    <h4>本文</h4>
    <pre class="body">${escapeHtml(r.body)}</pre>
    <p>出典メモ: ${escapeHtml(r.source_note || "（なし）")}</p>
    <p>許可確認: ${r.permission_confirmed ? "確認済み" : "未確認"} ／ 根拠: ${escapeHtml(r.permission_basis || "（なし）")}</p>
    <p>SHA-256ハッシュ全文: <span class="hash">${escapeHtml(r.body_hash)}</span></p>
    <p>詳細表示時の再計算: <strong>${match}</strong></p>
  `;
  section.hidden = false;
}

function escapeHtml(s) {
  var QUOT = String.fromCharCode(34);
  return String(s)
    .split('&').join('&')
    .split('<').join('<')
    .split('>').join('>')
    .split(QUOT).join('"');
}

// ---------------------------------------------------------------------------
// 原記録の投入（タスク①）
// ---------------------------------------------------------------------------
document.getElementById("record-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = document.getElementById("record-form-msg");
  msg.textContent = "";
  msg.className = "error";

  // 拒否された場合でも入力内容を保持するため、まず値を控える
  const snapshot = {
    title: document.getElementById("r-title").value,
    kind: document.getElementById("r-kind").value,
    body: document.getElementById("r-body").value,
    source_note: document.getElementById("r-source").value,
    permission_confirmed: document.getElementById("r-permission").checked,
    permission_basis: document.getElementById("r-basis").value,
  };

  let res;
  let data = null;
  try {
    res = await fetch(`/api/vaults/${vaultId}/records`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(snapshot),
    });
    data = await res.json().catch(() => null);
  } catch (networkErr) {
    // サーバー側のエラー（通信断など）でも入力は消さない
    msg.textContent = "保存に失敗しました（サーバーとの通信に失敗）: " + networkErr;
    return;
  }

  if (!res.ok) {
    // 保存拒否: 入力はそのまま残し、理由は1回だけ表示する（重複しない）
    msg.textContent = (data && data.detail) || `保存を拒否しました（HTTP ${res.status}）`;
    return;
  }

  // 保存成功したときだけ、フォームを空にして一覧へ追加する
  e.target.reset();
  msg.textContent = "";
  msg.className = "";
  loadRecords();
  showDetail(data.id);
});

// ---------------------------------------------------------------------------
// タスク②-a: 候補の登録
// ---------------------------------------------------------------------------
document.getElementById("candidate-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = document.getElementById("candidate-form-msg");
  msg.textContent = "";
  msg.className = "error";

  // 拒否されても入力を消さないため、まず値を控える
  const snapshot = {
    claim_text: document.getElementById("c-text").value,
    stage: document.getElementById("c-stage").value,
    record_id: document.getElementById("c-record").value,
    excerpt: document.getElementById("c-excerpt").value,
    speaker: document.getElementById("c-speaker").value,
    occurred_at: document.getElementById("c-occurred").value,
    source_type: document.getElementById("c-source-type").value,
  };

  let res;
  let data = null;
  try {
    res = await fetch(`/api/vaults/${vaultId}/candidates`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(snapshot),
    });
    data = await res.json().catch(() => null);
  } catch (networkErr) {
    msg.textContent = "登録に失敗しました（サーバーとの通信に失敗）: " + networkErr;
    return;
  }

  if (!res.ok) {
    // 登録拒否（例: 抜粋が本文に無い）: 入力はそのまま残し、理由を表示する
    const reason =
      (data && data.detail) ||
      `サーバーが登録を拒否しました（HTTP ${res.status}）`;
    msg.textContent = "候補登録を拒否しました: " + reason;
    return;
  }

  // 登録成功したときだけフォームを空にする
  e.target.reset();
  msg.textContent = "";
  msg.className = "";
  loadCandidates();
});

// ---------------------------------------------------------------------------
// タスク②-a: 候補一覧（段階ごと）
// ---------------------------------------------------------------------------
function candidateRow(c, withCheckbox) {
  const tr = document.createElement("tr");
  const who = c.speaker || "（不明）";
  const when = c.occurred_at || "（不明）";
  const meta = `${escapeHtml(who)} ・ ${escapeHtml(when)}`;
  const source = `${escapeHtml(c.record_title)} ／ 「${escapeHtml(c.excerpt)}」`;

  if (withCheckbox) {
    const tdCheck = document.createElement("td");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = true; // 既定で全てチェック済み
    cb.dataset.candidateId = c.id;
    cb.className = "b-check";
    tdCheck.appendChild(cb);
    tr.appendChild(tdCheck);
  }

  const tdText = document.createElement("td");
  const ta = document.createElement("textarea");
  ta.rows = 2;
  ta.value = c.claim_text;
  ta.className = "c-edit";
  ta.dataset.candidateId = c.id;
  tdText.appendChild(ta);
  tr.appendChild(tdText);

  tr.insertAdjacentHTML(
    "beforeend",
    `<td>${source}</td><td>${meta}</td><td>${escapeHtml(c.source_type)}</td>`
  );

  const tdOps = document.createElement("td");

  // 段階変更（どの段階でも承認前変えられる）
  const stageSel = document.createElement("select");
  stageSel.className = "c-stage";
  stageSel.dataset.candidateId = c.id;
  for (const s of ["A", "B", "C"]) {
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = s;
    if (s === c.stage) opt.selected = true;
    stageSel.appendChild(opt);
  }
  tdOps.appendChild(stageSel);

  // 確認状態（既定は確定。承認時に未確認も選べる）
  const confirmSel = document.createElement("select");
  confirmSel.className = "c-confirm";
  confirmSel.dataset.candidateId = c.id;
  for (const s of ["確定", "未確認"]) {
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = s;
    confirmSel.appendChild(opt);
  }
  tdOps.appendChild(confirmSel);

  const btnApprove = document.createElement("button");
  btnApprove.type = "button";
  btnApprove.textContent = "承認";
  btnApprove.addEventListener("click", async () => {
    const text = tdText.querySelector("textarea").value;
    const stage = stageSel.value;
    const confirmation = confirmSel.value;
    await apiPost(`/api/vaults/${vaultId}/candidates/${c.id}/approve`, {
      claim_text: text,
      stage,
      confirmation,
    });
    loadCandidates();
    loadLedger();
  });
  tdOps.appendChild(btnApprove);

  const btnReject = document.createElement("button");
  btnReject.type = "button";
  btnReject.textContent = "却下";
  btnReject.addEventListener("click", async () => {
    await apiPost(`/api/vaults/${vaultId}/candidates/${c.id}/reject`, {});
    loadCandidates();
  });
  tdOps.appendChild(btnReject);

  const btnExclude = document.createElement("button");
  btnExclude.type = "button";
  btnExclude.textContent = "台帳に入れない";
  btnExclude.addEventListener("click", async () => {
    await apiPost(`/api/vaults/${vaultId}/candidates/${c.id}/exclude`, {});
    loadCandidates();
    loadLedger();
  });
  tdOps.appendChild(btnExclude);

  tr.appendChild(tdOps);
  return tr;
}

async function apiPost(url, payload) {
  const msg = document.getElementById("candidates-msg");
  let res;
  let data = null;
  try {
    res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    data = await res.json().catch(() => null);
  } catch (networkErr) {
    msg.textContent = "通信に失敗しました: " + networkErr;
    return null;
  }
  if (!res.ok) {
    const reason = (data && data.detail) || `サーバーが拒否しました（HTTP ${res.status}）`;
    msg.textContent = "拒否されました: " + reason;
    return null;
  }
  msg.textContent = "";
  return data;
}

async function loadCandidates() {
  const res = await fetch(`/api/vaults/${vaultId}/candidates`);
  const candidates = await res.json();
  const tbA = document.getElementById("candidates-a");
  const tbB = document.getElementById("candidates-b");
  const tbC = document.getElementById("candidates-c");
  tbA.innerHTML = "";
  tbB.innerHTML = "";
  tbC.innerHTML = "";
  for (const c of candidates) {
    if (c.stage === "A") {
      tbA.appendChild(candidateRow(c, false));
    } else if (c.stage === "B") {
      tbB.appendChild(candidateRow(c, true));
    } else {
      tbC.appendChild(candidateRow(c, false));
    }
  }
}

// B段階のまとめて承認
document.getElementById("bulk-approve-btn").addEventListener("click", async () => {
  const checks = document.querySelectorAll(".b-check:checked");
  const ids = Array.from(checks).map((cb) => cb.dataset.candidateId);
  if (ids.length === 0) {
    document.getElementById("candidates-msg").textContent =
      "チェックされた候補がありません。";
    return;
  }
  const data = await apiPost(`/api/vaults/${vaultId}/candidates/bulk-approve`, {
    candidate_ids: ids,
    confirmation: "確定",
  });
  if (data) {
    document.getElementById("candidates-msg").textContent =
      `${data.approved.length}件を承認しました。外した候補は承認待ちに残ります。`;
  }
  loadCandidates();
  loadLedger();
});

// ---------------------------------------------------------------------------
// タスク②-a: 台帳一覧。タスク④: 既定は有効な主張だけ。
// 「置き換え済みも見る」で履歴（置き換え前の主張）も表示する。
// 各行に「訂正」ボタンを付け、手動訂正できる。
// ---------------------------------------------------------------------------
let ledgerIncludeSuperseded = false;

async function loadLedger() {
  const res = await fetch(
    `/api/vaults/${vaultId}/ledger?include_superseded=${ledgerIncludeSuperseded}`
  );
  const entries = await res.json();
  const tbody = document.getElementById("ledger-list");
  tbody.innerHTML = "";
  for (const e of entries) {
    const who = e.speaker || "（不明）";
    const when = e.occurred_at || "（不明）";
    const tr = document.createElement("tr");
    let textCell = escapeHtml(e.claim_text);
    if (e.edited && e.original_candidate_text) {
      textCell += `<details><summary>元の候補文面を見る</summary>${escapeHtml(e.original_candidate_text)}</details>`;
    }
    if (e.status === "置き換え済み") {
      textCell +=
        `<div class="superseded-note">置き換え済み（${escapeHtml(e.superseded_at || "")}）` +
        `理由: ${escapeHtml(e.superseded_reason || "（理由なし）")} ／ 決めた人: ${escapeHtml(e.superseded_by || "（不明）")}</div>`;
    }
    tr.innerHTML = `
      <td>${textCell}</td>
      <td>${escapeHtml(e.stage)}</td>
      <td>${escapeHtml(who)} ・ ${escapeHtml(when)}</td>
      <td>${escapeHtml(e.record_title)} ／ 「${escapeHtml(e.excerpt)}」</td>
      <td>${escapeHtml(e.source_type)}</td>
      <td>${escapeHtml(e.confirmation)}</td>
      <td>${escapeHtml(e.approved_by)}</td>
      <td>${jst(e.approved_at)}</td>
      <td class="ops"></td>
    `;
    const ops = tr.querySelector(".ops");
    if (e.status === "有効") {
      // 手動訂正: 元の主張を置き換え、新しい主張を作る（元は履歴として残る）
      const btnCorrect = document.createElement("button");
      btnCorrect.type = "button";
      btnCorrect.textContent = "訂正";
      btnCorrect.addEventListener("click", () => openCorrectionForm(e, ops));
      ops.appendChild(btnCorrect);
    }
    tbody.appendChild(tr);
  }
}

function openCorrectionForm(entry, opsCell) {
  // 手動訂正フォーム（インライン）。文面と理由を入力して送信する。
  opsCell.innerHTML = "";
  const form = document.createElement("div");
  form.className = "correction-form";
  form.innerHTML =
    `<label>新しい主張文: <textarea rows="2"></textarea></label>` +
    `<label>訂正の理由: <input type="text" /></label>` +
    `<button type="button" data-action="submit">訂正する</button>` +
    `<button type="button" data-action="cancel">キャンセル</button>` +
    `<div class="correction-msg"></div>`;
  opsCell.appendChild(form);
  const textarea = form.querySelector("textarea");
  const reasonInput = form.querySelector('input[type="text"]');
  const msgBox = form.querySelector(".correction-msg");
  form.querySelector('[data-action="cancel"]').addEventListener("click", () => loadLedger());
  form.querySelector('[data-action="submit"]').addEventListener("click", async () => {
    const data = await apiPost(`/api/vaults/${vaultId}/ledger/${entry.id}/correct`, {
      new_claim_text: textarea.value,
      reason: reasonInput.value,
    });
    if (!data) {
      msgBox.textContent = document.getElementById("candidates-msg").textContent;
      return;
    }
    msgBox.textContent =
      "訂正しました。元の主張は置き換え済みとして残ります。" +
      (data.affected_answers && data.affected_answers.length > 0
        ? ` 過去の回答 ${data.affected_answers.length} 件が要再確認です。`
        : "");
    loadLedger();
  });
}

// 「置き換え済みも見る」トグル
const ledgerToggle = document.getElementById("ledger-superseded-toggle");
if (ledgerToggle) {
  ledgerToggle.addEventListener("change", () => {
    ledgerIncludeSuperseded = ledgerToggle.checked;
    loadLedger();
  });
}

// ---------------------------------------------------------------------------
// タスク④: 要再確認リスト（訂正・置き換えで影響を受けた過去の回答）
// 回答本文と根拠の写しは書き換えない。「要再確認」の印だけを付ける。
// ---------------------------------------------------------------------------
async function loadRecheckList() {
  const section = document.getElementById("recheck-section");
  const list = document.getElementById("recheck-list");
  if (!section || !list) return;
  try {
    // 置き換え済みの主張を除外すると、まさに再確認が必要な影響一覧が消えるため
    // 置き換え済みも含めて取得する（受け入れ条件f）。
    const res = await fetch(`/api/vaults/${vaultId}/ledger?include_superseded=true`);
    const entries = await res.json();
    list.innerHTML = "";
    let any = false;
    for (const e of entries) {
      const r = await fetch(`/api/vaults/${vaultId}/ledger/${e.id}/recheck`);
      if (!r.ok) continue;
      const affected = await r.json();
      for (const a of affected) {
        // 再確認済みは未確認一覧から除外する（マーク自体は保持する）
        if (a.marked) continue;
        any = true;
        const li = document.createElement("li");
        li.innerHTML =
          `<div>主張「${escapeHtml(e.claim_text)}」を根拠にした回答（${escapeHtml(jst(a.created_at))}）</div>` +
          `<div class="note">質問: ${escapeHtml(a.question || "（不明）")}</div>`;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = "再確認済みにする";
        btn.addEventListener("click", async () => {
          await apiPost(`/api/vaults/${vaultId}/recheck-marks`, {
            claim_id: e.id,
            message_id: a.message_id,
          });
          loadRecheckList();
        });
        li.appendChild(btn);
        list.appendChild(li);
      }
    }
    section.hidden = !any;
    const empty = document.getElementById("recheck-empty");
    if (empty) empty.hidden = any;
  } catch (err) {
    // 取得失敗時は無視（他セクションは動くまま）
  }
}

loadVault();
loadRecords();
loadCandidates();
loadLedger();
loadRecheckList();
