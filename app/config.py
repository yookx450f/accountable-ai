"""サーバー設定。不変条件3: サーバーは 127.0.0.1 でのみ待ち受ける。"""

HOST = "127.0.0.1"
PORT = 8787

# 保管庫ごとのDBを置くディレクトリ（プロジェクト直下）
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULTS_DIR = os.path.join(BASE_DIR, "vaults")
