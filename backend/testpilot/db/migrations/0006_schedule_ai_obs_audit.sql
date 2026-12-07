-- TestPilot AI · 0006 · agendamentos, IA, observabilidade, auditoria, partições e visões

CREATE TABLE sched.schedules (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id    bigint REFERENCES core.projects(id) ON DELETE CASCADE,  -- NULL = todos os projetos
  plan_id       bigint REFERENCES plan.plans(id) ON DELETE CASCADE,
  name          text NOT NULL,
  test_types    text[] NOT NULL DEFAULT '{}',
  trigger_kind  text NOT NULL CHECK (trigger_kind IN ('cron','push','pull_request','deploy_bpm','release','manual')),
  cron          text,                                  -- "0 2 * * 1-5"
  timezone      text NOT NULL DEFAULT 'America/Sao_Paulo',
  event_filter  jsonb NOT NULL DEFAULT '{}',           -- {"branch":"develop"} | {"process_key":"aprovacao_pagamento"}
  run_once_at   timestamptz,
  mode          text NOT NULL DEFAULT 'script' CHECK (mode IN ('script','agent','hybrid')),
  priority      smallint NOT NULL DEFAULT 50,
  machine_pool  text NOT NULL DEFAULT 'any',
  max_parallel  smallint NOT NULL DEFAULT 1,
  blackout      jsonb NOT NULL DEFAULT '[]',           -- [{"days":"1-5","from":"08:00","to":"18:00"}]
  on_failure    text NOT NULL DEFAULT 'rerun_failed_once' CHECK (on_failure IN ('rerun_failed_once','notify_only','open_defect')),
  origin        text NOT NULL CHECK (origin IN ('ai','user')),
  ai_rationale  text,
  ai_suggestion jsonb,                                  -- valores originais da IA (para "restaurar sugestão")
  edited_by     bigint REFERENCES sec.users(id),
  enabled       boolean NOT NULL DEFAULT true,
  next_run_at   timestamptz,
  last_run_at   timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  CHECK (trigger_kind <> 'cron' OR cron IS NOT NULL)
);
CREATE INDEX schedules_due ON sched.schedules (next_run_at) WHERE enabled AND trigger_kind = 'cron';
CREATE INDEX schedules_events ON sched.schedules (trigger_kind, project_id) WHERE enabled AND trigger_kind <> 'cron';
CREATE TRIGGER schedules_touch BEFORE UPDATE ON sched.schedules FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
ALTER TABLE run.executions ADD CONSTRAINT executions_schedule_fk FOREIGN KEY (schedule_id) REFERENCES sched.schedules(id) ON DELETE SET NULL;

CREATE TABLE sched.conflicts (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  detected_at  timestamptz NOT NULL DEFAULT now(),
  schedule_a   bigint NOT NULL REFERENCES sched.schedules(id) ON DELETE CASCADE,
  schedule_b   bigint NOT NULL REFERENCES sched.schedules(id) ON DELETE CASCADE,
  resource     text NOT NULL,
  resolution   jsonb,
  status       text NOT NULL DEFAULT 'open' CHECK (status IN ('open','auto_resolved','accepted','dismissed'))
);

-- ===== IA =====
CREATE TABLE ai.providers (
  id          smallint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code        text NOT NULL UNIQUE,            -- local, anthropic, openai, gemini, azure_openai, bedrock, custom
  vendor      text NOT NULL CHECK (vendor IN ('openai_compatible','anthropic','gemini','azure_openai','heuristic')),
  display     text NOT NULL,
  base_url    text,
  secret_id   bigint REFERENCES sec.secrets(id),
  models      text[] NOT NULL DEFAULT '{}',
  is_cloud    boolean NOT NULL,
  enabled     boolean NOT NULL DEFAULT true
);

CREATE TABLE ai.task_routes (
  task              text PRIMARY KEY CHECK (task IN ('ingest','mapping_vision','code_analysis','plan','codegen','agent','diagnosis','verdict')),
  provider_id       smallint NOT NULL REFERENCES ai.providers(id),
  model             text,
  fallback_provider smallint REFERENCES ai.providers(id),
  fallback_model    text
);

