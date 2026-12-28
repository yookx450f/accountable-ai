"""受け入れ条件 g: 実際にサーバーを起動してHTTP 200を確認する。

uvicorn を subprocess で起動し、httpx でリクエストする。
本物の vaults/ に保管庫を作らないため、サーバーには
ACCOUNTABLE_VAULTS_DIR=一時フォルダ を渡して起動する。
"""

import os
import socket
import subprocess
import sys
import time

import pytest

FREE_PORT = 8790


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    if not _port_free(FREE_PORT):
        pytest.skip(f"port {FREE_PORT} already in use")
    # 本物の vaults/ を汚さないよう、一時フォルダを保管庫の置場として渡す
    vaults_dir = tmp_path_factory.mktemp("live_vaults") / "vaults"
    env = dict(os.environ)
    env["ACCOUNTABLE_VAULTS_DIR"] = str(vaults_dir)
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(FREE_PORT),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    # 起動待ち
    for _ in range(50):
        if not _port_free(FREE_PORT):
            break
        time.sleep(0.2)
    yield f"http://127.0.0.1:{FREE_PORT}"
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def test_g_pages_return_200(live_server):
    import httpx

    with httpx.Client(base_url=live_server, timeout=10) as c:
        # 作成した保管庫・原記録を使うため、まずAPIで作成
        v = c.post(
            "/api/vaults",
            json={
                "name": "起動確認保管庫",
                "retention_policy": "確認後削除（手動）",
                "permission_note": "テスト実行環境での確認",
            },
        )
        assert v.status_code == 201
        vault_id = v.json()["id"]

        r = c.post(
            f"/api/vaults/{vault_id}/records",
            json={
                "title": "起動確認メモ",
                "kind": "資料",
                "body": "これは受け入れ条件gの確認用本文です。",
                "source_note": "pytest",
                "permission_confirmed": True,
                "permission_basis": "自動テスト",
            },
        )
        assert r.status_code == 201
        record_id = r.json()["id"]

        # トップページ
        res = c.get("/")
        assert res.status_code == 200

        # 保管庫ページ
        res = c.get(f"/vaults/{vault_id}/page")
        assert res.status_code == 200

        # 原記録詳細（API）
        res = c.get(f"/api/vaults/{vault_id}/records/{record_id}")
        assert res.status_code == 200

        # タスク②-a: 候補の登録 → 承認 → 台帳一覧（画面/API）がHTTP 200
        cand = c.post(
            f"/api/vaults/{vault_id}/candidates",
            json={
                "claim_text": "受け入れ条件hの確認用主張",
                "stage": "A",
                "record_id": record_id,
                "excerpt": "受け入れ条件gの確認用本文です",
                "speaker": "Yoshio",
                "occurred_at": "2026-12-28",
                "source_type": "本人発言",
            },
        )
        assert cand.status_code == 201
        candidate_id = cand.json()["id"]

        res = c.post(
            f"/api/vaults/{vault_id}/candidates/{candidate_id}/approve", json={}
        )
        assert res.status_code == 200

        res = c.get(f"/api/vaults/{vault_id}/candidates")
        assert res.status_code == 200

        res = c.get(f"/api/vaults/{vault_id}/ledger")
        assert res.status_code == 200
        assert len(res.json()) == 1

        # タスク③: チャット画面がHTTP 200で返る
        res = c.get(f"/vaults/{vault_id}/chat")
        assert res.status_code == 200

        # スレッド作成 → メッセージ一覧（空）がHTTP 200
        res = c.post(f"/api/vaults/{vault_id}/threads", json={})
        assert res.status_code == 201
        thread_id = res.json()["id"]
        res = c.get(f"/api/vaults/{vault_id}/threads/{thread_id}/messages")
        assert res.status_code == 200
        assert res.json() == []
