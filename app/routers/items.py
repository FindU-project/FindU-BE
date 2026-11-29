# 게시물 API 라우터 작성 - 7개 엔드포인트

import os
import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import models, schemas
from app.database import get_db
from app.exceptions import APIException
from app.security import hash_password, verify_password
from app.services.ai_service import (
    remove_returned_from_matches,
    run_embed_and_match,
    run_rematch_only,
)

router = APIRouter(prefix="/api/items", tags=["Items"])

UPLOAD_DIR = "uploads"
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_FILE_SIZE = 10 * 1024 * 1024  # 10MB


async def save_uploaded_image(image: UploadFile, request: Request) -> str:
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

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    file_path = os.path.join(UPLOAD_DIR, filename)

    with open(file_path, "wb") as f:
        f.write(content)

    base_url = str(request.base_url).rstrip("/")
    return f"{base_url}/uploads/{filename}"


def get_post_or_404(db: Session, post_id: int) -> models.Post:
    post = db.query(models.Post).filter(models.Post.post_id == post_id).first()
    if not post:
        raise APIException(404, "POST_NOT_FOUND", "해당 게시물을 찾을 수 없습니다.")
    return post


# 1. 게시물 목록 조회 (GET /api/items)
@router.get("", response_model=schemas.PostListResponse)
def get_items(
    type: Optional[str] = Query(None, description="lost 또는 found"),
    category: Optional[str] = Query(None, description="카테고리 필터"),
    status: Optional[str] = Query(None, description="active 또는 returned"),
    keyword: Optional[str] = Query(None, description="제목/설명/장소 검색어"),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    query = db.query(models.Post)

    if type:
        query = query.filter(models.Post.type == type)
    if category:
        query = query.filter(models.Post.category == category)
    if status:
        query = query.filter(models.Post.status == status)
    if keyword:
        pattern = f"%{keyword}%"
        query = query.filter(
            or_(
                models.Post.title.ilike(pattern),
                models.Post.description.ilike(pattern),
                models.Post.location.ilike(pattern),
            )
        )

    total = query.count()
    items = (
        query.order_by(models.Post.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )

    return {
        "total": total,
        "page": page,
        "size": size,
        "items": items,
    }


# 2. 게시물 상세 조회 (GET /api/items/{post_id})
@router.get("/{post_id}", response_model=schemas.PostDetailResponse)
def get_item_detail(post_id: int, db: Session = Depends(get_db)):
    return get_post_or_404(db, post_id)


# 3. 게시물 등록 (POST /api/items)
@router.post("", response_model=schemas.PostCreateResponse)
async def create_item(
    request: Request,
    background_tasks: BackgroundTasks,
    type: str = Form(...),
    title: str = Form(...),
    category: str = Form(...),
    location: str = Form(...),
    date: date = Form(...),
    password: str = Form(...),
    color: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    contact: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    if type not in ("lost", "found"):
        raise APIException(400, "INVALID_TYPE", "type은 'lost' 또는 'found'여야 합니다.")

    image_url = None
    ai_status = "skipped"

    if image and image.filename:
        image_url = await save_uploaded_image(image, request)
        ai_status = "pending"

    new_post = models.Post(
        type=type,
        title=title,
        category=category,
        color=color,
        location=location,
        date=date,
        description=description,
        image_url=image_url,
        contact=contact,
        password_hash=hash_password(password),
        status="active",
        ai_status=ai_status,
    )

    db.add(new_post)
    db.commit()
    db.refresh(new_post)

    # 이미지가 있는 경우 백그라운드에서 임베딩 및 매칭 실행
    if ai_status == "pending":
        background_tasks.add_task(run_embed_and_match, new_post.post_id)

    return {
        "post_id": new_post.post_id,
        "ai_status": new_post.ai_status,
        "message": "게시물이 등록되었습니다.",
    }


# 4. AI 매칭 결과 조회 (GET /api/items/{post_id}/matches)
@router.get("/{post_id}/matches", response_model=schemas.MatchListResponse)
def get_item_matches(post_id: int, db: Session = Depends(get_db)):
    post = get_post_or_404(db, post_id)

    rows = (
        db.query(models.MatchResult, models.Post)
        .join(models.Post, models.MatchResult.matched_post_id == models.Post.post_id)
        .filter(
            models.MatchResult.query_post_id == post_id,
            models.Post.status == "active",
        )
        .order_by(models.MatchResult.rank.asc())
        .all()
    )

    matches = [
        {
            "post_id": matched_post.post_id,
            "rank": match.rank,
            "final_score": match.final_score,
            "type": matched_post.type,
            "title": matched_post.title,
            "category": matched_post.category,
            "location": matched_post.location,
            "date": matched_post.date,
            "image_url": matched_post.image_url,
            "status": matched_post.status,
        }
        for match, matched_post in rows
    ]

    return {
        "query_post_id": post.post_id,
        "ai_status": post.ai_status,
        "matches": matches,
    }


# 5. 반환 상태 변경 (PATCH /api/items/{post_id}/status)
@router.patch("/{post_id}/status", response_model=schemas.StatusUpdateResponse)
def update_item_status(
    post_id: int,
    body: schemas.StatusUpdateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    if body.status not in ("active", "returned"):
        raise APIException(
            400, "INVALID_STATUS", "status는 'active' 또는 'returned'여야 합니다."
        )

    post = get_post_or_404(db, post_id)

    if not verify_password(body.password, post.password_hash):
        raise APIException(401, "INVALID_PASSWORD", "비밀번호가 일치하지 않습니다.")

    post.status = body.status
    db.commit()
    db.refresh(post)

    # 반환 완료된 게시물은 기존 매칭 추천 결과에서 제거
    if body.status == "returned":
        background_tasks.add_task(remove_returned_from_matches, post.post_id)

    return {
        "post_id": post.post_id,
        "status": post.status,
        "message": "반환 상태가 변경되었습니다.",
    }


# 6. 게시물 수정 (PATCH /api/items/{post_id})
@router.patch("/{post_id}", response_model=schemas.PostMessageResponse)
async def update_item(
    post_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    password: Optional[str] = Form(None),
    title: Optional[str] = Form(None),
    category: Optional[str] = Form(None),
    color: Optional[str] = Form(None),
    location: Optional[str] = Form(None),
    date_str: Optional[str] = Form(None, alias="date"),
    description: Optional[str] = Form(None),
    contact: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    content_type = request.headers.get("content-type", "")
    if "application/json" in content_type:
        data = await request.json()
        password = data.get("password")
        title = data.get("title")
        category = data.get("category")
        color = data.get("color")
        location = data.get("location")
        date_str = data.get("date")
        description = data.get("description")
        contact = data.get("contact")

    if not password:
        raise APIException(400, "PASSWORD_REQUIRED", "비밀번호를 입력해 주세요.")

    post = get_post_or_404(db, post_id)

    if not verify_password(password, post.password_hash):
        raise APIException(401, "INVALID_PASSWORD", "비밀번호가 일치하지 않습니다.")

    metadata_changed = False
    if title is not None:
        post.title = title
    if category is not None and category != post.category:
        post.category = category
        metadata_changed = True
    if color is not None and color != post.color:
        post.color = color
        metadata_changed = True
    if location is not None and location != post.location:
        post.location = location
        metadata_changed = True
    if date_str is not None:
        new_date = date.fromisoformat(date_str)
        if new_date != post.date:
            post.date = new_date
            metadata_changed = True
    if description is not None:
        post.description = description
    if contact is not None:
        post.contact = contact

    image_changed = False
    if image and image.filename:
        post.image_url = await save_uploaded_image(image, request)
        post.ai_status = "pending"
        image_changed = True
    elif metadata_changed and post.image_url:
        post.ai_status = "pending"

    db.commit()

    # 이미지가 바뀌었으면 재임베딩+재매칭, 메타데이터만 바뀌었으면 재매칭만 실행
    if image_changed:
        background_tasks.add_task(run_embed_and_match, post.post_id)
    elif metadata_changed and post.image_url:
        background_tasks.add_task(run_rematch_only, post.post_id)

    return {
        "post_id": post.post_id,
        "message": "게시물이 수정되었습니다.",
    }


# 7. 게시물 삭제 (DELETE /api/items/{post_id})
@router.delete("/{post_id}", response_model=schemas.PostMessageResponse)
def delete_item(
    post_id: int,
    body: schemas.DeletePostRequest,
    db: Session = Depends(get_db),
):
    post = get_post_or_404(db, post_id)

    if not verify_password(body.password, post.password_hash):
        raise APIException(401, "INVALID_PASSWORD", "비밀번호가 일치하지 않습니다.")

    db.delete(post)
    db.commit()

    return {
        "post_id": post_id,
        "message": "게시물이 삭제되었습니다.",
    }