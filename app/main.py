from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import models
from app.database import engine

# 서버 시작 시 Supabase DB에 테이블 자동 생성
models.Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="FindU API",
    description="AI 기반 캠퍼스 분실물 매칭 플랫폼 백엔드 API",
    version="0.1.0",
)

# 프론트엔드 연동을 위한 CORS 허용 설정
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def health_check():
    return {"status": "ok", "message": "FindU Backend Server is running!"}