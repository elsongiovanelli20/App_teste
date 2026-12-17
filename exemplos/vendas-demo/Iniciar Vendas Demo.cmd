@echo off
title Vendas Demo (porta 8090)
cd /d "%~dp0"
where git 1>NUL 2>NUL && (
  if not exist .git git init -q -b main
  git add -A
  git -c user.name=Orqion -c user.email=demo@vendas.local commit -q -m "Vendas Demo: atualizacao"
) > git.log 2>&1
set "PY=C:\Program Files\Orqion Provixa\venv-server\Scripts\python.exe"
if not exist "%PY%" set "PY=C:\Program Files\TestPilot AI\venv-server\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" vendas_demo.py > demo.log 2>&1
