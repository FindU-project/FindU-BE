# 입출력 스키마 작성

from datetime import date, datetime, time
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, field_validator


class PostListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    post_id: int
    type: str
    title: str
    category: str
    color: Optional[str] = None
    campus: str
    building: str
    location: str
    date: date
    event_time: Optional[str] = None
    image_url: Optional[str] = None
    status: str
    created_at: datetime

    @field_validator("event_time", mode="before")
    @classmethod
    def format_event_time(cls, v):
        if isinstance(v, time):
            return v.strftime("%H:%M")
        return v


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
    campus: str
    building: str
    location: str
    date: date
    event_time: Optional[str] = None
    description: Optional[str] = None
    image_url: Optional[str] = None
    contact: Optional[str] = None
    status: str
    ai_status: str
    created_at: datetime

    @field_validator("event_time", mode="before")
    @classmethod
    def format_event_time(cls, v):
        if isinstance(v, time):
            return v.strftime("%H:%M")
        return v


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
    campus: str
    building: str
    location: str
    date: date
    event_time: Optional[str] = None
    image_url: Optional[str] = None
    status: str

    @field_validator("event_time", mode="before")
    @classmethod
    def format_event_time(cls, v):
        if isinstance(v, time):
            return v.strftime("%H:%M")
        return v


class MatchListResponse(BaseModel):
    query_post_id: int
    ai_status: str
    matches: List[MatchItemResponse]