"""공통 예외 핸들러(`app.core.exceptions`)가 각 예외 타입을 올바른 상태코드·응답 포맷으로
변환하는지 확인한다
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.exceptions import (
    BusinessRuleViolationError,
    ConflictError,
    ExternalServiceError,
    NotFoundError,
    register_exception_handlers,
)


@pytest.fixture
def error_test_client() -> TestClient:
    error_app = FastAPI()
    register_exception_handlers(error_app)

    @error_app.get("/not-found")
    def _not_found() -> None:
        raise NotFoundError("camera_id=999 not found")

    @error_app.get("/conflict")
    def _conflict() -> None:
        raise ConflictError("camera already registered on this channel")

    @error_app.get("/business-rule")
    def _business_rule() -> None:
        raise BusinessRuleViolationError(
            "warning_margin_px is only allowed for VIRTUAL_FENCE mappings"
        )

    @error_app.get("/external-service")
    def _external_service() -> None:
        raise ExternalServiceError("NVR Live API timeout")

    @error_app.get("/unexpected")
    def _unexpected() -> None:
        raise RuntimeError("something broke")

    return TestClient(error_app, raise_server_exceptions=False)


@pytest.mark.parametrize(
    ("path", "status_code", "error_code"),
    [
        ("/not-found", 404, "NOT_FOUND"),
        ("/conflict", 409, "CONFLICT"),
        ("/business-rule", 422, "BUSINESS_RULE_VIOLATION"),
        ("/external-service", 502, "EXTERNAL_SERVICE_ERROR"),
    ],
)
def test_app_error_subclasses_return_expected_status_and_body(
    error_test_client: TestClient, path: str, status_code: int, error_code: str
) -> None:
    response = error_test_client.get(path)

    body = response.json()
    assert response.status_code == status_code
    assert body["error_code"] == error_code
    assert "message" in body


def test_unhandled_exception_returns_generic_500(error_test_client: TestClient) -> None:
    response = error_test_client.get("/unexpected")

    body = response.json()
    assert response.status_code == 500
    assert body["error_code"] == "INTERNAL_ERROR"


def test_unknown_route_keeps_default_fastapi_404(error_test_client: TestClient) -> None:
    # 우리 핸들러가 FastAPI/Starlette의 기본 404(HTTPException) 처리를 덮어쓰지 않는지 확인.
    response = error_test_client.get("/does-not-exist")

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
