import os
import uuid
from typing import Optional

import httpx
from fastapi import Request, UploadFile

from app.exceptions import APIException

UPLOAD_DIR = "uploads"
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB

CONTENT_TYPE_MAP = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


async def upload_image(image: UploadFile, request: Request) -> str:
    ext = os.path.splitext(image.filename or "")[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise APIException(
            400,
            "INVALID_FILE_TYPE",
            "jpg, jpeg, png, webp 형식의 이미지만 업로드할 수 있습니다.",
        )

    content = await image.read()
    if len(content) > MAX_FILE_SIZE:
        raise APIException(
            400,
            "FILE_TOO_LARGE",
            "이미지 크기는 최대 10MB까지 업로드할 수 있습니다.",
        )

    filename = f"{uuid.uuid4().hex}{ext}"

    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.getenv("SUPABASE_KEY", "")
    supabase_bucket = os.getenv("SUPABASE_BUCKET", "item-images")

    # Supabase Storage 설정이 있으면 클라우드에 업로드
    if supabase_url and supabase_key:
        upload_url = f"{supabase_url}/storage/v1/object/{supabase_bucket}/{filename}"
        headers = {
            "Authorization": f"Bearer {supabase_key}",
            "apikey": supabase_key,
            "Content-Type": CONTENT_TYPE_MAP.get(ext, "application/octet-stream"),
            "x-upsert": "true",
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(upload_url, headers=headers, content=content)
            if resp.status_code not in (200, 201):
                print(f"[Supabase Storage Error] {resp.status_code}: {resp.text}")
                raise APIException(
                    500,
                    "IMAGE_UPLOAD_FAILED",
                    "이미지 클라우드 업로드에 실패했습니다.",
                )

        return f"{supabase_url}/storage/v1/object/public/{supabase_bucket}/{filename}"

    # 환경변수가 비어 있을 때만 기존 로컬 폴더에 저장 (테스트/폴백용)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    file_path = os.path.join(UPLOAD_DIR, filename)
    with open(file_path, "wb") as f:
        f.write(content)

    base_url = str(request.base_url).rstrip("/")
    return f"{base_url}/uploads/{filename}"


async def delete_image(image_url: Optional[str]) -> None:
    # 1. 지울 이미지 주소가 없으면 바로 종료
    if not image_url:
        return

    supabase_url = os.getenv("SUPABASE_URL", "").rstrip("/")
    supabase_key = os.getenv("SUPABASE_KEY", "")
    supabase_bucket = os.getenv("SUPABASE_BUCKET", "item-images")

    public_prefix = f"/storage/v1/object/public/{supabase_bucket}/"

    # 2. Supabase Storage 주소에서 파일 이름만 뽑아내어 삭제 요청
    if supabase_url and supabase_key and public_prefix in image_url:
        filename = image_url.split(public_prefix, 1)[1].split("?")[0]
        delete_url = f"{supabase_url}/storage/v1/object/{supabase_bucket}/{filename}"
        headers = {
            "Authorization": f"Bearer {supabase_key}",
            "apikey": supabase_key,
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.delete(delete_url, headers=headers)
        except Exception as e:
            print(f"[Supabase Storage Delete Error] {e}")