#!/usr/bin/env bash
# OnVision PostgreSQL 초기화 스크립트
#
# docker-compose의 db 서비스가 이 폴더(infra/postgres/)를
# /docker-entrypoint-initdb.d 로 마운트하며, 데이터 볼륨이 비어있는 최초 기동 시에만
# 공식 postgres 이미지 엔트리포인트가 이 스크립트를 1회 자동 실행한다.

set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    -- nvr_info.account_password 등 민감정보 암호화에 활용할 수 있도록 미리 활성화
    CREATE EXTENSION IF NOT EXISTS pgcrypto;

    ALTER DATABASE "$POSTGRES_DB" SET timezone TO 'Asia/Seoul';
EOSQL
