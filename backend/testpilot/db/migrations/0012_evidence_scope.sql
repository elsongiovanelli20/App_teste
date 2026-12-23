-- 1.4 · Evidências ricas (trace, console, rede, acessibilidade, desempenho, diff visual, integridade)
--       e escopo do teste por projeto (o que analisar quando não for o app inteiro).

-- ===== Evidências =====
-- tipos novos; 'json', 'dom' e 'other' já eram aceitos pela API e faltavam na restrição
ALTER TABLE run.evidences DROP CONSTRAINT IF EXISTS evidences_kind_check;
ALTER TABLE run.evidences ADD CONSTRAINT evidences_kind_check CHECK (kind IN (
  'screenshot','video','har','log','diff','report','trace','dom','json','other','a11y','perf','network','console'));
-- detalhes por passo: endereço/título da tela, elemento alvo (caixa), erros de console, requisições com falha,
-- desempenho da página e diff visual contra a baseline
ALTER TABLE run.step_runs ADD COLUMN IF NOT EXISTS details jsonb NOT NULL DEFAULT '{}';
-- resumo de qualidade do caso (acessibilidade, desempenho, console, rede, diff visual), para análise e painéis
ALTER TABLE run.case_runs ADD COLUMN IF NOT EXISTS quality jsonb NOT NULL DEFAULT '{}';

INSERT INTO core.settings (key, value) VALUES ('evidence', '{}') ON CONFLICT (key) DO NOTHING;
UPDATE core.settings SET value = jsonb_build_object(
    'trace', true, 'console', true, 'network', true, 'a11y', true, 'perf', true,
    'visual_threshold', 0.01, 'mask_selectors', '[]'::jsonb) || value
  WHERE key = 'evidence';

-- ===== Escopo do teste =====
-- full: o app inteiro · focused: só as áreas marcadas como incluídas
ALTER TABLE core.projects ADD COLUMN IF NOT EXISTS scope_mode text NOT NULL DEFAULT 'full'
  CHECK (scope_mode IN ('full','focused'));
ALTER TABLE core.projects ADD COLUMN IF NOT EXISTS scope_notes text;

CREATE TABLE IF NOT EXISTS core.scope_areas (
  id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  project_id  bigint NOT NULL REFERENCES core.projects(id) ON DELETE CASCADE,
  name        text NOT NULL,                        -- ex.: "Sinistro: abrir e acompanhar"
  goal        text NOT NULL DEFAULT '',             -- o que analisar, em linguagem natural
  entry       text,                                 -- tela ou endereço de entrada (rota relativa ou URL)
  persona     text,                                 -- quem usa (segurado, analista, gestor…)
  keywords    text[] NOT NULL DEFAULT '{}',         -- termos que identificam telas e requisitos desta área
  flows       jsonb NOT NULL DEFAULT '[]',          -- fluxos a cobrir: [{"name": "...", "steps": ["..."], "source": "manual|bpmn"}]
  included    boolean NOT NULL DEFAULT true,        -- false = fora do escopo (não testar)
  priority    smallint NOT NULL DEFAULT 2 CHECK (priority BETWEEN 1 AND 3),   -- 1 alta · 2 média · 3 baixa
  ord         int NOT NULL DEFAULT 0,
  created_by  bigint REFERENCES sec.users(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, name)
);
CREATE INDEX IF NOT EXISTS scope_areas_project ON core.scope_areas (project_id, ord);
CREATE TRIGGER scope_areas_touch BEFORE UPDATE ON core.scope_areas FOR EACH ROW EXECUTE FUNCTION core.touch_updated_at();
-- a área de origem de cada caso gerado fica em plan.cases.traceability->>'area' (cobertura por área)
