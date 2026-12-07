-- TestPilot AI · 0003 · fontes de conhecimento, Git, BPM e mapeamento do app

CREATE TABLE kb.sources (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id  bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  kind        text NOT NULL CHECK (kind IN ('pdd','sdd','document','diagram','bpmn','video','transcript',
                                            'conversation','screenshot','git_repo','user_story','openapi',
                                            'bpm_engine','test_plan_text')),
  title       text NOT NULL,
  file_path   text,                    -- caminho dentro de <raiz>/<projeto>/fontes
  sha256      bytea,
  size_bytes  bigint,
  mime        text,
  status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','processing','ready','error')),
  progress    smallint NOT NULL DEFAULT 0,
  summary     jsonb NOT NULL DEFAULT '{}',   -- ex.: {"requirements":42,"rules":7}
  ai_provider text,                          -- quem processou (claude, local...)
  confidential boolean NOT NULL DEFAULT false, -- true = só modelo local
  error       text,
  created_by  bigint REFERENCES sec.users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sources_project_kind ON kb.sources (project_id, kind);
CREATE INDEX sources_pending ON kb.sources (created_at) WHERE status IN ('pending','processing');
CREATE UNIQUE INDEX sources_dedup ON kb.sources (project_id, sha256) WHERE sha256 IS NOT NULL;
CREATE TRIGGER sources_touch BEFORE UPDATE ON kb.sources FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();

-- Trechos extraídos para busca textual (tsvector português) — base do RAG local
CREATE TABLE kb.chunks (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_id   bigint NOT NULL REFERENCES kb.sources(id) ON DELETE CASCADE,
  project_id  bigint NOT NULL,
  ord         int NOT NULL,
  locator     text,                    -- "p. 12", "00:14:32", "tela_07.png"
  content     text NOT NULL,
  tsv         tsvector GENERATED ALWAYS AS (to_tsvector('portuguese', content)) STORED
);
CREATE INDEX chunks_tsv ON kb.chunks USING gin (tsv);
CREATE INDEX chunks_project ON kb.chunks (project_id, source_id);

-- Requisitos, regras de negócio e critérios de aceite extraídos
CREATE TABLE kb.requirements (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id  bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  source_id   bigint REFERENCES kb.sources(id) ON DELETE SET NULL,
  code        text NOT NULL,                       -- REQ-017, RN-22, AC-3
  kind        text NOT NULL CHECK (kind IN ('requirement','business_rule','acceptance_criterion')),
  story_key   text,                                -- FIN-1312
  text        text NOT NULL,
  locator     text,
  active      boolean NOT NULL DEFAULT true,
  UNIQUE (project_id, code)
);
CREATE INDEX requirements_story ON kb.requirements (project_id, story_key) WHERE story_key IS NOT NULL;

-- Lacunas/perguntas da IA para o usuário
CREATE TABLE kb.gaps (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id  bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  question    text NOT NULL,
  answer      text,
  status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open','answered','dismissed')),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX gaps_open ON kb.gaps (project_id) WHERE status = 'open';

-- Repositórios Git (somente leitura)
CREATE TABLE kb.git_repos (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id      bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  url             text NOT NULL,
  branch          text NOT NULL DEFAULT 'develop',
  auth_secret_id  bigint REFERENCES sec.secrets(id),
  include_paths   text[] NOT NULL DEFAULT '{}',
  exclude_paths   text[] NOT NULL DEFAULT '{node_modules/,dist/,bin/,obj/}',
  webhook_secret_id bigint REFERENCES sec.secrets(id),
  stack           jsonb NOT NULL DEFAULT '{}',
  last_commit     text,
  last_synced_at  timestamptz,
  UNIQUE (project_id, url)
);

CREATE TABLE kb.git_commits (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  repo_id      bigint NOT NULL REFERENCES kb.git_repos(id) ON DELETE CASCADE,
  sha          text NOT NULL,
  author       text,
  committed_at timestamptz,
  message      text,
  files        text[] NOT NULL DEFAULT '{}',
  impacted_screen_ids bigint[] NOT NULL DEFAULT '{}',
  UNIQUE (repo_id, sha)
);
CREATE INDEX git_commits_recent ON kb.git_commits (repo_id, committed_at DESC);
CREATE INDEX git_commits_files ON kb.git_commits USING gin (files);

-- Entidades do código: rotas, componentes, endpoints, validações
CREATE TABLE kb.code_entities (
  id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  repo_id    bigint NOT NULL REFERENCES kb.git_repos(id) ON DELETE CASCADE,
  kind       text NOT NULL CHECK (kind IN ('route','component','endpoint','validation','test_id')),
  name       text NOT NULL,
  file_path  text NOT NULL,
  line       int,
  meta       jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX code_entities_lookup ON kb.code_entities (repo_id, kind);
CREATE INDEX code_entities_file ON kb.code_entities (repo_id, file_path);
CREATE INDEX code_entities_name_trgm ON kb.code_entities USING gin (name gin_trgm_ops);

-- Motores BPM e processos importados
CREATE TABLE kb.bpm_engines (
  id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id     bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  vendor         text NOT NULL CHECK (vendor IN ('camunda7','camunda8','bizagi','pega','bonita','jbpm','flowable','power_automate','file')),
  base_url       text,
  auth_secret_id bigint REFERENCES sec.secrets(id)
);

CREATE TABLE kb.bpm_processes (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id   bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  engine_id    bigint REFERENCES kb.bpm_engines(id),
  process_key  text NOT NULL,
  version      int NOT NULL,
  name         text NOT NULL,
  bpmn_xml     text NOT NULL,
  dmn          jsonb NOT NULL DEFAULT '[]',
  imported_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, process_key, version)
);

CREATE TABLE kb.bpm_elements (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  process_id  bigint NOT NULL REFERENCES kb.bpm_processes(id) ON DELETE CASCADE,
  element_id  text NOT NULL,
  kind        text NOT NULL,       -- startEvent, userTask, serviceTask, exclusiveGateway, timer...
  name        text,
  lane        text,
  outgoing    text[] NOT NULL DEFAULT '{}',
  UNIQUE (process_id, element_id)
);

-- ===== Mapeamento do app =====
CREATE TABLE map.screens (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id      bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  parent_id       bigint REFERENCES map.screens(id) ON DELETE SET NULL,
  route           text,
  name            text NOT NULL,
  origins         text[] NOT NULL DEFAULT '{}',   -- live, image, code
  out_of_scope    boolean NOT NULL DEFAULT false,
  last_seen_build text,
  screenshot_path text,
  UNIQUE (project_id, name)
);

CREATE TABLE map.objects (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id    bigint NOT NULL,
  screen_id     bigint NOT NULL REFERENCES map.screens(id) ON DELETE CASCADE,
  logical_name  text NOT NULL,
  kind          text NOT NULL,                  -- button, input, select, grid, link, menu...
  label         text,
  attributes    jsonb NOT NULL DEFAULT '{}',
  stability     text NOT NULL DEFAULT 'high' CHECK (stability IN ('high','medium','low')),
  origins       text[] NOT NULL DEFAULT '{}',
  UNIQUE (screen_id, logical_name)
);
CREATE INDEX objects_project ON map.objects (project_id);
CREATE INDEX objects_label_trgm ON map.objects USING gin (label gin_trgm_ops);

-- Estratégias de localização em ordem: testid → aria → css → xpath → ocr_text → image_anchor → coordinates
CREATE TABLE map.locators (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  object_id   bigint NOT NULL REFERENCES map.objects(id) ON DELETE CASCADE,
  priority    smallint NOT NULL,
  strategy    text NOT NULL CHECK (strategy IN ('testid','aria','css','xpath','text','ocr_text','image_anchor','coordinates','uia')),
  value       jsonb NOT NULL,              -- {"selector":"..."} | {"text":"...","offset":[0,22]} | {"image":"ancoras/x.png","threshold":0.9}
  confidence  real,
  last_ok_at  timestamptz,
  failures    int NOT NULL DEFAULT 0,
  UNIQUE (object_id, priority)
);

CREATE TABLE map.runs (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id  bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  modes       text[] NOT NULL,             -- live, image, code
  status      text NOT NULL DEFAULT 'queued',
  stats       jsonb NOT NULL DEFAULT '{}',
  started_at  timestamptz,
  finished_at timestamptz
);
