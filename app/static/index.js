async function loadVaults() {
  const res = await fetch("/api/vaults");
  const vaults = await res.json();
  const ul = document.getElementById("vault-list");
  ul.innerHTML = "";
  for (const v of vaults) {
    const li = document.createElement("li");
    // 日常導線: チャット画面。台帳・原記録は裏画面へのリンクとして残す。
    const a = document.createElement("a");
    a.href = `/vaults/${v.id}/chat`;
    a.textContent = `${v.name} — チャット`;
    const back = document.createElement("a");
    back.href = `/vaults/${v.id}/page`;
    back.textContent = "（台帳・原記録（裏画面））";
    back.className = "note";
    li.appendChild(a);
    li.appendChild(document.createTextNode(" "));
    li.appendChild(back);
    ul.appendChild(li);
  }
}

document.getElementById("vault-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = document.getElementById("vault-form-msg");
  msg.textContent = "";
  const res = await fetch("/api/vaults", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: document.getElementById("v-name").value,
      retention_policy: document.getElementById("v-retention").value,
      permission_note: document.getElementById("v-permission").value,
    }),
  });
  if (!res.ok) {
    const err = await res.json();
    msg.textContent = "作成に失敗しました: " + (err.detail || res.status);
    msg.className = "error";
    return;
  }
  msg.textContent = "保管庫を作成しました。";
  msg.className = "";
  e.target.reset();
  loadVaults();
});

loadVaults();
