"""Seed sample data for testing and demonstration"""
import asyncio
import sys
import os
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from core.infra_guardian import DeviceConfig, Base

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://stackguardian:postgres@postgres/stackguardian")

def seed_data():
    """Seed sample devices for testing"""
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=engine)
    
    # Create tables if they don't exist
    Base.metadata.create_all(engine)
    
    sample_devices = [
        {
            "device_id": "core-switch-01",
            "vendor": "cisco",
            "config_text": """hostname core-switch-01
!
interface GigabitEthernet0/0
 ip address 10.0.0.1 255.255.255.0
 no shutdown
!
interface GigabitEthernet0/1
 ip address 10.0.1.1 255.255.255.0
 no shutdown
!
access-list 100 permit ip any any
!
logging 10.0.0.100
!
crypto key generate rsa modulus 2048
!
aaa new-model
aaa authentication login default group tacacs+ local
!
end""",
        },
        {
            "device_id": "dist-router-01",
            "vendor": "juniper",
            "config_text": """set system host-name dist-router-01
set interfaces ge-0/0/0 unit 0 family inet address 192.168.1.1/24
set interfaces ge-0/0/1 unit 0 family inet address 192.168.2.1/24
set firewall family inet filter default term allow-all then accept
set system syslog host 192.168.1.100
set system services ssh
set system root-authentication encrypted-password "$1$encrypted"
set protocols bgp group external neighbor 10.0.0.1 peer-as 65001
commit and-quit""",
        },
        {
            "device_id": "edge-switch-01",
            "vendor": "arista",
            "config_text": """hostname edge-switch-01
!
interface Ethernet1
 ip address 172.16.0.1 255.255.255.0
 no shutdown
!
interface Ethernet2
 ip address 172.16.1.1 255.255.255.0
 no shutdown
!
ip access-list standard MANAGEMENT
 permit 10.0.0.0/8
!
logging host 10.0.0.100
!
aaa authentication login default group tacacs+ local
!
end""",
        }
    ]
    
    with Session() as session:
        for device_data in sample_devices:
            # Check if device exists
            existing = session.query(DeviceConfig).filter_by(device_id=device_data["device_id"]).first()
            if existing:
                print(f"Device {device_data['device_id']} already exists, skipping...")
                continue
            
            import hashlib
            config_hash = hashlib.sha256(device_data["config_text"].encode()).hexdigest()
            
            device = DeviceConfig(
                device_id=device_data["device_id"],
                config_text=device_data["config_text"],
                config_hash=config_hash,
                vendor=device_data["vendor"],
                last_seen=datetime.utcnow(),
                applied_at=datetime.utcnow(),
                compliance_status="pending"
            )
            session.add(device)
            print(f"[OK] Seeded device: {device_data['device_id']}")
        
        session.commit()
        print(f"\n[OK] Seeded {len(sample_devices)} sample devices")

if __name__ == "__main__":
    print("Seeding sample data...")
    seed_data()
    print("[OK] Done!")

