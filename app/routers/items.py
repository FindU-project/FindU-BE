from datetime import date, datetime, time
import os
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Request, UploadFile
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import models, schemas
from app.database import get_db
from app.exceptions import APIException
from app.limiter import limiter
from app.security import hash_password, verify_password
from app.services.ai_service import (
    remove_returned_from_matches,
    run_embed_and_match,
    run_rematch_only,
)
from app.services.storage_service import delete_image, upload_image

router = APIRouter(prefix="/api/items", tags=["Items"])

ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_IMAGE_SIZE_BYTES = 10 * 1024 * 1024  # 10MB


def get_post_or_404(db: Session, post_id: int) -> models.Post:
    post = db.query(models.Post).filter(models.Post.post_id == post_id).first()
    if not post:
        raise APIException(404, "POST_NOT_FOUND", "해당 게시물을 찾을 수 없습니다.")
    return post


def validate_password_length(password: str) -> None:
    if not password or not password.strip():
        raise APIException(400, "PASSWORD_REQUIRED", "비밀번호를 입력해 주세요.")
    if len(password.encode("utf-8")) > 64:
        raise APIException(
            400,
            "PASSWORD_TOO_LONG",
            "비밀번호는 최대 64바이트(영문 64자/한글 21자) 이하로 입력해 주세요.",
        )


