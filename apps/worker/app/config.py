from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

# apps/worker/app/config.py -> Monorepo 根目录 subflow/
ROOT_DIR = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    worker_port: int = 8001
    server_port: int = 3001
    data_dir: str = "./data"

    asr_provider: Literal["mock", "cloud", "local"] = "cloud"
    asr_model: str = "large-v3"
    asr_device: str = "cuda"
    asr_compute_type: str = "float16"
    enable_vocal_separation: bool = True

    asr_cloud_base_url: str = "https://api.groq.com/openai/v1"
    asr_cloud_api_key: str = ""
    asr_cloud_model: str = "whisper-large-v3"

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""

    @property
    def resolved_data_dir(self) -> Path:
        path = Path(self.data_dir)
        if not path.is_absolute():
            path = (ROOT_DIR / path).resolve()
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def server_url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


settings = Settings()
