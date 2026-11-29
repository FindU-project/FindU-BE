# 입출력 스키마 작성

from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict


class PostListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    post_id: int
    type: str
    title: str
    category: str
    color: Optional[str] = None
    location: str
    date: date
    image_url: Optional[str] = None
    status: str
    created_at: datetime


class PostListResponse(BaseModel):
    total: int
    page: int
    size: int
    items: List[PostListItem]


class PostDetailResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    post_id: int
    type: str
    title: str
    category: str
    color: Optional[str] = None
    location: str
    date: date
    description: Optional[str] = None
    image_url: Optional[str] = None
    contact: Optional[str] = None
    status: str
    ai_status: str
    created_at: datetime


class PostCreateResponse(BaseModel):
    post_id: int
    ai_status: str
    message: str


class PostMessageResponse(BaseModel):
    post_id: int
    message: str


class StatusUpdateRequest(BaseModel):
    status: str  # active / returned
    password: str


class StatusUpdateResponse(BaseModel):
    post_id: int
    status: str
    message: str


class DeletePostRequest(BaseModel):
    password: str


class MatchItemResponse(BaseModel):
    post_id: int
    rank: int
    final_score: float
    type: str
    title: str
    category: str
    location: str
    date: date
    image_url: Optional[str] = None
    status: str


class MatchListResponse(BaseModel):
    query_post_id: int
    ai_status: str
    matches: List[MatchItemResponse]