CREATE TABLE ai.calls (
  id           bigint GENERATED ALWAYS AS IDENTITY,
  created_at   timestamptz NOT NULL DEFAULT now(),
  provider     text NOT NULL,
  model        text,
  task         text NOT NULL,
  project_id   bigint,
  tokens_in    int NOT NULL DEFAULT 0,
  tokens_out   int NOT NULL DEFAULT 0,
  cost_cents   int NOT NULL DEFAULT 0,
  latency_ms   int,
  ok           boolean NOT NULL,
  masked       boolean NOT NULL DEFAULT false,
  error        text,
  PRIMARY KEY (id, created_at)
) PARTITION BY RANGE (created_at);
CREATE INDEX ai_calls_ts ON ai.calls USING brin (created_at);
CREATE INDEX ai_calls_provider ON ai.calls (provider, created_at DESC);

-- ===== Observabilidade =====
CREATE TABLE obs.machine_metrics (
  machine_id  bigint NOT NULL,
  ts          timestamptz NOT NULL,
  cpu         real, ram real, gpu real, disk real,
  net_kbps    real, temp_c real,
  active_slots smallint
) PARTITION BY RANGE (ts);
CREATE INDEX machine_metrics_ts ON obs.machine_metrics USING brin (ts);
CREATE INDEX machine_metrics_machine ON obs.machine_metrics (machine_id, ts DESC);

CREATE TABLE obs.logs (
  id            bigint GENERATED ALWAYS AS IDENTITY,
  ts            timestamptz NOT NULL DEFAULT now(),
  level         smallint NOT NULL,             -- 10 debug, 20 info, 30 aviso, 40 erro
  component     text NOT NULL,                 -- runner, ia, ocr, git, licenca, api, agendador
  execution_id  bigint,
  case_run_id   bigint,
  machine_id    bigint,
  message       text NOT NULL,
  attrs         jsonb NOT NULL DEFAULT '{}',
  PRIMARY KEY (id, ts)
) PARTITION BY RANGE (ts);
CREATE INDEX logs_ts ON obs.logs USING brin (ts);
CREATE INDEX logs_exec ON obs.logs (execution_id, ts) WHERE execution_id IS NOT NULL;
CREATE INDEX logs_errors ON obs.logs (ts DESC) WHERE level >= 30;

CREATE TABLE obs.alert_rules (
  code        text PRIMARY KEY,
  description text NOT NULL,
  severity    text NOT NULL CHECK (severity IN ('info','warning','serious','critical')),
  config      jsonb NOT NULL DEFAULT '{}',
  channels    text[] NOT NULL DEFAULT '{email}',
  enabled     boolean NOT NULL DEFAULT true
);

CREATE TABLE obs.alerts (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  rule_code   text NOT NULL REFERENCES obs.alert_rules(code),
  title       text NOT NULL,
  details     jsonb NOT NULL DEFAULT '{}',
  status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open','acknowledged','resolved')),
  opened_at   timestamptz NOT NULL DEFAULT now(),
  resolved_at timestamptz
);
CREATE INDEX alerts_open ON obs.alerts (opened_at DESC) WHERE status <> 'resolved';
CREATE UNIQUE INDEX alerts_one_open_per_rule ON obs.alerts (rule_code) WHERE status = 'open';

-- ===== Auditoria imutável e encadeada por hash =====
CREATE TABLE audit.events (
  id          bigint GENERATED ALWAYS AS IDENTITY,
  ts          timestamptz NOT NULL DEFAULT now(),
  actor_kind  text NOT NULL CHECK (actor_kind IN ('user','agent','system','mcp','runner')),
  actor_id    text,
  action      text NOT NULL,                   -- plan.approved, code.generated, settings.changed...
  target_kind text, target_id text,
  project_id  bigint,
  ip          inet,
  details     jsonb NOT NULL DEFAULT '{}',
  prev_hash   bytea,
  hash        bytea,
  PRIMARY KEY (id, ts)
) PARTITION BY RANGE (ts);
CREATE INDEX audit_ts ON audit.events USING brin (ts);
CREATE INDEX audit_target ON audit.events (target_kind, target_id);
CREATE INDEX audit_actor ON audit.events (actor_kind, actor_id, ts DESC);

