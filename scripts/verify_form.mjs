// 受け入れ確認: 投入フォームのケース1・2を、実サーバー(127.0.0.1:8787)に対して確認する。
// 使い方: node scripts/verify_form.mjs
// 依存: jsdom（なければ npm i jsdom で取得するか、ブラウザでの手動確認に置き換える）

// jsdom を /tmp にインストールして使う（プロジェクト本体には依存を追加しない）
const { JSDOM } = await import("/tmp/node_modules/jsdom/lib/api.js");

const BASE = "http://127.0.0.1:8787";

// 1. 保管庫を作成
const vaultRes = await fetch(`${BASE}/api/vaults`, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify({
    name: "フォーム確認保管庫",
    retention_policy: "確認後手動整理",
    permission_note: "ローカル自動確認",
  }),
});
if (!vaultRes.ok) throw new Error("保管庫作成失敗: " + vaultRes.status);
const vault = await vaultRes.json();
console.log("保管庫作成:", vault.id);

// 2. jsdomでvault.htmlを読み込み、fetchをnodeのfetchに差し替えて実行
const pageRes = await fetch(`${BASE}/vaults/${vault.id}/page`);
const html = await pageRes.text();
const dom = new JSDOM(html, { url: `${BASE}/vaults/${vault.id}/page` });
const { window } = dom;
window.fetch = (url, opts) =>
  fetch(url.startsWith("http") ? url : BASE + url, opts);

const script = await fetch(`${BASE}/static/vault.js`).then((r) => r.text());
const vm = await import("node:vm");
const context = vm.createContext({
  document: window.document,
  fetch: window.fetch,
  setTimeout,
  console,
  Event: window.Event,
});
vm.runInContext(
  `var window = { location: { pathname: "/vaults/${vault.id}/page" } };\n${script}`,
  context
);
await new Promise((r) => setTimeout(r, 300)); // 初期ロード待ち

const doc = window.document;

// --- ケース1: チェック無しで保存 ---
doc.getElementById("r-title").value = "ケース1タイトル";
doc.getElementById("r-kind").value = "資料";
doc.getElementById("r-body").value = "ケース1本文。チェック無し。";
doc.getElementById("r-source").value = "ケース1出典";
doc.getElementById("r-permission").checked = false;
doc.getElementById("r-basis").value = "ケース1根拠";

doc.getElementById("record-form").dispatchEvent(
  new window.Event("submit", { bubbles: true, cancelable: true })
);
await new Promise((r) => setTimeout(r, 500));

const msg1 = doc.getElementById("record-form-msg").textContent;
const case1 = {
  reasonShown: msg1.includes("拒否") && msg1.includes("許可"),
  titleKept: doc.getElementById("r-title").value === "ケース1タイトル",
  kindKept: doc.getElementById("r-kind").value === "資料",
  bodyKept: doc.getElementById("r-body").value === "ケース1本文。チェック無し。",
  sourceKept: doc.getElementById("r-source").value === "ケース1出典",
  basisKept: doc.getElementById("r-basis").value === "ケース1根拠",
};
const listRes1 = await fetch(`${BASE}/api/vaults/${vault.id}/records`);
const records1 = await listRes1.json();
case1.notAddedToList = records1.length === 0;
console.log("ケース1（拒否）:", JSON.stringify(case1, null, 2));
console.log("ケース1 表示理由:", msg1);

// --- ケース2: そのままチェックを入れて保存 ---
doc.getElementById("r-permission").checked = true;
doc.getElementById("record-form").dispatchEvent(
  new window.Event("submit", { bubbles: true, cancelable: true })
);
await new Promise((r) => setTimeout(r, 500));

const case2 = {
  formCleared:
    doc.getElementById("r-title").value === "" &&
    doc.getElementById("r-body").value === "",
};
const listRes2 = await fetch(`${BASE}/api/vaults/${vault.id}/records`);
const records2 = await listRes2.json();
case2.addedToList = records2.length === 1;
console.log("ケース2（成功）:", JSON.stringify(case2, null, 2));

const allPass =
  Object.values(case1).every(Boolean) && Object.values(case2).every(Boolean);
console.log(allPass ? "RESULT: PASS" : "RESULT: FAIL");
process.exit(allPass ? 0 : 1);
