# 게시물 등록/수정 응답을 지연시키지 않도록 백그라운드에서 AI 서버 호출 및 DB 저장 처리

from datetime import date
import math
import os
import random
from typing import Any, Dict, List, Optional, Set

import httpx
from sqlalchemy.orm import Session

from app import models
from app.database import SessionLocal

AI_SERVER_URL = os.getenv("AI_SERVER_URL", "http://localhost:8001").rstrip("/")
AI_MOCK_MODE = os.getenv("AI_MOCK_MODE", "true").lower() == "true"
AI_TIMEOUT = httpx.Timeout(30.0, connect=5.0)


def _extract_local_image_path(image_url: str) -> str:
    # 예: "http://localhost:8000/uploads/abc.jpg" -> "uploads/abc.jpg"
    if "/uploads/" in image_url:
        filename = image_url.split("/uploads/", 1)[1]
        return os.path.join("uploads", filename)
    return image_url


def _cosine_similarity(
    vec_a: Optional[List[float]], vec_b: Optional[List[float]]
) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def _make_mock_vector(seed_text: str, dim: int = 512) -> List[float]:
    rng = random.Random(seed_text)
    raw = [rng.uniform(-1.0, 1.0) for _ in range(dim)]
    norm = math.sqrt(sum(x * x for x in raw)) or 1.0
    return [round(x / norm, 6) for x in raw]


def _mock_embed(
    image_url: Optional[str], text_fields: Dict[str, str]
) -> Dict[str, Any]:
    # 이미지가 있을 때만 image_embedding 생성, 텍스트는 항상 text_embedding 생성
    image_embedding = _make_mock_vector(image_url) if image_url else None
    combined_text = " ".join(v for v in text_fields.values() if v).strip()
    text_embedding = (
        _make_mock_vector(f"text:{combined_text}") if combined_text else None
    )

    return {
        "image_embedding": image_embedding,
        "text_embedding": text_embedding,
        "dimension": 512,
        "model_id": "mock-clip-vit-b32",
    }


def _calc_mock_time_score(date_a: str, date_b: str) -> float:
    try:
        diff_days = abs((date.fromisoformat(date_a) - date.fromisoformat(date_b)).days)
        if diff_days == 0:
            return 1.0
        if diff_days <= 1:
            return 0.8
        if diff_days <= 3:
            return 0.5
        return 0.2
    except Exception:
        return 0.5


def _mock_match(
    query: Dict[str, Any], candidates: List[Dict[str, Any]], top_k: int = 5
) -> List[Dict[str, Any]]:
    scored = []
    for cand in candidates:
        q_img = query.get("image_embedding")
        c_img = cand.get("image_embedding")
        q_txt = query.get("text_embedding")
        c_txt = cand.get("text_embedding")

        # 1. 이미지 간 유사도 (양쪽 다 이미지가 있을 때만 계산)
        img_sim: Optional[float] = None
        if q_img and c_img:
            raw_img = _cosine_similarity(q_img, c_img)
            img_sim = round(0.65 + (raw_img * 0.35), 4)

        # 2. 텍스트-이미지(또는 텍스트-텍스트) 유사도
        text_img_sim: Optional[float] = None
        if q_txt and c_img:
            raw_ti = _cosine_similarity(q_txt, c_img)
            text_img_sim = round(0.60 + (raw_ti * 0.40), 4)
        elif q_img and c_txt:
            raw_ti = _cosine_similarity(q_img, c_txt)
            text_img_sim = round(0.60 + (raw_ti * 0.40), 4)
        elif q_txt and c_txt:
            raw_ti = _cosine_similarity(q_txt, c_txt)
            text_img_sim = round(0.60 + (raw_ti * 0.40), 4)

        # 3. 메타데이터 세부 점수 3종 (카테고리 / 장소 / 시간)
        category_score = 1.0 if query["category"] == cand["category"] else 0.0
        location_score = 1.0 if query["location"] == cand["location"] else 0.2
        time_score = _calc_mock_time_score(query["date"], cand["date"])

        # 가중합 계산 (초기 가중치: 이미지 50%, 텍스트-이미지 20%, 카테고리 15%, 장소 10%, 시간 5%)
        weighted_items = [
            (img_sim, 0.50),
            (text_img_sim, 0.20),
            (category_score, 0.15),
            (location_score, 0.10),
            (time_score, 0.05),
        ]
        valid_items = [(score, w) for score, w in weighted_items if score is not None]
        total_weight = sum(w for _, w in valid_items) or 1.0
        final_score = round(
            sum(score * w for score, w in valid_items) / total_weight, 4
        )

        scored.append(
            {
                "post_id": cand["post_id"],
                "image_similarity": img_sim,
                "text_image_similarity": text_img_sim,
                "category_score": category_score,
                "location_score": location_score,
                "time_score": time_score,
                "final_score": final_score,
            }
        )

    scored.sort(key=lambda x: x["final_score"], reverse=True)
    results = []
    for idx, item in enumerate(scored[:top_k], start=1):
        item["rank"] = idx
        results.append(item)
    return results


