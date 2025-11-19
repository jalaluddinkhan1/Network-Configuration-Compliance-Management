"""Cleanup script for 7-year audit log retention policy"""
import sys
import os
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from sqlalchemy import create_engine, and_
from sqlalchemy.orm import sessionmaker
from core.infra_guardian import AuditLog

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://stackguardian:postgres@postgres/stackguardian")

def cleanup_old_audit_logs(retention_years=7):
    """Remove audit logs older than retention period"""
    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    Session = sessionmaker(bind=engine)
    
    retention_date = datetime.utcnow() - timedelta(days=retention_years * 365)
    
    with Session() as session:
        # Count logs to be deleted
        old_logs = session.query(AuditLog).filter(
            AuditLog.created_at < retention_date
        ).count()
        
        if old_logs == 0:
            print(f"[OK] No audit logs older than {retention_years} years found")
            return
        
        print(f"[INFO] Found {old_logs} audit logs older than {retention_date.isoformat()}")
        
        # Delete old logs (in production, archive to cold storage first)
        deleted = session.query(AuditLog).filter(
            AuditLog.created_at < retention_date
        ).delete()
        
        session.commit()
        print(f"[OK] Deleted {deleted} audit logs (retention: {retention_years} years)")

if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Cleanup old audit logs")
    parser.add_argument("--years", type=int, default=7, help="Retention period in years")
    args = parser.parse_args()
    
    print(f"Cleaning up audit logs older than {args.years} years...")
    cleanup_old_audit_logs(args.years)
    print("[OK] Done!")

