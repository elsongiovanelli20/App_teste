-- 1.4 · Avaliação full stack: linha de base versionada do app (front, API, banco, regras), o que mudou entre versões,
--       contratos de campo (PDD/SDD gerados ou enviados) e revisão de código de automações.
CREATE SCHEMA IF NOT EXISTS qa;

-- Perfil de avaliação do projeto: quais camadas o Provixa avalia em cada execução.
ALTER TABLE core.projects ADD COLUMN IF NOT EXISTS profile jsonb NOT NULL DEFAULT
  '{"fullstack": false, "layers": ["frontend","happy_path"]}';

-- Acesso opcional, só leitura, ao banco e à especificação da API do ambiente (valores no cofre).
ALTER TABLE core.environments ADD COLUMN IF NOT EXISTS db_secret_id bigint REFERENCES sec.secrets(id);
ALTER TABLE core.environments ADD COLUMN IF NOT EXISTS api_spec_url text;

-- PDD/SDD gerados pelo Provixa a partir da análise das fontes ficam marcados como tal.
ALTER TABLE kb.sources ADD COLUMN IF NOT EXISTS generated boolean NOT NULL DEFAULT false;

-- Contrato de campo: o que o PDD/SDD diz de cada campo (obrigatório, tipo, regra). É o parâmetro para
-- detectar regressão de regra de negócio ("o campo era obrigatório e sumiu").
CREATE TABLE IF NOT EXISTS kb.field_contracts (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id  bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  source_id   bigint REFERENCES kb.sources(id) ON DELETE SET NULL,
  screen      text NOT NULL DEFAULT '',
  field       text NOT NULL,
  required    boolean NOT NULL DEFAULT false,
  ftype       text,
  rule        text,
  origin      text NOT NULL DEFAULT 'document',   -- document, generated, code, mapping
  UNIQUE (project_id, screen, field)
);

-- Retrato do app num momento (build): telas e campos, endpoints vistos/código, banco, regras, resultado dos casos.
CREATE TABLE IF NOT EXISTS qa.baselines (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id    bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  label         text NOT NULL,
  build_label   text,
  execution_id  bigint REFERENCES run.executions(id) ON DELETE SET NULL,
  is_reference  boolean NOT NULL DEFAULT false,      -- a versão "aprovada" usada para comparar
  snapshot      jsonb NOT NULL,
  stats         jsonb NOT NULL DEFAULT '{}',
  created_by    bigint REFERENCES sec.users(id),
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS baselines_project ON qa.baselines (project_id, created_at DESC);

-- O que mudou entre duas linhas de base, por camada, com as regressões encontradas.
CREATE TABLE IF NOT EXISTS qa.change_reports (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id   bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  from_id      bigint REFERENCES qa.baselines(id) ON DELETE CASCADE,
  to_id        bigint REFERENCES qa.baselines(id) ON DELETE CASCADE,
  diff         jsonb NOT NULL,
  summary      jsonb NOT NULL DEFAULT '{}',
  narrative    text,
  ai_provider  text,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS change_reports_project ON qa.change_reports (project_id, created_at DESC);

-- Revisão de código: automações Python (high-code) ou código do app.
CREATE TABLE IF NOT EXISTS qa.code_reviews (
  id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id   bigint REFERENCES core.projects(id) ON DELETE CASCADE,
  title        text NOT NULL,
  origin       text NOT NULL DEFAULT 'paste',      -- paste, upload, artifact, repo
  score        smallint,
  findings     jsonb NOT NULL DEFAULT '[]',
  metrics      jsonb NOT NULL DEFAULT '{}',
  advice       text,
  ai_provider  text,
  status       text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','error')),
  files        jsonb NOT NULL DEFAULT '{}',          -- nome → código revisado (até 2 MB no total)
  created_by   bigint REFERENCES sec.users(id),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS code_reviews_project ON qa.code_reviews (project_id, created_at DESC);

-- evidências novas: inventário da API observada e achados de segurança passiva
ALTER TABLE run.evidences DROP CONSTRAINT IF EXISTS evidences_kind_check;
ALTER TABLE run.evidences ADD CONSTRAINT evidences_kind_check CHECK (kind IN (
  'screenshot','video','har','log','diff','report','trace','dom','json','other','a11y','perf','network','console','api','security','ux'));

-- Modo de entrada: fast (preenchimento direto, como integração) ou human (mouse e teclado como uma pessoa).
-- "ambos" cria duas execuções pareadas; a comparação mostra o que só quebra quando um usuário real digita.
ALTER TABLE run.executions ADD COLUMN IF NOT EXISTS input_mode text NOT NULL DEFAULT 'fast' CHECK (input_mode IN ('fast','human'));
ALTER TABLE run.executions ADD COLUMN IF NOT EXISTS pair_id bigint REFERENCES run.executions(id) ON DELETE SET NULL;

-- trabalhos novos do servidor: gerar PDD/SDD e revisar código de automação
ALTER TABLE run.jobs DROP CONSTRAINT IF EXISTS jobs_kind_check;
ALTER TABLE run.jobs ADD CONSTRAINT jobs_kind_check CHECK (kind IN ('case_run','agent_session','ingest_source','map_app','analyze_repo',
  'generate_plan','generate_code','verdict','report','bpm_sync','maintenance','notify','generate_docs','code_review'));

-- Sondagens de segurança ativas (XSS com marcador inofensivo, acesso sem login, upload proibido): só em ambiente
-- de teste e só quando alguém liga explicitamente. Nunca em produção.
ALTER TABLE core.environments ADD COLUMN IF NOT EXISTS security_active boolean NOT NULL DEFAULT false;
