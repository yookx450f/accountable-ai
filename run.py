"""サーバー起動スクリプト。不変条件3: 127.0.0.1 のみで待ち受ける。"""

import uvicorn

from app import config

if __name__ == "__main__":
    uvicorn.run("app.main:app", host=config.HOST, port=config.PORT)
