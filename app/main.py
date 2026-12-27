"""FastAPIアプリ。

APIは更新・削除の手段を提供しない（不変条件1）。
画面は static/ の素のHTML/CSS/JSを返す。
"""

import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db

app = FastAPI(title="責任を持つAI MVP — 保管庫と原記録保存")

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class VaultCreate(BaseModel):
    name: str
    retention_policy: str
    permission_note: str


class RecordCreate(BaseModel):
    title: str
    kind: str
    body: str
    source_note: str = ""
    permission_confirmed: bool
    permission_basis: str = ""


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/vaults/{vault_id}/page", include_in_schema=False)
def vault_page(vault_id: str, record_id: str = ""):
    return FileResponse(os.path.join(STATIC_DIR, "vault.html"))


@app.get("/api/vaults")
def api_list_vaults():
    return db.list_vaults()


@app.post("/api/vaults", status_code=201)
def api_create_vault(body: VaultCreate):
    return db.create_vault(body.name, body.retention_policy, body.permission_note)


@app.get("/api/vaults/{vault_id}")
def api_get_vault(vault_id: str):
    v = db.get_vault(vault_id)
    if v is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return v


@app.get("/api/vaults/{vault_id}/records")
def api_list_records(vault_id: str):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    return db.list_records(vault_id)


@app.post("/api/vaults/{vault_id}/records", status_code=201)
def api_create_record(vault_id: str, body: RecordCreate):
    if db.get_vault(vault_id) is None:
        raise HTTPException(status_code=404, detail="保管庫が見つかりません")
    try:
        return db.create_record(
            vault_id,
            body.title,
            body.kind,
            body.body,
            body.source_note,
            body.permission_confirmed,
            body.permission_basis,
        )
    except PermissionError as e:
        # 不変条件4: 投入許可 unchecked は拒否し、理由を返す
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/vaults/{vault_id}/records/{record_id}")
def api_get_record(vault_id: str, record_id: str):
    r = db.get_record(vault_id, record_id)
    if r is None:
        raise HTTPException(status_code=404, detail="原記録が見つかりません")
    return r
