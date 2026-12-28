"""サーバー設定。不変条件3: サーバーは 127.0.0.1 でのみ待ち受ける。"""

HOST = "127.0.0.1"
PORT = 8787

# 保管庫ごとのDBを置くディレクトリ（プロジェクト直下）。
# テストや実サーバー確認では ACCOUNTABLE_VAULTS_DIR 環境変数で一時フォルダに
# 差し替えられる（本物の vaults/ に保管庫が増えないようにする）。
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULTS_DIR = os.environ.get(
    "ACCOUNTABLE_VAULTS_DIR", os.path.join(BASE_DIR, "vaults")
)

# タスク③: AI接続（oMLXのOpenAI互換API）。不変条件: 秘密は環境変数から読む。
# コード・DB・Gitには置かない。Ollama等に変える場合は環境変数だけ替えればよい。
OMLX_BASE_URL = os.environ.get("OMLX_BASE_URL", "http://127.0.0.1:8000/v1")
OMLX_MODEL = os.environ.get("OMLX_MODEL", "Qwen4-35B-A3B-oQ4e-mtp")
# APIキーはOMLX_API_KEY環境変数から読む。既定値は持たない（秘密を置かない）。
