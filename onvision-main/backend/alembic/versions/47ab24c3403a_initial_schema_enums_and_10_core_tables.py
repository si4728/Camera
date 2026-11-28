"""initial schema: enums and 10 core tables

ERD CLOUD를 기준으로 작성한 초기 리비전이다.
- ENUM 타입 6종: camera_type_enum, event_status_enum, object_type_enum,
  send_type_enum, send_status_enum, risk_level_enum
- 테이블 10종: nvr_info, camera, zone, event_type, zone_event_type,
  threshold_setting, event, event_object, event_object_position, event_send_log

Revision ID: 47ab24c3403a
Revises:
Create Date: 2026-08-05 02:37:45.172082

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "47ab24c3403a"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # 0. ENUM 타입 정의
    op.execute("""
        CREATE TYPE camera_type_enum AS ENUM ('GENERAL', 'THERMAL');
        CREATE TYPE event_status_enum AS ENUM ('ONGOING', 'ENDED');
        CREATE TYPE object_type_enum AS ENUM ('PERSON', 'FORKLIFT', 'DOOR', 'EQUIPMENT');
        CREATE TYPE send_type_enum AS ENUM ('START', 'ONGOING', 'END');
        CREATE TYPE send_status_enum AS ENUM ('SENT', 'FAILED');
        CREATE TYPE risk_level_enum AS ENUM ('WARNING', 'DANGER');
    """)

    # 1. NVR 연동 정보
    op.execute("""
        CREATE TABLE nvr_info (
            nvr_id            BIGSERIAL PRIMARY KEY,
            nvr_name          VARCHAR(100) NOT NULL,
            ip_address        VARCHAR(45)  NOT NULL,
            port              INTEGER      NOT NULL,
            account_id        VARCHAR(100) NOT NULL,
            account_password  VARCHAR(255) NOT NULL,
            api_base_url      VARCHAR(255) NOT NULL,
            created_at        TIMESTAMP    NOT NULL DEFAULT now(),
            updated_at        TIMESTAMP    NOT NULL DEFAULT now()
        );
        COMMENT ON TABLE nvr_info IS 'NVR(엠스톤 NVR) 연동 접속 정보';
    """)

    # 2. 카메라
    op.execute("""
        CREATE TABLE camera (
            camera_id        BIGSERIAL PRIMARY KEY,
            nvr_id           BIGINT            NOT NULL REFERENCES nvr_info(nvr_id),
            channel_no       INTEGER           NOT NULL,
            camera_name      VARCHAR(100)      NOT NULL,
            camera_type      camera_type_enum  NOT NULL,
            install_location VARCHAR(255),
            screen_width     INTEGER           NOT NULL,
            screen_height    INTEGER           NOT NULL,
            is_active        BOOLEAN           NOT NULL DEFAULT true,
            created_at       TIMESTAMP         NOT NULL DEFAULT now(),
            updated_at       TIMESTAMP         NOT NULL DEFAULT now(),
            CONSTRAINT uq_camera_channel UNIQUE (nvr_id, channel_no)
        );
        COMMENT ON TABLE camera IS '카메라 마스터(일반/열화상)';
        COMMENT ON COLUMN camera.screen_width IS '좌표 기준 화면 가로 크기(px)';
        COMMENT ON COLUMN camera.screen_height IS '좌표 기준 화면 세로 크기(px)';
    """)

    # 3. 구역/RoI 설정
    op.execute("""
        CREATE TABLE zone (
            zone_id         BIGSERIAL PRIMARY KEY,
            camera_id       BIGINT       NOT NULL REFERENCES camera(camera_id),
            zone_name       VARCHAR(100) NOT NULL,
            polygon_points  JSONB        NOT NULL,
            screen_width    INTEGER      NOT NULL,
            screen_height   INTEGER      NOT NULL,
            is_active       BOOLEAN      NOT NULL DEFAULT true,
            created_at      TIMESTAMP    NOT NULL DEFAULT now(),
            updated_at      TIMESTAMP    NOT NULL DEFAULT now(),
            CONSTRAINT chk_zone_polygon_min_points CHECK (jsonb_array_length(polygon_points) >= 3)
        );
        COMMENT ON TABLE zone IS '카메라별 구역/RoI 설정. 형태(사각형/다각형) 구분 없이 폴리곤 좌표 배열로만 표현. 가상펜스도 폴리곤 1개만 필요(경고 판정은 zone_event_type.warning_margin_px로 처리)';
        COMMENT ON COLUMN zone.polygon_points IS '꼭짓점 좌표 배열(JSON). JSON 배열은 원소 순서를 보장하므로 배열 위치가 곧 꼭짓점 순서이며 별도 order 필드는 두지 않음. SQL에서 순서가 필요하면 jsonb_array_elements(polygon_points) WITH ORDINALITY 사용';
    """)

    # 4. 이벤트 유형 코드 (점검용 전역 스위치)
    op.execute("""
        CREATE TABLE event_type (
            event_type_code       VARCHAR(30) PRIMARY KEY,
            event_type_name       VARCHAR(100) NOT NULL,
            is_active             BOOLEAN      NOT NULL DEFAULT false,
            detection_timeout_sec INTEGER      NOT NULL DEFAULT 5,
            notify_interval_sec   INTEGER      NOT NULL DEFAULT 3,
            description           VARCHAR(255),
            CONSTRAINT chk_event_type_timeout_positive CHECK (detection_timeout_sec > 0),
            CONSTRAINT chk_event_type_interval_positive CHECK (notify_interval_sec > 0)
        );
        COMMENT ON TABLE event_type IS '이벤트 유형 코드 - 점검용 전역 온오프, 종료/알림 타이밍 정의. 객체 관계 유형(SINGLE/MULTI), 최소 슬롯 수, 구역 필요 여부는 유형별 고정값이라 애플리케이션 코드 상수로 관리(DB 컬럼 아님). 마크로버 전송 코드는 event_type_code를 그대로 사용';
        COMMENT ON COLUMN event_type.is_active IS '평소 false, 현장 점검/검증 시에만 담당자가 이벤트 유형 전체를 true로 전환(카메라/구역별 개별 제어는 지원하지 않음)';
        COMMENT ON COLUMN event_type.detection_timeout_sec IS '마지막 감지 이후 이 시간(초) 동안 재감지가 없으면 이벤트 종료 처리';
        COMMENT ON COLUMN event_type.notify_interval_sec IS 'ONGOING 상태 동안 마크로버에 반복 알림을 보낼 간격(초)';
    """)

    # 5. 구역-감지기능 매핑 (다대다, 가상펜스 경고 마진 포함)
    op.execute("""
        CREATE TABLE zone_event_type (
            zone_id            BIGINT      NOT NULL REFERENCES zone(zone_id) ON DELETE CASCADE,
            event_type_code    VARCHAR(30) NOT NULL REFERENCES event_type(event_type_code),
            warning_margin_px  INTEGER,
            is_active          BOOLEAN     NOT NULL DEFAULT true,
            created_at         TIMESTAMP   NOT NULL DEFAULT now(),
            updated_at         TIMESTAMP   NOT NULL DEFAULT now(),
            PRIMARY KEY (zone_id, event_type_code),
            CONSTRAINT chk_zone_event_type_margin_positive CHECK (warning_margin_px IS NULL OR warning_margin_px > 0)
        );
        COMMENT ON TABLE zone_event_type IS '구역-감지기능 다대다 매핑. 한 구역에 여러 기능을 동시에 적용할 수 있음. 구역이 필요한 유형만 등록 대상(애플리케이션 코드에서 판단). 전역 온/오프는 event_type.is_active가, 구역별 개별 온/오프는 이 테이블의 is_active가 담당하며 둘은 AND 조건으로 함께 적용된다';
        COMMENT ON COLUMN zone_event_type.warning_margin_px IS 'VIRTUAL_FENCE 매핑에만 사용, 그 외 유형은 NULL. 구역 경계로부터 바깥쪽 이 픽셀 거리 이내는 WARNING, 폴리곤 내부는 DANGER로 비전 AI 엔진이 판정';
        COMMENT ON COLUMN zone_event_type.is_active IS '구역별 개별 온/오프 스위치(기본 true). event_type.is_active(전역)와 별개로, 실제 감지 동작은 두 값 모두 true일 때만 성립';
        COMMENT ON COLUMN zone_event_type.updated_at IS 'is_active 토글 또는 warning_margin_px 변경 시점 추적용';
    """)

    # 6. 임계값 설정 (설비 표면온도 전용)
    op.execute("""
        CREATE TABLE threshold_setting (
            threshold_id         BIGSERIAL PRIMARY KEY,
            camera_id            BIGINT REFERENCES camera(camera_id),
            zone_id              BIGINT REFERENCES zone(zone_id),
            min_threshold_value  NUMERIC(10,2),
            max_threshold_value  NUMERIC(10,2),
            unit                 VARCHAR(20)    NOT NULL,
            is_active            BOOLEAN        NOT NULL DEFAULT true,
            created_at           TIMESTAMP      NOT NULL DEFAULT now(),
            updated_at           TIMESTAMP      NOT NULL DEFAULT now(),
            CONSTRAINT chk_threshold_setting_min_or_max_required CHECK (min_threshold_value IS NOT NULL OR max_threshold_value IS NOT NULL),
            CONSTRAINT chk_threshold_setting_min_max_order CHECK (min_threshold_value IS NULL OR max_threshold_value IS NULL OR min_threshold_value <= max_threshold_value)
        );
        COMMENT ON TABLE threshold_setting IS '마크로버 API로 수신한 설비 표면온도 임계값 설정. 다른 임계값 유형/출처가 없어 threshold_type·source 컬럼은 두지 않음. 값 변경 시에도 이력 보존을 위해 하드 삭제하지 않고 is_active로 비활성화. 단일 threshold_value 대신 min/max 두 컬럼으로 분리해 상한/하한 중 어느 쪽이든(또는 둘 다) 표현 가능하도록 함';
        COMMENT ON COLUMN threshold_setting.min_threshold_value IS '하한 임계값(이 값 미만이면 경고). NULL이면 하한 미검사. max_threshold_value와 최소 하나는 값이 있어야 함(chk_threshold_setting_min_or_max_required)';
        COMMENT ON COLUMN threshold_setting.max_threshold_value IS '상한 임계값(이 값 초과면 경고). NULL이면 상한 미검사. min_threshold_value와 최소 하나는 값이 있어야 함(chk_threshold_setting_min_or_max_required)';
        COMMENT ON COLUMN threshold_setting.created_at IS '등록일시이자 적용 시작 시각(마크로버 API 값 수신 즉시 적용되어 effective_from을 별도로 두지 않음)';
    """)

    # 7. 이벤트 이력 (진행중/종료 상태 포함, 위험도는 재감지 시 갱신)
    op.execute("""
        CREATE TABLE event (
            event_id         BIGSERIAL PRIMARY KEY,
            event_type_code  VARCHAR(30)       NOT NULL REFERENCES event_type(event_type_code),
            camera_id        BIGINT            NOT NULL REFERENCES camera(camera_id),
            zone_id          BIGINT            REFERENCES zone(zone_id),
            threshold_id     BIGINT            REFERENCES threshold_setting(threshold_id),
            started_at       TIMESTAMP         NOT NULL,
            last_detected_at TIMESTAMP         NOT NULL,
            last_notified_at TIMESTAMP         NOT NULL,
            ended_at         TIMESTAMP,
            event_status     event_status_enum NOT NULL DEFAULT 'ONGOING',
            risk_level       risk_level_enum,
            created_at       TIMESTAMP         NOT NULL DEFAULT now(),
            CONSTRAINT chk_event_status_ended_at CHECK (
                (event_status = 'ONGOING' AND ended_at IS NULL) OR
                (event_status = 'ENDED' AND ended_at IS NOT NULL)
            )
        );
        COMMENT ON TABLE event IS '감지 이벤트 이력. 객체 트래킹 미수행으로 재감지가 끊기면(event_type.detection_timeout_sec 경과) 종료 처리. 마크로버 전송 상태는 이 테이블에 두지 않고 event_send_log가 유일한 소스';
        COMMENT ON COLUMN event.last_detected_at IS '동일 조건이 마지막으로 재확인된 시각(타임아웃 판정 기준)';
        COMMENT ON COLUMN event.last_notified_at IS '마크로버에 START/ONGOING 알림을 실제로 보낸 마지막 시각(event_type.notify_interval_sec 간격 판정 기준). 알림을 보내지 않고 건너뛴 재감지는 이 값을 갱신하지 않는다';
        COMMENT ON COLUMN event.ended_at IS '이벤트 종료 시각(NULL이면 진행중)';
        COMMENT ON COLUMN event.risk_level IS 'WARNING/DANGER(가상펜스 전용, 그 외 NULL). 생성 시점 고정값이 아니라 재감지마다 갱신되는 현재 위험도. 폴리곤 내부=DANGER, warning_margin_px 이내=WARNING';
    """)

    # 8. 이벤트 내 감지 슬롯 (핵심 규칙 반영, 객체 트래킹 미수행, 역할 구분 없음)
    op.execute("""
        CREATE TABLE event_object (
            event_object_id  BIGSERIAL PRIMARY KEY,
            event_id         BIGINT            NOT NULL REFERENCES event(event_id) ON DELETE CASCADE,
            object_type_code object_type_enum  NOT NULL,
            created_at       TIMESTAMP         NOT NULL DEFAULT now()
        );
        COMMENT ON TABLE event_object IS '이벤트 내 감지 슬롯. 객체 트래킹을 하지 않으므로 이벤트 범위 내에서만 유효. 충돌위험은 event_id당 2건 이상, 그 외는 1건이 원칙(고정값, 애플리케이션 코드에서 검증). 슬롯 간 역할 구분 없음';
    """)

    # 9. 슬롯별 위치 이력 (진행 중 반복 감지 스냅샷, 1:N)
    op.execute("""
        CREATE TABLE event_object_position (
            position_id      BIGSERIAL PRIMARY KEY,
            event_object_id  BIGINT    NOT NULL REFERENCES event_object(event_object_id) ON DELETE CASCADE,
            captured_at      TIMESTAMP NOT NULL,
            pos_x            INTEGER   NOT NULL,
            pos_y            INTEGER   NOT NULL,
            width            INTEGER   NOT NULL,
            height           INTEGER   NOT NULL,
            screen_width     INTEGER   NOT NULL,
            screen_height    INTEGER   NOT NULL,
            confidence_score NUMERIC(5,4),
            created_at       TIMESTAMP NOT NULL DEFAULT now(),
            CONSTRAINT chk_position_width_positive CHECK (width > 0),
            CONSTRAINT chk_position_height_positive CHECK (height > 0),
            CONSTRAINT chk_position_confidence_range CHECK (confidence_score IS NULL OR (confidence_score >= 0 AND confidence_score <= 1))
        );
        COMMENT ON TABLE event_object_position IS '이벤트 내 감지 슬롯의 위치 이력(진행 중 반복 감지될 때마다 스냅샷 추가, 1:N)';
        COMMENT ON COLUMN event_object_position.screen_width IS '이 좌표의 기준 화면 가로 크기(px)';
        COMMENT ON COLUMN event_object_position.screen_height IS '이 좌표의 기준 화면 세로 크기(px)';
    """)

    # 10. 마크로버 전송 이력 (시작/진행중/종료, 위험도 스냅샷 포함, 유일한 상태 소스, 재시도 없음)
    op.execute("""
        CREATE TABLE event_send_log (
            send_log_id      BIGSERIAL PRIMARY KEY,
            event_id         BIGINT            NOT NULL REFERENCES event(event_id) ON DELETE CASCADE,
            send_type        send_type_enum    NOT NULL,
            send_status      send_status_enum  NOT NULL,
            risk_level       risk_level_enum,
            sent_at          TIMESTAMP         NOT NULL DEFAULT now(),
            http_status_code INTEGER,
            response_body    TEXT,
            created_at       TIMESTAMP         NOT NULL DEFAULT now()
        );
        COMMENT ON TABLE event_send_log IS '이벤트 생명주기별 마크로버 전송 이력(시작/진행중 주기/종료). 전송 실패 시 재시도하지 않음(네트워크 문제로 간주). 이 테이블이 마크로버 전송 상태의 유일한 진실';
        COMMENT ON COLUMN event_send_log.send_status IS 'SENT(성공)/FAILED(실패). http_status_code만으로는 애매한 케이스(응답 자체를 못 받은 네트워크 오류 등)를 명확히 하기 위해 명시적으로 기록';
        COMMENT ON COLUMN event_send_log.risk_level IS 'WARNING/DANGER(가상펜스 전용, 그 외 NULL). 이 알림을 보낸 순간의 event.risk_level 스냅샷';
    """)

    # 인덱스
    op.execute("""
        CREATE INDEX idx_event_started_at ON event(started_at);
        CREATE INDEX idx_event_camera_id ON event(camera_id);
        CREATE INDEX idx_event_status ON event(event_status);
        CREATE INDEX idx_event_object_event_id ON event_object(event_id);
        CREATE INDEX idx_event_object_position_captured ON event_object_position(event_object_id, captured_at);
        CREATE INDEX idx_event_send_log_event_sent ON event_send_log(event_id, sent_at DESC);
        CREATE INDEX idx_zone_polygon_points ON zone USING GIN (polygon_points);
    """)


def downgrade() -> None:
    """Downgrade schema."""
    # 테이블은 FK 참조의 역순으로 제거한다 (자식 -> 부모).
    op.execute("DROP TABLE IF EXISTS event_send_log;")
    op.execute("DROP TABLE IF EXISTS event_object_position;")
    op.execute("DROP TABLE IF EXISTS event_object;")
    op.execute("DROP TABLE IF EXISTS event;")
    op.execute("DROP TABLE IF EXISTS threshold_setting;")
    op.execute("DROP TABLE IF EXISTS zone_event_type;")
    op.execute("DROP TABLE IF EXISTS zone;")
    op.execute("DROP TABLE IF EXISTS camera;")
    op.execute("DROP TABLE IF EXISTS event_type;")
    op.execute("DROP TABLE IF EXISTS nvr_info;")

    op.execute("DROP TYPE IF EXISTS risk_level_enum;")
    op.execute("DROP TYPE IF EXISTS send_status_enum;")
    op.execute("DROP TYPE IF EXISTS send_type_enum;")
    op.execute("DROP TYPE IF EXISTS object_type_enum;")
    op.execute("DROP TYPE IF EXISTS event_status_enum;")
    op.execute("DROP TYPE IF EXISTS camera_type_enum;")
