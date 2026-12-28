"""pytest共通フィクスチャ。

テストごとに一時ディレクトリを保管庫の置場に使う。
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture()
def vaults_root(tmp_path, monkeypatch):
    """config.VAULTS_DIR を一時ディレクトリに差し替える。

    本物の vaults/ に保管庫を作らないため、テスト中は常に一時フォルダを使う。
    """
    root = tmp_path / "vaults"
    from app import config

    monkeypatch.setattr(config, "VAULTS_DIR", str(root))
    yield str(root)
