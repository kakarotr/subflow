from app.asr.base import ASRProvider
from app.asr.cloud import CloudASRProvider
from app.asr.local import LocalASRProvider
from app.asr.mock import MockASRProvider
from app.config import settings


def create_asr_provider(
    provider_name: str | None = None,
    *,
    enable_vocal_separation: bool | None = None,
) -> ASRProvider:
    """按指定名称或默认配置创建对应的 ASRProvider 实例。"""
    provider = settings.asr_provider if provider_name is None else provider_name
    if provider == "mock":
        return MockASRProvider()
    if provider == "cloud":
        return CloudASRProvider()
    if provider == "local":
        return LocalASRProvider(enable_vocal_separation=enable_vocal_separation)
    raise ValueError(f"不支持的 ASR_PROVIDER: {provider}")
