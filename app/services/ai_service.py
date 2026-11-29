# 게시물/등록 수정 응답을 지연시키지 않도록 백그라운드에서 AI 서버 호출 및 DB 저장 처리

import math
import os
import random
from typing import Any, Dict, List

import httpx
from sqlalchemy.orm import Session

from app import models
from app.database import SessionLocal

AI_SERVER_URL = os.getenv("AI_SERVER_URL", "http://localhost:8001").rstrip("/")
AI_MOCK_MODE = os.getenv("AI_MOCK_MODE", "true").lower() == "true"


def _extract_local_image_path(image_url: str) -> str:
    # 예: "http://localhost:8000/uploads/abc.jpg" -> "uploads/abc.jpg"
    if "/uploads/" in image_url:
        filename = image_url.split("/uploads/", 1)[1]
        return os.path.join("uploads", filename)
    return image_url


def _cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def _mock_embed(file_path: str) -> Dict[str, Any]:
    # 파일명 기준 시드로 일관된 512차원 테스트 벡터 생성
    rng = random.Random(file_path)
    raw = [rng.uniform(-1.0, 1.0) for _ in range(512)]
    norm = math.sqrt(sum(x * x for x in raw)) or 1.0
    embedding = [round(x / norm, 6) for x in raw]
    return {
        "embedding": embedding,
        "dimension": 512,
        "model_id": "mock-clip-vit-b32",
    }


def _mock_match(
    query: Dict[str, Any], candidates: List[Dict[str, Any]], top_k: int = 5
) -> List[Dict[str, Any]]:
    scored = []
    for cand in candidates:
        img_sim = _cosine_similarity(query["embedding"], cand["embedding"])
        # Mock 환경에서도 매칭 동작을 쉽게 확인할 수 있도록 기본 유사도 보정
        img_sim = round(0.65 + (img_sim * 0.35), 4)

        meta_points = 0.0
        if query["category"] == cand["category"]:
            meta_points += 0.5
        if query.get("color") and query.get("color") == cand.get("color"):
            meta_points += 0.25
        if query["location"] == cand["location"]:
            meta_points += 0.25

        final_score = round((img_sim * 0.7) + (meta_points * 0.3), 4)
        scored.append(
            {
                "post_id": cand["post_id"],
                "image_similarity": img_sim,
                "metadata_score": round(meta_points, 4),
                "final_score": final_score,
            }
        )

    scored.sort(key=lambda x: x["final_score"], reverse=True)
    results = []
    for idx, item in enumerate(scored[:top_k], start=1):
        item["rank"] = idx
        results.append(item)
    return results


async def _request_embedding(image_url: str) -> Dict[str, Any]:
    if AI_MOCK_MODE:
        return _mock_embed(image_url)

    # 로컬 경로면 디스크에서 읽고, 클라우드 URL이면 다운로드해서 AI 서버로 전달
    if "/uploads/" in image_url or not image_url.startswith(("http://", "https://")):
        local_path = _extract_local_image_path(image_url)
        filename = os.path.basename(local_path)
        with open(local_path, "rb") as f:
            image_bytes = f.read()
        content_type = "image/jpeg"
    else:
        async with httpx.AsyncClient(timeout=15.0) as client:
            img_resp = await client.get(image_url)
            img_resp.raise_for_status()
            image_bytes = img_resp.content
            content_type = img_resp.headers.get("content-type", "image/jpeg")
        filename = image_url.split("/")[-1].split("?")[0] or "image.jpg"

    async with httpx.AsyncClient(timeout=15.0) as client:
        files = {"image": (filename, image_bytes, content_type)}
        resp = await client.post(f"{AI_SERVER_URL}/ai/embed", files=files)
        resp.raise_for_status()
        return resp.json()


async def _request_matching(
    query: Dict[str, Any], candidates: List[Dict[str, Any]], top_k: int = 5
) -> List[Dict[str, Any]]:
    if not candidates:
        return []

    if AI_MOCK_MODE:
        return _mock_match(query, candidates, top_k=top_k)

    payload = {
        "query": query,
        "candidates": candidates,
        "top_k": top_k,
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(f"{AI_SERVER_URL}/ai/match", json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data.get("matches", [])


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
        "category": post.category,
        "color": post.color,
        "location": post.location,
        "date": post.date.isoformat(),
        "embedding": emb_row.embedding,
    }

    candidates_payload = [
        {
            "post_id": cand_post.post_id,
            "type": cand_post.type,
            "category": cand_post.category,
            "color": cand_post.color,
            "location": cand_post.location,
            "date": cand_post.date.isoformat(),
            "embedding": cand_emb.embedding,
        }
        for cand_post, cand_emb in candidate_rows
    ]

    matches = await _request_matching(query_payload, candidates_payload, top_k=5)

    # 기존 매칭 결과 초기화 후 최신 TOP 5 저장
    db.query(models.MatchResult).filter(
        models.MatchResult.query_post_id == post.post_id
    ).delete()

    for m in matches:
        db.add(
            models.MatchResult(
                query_post_id=post.post_id,
                matched_post_id=m["post_id"],
                image_similarity=m["image_similarity"],
                metadata_score=m["metadata_score"],
                final_score=m["final_score"],
                rank=m["rank"],
            )
        )


async def run_embed_and_match(post_id: int) -> None:
    db = SessionLocal()
    try:
        post = db.query(models.Post).filter(models.Post.post_id == post_id).first()
        if not post or not post.image_url:
            return

        embed_res = await _request_embedding(post.image_url)

        emb_row = (
            db.query(models.PostEmbedding)
            .filter(models.PostEmbedding.post_id == post.post_id)
            .first()
        )
        if emb_row:
            emb_row.embedding = embed_res["embedding"]
            emb_row.model_id = embed_res["model_id"]
            emb_row.dimension = embed_res["dimension"]
        else:
            emb_row = models.PostEmbedding(
                post_id=post.post_id,
                embedding=embed_res["embedding"],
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
        db.query(models.MatchResult).filter(
            models.MatchResult.matched_post_id == post_id
        ).delete()
        db.commit()
    finally:
        db.close()