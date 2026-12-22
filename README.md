# FindU-BE (AI 기반 캠퍼스 분실물 매칭 플랫폼 백엔드)

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Supabase-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Render](https://img.shields.io/badge/Render-46E3B7?logo=render&logoColor=black)

**FindU**는 캠퍼스 내 분실물과 습득물을 이미지·텍스트 멀티모달 AI로 자동 매칭해 주는 플랫폼입니다.  
`FindU-BE`는 게시물 CRUD, 이미지 클라우드 스토리지 관리, 비동기 AI 매칭 파이프라인 오케스트레이션, 양방향 추천 순위 동기화 및 비회원 기반 보안 방어선을 담당하는 백엔드 서버입니다.

- **진행 기간 / 담당:** 2026.11 ~ 2026.12 | Backend ([@seopx2](https://github.com/seopx2)
- **배포 URL:** [https://findu-be.onrender.com](https://findu-be.onrender.com)
- **API 명세서 (Swagger):** [https://findu-be.onrender.com/docs](https://findu-be.onrender.com/docs)
- **헬스체크:** [https://findu-be.onrender.com/api/health](https://findu-be.onrender.com/api/health)
- **관련 레포지토리:** `FindU-FE` | `FindU-BE` | `FindU-AI` (GitHub Organization: `FindU-project`)

---

## 1. 시스템 아키텍처

DB와 파일 스토리지를 외부 클라우드(Supabase)로 분리한 **무상태(Stateless) 단일 Docker 컨테이너 구조**로 설계했으며, AI 추론 및 유사도 계산은 비동기 백그라운드 태스크로 격리해 API 응답 지연을 최소화했습니다.

```mermaid
flowchart LR
    FE[Frontend Web] -->|REST API / Multipart| BE[FindU-BE<br/>FastAPI on Render Docker]
    BE -->|SQLAlchemy / psycopg| DB[(Supabase PostgreSQL<br/>posts / embeddings / matches)]
    BE -->|REST API| Storage[(Supabase Storage<br/>Image Bucket)]
    BE -.->|Async BackgroundTasks<br/>httpx / timeout| AI[FindU-AI Server<br/>/ai/embed, /ai/match]
```

---

## 2. 기술 스택

| 구분 | 기술 및 도구 | 활용 내역 |
| --- | --- | --- |
| **Language** | Python 3.12 | 백엔드 서버 로직, 비동기 파이프라인, E2E 테스트 스크립트 |
| **Framework & Server** | FastAPI, Uvicorn | RESTful API, `BackgroundTasks` 비동기 처리, ASGI 서버 구동 |
| **Database & ORM** | PostgreSQL (Supabase), SQLAlchemy, psycopg | 3개 테이블 ERD 설계, JSONB 기반 임베딩 저장, ORM 모델링 |
| **Storage** | Supabase Storage | 클라우드 이미지 업로드·교체·삭제 연동 |
| **HTTP & Validation** | httpx, Pydantic, python-multipart | 외부 AI 서버 비동기 통신, 스키마 검증, 멀티파트 업로드 처리 |
| **Security** | slowapi, Supabase RLS | IP 기반 Rate Limiting(분당 30회), DB 외부 REST 접근 차단, 비밀번호 해싱 |
| **Infra & Deploy** | Docker (`python:3.12-slim`), Render | 무상태 단일 컨테이너 빌드 및 클라우드 배포 |

---

## 3. 핵심 설계 및 구현 포인트

### ① 양방향 역매칭 및 TOP 5 추천 목록 동기화
- 신규 게시물(B)이 등록되어 기존 게시물(A)과 매칭되면, B의 추천 목록뿐 아니라 **기존 게시물 A의 `match_results`에도 역방향 점수를 반영**하고 `final_score` 기준 상위 5개(`rank` 1~5)로 재정렬합니다.
- 게시물이 반환 완료(`returned`)로 변경되면 백그라운드 태스크가 타 게시물의 추천 목록에서 해당 게시물을 즉시 제외하고 잔여 순위를 재정렬합니다.

### ② 무이미지(텍스트 전용) 매칭 확장 및 수정 시 AI 연산 분기
- `post_embeddings`를 `image_embedding`과 `text_embedding`(모두 `NULL` 허용, JSONB)으로 분리해 사진이 없는 분실물도 텍스트 설명만으로 AI 매칭이 실행되도록 지원합니다.
- `PATCH /api/items/{post_id}` 수정 시 **이미지나 핵심 텍스트(`title`, `category`, `color`, `description`) 변경 시에만 재임베딩+재매칭(`run_embed_and_match`)**을 수행하고, 장소·날짜 등 메타데이터만 변경되면 **기존 벡터를 재사용해 점수만 재계산(`run_rematch_only`)**하도록 분기해 AI 서버 부하를 줄였습니다.

### ③ 외부 AI 장애 격리 및 병렬 개발용 `AI_MOCK_MODE`
- AI 임베딩·매칭을 `BackgroundTasks`로 분리하고 `httpx` 타임아웃을 적용해, AI 서버 지연·장애 시에도 게시물 등록이 실패하지 않고 `ai_status: "failed"`로 격리되며 `POST /api/items/{post_id}/ai/retry`로 복구할 수 있습니다.
- 환경변수(`AI_MOCK_MODE=true/false`) 전환만으로 모의 AI 응답과 실제 AI 서버 통신을 오갈 수 있어 타 파트 일정과 무관하게 독립 개발 및 E2E 검증이 가능합니다.

### ④ 비회원 서비스 맞춤형 다계층 보안
- **DB 접근 차단:** Supabase 테이블 3종에 정책 없는 RLS(Row Level Security)를 활성화해 외부 REST API 직접 접근을 차단했습니다.
- **어뷰징 방어:** `slowapi`로 쓰기 API에 IP당 분당 30회 Rate Limiting을 적용하고, 이미지 업로드 전 확장자(`jpg`, `jpeg`, `png`, `webp`) 및 최대 용량(10MB)을 사전 검증합니다.
- **인증·운영 보안:** 비밀번호 해시 저장 및 UTF-8 64바이트 길이 사전 검증으로 예외 크래시를 방지하며, `ENV=production` 설정 시 Swagger(`/docs`)를 자동 비활성화합니다.

---

## 4. 데이터베이스 구조 (PostgreSQL / Supabase)

| 테이블명 | 역할 | 주요 컬럼 |
| --- | --- | --- |
| **`posts`** | 분실물·습득물 게시물 정보 | `post_id`, `type` (`lost`/`found`), `title`, `category`, `color`, `campus`, `building`, `location`, `date`, `event_time`, `description`, `image_url`, `contact`, `password_hash`, `status` (`active`/`returned`), `ai_status` (`pending`/`completed`/`failed`) |
| **`post_embeddings`** | 게시물별 이미지·텍스트 임베딩 | `post_id` (FK), `image_embedding` (JSONB), `text_embedding` (JSONB), `model_id`, `dimension` |
| **`match_results`** | AI 매칭 결과 및 세부 점수 | `query_post_id` (FK), `matched_post_id` (FK), `image_similarity`, `text_image_similarity`, `category_score`, `location_score`, `time_score`, `final_score`, `rank` (1~5) |

---

## 5. API 명세 요약

| Method | Endpoint | 설명 | 비고 |
| --- | --- | --- | --- |
| `GET` | `/api/health` | 백엔드·DB·AI 서버 통합 상태 확인 | 배포/시연 웜업 진단용 |
| `GET` | `/api/items` | 게시물 목록 조회 | `type`, `category`, `campus`, `building` (복수 선택 지원), `status`, `keyword`, `page`, `size` |
| `GET` | `/api/items/{post_id}` | 게시물 상세 조회 | `ai_status` 포함 |
| `POST` | `/api/items` | 게시물 등록 | `multipart/form-data`, 비동기 AI 매칭 트리거 |
| `GET` | `/api/items/{post_id}/matches` | AI 매칭 추천 결과 조회 | `active` 상태 후보만 `rank` 순 최대 5개 반환 |
| `PATCH` | `/api/items/{post_id}` | 게시물 수정 | `multipart/JSON` 지원, 비밀번호 검증, 변경 필드별 AI 분기 |
| `PATCH` | `/api/items/{post_id}/status` | 반환 상태 변경 (`active`/`returned`) | 비밀번호 검증, `returned` 시 타 게시물 추천 제외 |
| `DELETE` | `/api/items/{post_id}` | 게시물 삭제 | 비밀번호 검증, DB 연쇄 삭제 및 스토리지 이미지 삭제 |
| `POST` | `/api/items/{post_id}/ai/retry` | AI 분석·매칭 재시도 | 실패 복구 및 모델 업데이트 시 재임베딩·재매칭 |

---

## 6. 프로젝트 구조
```text
FindU-BE/
├── app/
│   ├── routers/
│   │   ├── __init__.py
│   │   └── items.py             # 게시물 CRUD, 매칭 조회, 상태 변경, AI 재시도 API
│   ├── services/
│   │   ├── __init__.py
│   │   ├── ai_service.py        # AI 서버 통신(/ai/embed, /ai/match), 양방향 역매칭, Mock 모드
│   │   └── storage_service.py   # Supabase Storage 이미지 업로드·삭제
│   ├── __init__.py
│   ├── database.py              # SQLAlchemy 엔진 및 세션 설정
│   ├── exceptions.py            # 공통 API 예외 포맷 핸들러
│   ├── limiter.py               # slowapi Rate Limiter 설정
│   ├── main.py                  # FastAPI 앱, CORS, 예외 핸들러, 헬스체크
│   ├── models.py                # ORM 모델 (posts, post_embeddings, match_results)
│   ├── schemas.py               # Pydantic 요청/응답 스키마
│   └── security.py              # 비밀번호 해싱 및 검증
├── test_e2e.py                  # E2E 시나리오 자동 검증 스크립트
├── Dockerfile                   # python:3.12-slim 기반 컨테이너 빌드
├── README.md
└── requirements.txt
```

---

## 7. 실행 및 배포 방법

### 환경변수 설정 (`.env`)
```env
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST:5432/postgres
SUPABASE_URL=https://YOUR_PROJECT.supabase.co
SUPABASE_KEY=YOUR_SERVICE_ROLE_KEY
SUPABASE_BUCKET=item-images

AI_SERVER_URL=http://localhost:8001
AI_MOCK_MODE=true
CORS_ORIGINS=*
ENV=development
```

### 로컬 실행
```bash
python -m venv venv
source venv/bin/activate  # Windows: .\venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Docker 실행
```bash
docker build -t findu-be .
docker run -p 8000:8000 --env-file .env findu-be
```

### E2E 자동 검증 실행
```bash
# 백엔드 서버 실행 상태에서 별도 터미널에서 실행
# AI_MOCK_MODE=true 설정 필요
python test_e2e.py
```