def validate_non_empty_location(value: str, field_label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise APIException(
            400,
            "LOCATION_REQUIRED",
            f"{field_label}을(를) 입력해 주세요.",
        )
    return cleaned


def parse_event_time(value: Optional[str]) -> Optional[time]:
    if value is None or not value.strip():
        return None
    try:
        return datetime.strptime(value.strip(), "%H:%M").time()
    except ValueError:
        raise APIException(
            400,
            "INVALID_TIME_FORMAT",
            "시간은 'HH:MM' 형식(예: 14:30)으로 입력해 주세요.",
        )


async def validate_image_file(image: UploadFile) -> None:
    ext = os.path.splitext(image.filename or "")[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS or (
        image.content_type and image.content_type not in ALLOWED_IMAGE_TYPES
    ):
        raise APIException(
            400,
            "INVALID_IMAGE_FORMAT",
            "지원하지 않는 이미지 형식입니다. (jpg, png, webp만 가능)",
        )

    contents = await image.read()
    if len(contents) > MAX_IMAGE_SIZE_BYTES:
        raise APIException(
            400,
            "IMAGE_TOO_LARGE",
            "이미지 파일 크기는 최대 10MB를 초과할 수 없습니다.",
        )
    await image.seek(0)


# 1. 게시물 목록 조회 (GET /api/items)
@router.get("", response_model=schemas.PostListResponse)
def get_items(
    type: Optional[str] = Query(None, description="lost 또는 found"),
    category: Optional[str] = Query(None, description="카테고리 필터"),
    campus: Optional[str] = Query(None, description="캠퍼스 필터"),
    building: Optional[List[str]] = Query(None, description="건물 필터 (복수 선택 가능)"),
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
    if campus:
        query = query.filter(models.Post.campus == campus)
    if building:
        query = query.filter(models.Post.building.in_(building))
    if status:
        query = query.filter(models.Post.status == status)
    if keyword:
        pattern = f"%{keyword}%"
        query = query.filter(
            or_(
                models.Post.title.ilike(pattern),
                models.Post.description.ilike(pattern),
                models.Post.campus.ilike(pattern),
                models.Post.building.ilike(pattern),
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
@limiter.limit("30/minute")
async def create_item(
    request: Request,
    background_tasks: BackgroundTasks,
    type: str = Form(...),
    title: str = Form(...),
    category: str = Form(...),
    campus: str = Form(...),
    building: str = Form(...),
    location: str = Form(...),
    date: date = Form(...),
    password: str = Form(...),
    color: Optional[str] = Form(None),
    event_time: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    contact: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    if type not in ("lost", "found"):
        raise APIException(400, "INVALID_TYPE", "type은 'lost' 또는 'found'여야 합니다.")

    validate_password_length(password)

    cleaned_campus = validate_non_empty_location(campus, "캠퍼스")
    cleaned_building = validate_non_empty_location(building, "건물")
    cleaned_location = validate_non_empty_location(location, "세부 장소")
    parsed_event_time = parse_event_time(event_time)

    image_url = None
    if image and image.filename:
        await validate_image_file(image)
        image_url = await upload_image(image, request)

    new_post = models.Post(
        type=type,
        title=title,
        category=category,
        color=color,
        campus=cleaned_campus,
        building=cleaned_building,
        location=cleaned_location,
        date=date,
        event_time=parsed_event_time,
        description=description,
        image_url=image_url,
        contact=contact,
        password_hash=hash_password(password),
        status="active",
        ai_status="pending",
    )

    db.add(new_post)
    db.commit()
    db.refresh(new_post)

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
            "campus": matched_post.campus,
            "building": matched_post.building,
            "location": matched_post.location,
            "date": matched_post.date,
            "event_time": matched_post.event_time,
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
@limiter.limit("30/minute")
def update_item_status(
    post_id: int,
    request: Request,
    body: schemas.StatusUpdateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    if body.status not in ("active", "returned"):
        raise APIException(
            400, "INVALID_STATUS", "status는 'active' 또는 'returned'여야 합니다."
        )

    validate_password_length(body.password)
    post = get_post_or_404(db, post_id)

    if not verify_password(body.password, post.password_hash):
        raise APIException(401, "INVALID_PASSWORD", "비밀번호가 일치하지 않습니다.")

    post.status = body.status
    db.commit()
    db.refresh(post)

    if body.status == "returned":
        background_tasks.add_task(remove_returned_from_matches, post.post_id)

    return {
        "post_id": post.post_id,
        "status": post.status,
        "message": "반환 상태가 변경되었습니다.",
    }


# 6. 게시물 수정 (PATCH /api/items/{post_id})
@router.patch("/{post_id}", response_model=schemas.PostMessageResponse)
@limiter.limit("30/minute")
async def update_item(
    post_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    password: Optional[str] = Form(None),
    title: Optional[str] = Form(None),
    category: Optional[str] = Form(None),
    color: Optional[str] = Form(None),
    campus: Optional[str] = Form(None),
    building: Optional[str] = Form(None),
    location: Optional[str] = Form(None),
    date_str: Optional[str] = Form(None, alias="date"),
    event_time_str: Optional[str] = Form(None, alias="event_time"),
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
        campus = data.get("campus")
        building = data.get("building")
        location = data.get("location")
        date_str = data.get("date")
        event_time_str = data.get("event_time")
        description = data.get("description")
        contact = data.get("contact")

    validate_password_length(password or "")
    post = get_post_or_404(db, post_id)

    if not verify_password(password, post.password_hash):
        raise APIException(401, "INVALID_PASSWORD", "비밀번호가 일치하지 않습니다.")

    text_changed = False
    metadata_changed = False

    if title is not None and title != post.title:
        post.title = title
        text_changed = True
    if category is not None and category != post.category:
        post.category = category
        text_changed = True
    if color is not None and color != post.color:
        post.color = color
        text_changed = True
    if campus is not None:
        cleaned_campus = validate_non_empty_location(campus, "캠퍼스")
        if cleaned_campus != post.campus:
            post.campus = cleaned_campus
            metadata_changed = True
    if building is not None:
        cleaned_building = validate_non_empty_location(building, "건물")
        if cleaned_building != post.building:
            post.building = cleaned_building
            metadata_changed = True
    if location is not None:
        cleaned_location = validate_non_empty_location(location, "세부 장소")
        if cleaned_location != post.location:
            post.location = cleaned_location
            metadata_changed = True
    if date_str is not None:
        try:
            new_date = date.fromisoformat(date_str)
        except ValueError:
            raise APIException(
                400, "INVALID_DATE_FORMAT", "날짜는 'YYYY-MM-DD' 형식으로 입력해 주세요."
            )
        if new_date != post.date:
            post.date = new_date
            metadata_changed = True
    if event_time_str is not None:
        new_event_time = parse_event_time(event_time_str)
        if new_event_time != post.event_time:
            post.event_time = new_event_time
            metadata_changed = True
    if description is not None and description != post.description:
        post.description = description
        text_changed = True
    if contact is not None:
        post.contact = contact

    old_image_url = post.image_url
    image_changed = False

    if image and image.filename:
        await validate_image_file(image)
        post.image_url = await upload_image(image, request)
        image_changed = True

    if image_changed or text_changed or metadata_changed:
        post.ai_status = "pending"

    db.commit()

    if image_changed and old_image_url and old_image_url != post.image_url:
        await delete_image(old_image_url)

    if image_changed or text_changed:
        background_tasks.add_task(run_embed_and_match, post.post_id)
    elif metadata_changed:
        has_embedding = (
            db.query(models.PostEmbedding)
            .filter(models.PostEmbedding.post_id == post.post_id)
            .first()
            is not None
        )
        if has_embedding:
            background_tasks.add_task(run_rematch_only, post.post_id)
        else:
            background_tasks.add_task(run_embed_and_match, post.post_id)

    return {
        "post_id": post.post_id,
        "message": "게시물이 수정되었습니다.",
    }


# 7. 게시물 삭제 (DELETE /api/items/{post_id})
@router.delete("/{post_id}", response_model=schemas.PostMessageResponse)
@limiter.limit("30/minute")
async def delete_item(
    post_id: int,
    request: Request,
    body: schemas.DeletePostRequest,
    db: Session = Depends(get_db),
):
    validate_password_length(body.password)
    post = get_post_or_404(db, post_id)

    if not verify_password(body.password, post.password_hash):
        raise APIException(401, "INVALID_PASSWORD", "비밀번호가 일치하지 않습니다.")

    image_url = post.image_url
    db.delete(post)
    db.commit()

    if image_url:
        await delete_image(image_url)

    return {
        "post_id": post_id,
        "message": "게시물이 삭제되었습니다.",
    }


# 8. AI 임베딩 및 매칭 재시도 (POST /api/items/{post_id}/ai/retry)
@router.post("/{post_id}/ai/retry", response_model=schemas.PostCreateResponse)
@limiter.limit("30/minute")
def retry_item_ai(
    post_id: int,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    post = get_post_or_404(db, post_id)
    post.ai_status = "pending"
    db.commit()
    db.refresh(post)

    background_tasks.add_task(run_embed_and_match, post.post_id)

    return {
        "post_id": post.post_id,
        "ai_status": post.ai_status,
        "message": "AI 임베딩 및 매칭을 재시도합니다.",
    }