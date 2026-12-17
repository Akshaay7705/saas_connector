from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import recover_interrupted_runs, router


@asynccontextmanager
async def lifespan(app: FastAPI):
    recover_interrupted_runs()
    yield


app = FastAPI(title="Issue Connector Service", version="0.1.0", lifespan=lifespan)
app.include_router(router)
