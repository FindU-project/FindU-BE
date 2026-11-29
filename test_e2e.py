# 자동 검증 스크립트 (E2E 통합 테스트)
# 헬스체크 -> 잘못된 파일 차단 -> 사진 없는 분실물 등록 -> 습득물 2건 등록 및 양방향 매칭 순위 확인 -> 수정 및 AI 재시도 -> 잘못된 비밀번호 차단 -> 반환 완료 시 추천 목록 자동 제외 -> 테스트 데이터 삭제

import time
import httpx

BASE_URL = "http://127.0.0.1:8000"
TEST_PW = "test1234!"


def wait_for_ai(client: httpx.Client, post_id: int, timeout: float = 15.0) -> str:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/api/items/{post_id}")
        resp.raise_for_status()
        status = resp.json()["ai_status"]
        if status in ("completed", "failed"):
            return status
        time.sleep(0.5)
    raise TimeoutError(f"post_id={post_id} AI 처리 대기 시간 초과")


def run_e2e_test() -> None:
    created_posts: list[tuple[int, str]] = []

    with httpx.Client(base_url=BASE_URL, timeout=15.0) as client:
        try:
            # 1. 통합 헬스체크
            r = client.get("/api/health")
            assert r.status_code == 200, f"헬스체크 실패: {r.text}"
            health = r.json()
            assert health["backend"] == "ok" and health["database"] == "ok", f"비정상 상태: {health}"
            print(f"[1/8] 통합 헬스체크 통과 -> {health}")

            # 2. 잘못된 파일 형식 사전 차단 확인 (400 INVALID_IMAGE_FORMAT)
            bad_file = {"image": ("malicious.txt", b"not an image", "text/plain")}
            r = client.post(
                "/api/items",
                data={
                    "type": "lost",
                    "title": "잘못된 파일 테스트",
                    "category": "기타",
                    "location": "중앙도서관",
                    "date": "2026-11-29",
                    "password": TEST_PW,
                },
                files=bad_file,
            )
            assert r.status_code == 400 and r.json()["code"] == "INVALID_IMAGE_FORMAT", f"파일 검증 실패: {r.text}"
            print("[2/8] 잘못된 파일 업로드 차단(400 INVALID_IMAGE_FORMAT) 통과")

            # 3. 사진 없는 분실물(A) 등록 -> 텍스트 기반 AI 처리 확인
            r = client.post(
                "/api/items",
                data={
                    "type": "lost",
                    "title": "[E2E] 검정 가죽 반지갑",
                    "category": "지갑",
                    "color": "검정",
                    "location": "중앙도서관",
                    "date": "2026-11-29",
                    "description": "3층 열람실 책상 위에서 분실",
                    "contact": "https://open.kakao.com/o/test",
                    "password": TEST_PW,
                },
            )
            assert r.status_code == 200, f"분실물 등록 실패: {r.text}"
            lost_id = r.json()["post_id"]
            created_posts.append((lost_id, TEST_PW))
            assert wait_for_ai(client, lost_id) == "completed", "분실물 AI 처리 실패"
            print(f"[3/8] 사진 없는 분실물 등록 및 텍스트 AI 처리 완료 (post_id={lost_id})")

            # 4. 습득물 2건(B1: 높은 유사도, B2: 낮은 유사도) 등록
            r1 = client.post(
                "/api/items",
                data={
                    "type": "found",
                    "title": "[E2E] 검은색 지갑 주웠습니다",
                    "category": "지갑",
                    "color": "검정",
                    "location": "중앙도서관",
                    "date": "2026-11-29",
                    "password": TEST_PW,
                },
            )
            assert r1.status_code == 200, f"습득물1 등록 실패: {r1.text}"
            found_high_id = r1.json()["post_id"]
            created_posts.append((found_high_id, TEST_PW))
            assert wait_for_ai(client, found_high_id) == "completed"

            r2 = client.post(
                "/api/items",
                data={
                    "type": "found",
                    "title": "[E2E] 흰색 이어폰 케이스 습득",
                    "category": "전자기기",
                    "color": "흰색",
                    "location": "학생회관",
                    "date": "2026-11-25",
                    "password": TEST_PW,
                },
            )
            assert r2.status_code == 200, f"습득물2 등록 실패: {r2.text}"
            found_low_id = r2.json()["post_id"]
            created_posts.append((found_low_id, TEST_PW))
            assert wait_for_ai(client, found_low_id) == "completed"
            print(f"[4/8] 습득물 2건 등록 및 AI 처리 완료 (post_id={found_high_id}, {found_low_id})")

            # 5. 양방향 매칭 검증 (먼저 올린 분실물 A에서도 B1, B2가 점수순 추천되는지 확인)
            r = client.get(f"/api/items/{lost_id}/matches")
            assert r.status_code == 200, f"매칭 조회 실패: {r.text}"
            matches = r.json()["matches"]
            matched_ids = [m["post_id"] for m in matches]
            assert found_high_id in matched_ids and found_low_id in matched_ids, f"양방향 매칭 누락: {matches}"
            assert matched_ids.index(found_high_id) < matched_ids.index(found_low_id), f"점수 정렬 오류: {matches}"
            print(f"[5/8] 양방향 매칭 및 순위 정렬 통과 (추천 ID 순서: {matched_ids})")

            # 6. 게시물 수정 및 AI 재시도 API 확인
            r = client.patch(
                f"/api/items/{lost_id}",
                json={"password": TEST_PW, "description": "3층 열람실 입구 근처에서 분실"},
            )
            assert r.status_code == 200, f"게시물 수정 실패: {r.text}"
            assert wait_for_ai(client, lost_id) == "completed"

            r = client.post(f"/api/items/{lost_id}/ai/retry")
            assert r.status_code == 200 and r.json()["ai_status"] == "pending", f"AI 재시도 실패: {r.text}"
            assert wait_for_ai(client, lost_id) == "completed"
            print("[6/8] 게시물 수정 및 AI 재시도(/ai/retry) 통과")

            # 7. 잘못된 비밀번호 차단(401) + 반환 완료(returned) 시 추천 목록 자동 제외 확인
            r = client.patch(
                f"/api/items/{found_high_id}/status",
                json={"status": "returned", "password": "wrong_password"},
            )
            assert r.status_code == 401 and r.json()["code"] == "INVALID_PASSWORD"

            r = client.patch(
                f"/api/items/{found_high_id}/status",
                json={"status": "returned", "password": TEST_PW},
            )
            assert r.status_code == 200 and r.json()["status"] == "returned"

            time.sleep(0.5)
            r = client.get(f"/api/items/{lost_id}/matches")
            remaining_ids = [m["post_id"] for m in r.json()["matches"]]
            assert found_high_id not in remaining_ids, f"반환 완료 글이 추천 목록에 남아있음: {remaining_ids}"
            print(f"[7/8] 비밀번호 검증 및 반환 완료 글 추천 제외 통과 (남은 추천 ID: {remaining_ids})")

        finally:
            # 8. 테스트 게시물 자동 삭제
            for pid, pw in created_posts:
                client.request("DELETE", f"/api/items/{pid}", json={"password": pw})
            print(f"[8/8] 테스트 데이터 {len(created_posts)}건 정리 완료")
            print("\n🎉 모든 E2E 통합 검증이 성공적으로 통과했습니다!")


if __name__ == "__main__":
    run_e2e_test()