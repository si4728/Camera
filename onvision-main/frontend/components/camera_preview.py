"""
NVR 참고 영상 표시 컴포넌트.

zone_editor.py가 폴리곤을 그릴 배경 이미지로 쓸 스냅샷을 백엔드의
Live 스트림 프록시(app/api/cameras.py)에서 가져온다. 프록시가 실제 NVR과의
인증/연결을 다 처리해주므로, 프론트는 카메라 스냅샷의 접속 정보(NVR IP,
계정 등)를 전혀 몰라도 된다 - camera_id만 알면 됨.
"""

import io

import httpx
from PIL import Image


def fetch_camera_snapshot(
    backend_url: str, camera_id: int, timeout: float = 5.0
) -> Image.Image | None:
    """카메라 스냅샷(JPEG) 1장을 가져와 PIL Image로 반환. 실패하면 None."""
    try:
        response = httpx.get(
            f"{backend_url}/api/cameras/{camera_id}/live/snapshot", timeout=timeout
        )
        response.raise_for_status()
        return Image.open(io.BytesIO(response.content))
    except (httpx.HTTPError, OSError):
        return None
