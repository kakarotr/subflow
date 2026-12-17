from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint_returns_worker_diagnostics() -> None:
    """验证 GET /health 返回 Worker 状态与环境诊断信息。"""
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert isinstance(payload["asrProvider"], str)
    assert isinstance(payload["asrModel"], str)
    assert isinstance(payload["ffmpegAvailable"], bool)
    assert isinstance(payload["cudaAvailable"], bool)
    assert isinstance(payload["python"], str)
    assert isinstance(payload["dataDir"], str)
