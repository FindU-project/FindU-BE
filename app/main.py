import os
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models
from app.database import engine, get_db
from app.exceptions import APIException, api_exception_handler
from app.limiter import limiter, rate_limit_exceeded_handler
from app.routers import items
from app.services.ai_service import check_ai_health

models.Base.metadata.create_all(bind=engine)

is_prod = os.getenv("ENV", "development").lower() == "production"

app = FastAPI(
    title="FindU API",
    description="AI 기반 캠퍼스 분실물 매칭 플랫폼 백엔드 API",
    version="0.1.0",
    docs_url=None if is_prod else "/docs",
    redoc_url=None if is_prod else "/redoc",
    openapi_url=None if is_prod else "/openapi.json",
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)

raw_origins = os.getenv("CORS_ORIGINS", "*").strip()
allow_origins = (
    ["*"]
    if raw_origins == "*"
    else [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allow_origins,
    allow_credentials=("*" not in allow_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_exception_handler(APIException, api_exception_handler)

os.makedirs("uploads", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

app.include_router(items.router)


@app.get("/", tags=["Health"])
def root_check():
    return {"status": "ok", "message": "FindU Backend Server is running!"}


@app.get("/api/health", tags=["Health"])
async def health_check(db: Session = Depends(get_db)):
    db_status = "ok"
    try:
        db.execute(text("SELECT 1"))
    except Exception as e:
        db_status = f"error: {e}"

    ai_status = await check_ai_health()
    return {
        "backend": "ok",
        "database": db_status,
        "ai_server": ai_status,
    }