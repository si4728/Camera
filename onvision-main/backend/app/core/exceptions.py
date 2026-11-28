"""공통 예외 계층 및 FastAPI 예외 핸들러"""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.logging import get_logger
from app.schemas.base import ErrorResponse

logger = get_logger(__name__)


class AppError(Exception):
    """애플리케이션 공통 예외의 베이스 클래스. 직접 사용하지 않고 하위 클래스를 던진다."""

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(AppError):
    """요청한 리소스가 존재하지 않을 때 (예: 존재하지 않는 camera_id/zone_id/nvr_id 조회)."""

    status_code = 404
    error_code = "NOT_FOUND"


class ConflictError(AppError):
    """이미 존재하는 값과 충돌할 때 (예: 동일 nvr_id+channel_no 카메라 중복 등록)."""

    status_code = 409
    error_code = "CONFLICT"


class BusinessRuleViolationError(AppError):
    """요청 형식은 유효하지만 업무 규칙을 위반할 때.

    예: warning_margin_px를 VIRTUAL_FENCE가 아닌 zone_event_type 매핑에 설정, 임계값의
    camera_id/zone_id가 서로 다른 카메라를 가리키는 경우 등. 요청 본문 자체의 타입/형식
    오류는 FastAPI/Pydantic의 기본 RequestValidationError(422)가 처리하므로 이 예외와는
    구분된다.
    """

    status_code = 422
    error_code = "BUSINESS_RULE_VIOLATION"


class ExternalServiceError(AppError):
    """외부 연동(엠스톤 NVR Live API, 마크로버 이벤트/임계값 API) 호출이 실패했을 때."""

    status_code = 502
    error_code = "EXTERNAL_SERVICE_ERROR"


def _error_response(status_code: int, error_code: str, message: str) -> JSONResponse:
    body = ErrorResponse(error_code=error_code, message=message)
    return JSONResponse(status_code=status_code, content=body.model_dump())


async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
    logger.warning("%s %s -> %s: %s", request.method, request.url.path, exc.error_code, exc.message)
    return _error_response(exc.status_code, exc.error_code, exc.message)


async def _handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
    return _error_response(500, "INTERNAL_ERROR", "예상치 못한 오류가 발생했습니다.")


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(Exception, _handle_unexpected_error)
