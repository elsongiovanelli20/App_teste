-- 1.3 · Triagem de falhas por causa, registro de defeitos, quarentena de instáveis e notificações.

-- ===== Assinatura de falha: mesma causa (mensagem normalizada + passo) = mesmo grupo =====
CREATE TABLE run.failure_signatures (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id       bigint NOT NULL REFERENCES core.projects(id),
  signature        text NOT NULL,                 -- sha256 do texto normalizado
  title            text NOT NULL,                 -- mensagem normalizada (legível)
  step_name        text,
  sample_message   text,
  occurrences      int NOT NULL DEFAULT 0,
  first_seen_at    timestamptz NOT NULL DEFAULT now(),
  last_seen_at     timestamptz NOT NULL DEFAULT now(),
  first_execution_id bigint,
  last_execution_id  bigint,
  defect_system    text,                          -- jira | azure_devops | github | gitlab | manual
  defect_key       text,
  defect_url       text,
  defect_created_at timestamptz,
  defect_created_by bigint REFERENCES sec.users(id),
  UNIQUE (project_id, signature)
);
ALTER TABLE run.case_runs ADD COLUMN failure_signature_id bigint;
ALTER TABLE run.case_runs ADD COLUMN quarantined boolean NOT NULL DEFAULT false;
CREATE INDEX case_runs_signature ON run.case_runs (failure_signature_id) WHERE failure_signature_id IS NOT NULL;

-- ===== Quarentena: o caso continua rodando, mas a falha não bloqueia o gate =====
CREATE TABLE run.quarantine (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id  bigint NOT NULL REFERENCES core.projects(id),
  case_code   text NOT NULL,
  reason      text NOT NULL,
  created_by  bigint REFERENCES sec.users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL,
  released_at timestamptz,
  released_by bigint REFERENCES sec.users(id),
  release_reason text
);
CREATE UNIQUE INDEX quarantine_one_active ON run.quarantine (project_id, case_code) WHERE released_at IS NULL;

-- ===== Notificações (Teams, Slack, Google Chat, webhook assinado) =====
ALTER TABLE run.jobs DROP CONSTRAINT jobs_kind_check;
ALTER TABLE run.jobs ADD CONSTRAINT jobs_kind_check CHECK (kind IN ('case_run','agent_session','ingest_source','map_app','analyze_repo',
  'generate_plan','generate_code','verdict','report','bpm_sync','maintenance','notify'));
CREATE TABLE core.notification_channels (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  name        text NOT NULL,
  kind        text NOT NULL CHECK (kind IN ('teams','slack','google_chat','webhook')),
  url_secret_id    bigint NOT NULL REFERENCES sec.secrets(id),   -- a URL do webhook é segredo: fica no cofre
  signing_secret_id bigint REFERENCES sec.secrets(id),           -- webhook genérico: assinatura HMAC
  url_host    text NOT NULL,                                     -- só para exibição
  events      text[] NOT NULL,
  project_id  bigint REFERENCES core.projects(id),               -- NULL = todos os projetos
  enabled     boolean NOT NULL DEFAULT true,
  created_by  bigint REFERENCES sec.users(id),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE core.notification_deliveries (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  channel_id  bigint NOT NULL REFERENCES core.notification_channels(id) ON DELETE CASCADE,
  event       text NOT NULL,
  title       text NOT NULL,
  status      text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sent','failed')),
  http_status int,
  error       text,
  attempts    int NOT NULL DEFAULT 0,
  created_at  timestamptz NOT NULL DEFAULT now(),
  sent_at     timestamptz
);
CREATE INDEX notification_deliveries_recent ON core.notification_deliveries (created_at DESC);

INSERT INTO sec.permissions (code, description) VALUES
 ('defects.write', 'Abrir e vincular defeitos a partir das falhas'),
 ('quarantine.manage', 'Colocar e tirar casos instáveis da quarentena')
ON CONFLICT DO NOTHING;
INSERT INTO sec.role_permissions (role_id, permission_code) VALUES
 (1,'defects.write'), (2,'defects.write'), (3,'defects.write'), (4,'defects.write'),
 (1,'quarantine.manage'), (2,'quarantine.manage')
ON CONFLICT DO NOTHING;

-- Integração com o rastreador de defeitos (o token fica no cofre; aqui só a referência)
INSERT INTO core.settings (key, value) VALUES
 ('defects', '{"system":"none","base_url":"","project_key":"","issue_type":"Bug","token_ref":"","user":"","area_path":""}'),
 ('notifications', '{"public_url":""}')
ON CONFLICT (key) DO NOTHING;
