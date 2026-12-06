from sqlalchemy import (
    BigInteger,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    Time,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from app.database import Base


class Post(Base):
    __tablename__ = "posts"

    post_id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    type = Column(String(10), nullable=False)  # lost / found
    title = Column(String(100), nullable=False)
    category = Column(String(50), nullable=False)
    color = Column(String(30), nullable=True)
    campus = Column(String(50), nullable=False)
    building = Column(String(100), nullable=False)
    location = Column(String(100), nullable=False)
    date = Column(Date, nullable=False)
    event_time = Column(Time, nullable=True)
    description = Column(Text, nullable=True)
    image_url = Column(String(500), nullable=True)
    contact = Column(String(255), nullable=True)
    password_hash = Column(String(255), nullable=False)
    status = Column(String(20), nullable=False, server_default="active", default="active")
    ai_status = Column(String(20), nullable=False, server_default="pending", default="pending")
    created_at = Column(DateTime, nullable=False, server_default=func.now())
    updated_at = Column(DateTime, nullable=False, server_default=func.now(), onupdate=func.now())


class PostEmbedding(Base):
    __tablename__ = "post_embeddings"

    post_id = Column(BigInteger, ForeignKey("posts.post_id", ondelete="CASCADE"), primary_key=True)
    image_embedding = Column(JSONB, nullable=True)
    text_embedding = Column(JSONB, nullable=True)
    model_id = Column(String(100), nullable=False)
    dimension = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class MatchResult(Base):
    __tablename__ = "match_results"

    match_id = Column(BigInteger, primary_key=True, index=True, autoincrement=True)
    query_post_id = Column(BigInteger, ForeignKey("posts.post_id", ondelete="CASCADE"), nullable=False, index=True)
    matched_post_id = Column(BigInteger, ForeignKey("posts.post_id", ondelete="CASCADE"), nullable=False)
    image_similarity = Column(Float, nullable=True)
    text_image_similarity = Column(Float, nullable=True)
    category_score = Column(Float, nullable=True)
    location_score = Column(Float, nullable=True)
    time_score = Column(Float, nullable=True)
    final_score = Column(Float, nullable=False)
    rank = Column(Integer, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)