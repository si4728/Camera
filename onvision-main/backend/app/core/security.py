"""DB에 저장하는 외부 계정 비밀번호의 대칭키 암호화."""

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings


class CredentialEncryptionError(Exception):
    """암호화 키가 설정되지 않았거나, 저장된 값이 이 키로 복호화되지 않을 때."""


@lru_cache
def _get_fernet() -> Fernet:
    key = get_settings().credential_encryption_key
    if not key:
        raise CredentialEncryptionError(
            "CREDENTIAL_ENCRYPTION_KEY가 설정되지 않았습니다. "
            '`python -c "from cryptography.fernet import Fernet; '
            'print(Fernet.generate_key().decode())"`로 키를 생성해 '
            "backend/.env의 CREDENTIAL_ENCRYPTION_KEY에 설정하세요."
        )
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise CredentialEncryptionError(
            "CREDENTIAL_ENCRYPTION_KEY 형식이 올바르지 않습니다(Fernet 키는 32바이트를 "
            "urlsafe-base64로 인코딩한 문자열이어야 합니다)."
        ) from exc


def encrypt_secret(plain_text: str) -> str:
    """평문을 암호화해 DB에 저장할 문자열로 변환한다."""
    return _get_fernet().encrypt(plain_text.encode()).decode()


def decrypt_secret(cipher_text: str) -> str:
    """DB에 저장된 암호문을 복호화한다.

    저장된 값이 이 키로 만든 것이 아니거나(키가 바뀐 경우 등) 손상된 경우
    `CredentialEncryptionError`를 던진다.
    """
    try:
        return _get_fernet().decrypt(cipher_text.encode()).decode()
    except InvalidToken as exc:
        raise CredentialEncryptionError(
            "저장된 값을 현재 CREDENTIAL_ENCRYPTION_KEY로 복호화할 수 없습니다."
        ) from exc