async def _request_embedding(post: models.Post) -> Dict[str, Any]:
    form_data = {
        "title": post.title or "",
        "category": post.category or "",
        "color": post.color or "",
        "description": post.description or "",
        "campus": post.campus or "",
        "building": post.building or "",
        "location": post.location or "",
        "event_time": post.event_time.strftime("%H:%M") if post.event_time else "",
    }

    if AI_MOCK_MODE:
        return _mock_embed(post.image_url, form_data)

    files = None
    if post.image_url:
        # 로컬 경로면 디스크에서 읽고, 클라우드 URL이면 다운로드해서 AI 서버로 전달
        if "/uploads/" in post.image_url or not post.image_url.startswith(
            ("http://", "https://")
        ):
            local_path = _extract_local_image_path(post.image_url)
            filename = os.path.basename(local_path)
            with open(local_path, "rb") as f:
                image_bytes = f.read()
            content_type = "image/jpeg"
        else:
            async with httpx.AsyncClient(timeout=AI_TIMEOUT) as client:
                img_resp = await client.get(post.image_url)
                img_resp.raise_for_status()
                image_bytes = img_resp.content
                content_type = img_resp.headers.get("content-type", "image/jpeg")
            filename = post.image_url.split("/")[-1].split("?")[0] or "image.jpg"

        files = {"image": (filename, image_bytes, content_type)}

    async with httpx.AsyncClient(timeout=AI_TIMEOUT) as client:
        resp = await client.post(
            f"{AI_SERVER_URL}/ai/embed", data=form_data, files=files
        )
        resp.raise_for_status()
        return resp.json()


ALLOWED_MATCH_KEYS = {
    "post_id",
    "type",
    "status",
    "category",
    "campus",
    "building",
    "location",
    "date",
    "event_time",
    "image_embedding",
    "text_embedding",
    "model_id",
    "dimension",
}

