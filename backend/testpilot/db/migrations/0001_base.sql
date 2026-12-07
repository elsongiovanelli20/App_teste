-- TestPilot AI · 0001 · extensões, utilitários e núcleo
-- Todas as extensões abaixo vêm com o PostgreSQL (contrib), inclusive no Windows.
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS ltree;
CREATE EXTENSION IF NOT EXISTS btree_gin;

CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS sec;
CREATE SCHEMA IF NOT EXISTS lic;
CREATE SCHEMA IF NOT EXISTS kb;
CREATE SCHEMA IF NOT EXISTS map;
CREATE SCHEMA IF NOT EXISTS plan;
CREATE SCHEMA IF NOT EXISTS code;
CREATE SCHEMA IF NOT EXISTS run;
CREATE SCHEMA IF NOT EXISTS agent;
CREATE SCHEMA IF NOT EXISTS sched;
CREATE SCHEMA IF NOT EXISTS ai;
CREATE SCHEMA IF NOT EXISTS obs;
CREATE SCHEMA IF NOT EXISTS audit;

-- updated_at automático
CREATE OR REPLACE FUNCTION core.touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END $$;

-- Cria partições mensais [início do mês, +1 mês) para uma tabela particionada por RANGE(timestamptz).
-- Chamada na migração e diariamente pelo agendador (core.ensure_partitions).
CREATE OR REPLACE FUNCTION core.create_monthly_partitions(parent regclass, from_month date, months int)
RETURNS int LANGUAGE plpgsql AS $$
DECLARE
  i int; created int := 0; start_d date; end_d date; part_name text;
  sch text := split_part(parent::text, '.', 1);
  tbl text := split_part(parent::text, '.', 2);
BEGIN
  FOR i IN 0..months-1 LOOP
    start_d := (date_trunc('month', from_month) + make_interval(months => i))::date;
    end_d   := (start_d + interval '1 month')::date;
    part_name := format('%s_%s', tbl, to_char(start_d, 'YYYYMM'));
    IF to_regclass(format('%I.%I', sch, part_name)) IS NULL THEN
      EXECUTE format('CREATE TABLE %I.%I PARTITION OF %s FOR VALUES FROM (%L) TO (%L)',
                     sch, part_name, parent, start_d, end_d);
      created := created + 1;
    END IF;
  END LOOP;
  RETURN created;
END $$;

-- Configurações chave/valor (políticas de segurança, diretório raiz, IA, evidências...)
CREATE TABLE core.settings (
  key         text PRIMARY KEY,
  value       jsonb NOT NULL,
  updated_by  bigint,
  updated_at  timestamptz NOT NULL DEFAULT now()
);

-- Projetos (um por aplicação sob teste)
CREATE TABLE core.projects (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  public_id    uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
  key          text NOT NULL UNIQUE CHECK (key ~ '^[A-Z0-9][A-Z0-9_-]{1,31}$'),
  name         text NOT NULL,
  description  text,
  app_type     text NOT NULL DEFAULT 'web' CHECK (app_type IN ('web','desktop','mobile','api','sap_gui','mixed')),
  root_subdir  text NOT NULL,                       -- pasta do projeto dentro do diretório raiz
  max_machines smallint NOT NULL DEFAULT 3,
  max_agents   smallint NOT NULL DEFAULT 1,
  archived_at  timestamptz,
  created_by   bigint,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX projects_name_trgm ON core.projects USING gin (name gin_trgm_ops);
CREATE TRIGGER projects_touch BEFORE UPDATE ON core.projects FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();

-- Ambientes do app sob teste (DEV, HML...). write_lock = só uma execução que grava dados por vez.
CREATE TABLE core.environments (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id   bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  name         text NOT NULL,
  kind         text NOT NULL DEFAULT 'hml' CHECK (kind IN ('dev','hml','qa','preview','prod_readonly')),
  base_url     text,
  executable   text,
  credential_secret_id bigint,
  write_lock   boolean NOT NULL DEFAULT true,
  UNIQUE (project_id, name)
);

-- Pastas (árvore com ltree: subárvore = consulta indexada "path <@ 'financeiro'")
CREATE TABLE core.folders (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id  bigint REFERENCES core.projects(id) ON DELETE CASCADE,
  name        text NOT NULL,
  path        ltree NOT NULL UNIQUE,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX folders_path_gist ON core.folders USING gist (path);

-- Registro de migrações aplicadas
CREATE TABLE IF NOT EXISTS core.schema_migrations (
  version    text PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now(),
  checksum   text NOT NULL
);
