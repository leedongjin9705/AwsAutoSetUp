-- 확장기능 추가 postgres 계정으로 만들어야됨 select * from pg_available_extensions
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
