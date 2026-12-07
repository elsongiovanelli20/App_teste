-- TestPilot AI · 0005 · máquinas, fila de trabalhos, execuções, agentes, pareceres e gate de qualidade
-- Tabelas de alto volume (case_runs, step_runs, evidences, agent.actions) são particionadas por mês.
-- Em tabelas particionadas não usamos FK de entrada; a integridade é garantida pela aplicação.

CREATE TABLE run.machines (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code             text NOT NULL UNIQUE,           -- WRK-01
  hostname         text NOT NULL,
  os               text,
  kind             text NOT NULL DEFAULT 'web' CHECK (kind IN ('web','desktop','headless','reserve')),
  pool             text NOT NULL DEFAULT 'default',
  capabilities     text[] NOT NULL DEFAULT '{}',   -- chrome, playwright, pywinauto, ocr, gpu, excel, outlook
  cpu_cores        smallint, ram_gb smallint, gpu text,
  max_slots        smallint NOT NULL DEFAULT 2,
  token_hash       bytea NOT NULL UNIQUE,          -- credencial do runner
  status           text NOT NULL DEFAULT 'offline' CHECK (status IN ('online','offline','draining','disabled')),
  agent_version    text,
  last_heartbeat_at timestamptz,
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX machines_caps ON run.machines USING gin (capabilities);

CREATE TABLE run.executions (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code              text NOT NULL UNIQUE,          -- E-1284
  project_id        bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  plan_id           bigint REFERENCES plan.plans(id) ON DELETE SET NULL,
  version_id        bigint REFERENCES plan.versions(id) ON DELETE SET NULL,
  artifact_id       bigint REFERENCES code.artifacts(id) ON DELETE SET NULL,
  environment_id    bigint REFERENCES core.environments(id) ON DELETE SET NULL,
  schedule_id       bigint,
  trigger           text NOT NULL CHECK (trigger IN ('manual','schedule','push','pull_request','deploy_bpm','release','rerun','mcp')),
  trigger_ref       jsonb NOT NULL DEFAULT '{}',   -- {"commit":"a3f9c2","pr":482,"branch":"develop"}
  mode              text NOT NULL CHECK (mode IN ('script','agent','hybrid')),
  test_types        text[] NOT NULL DEFAULT '{}',
  status            text NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued','running','passed','failed','partial','aborted','waiting_human','blocked_license')),
  priority          smallint NOT NULL DEFAULT 50,  -- maior = antes
  build_label       text,
  baseline_id       bigint REFERENCES run.executions(id),
  case_filter       text[],                        -- só estes códigos (reexecução / impacto)
  requested_by      bigint REFERENCES sec.users(id),
  root_path         text,
  summary           jsonb NOT NULL DEFAULT '{}',   -- {"passed":43,"failed":1,"regression":2,...}
  queued_at         timestamptz NOT NULL DEFAULT now(),
  started_at        timestamptz,
  finished_at       timestamptz
);
CREATE INDEX executions_project_recent ON run.executions (project_id, queued_at DESC);
CREATE INDEX executions_plan_recent ON run.executions (plan_id, queued_at DESC);
CREATE INDEX executions_active ON run.executions (status, priority DESC) WHERE status IN ('queued','running','waiting_human');
CREATE SEQUENCE run.execution_code_seq START 1000;

-- Resultado de cada caso dentro de uma execução
CREATE TABLE run.case_runs (
  id            bigint GENERATED ALWAYS AS IDENTITY,
  created_at    timestamptz NOT NULL DEFAULT now(),
  execution_id  bigint NOT NULL,
  project_id    bigint NOT NULL,
  case_id       bigint,
  case_code     text NOT NULL,
  machine_id    bigint,
  attempt       smallint NOT NULL DEFAULT 1,
  status        text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','passed','failed','error','skipped','blocked','retrying','waiting_human','aborted')),
  regression    boolean NOT NULL DEFAULT false,   -- passou na baseline e falhou agora
  autocorrected boolean NOT NULL DEFAULT false,   -- localizador corrigido em tempo de execução
  current_step  smallint NOT NULL DEFAULT 0,
  total_steps   smallint NOT NULL DEFAULT 0,
  current_step_text text,
  started_at    timestamptz,
  finished_at   timestamptz,
  duration_ms   int,
  error         jsonb,
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX case_runs_execution ON run.case_runs (execution_id);
CREATE INDEX case_runs_case_hist ON run.case_runs (project_id, case_code, created_at DESC);  -- histórico/flaky
CREATE INDEX case_runs_live ON run.case_runs (machine_id) WHERE status IN ('running','retrying','waiting_human');

CREATE TABLE run.step_runs (
  id            bigint GENERATED ALWAYS AS IDENTITY,
  created_at    timestamptz NOT NULL DEFAULT now(),
  case_run_id   bigint NOT NULL,
  ord           smallint NOT NULL,
  name          text NOT NULL,
  status        text NOT NULL CHECK (status IN ('running','passed','failed','skipped')),
  duration_ms   int,
  locator_used  text,             -- testid | ocr_text | image_anchor ...
  screenshot    text,
  message       text,
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX step_runs_case ON run.step_runs (case_run_id, ord);

CREATE TABLE run.evidences (
  id            bigint GENERATED ALWAYS AS IDENTITY,
  created_at    timestamptz NOT NULL DEFAULT now(),
  case_run_id   bigint NOT NULL,
  execution_id  bigint NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('screenshot','video','har','log','diff','report','trace')),
  path          text NOT NULL,
  size_bytes    bigint,
  sha256        bytea,
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX evidences_case ON run.evidences (case_run_id);
CREATE INDEX evidences_exec ON run.evidences (execution_id);

-- ===== Fila de trabalhos no próprio PostgreSQL =====
-- Consumo: SELECT ... FOR UPDATE SKIP LOCKED (sem Redis/RabbitMQ, que não têm suporte oficial no Windows).
CREATE TABLE run.jobs (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind          text NOT NULL CHECK (kind IN ('case_run','agent_session','ingest_source','map_app','analyze_repo',
                                              'generate_plan','generate_code','verdict','report','bpm_sync','maintenance')),
  target        text NOT NULL DEFAULT 'server' CHECK (target IN ('server','runner')),
  project_id    bigint,
  execution_id  bigint,
  payload       jsonb NOT NULL DEFAULT '{}',
  priority      smallint NOT NULL DEFAULT 50,
  requires      text[] NOT NULL DEFAULT '{}',   -- capacidades exigidas da máquina
  locks         text[] NOT NULL DEFAULT '{}',   -- recursos exclusivos: env:12:write
  status        text NOT NULL DEFAULT 'ready' CHECK (status IN ('ready','leased','done','failed','dead','cancelled')),
  attempts      smallint NOT NULL DEFAULT 0,
  max_attempts  smallint NOT NULL DEFAULT 3,
  run_after     timestamptz NOT NULL DEFAULT now(),
  leased_by     text,
  leased_until  timestamptz,
  last_error    text,
  created_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz
);
CREATE INDEX jobs_ready ON run.jobs (target, priority DESC, run_after, id) WHERE status = 'ready';
CREATE INDEX jobs_leased ON run.jobs (leased_until) WHERE status = 'leased';
CREATE INDEX jobs_execution ON run.jobs (execution_id) WHERE execution_id IS NOT NULL;

-- Trava de recurso compartilhado (ex.: ambiente HML que só aceita uma execução gravando dados por vez).
-- holder = execução dona da trava: casos da MESMA execução podem rodar em paralelo; outras execuções esperam.
CREATE TABLE run.resource_locks (
  resource     text PRIMARY KEY,
  holder       text NOT NULL,
  acquired_at  timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL
);

-- Pareceres (IA e humanos) — cadeia: cada contestação gera novo parecer que "supersedes" o anterior
CREATE TABLE run.verdicts (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  execution_id  bigint NOT NULL REFERENCES run.executions(id) ON DELETE CASCADE,
  case_run_id   bigint NOT NULL,
  case_code     text NOT NULL,
  author        text NOT NULL CHECK (author IN ('ai','user')),
  user_id       bigint REFERENCES sec.users(id),
  decision      text NOT NULL CHECK (decision IN ('acceptable','not_acceptable','uncertain')),
  confidence    real,
  rationale     text NOT NULL,
  evidence_refs jsonb NOT NULL DEFAULT '[]',
  supersedes_id bigint REFERENCES run.verdicts(id),
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX verdicts_exec ON run.verdicts (execution_id, case_code, created_at DESC);
CREATE INDEX verdicts_pending_user ON run.verdicts (execution_id) WHERE author = 'ai' AND decision = 'uncertain';

-- Ajustes que a IA fez após contestação (script, instrução do agente, plano, história)
CREATE TABLE run.adjustments (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  verdict_id       bigint NOT NULL REFERENCES run.verdicts(id) ON DELETE CASCADE,
  target           text NOT NULL CHECK (target IN ('script','agent_instructions','plan_case','user_story','locator')),
  description      text NOT NULL,
  diff             text,
  applied          boolean NOT NULL DEFAULT false,
  rerun_execution_id bigint REFERENCES run.executions(id),
  created_at       timestamptz NOT NULL DEFAULT now()
);

-- Gate de qualidade (PR, história, release, versão de processo BPM)
CREATE TABLE run.quality_gates (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id    bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  ref_kind      text NOT NULL CHECK (ref_kind IN ('pull_request','story','release','bpm_version')),
  ref_key       text NOT NULL,                  -- "482", "FIN-1312", "4.3", "aprovacao_pagamento:7"
  execution_id  bigint REFERENCES run.executions(id),
  verdict       text CHECK (verdict IN ('acceptable','not_acceptable','acceptable_with_caveat','pending')),
  criteria      jsonb NOT NULL DEFAULT '[]',    -- [{"code":"acceptance","status":"blocking","detail":"..."}]
  published_at  timestamptz,
  decided_by    bigint REFERENCES sec.users(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, ref_kind, ref_key, execution_id)
);
CREATE INDEX quality_gates_pending ON run.quality_gates (project_id) WHERE verdict IN ('pending','not_acceptable');

CREATE TABLE run.bpm_coverage (
  execution_id bigint NOT NULL REFERENCES run.executions(id) ON DELETE CASCADE,
  process_id   bigint NOT NULL REFERENCES kb.bpm_processes(id) ON DELETE CASCADE,
  element_id   text NOT NULL,
  instances    int NOT NULL DEFAULT 0,
  passed       int NOT NULL DEFAULT 0,
  failed       int NOT NULL DEFAULT 0,
  PRIMARY KEY (execution_id, process_id, element_id)
);

-- ===== Agentes de IA =====
CREATE TABLE agent.sessions (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code          text NOT NULL UNIQUE,         -- A-0192
  execution_id  bigint REFERENCES run.executions(id) ON DELETE CASCADE,
  case_run_id   bigint,
  machine_id    bigint REFERENCES run.machines(id),
  engine        text NOT NULL DEFAULT 'builtin' CHECK (engine IN ('builtin','picoclaw')),
  provider      text, model text,
  status        text NOT NULL DEFAULT 'starting' CHECK (status IN ('starting','running','waiting_human','paused','finished','failed','aborted')),
  guardrails    jsonb NOT NULL DEFAULT '{}',  -- {"allowed_apps":[...],"max_minutes":45,"max_actions_per_step":25,"approval_for":["send","delete"]}
  tokens_in     int NOT NULL DEFAULT 0,
  tokens_out    int NOT NULL DEFAULT 0,
  cost_cents    int NOT NULL DEFAULT 0,
  started_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz
);
CREATE SEQUENCE agent.session_code_seq START 100;

CREATE TABLE agent.actions (
  id          bigint GENERATED ALWAYS AS IDENTITY,
  created_at  timestamptz NOT NULL DEFAULT now(),
  session_id  bigint NOT NULL,
  ord         int NOT NULL,
  kind        text NOT NULL,                  -- thought, screenshot, ocr, click, type, key, open_app, approval_request, finish
  payload     jsonb NOT NULL DEFAULT '{}',
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX agent_actions_session ON agent.actions (session_id, ord);

CREATE TABLE agent.approvals (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  session_id   bigint NOT NULL REFERENCES agent.sessions(id) ON DELETE CASCADE,
  action       jsonb NOT NULL,
  reason       text NOT NULL,
  requested_at timestamptz NOT NULL DEFAULT now(),
  decision     text CHECK (decision IN ('allow','deny','skip')),
  decided_by   bigint REFERENCES sec.users(id),
  decided_at   timestamptz
);
CREATE INDEX approvals_pending ON agent.approvals (session_id) WHERE decision IS NULL;
