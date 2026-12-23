"""Configuração do servidor. Lida de variáveis TP_* e do arquivo <data_dir>/testpilot.env gerado pelo instalador."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def default_data_dir() -> Path:
    if os.environ.get("TP_DATA_DIR"):       # instalação por usuário (sem admin) aponta para a pasta do perfil
        return Path(os.environ["TP_DATA_DIR"])
    if os.name == "nt":
        base = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
        # instalações anteriores (TestPilot AI 1.0, Orqion Qortex 1.1-1.3) continuam usando a pasta delas
        new = base / "OrqionProvixa"
        if not (new / "testpilot.env").exists():
            for old in (base / "OrqionQortex", base / "TestPilot"):
                if (old / "testpilot.env").exists():
                    return old
        return new
    return Path(os.environ.get("TP_DATA_DIR", Path.home() / ".testpilot"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TP_",
        env_file=(str(default_data_dir() / "testpilot.env"), ".env"),
        extra="ignore",
    )

    database_url: str = "postgresql://testpilot:testpilot@127.0.0.1:5432/testpilot"
    db_pool_min: int = 2
    db_pool_max: int = 20

    host: str = "127.0.0.1"
    port: int = 8470
    data_dir: Path = default_data_dir()
    web_dir: Path | None = None          # build do frontend; padrão: testpilot/web

    jwt_secret: str = ""                 # gerado na instalação
    access_token_minutes: int = 15
    refresh_token_hours: int = 12

    # Chave pública Ed25519 do emissor de licenças (PEM ou base64 raw). Embutida no build oficial.
    license_public_key: str = ""
    license_check_seconds: int = 60

    # rede corporativa: proxy de saída, exceções e CAs adicionais (.pem); o repositório do Windows já é usado
    proxy: str = ""
    no_proxy: str = ""
    ca_bundle: str = ""
    system_trust: bool = True

    runner_lease_seconds: int = 120
    dev_mode: bool = False

    @property
    def master_key_file(self) -> Path:
        return self.data_dir / "master.key"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return s
