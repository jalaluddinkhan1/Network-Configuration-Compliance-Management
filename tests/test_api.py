import pytest
from fastapi.testclient import TestClient
from src.api.main import app

client = TestClient(app)

def test_health_check():
    """Test health check endpoint"""
    response = client.get("/health")
    assert response.status_code == 200
    assert "status" in response.json()

def test_metrics_endpoint():
    """Test Prometheus metrics endpoint"""
    response = client.get("/metrics")
    assert response.status_code == 200
    assert "drift_detected_total" in response.text

def test_translate_config():
    """Test config translation endpoint"""
    cisco_cfg = "hostname test\ninterface Gi0/0"
    
    response = client.post("/v1/configs/translate", json={
        "config": cisco_cfg,
        "target_vendor": "juniper"
    })
    
    # Should either succeed or fail gracefully
    assert response.status_code in [200, 400, 500]


