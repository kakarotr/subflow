import sys

import uvicorn
from fastapi import FastAPI

from app.api.router import router
from app.config import settings

app = FastAPI(title="SubFlow Worker", version="0.1.0")

app.include_router(router)

if __name__ == "__main__":
    reload_enabled = "--reload" in sys.argv
    uvicorn.run(
        "app.main:app",
        host="127.0.0.1",
        port=settings.worker_port,
        reload=reload_enabled,
    )