CREATE TABLE audit.chain_head (id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1), last_hash bytea);
INSERT INTO audit.chain_head VALUES (1, '\x00'::bytea);

CREATE OR REPLACE FUNCTION audit.chain() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prev bytea;
BEGIN
  SELECT last_hash INTO prev FROM audit.chain_head WHERE id = 1 FOR UPDATE;  -- serializa a cadeia
  NEW.prev_hash := prev;
  NEW.hash := digest(prev || convert_to(concat_ws('|', to_char(NEW.ts AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'), NEW.actor_kind, NEW.actor_id, NEW.action,
                       NEW.target_kind, NEW.target_id, NEW.project_id, NEW.details::text), 'UTF8'), 'sha256');
  UPDATE audit.chain_head SET last_hash = NEW.hash WHERE id = 1;
  RETURN NEW;
END $$;
CREATE TRIGGER audit_chain BEFORE INSERT ON audit.events FOR EACH ROW EXECUTE FUNCTION audit.chain();

CREATE OR REPLACE FUNCTION audit.block_changes() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit.events é somente inclusão'; END $$;
CREATE TRIGGER audit_no_update BEFORE UPDATE OR DELETE ON audit.events FOR EACH ROW EXECUTE FUNCTION audit.block_changes();

-- ===== Partições =====
CREATE OR REPLACE FUNCTION core.ensure_partitions(months_ahead int DEFAULT 3) RETURNS int LANGUAGE plpgsql AS $$
DECLARE t regclass; total int := 0;
BEGIN
  FOREACH t IN ARRAY ARRAY['run.case_runs','run.step_runs','run.evidences','agent.actions','ai.calls',
                           'obs.machine_metrics','obs.logs','audit.events']::regclass[] LOOP
    total := total + core.create_monthly_partitions(t, (date_trunc('month', now()) - interval '1 month')::date, months_ahead + 2);
  END LOOP;
  RETURN total;
END $$;
SELECT core.ensure_partitions(3);

-- ===== Visões para as telas =====
-- Instabilidade (flaky): casos que alternam passou/falhou nas últimas 10 execuções sem mudança de versão
CREATE MATERIALIZED VIEW run.mv_flaky_cases AS
WITH last10 AS (
  SELECT project_id, case_code, status,
         row_number() OVER (PARTITION BY project_id, case_code ORDER BY created_at DESC) rn
  FROM run.case_runs
  WHERE created_at > now() - interval '30 days' AND status IN ('passed','failed')
)
SELECT project_id, case_code,
       count(*) FILTER (WHERE status = 'failed') AS failures,
       count(*) AS runs
FROM last10 WHERE rn <= 10
GROUP BY project_id, case_code
HAVING count(*) FILTER (WHERE status = 'failed') BETWEEN 1 AND count(*) - 1;
CREATE UNIQUE INDEX mv_flaky_cases_pk ON run.mv_flaky_cases (project_id, case_code);

-- Monitor ao vivo: casos em andamento com máquina e projeto
CREATE VIEW run.v_live_case_runs AS
SELECT cr.id, cr.case_code, cr.status, cr.current_step, cr.total_steps, cr.current_step_text,
       cr.started_at, cr.attempt, e.code AS execution_code, e.mode, e.test_types,
       p.key AS project_key, p.name AS project_name, m.code AS machine_code
FROM run.case_runs cr
JOIN run.executions e ON e.id = cr.execution_id
JOIN core.projects p ON p.id = cr.project_id
LEFT JOIN run.machines m ON m.id = cr.machine_id
WHERE cr.status IN ('queued','running','retrying','waiting_human')
  AND cr.created_at > now() - interval '2 days';