def _prepare_match_item(item: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = {k: v for k, v in item.items() if k in ALLOWED_MATCH_KEYS}
    cleaned.setdefault("status", "active")
    cleaned.setdefault("model_id", "clip-ko-b32-v1")
    cleaned.setdefault("dimension", 512)
    return cleaned


async def _request_matching(
    query: Dict[str, Any], candidates: List[Dict[str, Any]], top_k: int = 5
) -> List[Dict[str, Any]]:
    if not candidates:
        return []

    if AI_MOCK_MODE:
        return _mock_match(query, candidates, top_k=top_k)

    payload = {
        "query": _prepare_match_item(query),
        "candidates": [_prepare_match_item(cand) for cand in candidates],
    }
    async with httpx.AsyncClient(timeout=AI_TIMEOUT) as client:
        resp = await client.post(f"{AI_SERVER_URL}/ai/match", json=payload)
        if resp.status_code >= 400:
            print("[AI /ai/match Error Detail]", resp.text)
        resp.raise_for_status()
        data = resp.json()

        normalized_matches = []
        for match in data.get("matches", []):
            item = dict(match)
            if "post_id" not in item and "matched_post_id" in item:
                item["post_id"] = item["matched_post_id"]
            normalized_matches.append(item)

        return normalized_matches[:top_k]
    
def _recalculate_ranks(
    db: Session, query_post_ids: Set[int], top_k: int = 5
) -> None:
    """대상 게시물들의 매칭 목록을 final_score 기준으로 재정렬하고 TOP K만 유지"""
    for q_id in query_post_ids:
        rows = (
            db.query(models.MatchResult)
            .filter(models.MatchResult.query_post_id == q_id)
            .order_by(
                models.MatchResult.final_score.desc(),
                models.MatchResult.created_at.desc(),
            )
            .all()
        )
        for idx, row in enumerate(rows, start=1):
            if idx <= top_k:
                row.rank = idx
            else:
                db.delete(row)


def _sync_reverse_matches(
    db: Session, source_post_id: int, matches: List[Dict[str, Any]], top_k: int = 5
) -> None:
    """양방향 매칭: 새/수정 게시물과 매칭된 기존 게시물들의 추천 목록에도 현재 게시물을 반영"""
    # 1. 기존에 다른 게시물의 추천 목록에 들어가 있던 현재 게시물 기록 조회 및 제거
    existing_reverse_rows = (
        db.query(models.MatchResult)
        .filter(models.MatchResult.matched_post_id == source_post_id)
        .all()
    )
    affected_query_ids: Set[int] = {
        row.query_post_id for row in existing_reverse_rows
    }

    if existing_reverse_rows:
        db.query(models.MatchResult).filter(
            models.MatchResult.matched_post_id == source_post_id
        ).delete()
        db.flush()

    # 2. 이번 매칭 결과의 각 후보 게시물 추천 목록에 현재 게시물을 역방향으로 추가
    for m in matches:
        target_query_id = m["post_id"]
        affected_query_ids.add(target_query_id)
        db.add(
            models.MatchResult(
                query_post_id=target_query_id,
                matched_post_id=source_post_id,
                image_similarity=m.get("image_similarity"),
                text_image_similarity=m.get("text_image_similarity"),
                category_score=m.get("category_score"),
                location_score=m.get("location_score"),
                time_score=m.get("time_score"),
                final_score=m["final_score"],
                rank=0,  # 바로 아래 _recalculate_ranks에서 최종 순위 부여
            )
        )

    db.flush()

    # 3. 영향을 받은 모든 기존 게시물의 추천 목록 순위 재정렬 및 TOP 5 유지
    _recalculate_ranks(db, affected_query_ids, top_k=top_k)


async def _execute_matching(
    db: Session, post: models.Post, emb_row: models.PostEmbedding
) -> None:
    target_type = "found" if post.type == "lost" else "lost"

    # 1차 후보 조회: 반대 유형, active 상태, 임베딩 존재, 동일 model_id
    candidate_rows = (
        db.query(models.Post, models.PostEmbedding)
        .join(
            models.PostEmbedding,
            models.Post.post_id == models.PostEmbedding.post_id,
        )
        .filter(
            models.Post.type == target_type,
            models.Post.status == "active",
            models.Post.post_id != post.post_id,
            models.PostEmbedding.model_id == emb_row.model_id,
        )
        .all()
    )

    query_payload = {
        "post_id": post.post_id,
        "type": post.type,
        "status": post.status,
        "title": post.title,
        "category": post.category,
        "color": post.color,
        "campus": post.campus,
        "building": post.building,
        "location": post.location,
        "date": post.date.isoformat(),
        "event_time": post.event_time.strftime("%H:%M") if post.event_time else None,
        "description": post.description,
        "image_embedding": emb_row.image_embedding,
        "text_embedding": emb_row.text_embedding,
        "model_id": emb_row.model_id,
        "dimension": emb_row.dimension,
    }

    candidates_payload = [
        {
            "post_id": cand_post.post_id,
            "type": cand_post.type,
            "status": cand_post.status,
            "title": cand_post.title,
            "category": cand_post.category,
            "color": cand_post.color,
            "campus": cand_post.campus,
            "building": cand_post.building,
            "location": cand_post.location,
            "date": cand_post.date.isoformat(),
            "event_time": cand_post.event_time.strftime("%H:%M") if cand_post.event_time else None,
            "description": cand_post.description,
            "image_embedding": cand_emb.image_embedding,
            "text_embedding": cand_emb.text_embedding,
            "model_id": cand_emb.model_id,
            "dimension": cand_emb.dimension,
        }
        for cand_post, cand_emb in candidate_rows
    ]

    matches = await _request_matching(query_payload, candidates_payload, top_k=5)

    # 1) 현재 게시물의 기존 매칭 결과 초기화 후 최신 TOP 5 저장
    db.query(models.MatchResult).filter(
        models.MatchResult.query_post_id == post.post_id
    ).delete()

    for m in matches:
        db.add(
            models.MatchResult(
                query_post_id=post.post_id,
                matched_post_id=m["post_id"],
                image_similarity=m.get("image_similarity"),
                text_image_similarity=m.get("text_image_similarity"),
                category_score=m.get("category_score"),
                location_score=m.get("location_score"),
                time_score=m.get("time_score"),
                final_score=m["final_score"],
                rank=m["rank"],
            )
        )

    db.flush()

    # 2) 양방향 매칭: 매칭된 기존 게시물들의 추천 목록에도 현재 게시물 반영
    _sync_reverse_matches(db, post.post_id, matches, top_k=5)


async def run_embed_and_match(post_id: int) -> None:
    db = SessionLocal()
    try:
        post = db.query(models.Post).filter(models.Post.post_id == post_id).first()
        if not post:
            return

        embed_res = await _request_embedding(post)

        emb_row = (
            db.query(models.PostEmbedding)
            .filter(models.PostEmbedding.post_id == post.post_id)
            .first()
        )
        if emb_row:
            emb_row.image_embedding = embed_res.get("image_embedding")
            emb_row.text_embedding = embed_res.get("text_embedding")
            emb_row.model_id = embed_res["model_id"]
            emb_row.dimension = embed_res["dimension"]
        else:
            emb_row = models.PostEmbedding(
                post_id=post.post_id,
                image_embedding=embed_res.get("image_embedding"),
                text_embedding=embed_res.get("text_embedding"),
                model_id=embed_res["model_id"],
                dimension=embed_res["dimension"],
            )
            db.add(emb_row)

        db.flush()

        await _execute_matching(db, post, emb_row)
        post.ai_status = "completed"
        db.commit()

    except Exception as e:
        db.rollback()
        print(f"[AI Pipeline Error] post_id={post_id}: {e}")
        post = db.query(models.Post).filter(models.Post.post_id == post_id).first()
        if post:
            post.ai_status = "failed"
            db.commit()
    finally:
        db.close()


async def run_rematch_only(post_id: int) -> None:
    db = SessionLocal()
    try:
        post = db.query(models.Post).filter(models.Post.post_id == post_id).first()
        emb_row = (
            db.query(models.PostEmbedding)
            .filter(models.PostEmbedding.post_id == post_id)
            .first()
        )
        if not post or not emb_row:
            return

        await _execute_matching(db, post, emb_row)
        post.ai_status = "completed"
        db.commit()

    except Exception as e:
        db.rollback()
        print(f"[AI Rematch Error] post_id={post_id}: {e}")
        post = db.query(models.Post).filter(models.Post.post_id == post_id).first()
        if post:
            post.ai_status = "failed"
            db.commit()
    finally:
        db.close()


def remove_returned_from_matches(post_id: int) -> None:
    db = SessionLocal()
    try:
        affected_rows = (
            db.query(models.MatchResult)
            .filter(models.MatchResult.matched_post_id == post_id)
            .all()
        )
        affected_query_ids: Set[int] = {row.query_post_id for row in affected_rows}

        if affected_rows:
            db.query(models.MatchResult).filter(
                models.MatchResult.matched_post_id == post_id
            ).delete()
            db.flush()
            _recalculate_ranks(db, affected_query_ids, top_k=5)

        db.commit()
    finally:
        db.close()


async def check_ai_health() -> Dict[str, Any]:
    if AI_MOCK_MODE:
        return {"status": "mock", "url": AI_SERVER_URL}

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.get(f"{AI_SERVER_URL}/ai/health")
            resp.raise_for_status()
            return {
                "status": "ok",
                "url": AI_SERVER_URL,
                "detail": resp.json(),
            }
    except Exception as e:
        return {
            "status": "unreachable",
            "url": AI_SERVER_URL,
            "error": str(e),
        }