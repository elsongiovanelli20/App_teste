-- 1.4.x: autoteste do pacote de automação (o app executa o zip exportado e confere se o script faz o que o plano propõe)
ALTER TABLE run.jobs DROP CONSTRAINT IF EXISTS jobs_kind_check;
ALTER TABLE run.jobs ADD CONSTRAINT jobs_kind_check CHECK (kind IN ('case_run','agent_session','ingest_source','map_app','analyze_repo',
  'generate_plan','generate_code','verdict','report','bpm_sync','maintenance','notify','generate_docs','code_review','uat_seed',
  'selftest_code'));
