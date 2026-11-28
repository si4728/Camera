"""DB 세션/커넥션 설정.

SQLAlchemy 엔진과 세션 팩토리를 초기화하고, FastAPI 의존성 주입용 get_db()를 제공한다.
"""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

settings = get_settings()

# pool_pre_ping: 커넥션 풀에서 꺼낸 연결이 끊어져 있으면(DB 재시작 등) 자동으로 재연결한다.
engine = create_engine(settings.database_url, pool_pre_ping=True)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def get_db() -> Generator[Session, None, None]:
    """요청 단위 DB 세션을 생성하고, 요청이 끝나면 반드시 닫는다.

    FastAPI 라우트에서 `db: Session = Depends(get_db)` 형태로 주입해 사용한다.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
