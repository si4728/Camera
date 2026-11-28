"""pytest 공용 fixture 및 SQLite 기반 서비스/API 단위 테스트 헬퍼.

운영 DB는 PostgreSQL이지만, 서비스 계층·API 계층 단위 테스트는 외부 DB 의존 없이 빠르게
돌리기 위해 SQLite 인메모리 DB를 쓴다. 모델이 PostgreSQL 전용 요소를 쓰기 때문에
SQLite에서도 그대로 동작하도록 아래 2가지를 메운다.

1. JSONB 타입 -> SQLite에서는 표준 JSON으로 렌더링(`zone.polygon_points`).
2. `jsonb_array_length()` 함수 -> 동일한 이름의 SQLite UDF(사용자 정의 함수)로 등록
   (`zone.chk_zone_polygon_min_points` CHECK 제약이 이 함수를 사용한다).

또한 SQLAlchemy `BigInteger` PK는 SQLite에서 `BIGINT`로 렌더링되어(정확히
`INTEGER PRIMARY KEY`가 아니면) rowid 별칭으로 자동 채번되지 않으므로, `autoincrement_pk`
로 `before_insert` 리스너를 등록해 테스트에서 직접 채번한다.
"""

import itertools
import json
from collections.abc import Callable, Generator
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Table, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Mapper
from sqlalchemy.pool import StaticPool
from sqlalchemy.types import JSON

from app.main import app, orchestration_manager


@pytest.fixture(autouse=True)
def _disable_camera_orchestration_on_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """API 계층 테스트는 라우트/서비스 동작만 검증한다 — `app.main`의 lifespan이
    `TestClient(app)`를 여는 모든 테스트 파일에서(이 파일 자체가 각자 `with
    TestClient(app) as ...:`를 쓰기도 한다) 실제로 카메라 감지 루프를 띄우거나
    (onnx/PaddleOCR 필요) 운영 DB(PostgreSQL)에 붙으면 안 되므로, 모든 테스트에
    자동 적용되도록 autouse로 start_all/stop_all을 아무 것도 안 하는 것으로
    바꿔치기한다.
    """
    monkeypatch.setattr(orchestration_manager, "start_all", AsyncMock())
    monkeypatch.setattr(orchestration_manager, "stop_all", AsyncMock())


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    with TestClient(app) as test_client:
        yield test_client


# --- SQLite 호환 헬퍼 ---------------------------------------------------------


@compiles(JSONB, "sqlite")
def _jsonb_as_json_on_sqlite(element: JSONB, compiler, **kw) -> str:  # noqa: ANN001
    return compiler.visit_JSON(JSON(), **kw)


def _jsonb_array_length(value: str | None) -> int:
    """SQLite UDF: PostgreSQL의 `jsonb_array_length()`와 동일하게 배열 길이를 센다.

    SQLite는 JSON을 TEXT로 저장하므로 직접 파싱해서 길이를 구한다.
    """
    if value is None:
        return 0
    return len(json.loads(value))


def create_sqlite_engine(*tables: Table) -> Engine:
    """전달한 테이블만 포함하는 SQLite 인메모리 엔진을 만든다.

    운영 DB(PostgreSQL)를 대체하지 않으며, 서비스/API 계층 단위 테스트 전용이다.
    `StaticPool` + `check_same_thread=False`로 단일 커넥션을 여러 스레드에서 공유한다 —
    API 계층 테스트는 `TestClient`가 요청을 별도 스레드풀에서 처리하므로, 기본 풀을
    쓰면 스레드마다 별도의(테이블이 없는) `:memory:` DB를 새로 열거나 sqlite3의
    "created in a thread" 오류가 난다.
    """
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _configure_connection(dbapi_connection, connection_record) -> None:  # noqa: ANN001, ARG001
        dbapi_connection.create_function("jsonb_array_length", 1, _jsonb_array_length)
        # SQLite는 기본적으로 FK 제약을 강제하지 않는다. PostgreSQL(운영 DB)에서는 항상
        # 강제되므로, `delete_zone`/`delete_camera` 등이 IntegrityError -> ConflictError로
        # 변환하는 동작을 테스트에서도 재현하려면 커넥션마다 명시적으로 켜야 한다.
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    metadata = tables[0].metadata
    metadata.create_all(engine, tables=list(tables))
    return engine


def autoincrement_pk(model: type, pk_column: str) -> Callable[..., None]:
    """SQLite에서 `BigInteger` PK를 1부터 채번하는 `before_insert` 리스너를 등록하고 반환한다.

    호출한 쪽(테스트 fixture)이 테스트가 끝난 뒤 `event.remove(model, "before_insert",
    listener)`로 반드시 제거해야 한다 — 클래스 단위로 등록되는 이벤트라 제거하지 않으면
    다른 테스트의 같은 모델에도 계속 영향을 준다.
    """
    counter = itertools.count(1)

    def _listener(mapper: Mapper, connection, target: object) -> None:  # noqa: ANN001, ARG001
        if getattr(target, pk_column) is None:
            setattr(target, pk_column, next(counter))

    event.listen(model, "before_insert", _listener)
    return _listener
