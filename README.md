# 責任を持つAI MVP — 保管庫と原記録保存

「責任を持つAI」MVPの最初の実装。このリポジトリの範囲は **保管庫（vault）と原記録（record）の保存だけ** です。

## 起動方法

サーバーは **127.0.0.1:8787** のみで待ち受けます（LAN公開しません）。

```sh
# 初回のみ
pip install -r requirements.txt

# 起動（プロジェクト直下で）
python run.py
# または
uvicorn app.main:app --host 127.0.0.1 --port 8787
```

ブラウザで http://127.0.0.1:8787/ を開きます。

## テストの実行方法

```sh
pip install -r requirements-dev.txt
pytest tests/ -v
```

`tests/test_live_server.py` は実際にuvicornをサブプロセスで起動し、HTTP 200を確認します（ポート8790を使用）。

## このタスクの範囲

- 保管庫の作成と一覧（保管庫名・保持方針・投入許可の確認メモ、IDはUUID）
- 保管庫ページ（原記録一覧：タイトル・種類・投入日時・ハッシュ先頭8文字）
- 原記録の投入フォーム（タイトル・種類・本文・出典メモ・投入許可チェックと根拠メモ）
- 原記録の詳細表示（本文そのまま・投入日時・出典メモ・許可確認の記録・SHA-256ハッシュ全文と再計算一致の確認）
- 原記録は保管庫ごとのSQLiteファイル（`vaults/<保管庫ID>/vault.db`）に保存。本文もDB内。
- 不変条件:
  1. 原記録はUPDATE・DELETE不可（DBトリガーで禁止。API・画面にも更新/削除手段なし）
  2. 保管庫同士は分離（保管庫ごとにDBファイルが分かれる）
  3. サーバーは127.0.0.1のみ
  4. 投入許可チェック無い原記録は保存拒否

## 範囲外（このタスクでは作らない）

- AI（oMLX / Ollama）への接続
- 主張の抽出・主張台帳
- 検索・埋め込み
- 暗号化（将来、保管庫ごとの暗号化を入れるため本文はDB内に集約済み）
- 保管庫の削除・書き出し
- ログイン・認証
- クラウド同期

## 技術構成

- Python 3 + FastAPI + uvicorn
- SQLite（標準ライブラリ sqlite3）
- 画面は素のHTML/CSS/JavaScript（ビルド工程なし）
- テストは pytest（`requirements.txt` と `requirements-dev.txt` を分離）
