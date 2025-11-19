import pytest
from src.core.translator import ConfigTranslator

@pytest.mark.asyncio
async def test_cisco_to_juniper():
    """Test Cisco to Juniper translation"""
    translator = ConfigTranslator("http://netbox:8080")
    
    cisco_cfg = """hostname CORE-R1
!
interface GigabitEthernet0/0
 ip address 10.0.0.1 255.255.255.0
!
end"""
    
    juniper_cfg = await translator.translate(cisco_cfg, "juniper")
    
    assert "set system host-name CORE-R1" in juniper_cfg or "CORE-R1" in juniper_cfg
    assert "10.0.0.1" in juniper_cfg

@pytest.mark.asyncio
async def test_juniper_to_cisco():
    """Test Juniper to Cisco translation"""
    translator = ConfigTranslator("http://netbox:8080")
    
    juniper_cfg = """set system host-name DIST-R2
set interfaces ge-0/0/0 unit 0 family inet address 10.0.1.1/24"""
    
    cisco_cfg = await translator.translate(juniper_cfg, "cisco")
    
    assert "hostname DIST-R2" in cisco_cfg or "DIST-R2" in cisco_cfg
    assert "10.0.1.1" in cisco_cfg

def test_vendor_detection():
    """Test vendor detection"""
    translator = ConfigTranslator("http://netbox:8080")
    
    cisco_cfg = "hostname test\ninterface GigabitEthernet0/0"
    vendor, confidence = translator.detect_vendor(cisco_cfg)
    
    assert vendor == "cisco"
    assert confidence > 0.5


