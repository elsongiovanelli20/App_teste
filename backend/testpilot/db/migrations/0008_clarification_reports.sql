-- TestPilot AI · 0008 · lacunas tipadas (ciclo de esclarecimento) e âncoras de imagem do mapeamento

ALTER TABLE kb.gaps
  ADD COLUMN kind      text NOT NULL DEFAULT 'general'
                       CHECK (kind IN ('general','base_url','executable','credentials','expected','field_unknown',
                                       'requirement_untested','conflict','no_sources','ambiguous_step','strategy')),
  ADD COLUMN target    jsonb NOT NULL DEFAULT '{}',     -- {"case_code":"CT-004"} | {"requirement":"RN-22"} | {"label":"Valor"}
  ADD COLUMN blocking  boolean NOT NULL DEFAULT true,   -- impede gerar o plano até ser respondida/dispensada
  ADD COLUMN source    text NOT NULL DEFAULT 'heuristic', -- heuristic | ai
  ADD COLUMN answered_by bigint REFERENCES sec.users(id),
  ADD COLUMN answered_at timestamptz;
CREATE UNIQUE INDEX gaps_dedup ON kb.gaps (project_id, kind, md5(question)) WHERE status = 'open';

-- Recortes de imagem dos elementos (clique por imagem) e metadados de posição/ordem de Tab
ALTER TABLE map.objects ADD COLUMN bbox jsonb, ADD COLUMN tab_index int, ADD COLUMN anchor_path text;

-- Estratégia de automação escolhida para o projeto (código-fonte, navegação web, desktop UIA, imagens)
ALTER TABLE core.projects ADD COLUMN strategy jsonb NOT NULL DEFAULT '{}';

-- Desafios anti-robô (CAPTCHA) em apps do cliente: liberação do ambiente de teste e intervenção humana
-- bypass = {"header":"X-Test-Bypass","secret_ref":"cofre://...","note":"..."} — o backend do app aceita só em HML
ALTER TABLE core.environments ADD COLUMN bypass jsonb NOT NULL DEFAULT '{}';
-- aprovações também servem para "pessoa no circuito" em scripts (sem sessão de agente)
ALTER TABLE agent.approvals ALTER COLUMN session_id DROP NOT NULL,
  ADD COLUMN case_run_id bigint,
  ADD COLUMN machine_id bigint REFERENCES run.machines(id),
  ADD COLUMN kind text NOT NULL DEFAULT 'action' CHECK (kind IN ('action','human_challenge'));
