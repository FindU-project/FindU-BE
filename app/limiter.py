# 요청 횟수 초과 시 기존 공통 에러 응답 형식({"code", "message"})으로 429 반환

from fastapi import Request
from fastapi.responses import JSONResponse
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)


async def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={
            "code": "TOO_MANY_REQUESTS",
            "message": "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.",
        },
    )