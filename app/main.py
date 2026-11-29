import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import models
from app.database import engine
from app.exceptions import APIException, api_exception_handler
from app.routers import items

models.Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="FindU API",
    description="AI 기반 캠퍼스 분실물 매칭 플랫폼 백엔드 API",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 공통 에러 포맷 핸들러 등록
app.add_exception_handler(APIException, api_exception_handler)

# 업로드된 이미지 정적 파일 서빙 (/uploads/파일명)
os.makedirs("uploads", exist_ok=True)
app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")

# 게시물 API 라우터 연결
app.include_router(items.router)


@app.get("/")
def health_check():
    return {"status": "ok", "message": "FindU Backend Server is running!"}