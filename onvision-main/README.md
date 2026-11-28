# OnVision

2026년 안전한 조선소 작업환경 구축사업 — 온브랜딩 비전 AI 안전 모니터링 시스템

## 개요

한진케미컬 현장에 설치된 일반카메라 4대·열화상카메라 2대의 NVR(엠스톤) 영상을 분석해 가상펜스 침입, 전도(쓰러짐), 보호구 미착용, 작업자-지게차 충돌위험, 문 개폐 상태변화, 설비 이상 고온 등 6종 이벤트를 감지하고, 마크로버 AX플랫폼에 표준 포맷으로 전송한다. 온브랜딩 시스템은 영상 원본을 저장하지 않으며 구역·임계값·이벤트 메타데이터만 관리한다.

## 아키텍처 개요

- **Backend**: FastAPI 단일 프로세스 (NVR 연동, 비전 AI 엔진, 구역·RoI 설정, 임계값 관리, 이벤트 처리가 내부 모듈로 구성)
- **Frontend**: Streamlit — 구역 설정 화면(마크로버 담당자용), 관리자 화면(온브랜딩 전용: NVR/카메라 등록, 감지기능 on/off, 임계값·이벤트 이력 조회)
- **DB**: PostgreSQL (설정 및 이벤트 메타데이터만 저장, 영상 미저장)
- **배포**: 온브랜딩 PC 한 대에 Docker Compose로 backend·frontend·PostgreSQL 컨테이너를 함께 기동 (온프레미스 폐쇄망)

## 폴더 구조

```
onvision/
├── backend/     # FastAPI 백엔드 (Python >= 3.11, FastAPI >= 0.115)
├── frontend/    # Streamlit 프론트엔드 (Python >= 3.11, Streamlit >= 1.38)
├── infra/       # DB 초기화 스크립트, 호스트 자동기동/배포 스크립트
├── docker-compose.yml           # backend·frontend 오케스트레이션 (DB는 1단계에서 추가 예정)
└── docker-compose.override.yml  # 로컬 개발용 오버라이드 (핫리로드, 포트 등)
```


## 개발 환경 준비

의존성 관리는 [uv](https://docs.astral.sh/uv/)를 사용한다. backend/frontend는 각각 독립된 Python 프로젝트(pyproject.toml)로 관리된다.

```bash
# backend
cd backend
cp .env.example .env
uv sync
uv run uvicorn app.main:app --reload --port 8000

# frontend (다른 터미널)
cd frontend
cp .env.example .env
uv sync
uv run streamlit run app.py
```

정상 기동 후 프론트엔드 화면에서 "백엔드 상태 확인" 버튼을 누르면 backend의 `/health`를 호출해 연결 상태를 보여준다.

## Lint / Format (Ruff)

backend, frontend 각각 [Ruff](https://docs.astral.sh/ruff/)를 lint/format 도구로 사용한다.

```bash
cd backend  # 또는 frontend
uv run ruff check .      # lint
uv run ruff format .     # format
```

리포지토리 루트에 [pre-commit](https://pre-commit.com/) 설정(`.pre-commit-config.yaml`)이 포함되어 있어, 커밋 전 자동으로 ruff check/format이 실행된다. 로컬에서 활성화하려면:

```bash
pip install pre-commit  # 또는 uvx pre-commit
pre-commit install
```

## Docker Compose로 통합 기동

```bash
docker compose up --build
```

- backend: http://localhost:8000
- frontend: http://localhost:8501

PostgreSQL 서비스는 DB 스키마 작업 단계(1단계)에서 `docker-compose.yml`에 추가될 예정이다.

## Git 브랜치 전략

`main`은 항상 배포 가능한 상태로 유지하며 직접 push는 지양한다(단, 브랜치 전략 확정 전 이미 push된 GitLab 기본 초기 커밋 Initial commit은 예외로 소급 적용하지 않는다). `init project scaffolding` 커밋을 포함해 그 이후 모든 작업은 브랜치+MR로 진행한다. 브랜치는 두 축으로 구분해서 명명한다.

- 기능명세서에 대응하는 기능 구현: `feature/{기능명세서 ID 2자리}` (예: `feature/02`, `feature/13`) — ID는 기능 명세서 DB 기준
- 기능명세서에 대응하지 않는 인프라/횡단 작업: `chore/{영문 슬러그}` (예: `chore/project-scaffolding`, `chore/db-schema`)
- 버그 수정: `fix/버그내용`

생성한 브랜치는 `main`을 대상으로 MR(Merge Request)을 올려 병합하며, 병합 전 최소 1인 리뷰를 권장한다. 커밋 메시지는 [Conventional Commits](https://www.conventionalcommits.org/)(`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`) 형식을 따른다.
