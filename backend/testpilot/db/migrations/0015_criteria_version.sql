-- 1.4 · versão do critério de avaliação usado na execução.
-- Regressão só existe entre execuções avaliadas com o MESMO critério: se a ferramenta passou a reprovar algo
-- (ex.: exceção JavaScript não tratada), a falha nova é "mudança de critério", não regressão do app.
-- Execuções antigas ficam com 1; as da 1.4 final gravam a versão atual.
ALTER TABLE run.executions ADD COLUMN IF NOT EXISTS criteria_version integer NOT NULL DEFAULT 1;
