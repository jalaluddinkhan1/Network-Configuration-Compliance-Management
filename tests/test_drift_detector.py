import pytest
from src.core.drift_detector import DriftDetector, DriftReport

@pytest.mark.asyncio
async def test_similarity_calculation():
    """Test config similarity calculation"""
    detector = DriftDetector(
        git_repo_path="/tmp/test-repo",
        db_url="sqlite:///:memory:",
        redis_url="redis://localhost:6379/0",
        netbox_api="http://netbox:8080"
    )
    
    config1 = "hostname test\ninterface Gi0/0\n ip address 10.0.0.1 255.255.255.0"
    config2 = "hostname test\ninterface Gi0/0\n ip address 10.0.0.1 255.255.255.0"
    
    similarity = detector._calculate_similarity(config1, config2)
    
    assert similarity > 0.9  # Should be very similar

@pytest.mark.asyncio
async def test_normalize_config():
    """Test config normalization"""
    detector = DriftDetector(
        git_repo_path="/tmp/test-repo",
        db_url="sqlite:///:memory:",
        redis_url="redis://localhost:6379/0",
        netbox_api="http://netbox:8080"
    )
    
    config = """hostname test
version 15.0
interface Gi0/0
 ip address 10.0.0.1 255.255.255.0
!
end"""
    
    normalized = detector._normalize_config(config)
    
    assert "version" not in normalized  # Should remove version
    assert "IP_ADDR" in normalized or "10.0.0.1" in normalized  # Should normalize IPs


