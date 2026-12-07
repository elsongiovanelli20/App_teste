-- TestPilot AI · 0004 · planos de teste versionados e código gerado

CREATE TABLE plan.plans (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  public_id          uuid NOT NULL DEFAULT gen_random_uuid() UNIQUE,
  project_id         bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  folder_id          bigint REFERENCES core.folders(id) ON DELETE SET NULL,
  name               text NOT NULL,
  tags               text[] NOT NULL DEFAULT '{}',
  owner_id           bigint REFERENCES sec.users(id),
  status             text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','in_review','approved','obsolete','archived')),
  default_mode       text NOT NULL DEFAULT 'script' CHECK (default_mode IN ('script','agent','hybrid')),
  current_version_id bigint,             -- última versão aprovada
  latest_version_id  bigint,             -- última versão criada
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, name)
);
CREATE INDEX plans_project_status ON plan.plans (project_id, status);
CREATE INDEX plans_folder ON plan.plans (folder_id);
CREATE INDEX plans_tags ON plan.plans USING gin (tags);
CREATE INDEX plans_name_trgm ON plan.plans USING gin (name gin_trgm_ops);
CREATE TRIGGER plans_touch BEFORE UPDATE ON plan.plans FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();

CREATE TABLE plan.versions (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  plan_id         bigint NOT NULL REFERENCES plan.plans(id) ON DELETE CASCADE,
  major           int NOT NULL,
  minor           int NOT NULL DEFAULT 0,
  label           text GENERATED ALWAYS AS ('v' || major || CASE WHEN minor > 0 THEN '.' || minor ELSE '' END) STORED,
  status          text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','in_review','approved','superseded','rejected')),
  generated_by    text NOT NULL CHECK (generated_by IN ('ai','user','ai_adjustment')),
  source_ids      bigint[] NOT NULL DEFAULT '{}',
  parent_id       bigint REFERENCES plan.versions(id),
  change_summary  jsonb NOT NULL DEFAULT '{}',   -- {"added":5,"changed":3,"removed":1}
  content_hash    bytea,
  created_by      bigint REFERENCES sec.users(id),
  created_at      timestamptz NOT NULL DEFAULT now(),
  approved_by     bigint REFERENCES sec.users(id),
  approved_at     timestamptz,
  UNIQUE (plan_id, major, minor)
);
CREATE INDEX versions_plan_recent ON plan.versions (plan_id, created_at DESC);
ALTER TABLE plan.plans ADD CONSTRAINT plans_current_fk FOREIGN KEY (current_version_id) REFERENCES plan.versions(id);
ALTER TABLE plan.plans ADD CONSTRAINT plans_latest_fk  FOREIGN KEY (latest_version_id)  REFERENCES plan.versions(id);

CREATE TABLE plan.suites (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  version_id  bigint NOT NULL REFERENCES plan.versions(id) ON DELETE CASCADE,
  code        text NOT NULL,
  name        text NOT NULL,
  ord         int NOT NULL,
  UNIQUE (version_id, code)
);

CREATE TABLE plan.cases (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  version_id     bigint NOT NULL REFERENCES plan.versions(id) ON DELETE CASCADE,
  suite_id       bigint REFERENCES plan.suites(id) ON DELETE SET NULL,
  code           text NOT NULL,                 -- CT-004: estável entre versões (base da comparação)
  title          text NOT NULL,
  priority       text NOT NULL DEFAULT 'medium' CHECK (priority IN ('critical','high','medium','low')),
  kinds          text[] NOT NULL DEFAULT '{}',  -- positive, negative, regression, smoke, api, visual, bpm, performance
  exec_mode      text NOT NULL DEFAULT 'script' CHECK (exec_mode IN ('script','agent','hybrid')),
  preconditions  text,
  test_data      jsonb NOT NULL DEFAULT '{}',
  expected       text,
  agent_instructions text,                     -- usadas quando exec_mode = agent/hybrid
  traceability   jsonb NOT NULL DEFAULT '{}',  -- {"source":"PDD p.12","code":"titulo.validator.ts:48"}
  ord            int NOT NULL,
  UNIQUE (version_id, code)
);
CREATE INDEX cases_suite ON plan.cases (suite_id, ord);
CREATE INDEX cases_kinds ON plan.cases USING gin (kinds);

CREATE TABLE plan.steps (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  case_id    bigint NOT NULL REFERENCES plan.cases(id) ON DELETE CASCADE,
  ord        int NOT NULL,
  action     text NOT NULL,
  data       text,
  expected   text,
  object_id  bigint REFERENCES map.objects(id) ON DELETE SET NULL,
  UNIQUE (case_id, ord)
);

-- Matriz de rastreabilidade caso ↔ requisito
CREATE TABLE plan.case_requirements (
  case_id        bigint NOT NULL REFERENCES plan.cases(id) ON DELETE CASCADE,
  requirement_id bigint NOT NULL REFERENCES kb.requirements(id) ON DELETE CASCADE,
  PRIMARY KEY (case_id, requirement_id)
);
CREATE INDEX case_requirements_req ON plan.case_requirements (requirement_id);

-- Regras de aceitação aprendidas com contestações
CREATE TABLE plan.acceptance_rules (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id    bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  text          text NOT NULL,
  origin        text NOT NULL CHECK (origin IN ('contestation','user','ai')),
  created_by    bigint REFERENCES sec.users(id),
  confirmations int NOT NULL DEFAULT 1,
  active        boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX acceptance_rules_active ON plan.acceptance_rules (project_id) WHERE active;

-- ===== Código gerado =====
CREATE TABLE code.artifacts (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  version_id     bigint NOT NULL REFERENCES plan.versions(id) ON DELETE CASCADE,
  revision       int NOT NULL DEFAULT 1,
  framework      text NOT NULL CHECK (framework IN ('playwright','selenium','pywinauto','appium','requests')),
  structure      text NOT NULL DEFAULT 'pytest_page_objects',
  vision_mode    text NOT NULL DEFAULT 'fallback' CHECK (vision_mode IN ('fallback','always','off')),
  status         text NOT NULL DEFAULT 'generating' CHECK (status IN ('generating','ready','failed','superseded')),
  storage_path   text,
  files_count    int NOT NULL DEFAULT 0,
  checks         jsonb NOT NULL DEFAULT '{}',
  ai_provider    text,
  created_by     bigint REFERENCES sec.users(id),
  created_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (version_id, revision)
);

CREATE TABLE code.files (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  artifact_id  bigint NOT NULL REFERENCES code.artifacts(id) ON DELETE CASCADE,
  path         text NOT NULL,
  sha256       bytea NOT NULL,
  case_code    text,
  UNIQUE (artifact_id, path)
);
