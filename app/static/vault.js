const pathParts = window.location.pathname.split("/");
const vaultId = decodeURIComponent(pathParts[2]);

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
    tr.insertAdjacentHTML("beforeend", `<td>${r.kind}</td><td>${r.created_at}</td><td class="hash">${r.hash_prefix}</td>`);
    tbody.appendChild(tr);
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
    <p>投入日時: ${escapeHtml(r.created_at)}</p>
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
    .split(QUOT).join('&quot;');
}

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
    // 保存拒否: 入力はそのまま残し、理由を表示する
    const reason =
      (data && data.detail) ||
      `サーバーが保存を拒否しました（HTTP ${res.status}）`;
    msg.textContent = "保存を拒否しました: " + reason;
    return;
  }

  // 保存成功したときだけ、フォームを空にして一覧へ追加する
  e.target.reset();
  msg.textContent = "";
  msg.className = "";
  loadRecords();
  showDetail(data.id);
});

loadVault();
loadRecords();
