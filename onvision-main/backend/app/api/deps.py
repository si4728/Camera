"""API 라우터가 공유하는 FastAPI 의존성."""

from collections.abc import Callable

from app.core.config import get_settings
from app.core.security import decrypt_secret
from app.db.models import NvrInfo
from app.nvr_integration.client import EmstoneNvrClient
from app.nvr_integration.schemas import NvrConnectionInfo

NvrClientFactory = Callable[[NvrInfo], EmstoneNvrClient]


def get_nvr_client_factory() -> NvrClientFactory:
    """`NvrInfo` ORM 행 하나를 받아 그 NVR에 대한 `EmstoneNvrClient`를 만드는 팩토리."""

    def _build(nvr: NvrInfo) -> EmstoneNvrClient:
        settings = get_settings()
        connection = NvrConnectionInfo(
            ip_address=nvr.ip_address,
            port=nvr.port,
            account_id=nvr.account_id,
            account_password=decrypt_secret(nvr.account_password),
            api_base_url=nvr.api_base_url,
        )
        return EmstoneNvrClient(
            connection,
            connect_timeout_sec=settings.nvr_connect_timeout_sec,
            stream_read_timeout_sec=settings.nvr_stream_read_timeout_sec,
        )

    return _build
