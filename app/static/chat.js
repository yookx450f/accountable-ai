// タスク③: チャット画面。
// 左にスレッド一覧（新規スレッド作成ボタン付き）、中央にメッセージの流れ、
// 下に入力欄と送信ボタン。メッセージは追記のみ（編集・削除の手段は作らない）。
// AIの回答の下には「根拠」を表示する（保存された写しから再現する）。

const pathParts = window.location.pathname.split("/");
const vaultId = decodeURIComponent(pathParts[2]);
document.getElementById("backlink").href = `/vaults/${vaultId}/page`;

let currentThreadId = null;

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
  // 原記録タイトル）をそのまま表示する。
  if (!evidence || evidence.length === 0) {
    return '<div class="evidence"><strong>根拠：なし（記録からは決められない）</strong></div>';
  }
  let html = '<div class="evidence"><strong>根拠：</strong>';
  for (const e of evidence) {
    html += `<div class="evidence-item">
      <div class="evidence-claim">${escapeHtml(e.claim_text)}</div>
      <div class="evidence-meta">
        確認状態: ${escapeHtml(e.confirmation)} ／
        出典: ${escapeHtml(e.record_title)} ／
        ID: <span class="hash">${escapeHtml(e.claim_id)}</span>
      </div>
      <div class="evidence-excerpt">抜粋: ${escapeHtml(e.excerpt)}</div>
    </div>`;
  }
  html += "</div>";
  return html;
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

async function openThread(threadId) {
  currentThreadId = threadId;
  await loadThreads();
  const res = await fetch(`/api/vaults/${vaultId}/threads/${threadId}/messages`);
  const messages = await res.json();
  const box = document.getElementById("messages");
  box.innerHTML = "";
  for (const m of messages) {
    box.appendChild(renderMessage(m));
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

(async function init() {
  await loadVault();
  await loadThreads();
})();