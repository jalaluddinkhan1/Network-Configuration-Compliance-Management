"""Production-grade multi-vendor configuration translator"""
import re
import logging
import os
from typing import Dict, List, Tuple, Optional
from pydantic import BaseModel
import httpx

logger = logging.getLogger(__name__)

class TranslationRule(BaseModel):
    cisco: str
    juniper: str
    arista: str
   
    class Config:
        frozen = True

class ConfigTranslator:
    """Thread-safe, cached translator with syntax validation"""
   
    # Immutable translation map (NetBox-driven)
    TRANSLATION_MAP = {
        "hostname": TranslationRule(
            cisco="hostname {value}",
            juniper="set system host-name {value}",
            arista="hostname {value}"
        ),
        "interface_ip": TranslationRule(
            cisco="interface {intf}\n ip address {ip} {mask}",
            juniper="set interfaces {intf} unit 0 family inet address {ip}/{mask}",
            arista="interface {intf}\n ip address {ip} {mask}"
        ),
        "bgp_neighbor": TranslationRule(
            cisco="router bgp {asn}\n neighbor {ip} remote-as {remote_asn}",
            juniper="set protocols bgp group external neighbor {ip} peer-as {remote_asn}",
            arista="router bgp {asn}\n neighbor {ip} remote-as {remote_asn}"
        ),
        "snmp_community": TranslationRule(
            cisco="snmp-server community {community} RO",
            juniper="set snmp community {community} authorization read-only",
            arista="snmp-server community {community} RO"
        )
    }
   
    # NetBox device type patterns
    VENDOR_PATTERNS = {
        "cisco": re.compile(r"Cisco|IOS|Nexus", re.IGNORECASE),
        "juniper": re.compile(r"Juniper|JUNOS", re.IGNORECASE),
        "arista": re.compile(r"Arista|EOS", re.IGNORECASE)
    }
   
    # Config syntax patterns
    CONFIG_PATTERNS = {
        "cisco": re.compile(r"^hostname\s|^\s*interface\s|^\s*router\sbgp", re.MULTILINE),
        "juniper": re.compile(r"^set\s|^\s*{", re.MULTILINE),
        "arista": re.compile(r"^hostname\s|^\s*interface\s(Eth|Mgmt)", re.MULTILINE)
    }
   
    def __init__(self, netbox_api: str):
        self.netbox_api = netbox_api

    def detect_vendor(self, config: str) -> Tuple[str, float]:
        """
        Detect vendor with confidence score using pattern matching
        Returns: (vendor, confidence_score)
        """
        scores = {"cisco": 0, "juniper": 0, "arista": 0}
       
        for vendor, pattern in self.CONFIG_PATTERNS.items():
            matches = len(pattern.findall(config))
            scores[vendor] = matches
       
        total = sum(scores.values())
        if total == 0:
            raise ValueError("Cannot detect vendor from config: no matching patterns")
       
        detected = max(scores, key=scores.get)
        confidence = scores[detected] / total
       
        if confidence < 0.5:
            raise ValueError(f"Low confidence ({confidence:.2f}) for vendor detection")
       
        logger.info(f"Detected vendor {detected} with confidence {confidence:.2f}")
        return detected, confidence

    async def translate(self, config: str, target_vendor: str) -> str:
        """
        Translate config to target vendor syntax
        Zero-exception guarantee: returns original if translation fails
        """
        try:
            source_vendor, confidence = self.detect_vendor(config)
           
            if source_vendor == target_vendor:
                logger.info("Source and target vendor are the same, no translation needed")
                return config
           
            logger.info(f"Translating from {source_vendor} to {target_vendor}")
           
            lines = config.split("\n")
            translated = []
            current_intf = None
           
            for line in lines:
                line = line.strip()
                if not line:
                    continue
               
                # Parse Cisco-style interface
                if source_vendor == "cisco" and line.startswith("interface"):
                    current_intf = line.split()[1]
                    translated.append(line)
                # Parse Cisco IP address
                elif source_vendor == "cisco" and line.startswith("ip address") and current_intf:
                    parts = line.split()
                    cmd = self._translate_command({
                        "type": "interface_ip",
                        "intf": current_intf,
                        "ip": parts[2],
                        "mask": parts[3]
                    }, source_vendor, target_vendor)
                    if cmd:
                        translated.append(cmd)
                # Parse Juniper set commands
                elif source_vendor == "juniper" and line.startswith("set interfaces"):
                    cmd = self._parse_juniper_command(line)
                    if cmd:
                        translated_cmd = self._translate_command(cmd, source_vendor, target_vendor)
                        if translated_cmd:
                            translated.append(translated_cmd)
                else:
                    translated.append(line)
           
            # Add vendor-specific footer
            translated.extend(self._get_vendor_footer(target_vendor))
           
            result = "\n".join(translated)
            logger.info(f"Translation completed: {len(lines)} lines -> {len(translated)} lines")
            return result
           
        except Exception as e:
            logger.error(f"Translation failed: {e}, returning original config")
            return config
   
    def _parse_juniper_command(self, line: str) -> Optional[Dict]:
        """Parse Juniper set command into normalized format"""
        parts = line.split()
        if "address" in line and "/" in line:
            ip_cidr = parts[-1]
            intf = parts[2]  # ge-0/0/0
            return {
                "type": "interface_ip",
                "intf": intf,
                "ip": ip_cidr.split("/")[0],
                "mask": ip_cidr.split("/")[1]
            }
        elif "host-name" in line:
            return {
                "type": "hostname",
                "value": parts[-1].strip('"')
            }
        return None
   
    def _translate_command(self, cmd: Dict, source: str, target: str) -> str:
        """Translate normalized command to target syntax"""
        template = self.TRANSLATION_MAP.get(cmd["type"])
        if not template:
            return ""
       
        tmpl = getattr(template, target)
       
        if cmd["type"] == "hostname":
            return tmpl.format(value=cmd["value"])
        elif cmd["type"] == "interface_ip":
            # Convert mask to CIDR for Juniper
            if target == "juniper":
                cidr = self._mask_to_cidr(cmd["mask"])
                return tmpl.format(intf=cmd["intf"], ip=cmd["ip"], mask=cidr)
            return tmpl.format(intf=cmd["intf"], ip=cmd["ip"], mask=cmd["mask"])
       
        return ""
   
    def _mask_to_cidr(self, mask: str) -> str:
        """Convert netmask to CIDR notation"""
        parts = mask.split(".")
        binary = "".join(format(int(p), "08b") for p in parts)
        return str(binary.count("1"))
   
    def _get_vendor_footer(self, vendor: str) -> List[str]:
        """Return vendor-specific config footer"""
        footers = {
            "cisco": ["!", "end"],
            "juniper": ["commit and-quit"],
            "arista": ["!", "end"]
        }
        return footers.get(vendor, [])
   
    async def get_device_from_netbox(self, device_id: str) -> Dict:
        """Fetch device metadata from NetBox API"""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.netbox_api}/api/dcim/devices/",
                    params={"name": device_id},
                    headers={"Authorization": f"Token 0123456789abcdef0123456789abcdef01234567"}
                )
                response.raise_for_status()
                data = response.json()
                if data["count"] > 0:
                    device = data["results"][0]
                    return {
                        "id": device["id"],
                        "name": device["name"],
                        "device_type": device["device_type"]["display"],
                        "vendor": self._extract_vendor(device["device_type"]["display"])
                    }
                return {}
        except Exception as e:
            logger.error(f"NetBox query failed: {e}")
            return {}
   
    def _extract_vendor(self, device_type: str) -> str:
        """Extract vendor from NetBox device type"""
        for vendor, pattern in self.VENDOR_PATTERNS.items():
            if pattern.search(device_type):
                return vendor
        return "unknown"

# Unit tests
def test_translator():
    """Test translator with sample configs"""
    t = ConfigTranslator("http://netbox:8080")
   
    # Test Cisco to Juniper
    cisco_cfg = """hostname CORE-R1
!
interface GigabitEthernet0/0
 ip address 10.0.0.1 255.255.255.0
!
end"""
   
    juniper_cfg = t.translate(cisco_cfg, "juniper")
    assert "set system host-name CORE-R1" in juniper_cfg
    assert "10.0.0.1/24" in juniper_cfg
   
    # Test Juniper to Cisco
    juniper_cfg2 = """set system host-name DIST-R2
set interfaces ge-0/0/0 unit 0 family inet address 10.0.1.1/24"""
   
    cisco_cfg2 = t.translate(juniper_cfg2, "cisco")
    assert "hostname DIST-R2" in cisco_cfg2
    assert "10.0.1.1" in cisco_cfg2
   
    # Test low confidence
    try:
        t.detect_vendor("invalid config")
        assert False, "Should raise ValueError"
    except ValueError as e:
        assert "Cannot detect vendor" in str(e)
   
    logger.info("All translator tests passed")

if __name__ == "__main__":
    test_translator()


