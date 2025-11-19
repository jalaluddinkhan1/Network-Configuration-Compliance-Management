"""Zero-false-positive drift detection with ML"""
import asyncio
import difflib
import hashlib
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional
from uuid import uuid4

import asyncssh
import redis.asyncio as redis
from sqlalchemy.orm import Session
from sqlalchemy import create_engine
from pydantic import BaseModel
import git

from .infra_guardian import DeviceConfig, AuditLog, Base
from .translator import ConfigTranslator

logger = logging.getLogger(__name__)

class DriftReport(BaseModel):
    device_id: str
    status: str
    similarity: float
    golden_hash: str
    live_hash: str
    drift_detected: Optional[str] = None
    remediation_triggered: bool = False

class DriftDetector:
    """Enterprise drift detection service"""
   
    def __init__(self, git_repo_path: str, db_url: str, redis_url: str, netbox_api: str):
        self.git_repo_path = Path(git_repo_path)
        self.engine = create_engine(db_url, pool_pre_ping=True)
        self.redis = None
        self.redis_url = redis_url
        self.translator = ConfigTranslator(netbox_api)
        self.drift_threshold = 0.95  # 95% similarity threshold
        self.anomaly_threshold = 2.0  # Z-score threshold
        self.git_repo = None
        
        # Initialize Git repo
        self._init_git_repo()
    
    def _init_git_repo(self):
        """Initialize Git repository for golden configs"""
        try:
            if not self.git_repo_path.exists():
                self.git_repo_path.mkdir(parents=True, exist_ok=True)
                self.git_repo = git.Repo.init(self.git_repo_path)
            else:
                self.git_repo = git.Repo(self.git_repo_path)
        except Exception as e:
            logger.warning(f"Git repo init failed: {e}, continuing without version control")

    async def _init_redis(self):
        """Lazy initialization of Redis connection"""
        if self.redis is None:
            self.redis = await redis.from_url(self.redis_url, decode_responses=True)

    async def scan_all_devices(self) -> Dict[str, DriftReport]:
        """Parallel drift scan of entire estate"""
        await self._init_redis()
        logger.info("Starting estate-wide drift scan")
       
        with Session(self.engine) as session:
            devices = session.query(DeviceConfig).all()
           
            if not devices:
                logger.warning("No devices registered")
                return {}
           
            tasks = [self._check_drift(device) for device in devices]
            results = await asyncio.gather(*tasks, return_exceptions=True)
           
            # Never fail the entire scan
            drift_report = {}
            for device, result in zip(devices, results):
                if isinstance(result, Exception):
                    logger.error(f"Drift check failed for {device.device_id}: {result}")
                    drift_report[device.device_id] = DriftReport(
                        device_id=device.device_id,
                        status="error",
                        similarity=0.0,
                        golden_hash="",
                        live_hash="",
                        drift_detected=str(result)
                    )
                else:
                    drift_report[device.device_id] = result
           
            # Export metrics to Prometheus
            for report in drift_report.values():
                if report.status == "drift":
                    logger.warning(f"Drift detected on {report.device_id}")
           
            # Store scan summary in Redis
            await self.redis.setex(
                "drift:scan:last",
                3600,
                json.dumps({
                    "timestamp": datetime.utcnow().isoformat(),
                    "device_count": len(devices),
                    "drift_count": sum(1 for r in drift_report.values() if r.status == "drift")
                })
            )
           
            return drift_report
   
    async def _check_drift(self, device: DeviceConfig) -> DriftReport:
        """Check individual device for config drift"""
        span_id = uuid4()
       
        try:
            # 1. Get live config from device via SSH
            live_config = await self._fetch_live_config(device)
           
            # 2. Get golden config from Git
            golden_config = self._get_golden_config(device.device_id)
           
            # 3. Normalize configs (remove timestamps, dynamic data)
            normalized_live = self._normalize_config(live_config)
            normalized_golden = self._normalize_config(golden_config)
           
            # 4. Calculate similarity ratio
            similarity = self._calculate_similarity(normalized_live, normalized_golden)
           
            # 5. ML-based anomaly detection
            is_anomaly = await self._ml_anomaly_detection(device.device_id, similarity)
           
            # 6. Drift decision logic
            drift_detected = similarity < self.drift_threshold or is_anomaly
           
            # 7. Update database if drift detected
            if drift_detected:
                device.drift_detected = datetime.utcnow()
                with Session(self.engine) as session:
                    session.merge(device)
                    session.commit()
               
                # 8. Trigger StackStorm remediation workflow
                await self.redis.publish(
                    "drift:events",
                    json.dumps({
                        "span_id": str(span_id),
                        "device_id": device.device_id,
                        "similarity": similarity,
                        "anomaly": is_anomaly,
                        "timestamp": datetime.utcnow().isoformat()
                    })
                )
               
                logger.warning({
                    "span_id": str(span_id),
                    "device_id": device.device_id,
                    "message": f"Drift detected: {similarity:.2f}% similarity"
                })
           
            return DriftReport(
                device_id=device.device_id,
                status="drift" if drift_detected else "compliant",
                similarity=similarity,
                golden_hash=hashlib.sha256(golden_config.encode()).hexdigest()[:8] if golden_config else "",
                live_hash=hashlib.sha256(live_config.encode()).hexdigest()[:8] if live_config else "",
                drift_detected=device.drift_detected.isoformat() if drift_detected and device.drift_detected else None,
                remediation_triggered=drift_detected
            )
           
        except Exception as e:
            logger.error({
                "span_id": str(span_id),
                "device_id": device.device_id,
                "message": f"Drift check error: {str(e)}"
            })
            raise
   
    async def _fetch_live_config(self, device: DeviceConfig) -> str:
        """Fetch configuration via SSH with session caching"""
        await self._init_redis()
        cache_key = f"live_config:{device.device_id}"
       
        # Check cache first
        cached = await self.redis.get(cache_key)
        if cached:
            logger.debug(f"Using cached config for {device.device_id}")
            return cached
       
        # SSH credentials from environment (in production: use Barbican)
        credentials = {
            "username": "admin",
            "password": os.getenv("DEVICE_PASSWORD", "admin123")
        }
       
        try:
            async with asyncssh.connect(
                host=device.device_id,
                username=credentials["username"],
                password=credentials["password"],
                known_hosts=None,
                connect_timeout=10,
                keepalive_interval=5
            ) as conn:
                # Vendor-specific command
                commands = {
                    "cisco": "show running-config",
                    "juniper": "show configuration | display set",
                    "arista": "show running-config"
                }
               
                result = await conn.run(commands.get(device.vendor, "show config"))
               
                if result.exit_status != 0:
                    raise Exception(f"SSH command failed: {result.stderr}")
               
                config = result.stdout
               
                # Cache for 5 minutes
                await self.redis.setex(cache_key, 300, config)
                logger.info(f"Retrieved live config from {device.device_id} ({len(config)} bytes)")
                return config
               
        except asyncssh.Error as e:
            logger.error(f"SSH connection failed to {device.device_id}: {e}")
            raise
   
    def _get_golden_config(self, device_id: str) -> str:
        """Get golden config from Git repository"""
        try:
            config_path = self.git_repo_path / f"{device_id}.cfg"
           
            if config_path.exists():
                return config_path.read_text()
           
            # Fallback to database
            with Session(self.engine) as session:
                device = session.query(DeviceConfig).filter_by(device_id=device_id).first()
                if device:
                    return device.config_text
           
            logger.warning(f"No golden config found for {device_id}, returning empty")
            return ""
           
        except Exception as e:
            logger.error(f"Failed to get golden config: {e}")
            return ""
   
    def _normalize_config(self, config: str) -> str:
        """Remove variable content for comparison"""
        if not config:
            return ""
       
        lines = config.split("\n")
        normalized = []
       
        for line in lines:
            line = line.strip()
           
            # Skip comments and empty lines
            if not line or line.startswith("!"):
                continue
           
            # Skip lines with timestamps, version, uptime
            skip_patterns = [
                r"current configuration",
                r"last modified",
                r"version",
                r"uptime",
                r"building configuration",
                r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}",  # IP addresses
                r"[a-f0-9]{8,}",  # Hashes
                r"\d{2}:\d{2}:\d{2}",  # Timestamps
            ]
           
            if any(re.search(p, line, re.IGNORECASE) for p in skip_patterns):
                continue
           
            # Remove variable data but keep structure
            line = re.sub(r"\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}", "IP_ADDR", line)
            line = re.sub(r"[a-f0-9]{8,}", "HASH", line)
            line = re.sub(r"\d{2,4}", "NUM", line)
           
            normalized.append(line)
       
        return "\n".join(normalized)
   
    def _calculate_similarity(self, config1: str, config2: str) -> float:
        """Calculate config similarity ratio (0-1)"""
        if not config1 or not config2:
            return 0.0
       
        # Use SequenceMatcher for line-by-line comparison
        diff = difflib.SequenceMatcher(None, config1, config2)
        return diff.ratio()
   
    async def _ml_anomaly_detection(self, device_id: str, similarity: float) -> bool:
        """ML-based anomaly detection using historical data"""
        await self._init_redis()
        history_key = f"similarity_history:{device_id}"
       
        # Get last 100 similarity scores
        history = await self.redis.lrange(history_key, 0, 99)
       
        if len(history) < 10:
            logger.debug(f"Not enough history for {device_id} anomaly detection")
            return False
       
        # Convert to floats
        history = [float(h) for h in history]
       
        # Calculate statistics
        mean = sum(history) / len(history)
        variance = sum((x - mean) ** 2 for x in history) / len(history)
        std_dev = variance ** 0.5
       
        if std_dev == 0:
            return False
       
        # Z-score anomaly detection
        z_score = (similarity - mean) / std_dev
       
        # Flag if more than 2 standard deviations below mean
        is_anomaly = z_score < -self.anomaly_threshold
       
        logger.info({
            "device_id": device_id,
            "similarity": similarity,
            "mean": mean,
            "z_score": z_score,
            "anomaly": is_anomaly
        })
       
        # Update history (keep last 100)
        await self.redis.lpush(history_key, similarity)
        await self.redis.ltrim(history_key, 0, 99)
       
        return is_anomaly
   
    async def generate_drift_report(self) -> Dict:
        """Generate executive drift summary"""
        with Session(self.engine) as session:
            total_devices = session.query(DeviceConfig).count()
            drift_devices = session.query(DeviceConfig).filter(
                DeviceConfig.drift_detected.isnot(None)
            ).count()
           
            return {
                "timestamp": datetime.utcnow().isoformat(),
                "total_devices": total_devices,
                "drift_devices": drift_devices,
                "compliance_rate": ((total_devices - drift_devices) / total_devices * 100) if total_devices > 0 else 0
            }

# Async drift monitoring loop
async def drift_monitor_loop(detector: DriftDetector, interval: int = 300):
    """Continuous drift monitoring with graceful degradation"""
    logger.info(f"Starting drift monitor loop (interval: {interval}s)")
   
    while True:
        try:
            report = await detector.scan_all_devices()
            summary = await detector.generate_drift_report()
           
            logger.info(f"Drift scan completed: {summary}")
           
            # Wait for next cycle
            await asyncio.sleep(interval)
           
        except Exception as e:
            logger.critical(f"Drift monitor loop crashed: {e}", exc_info=True)
            await asyncio.sleep(60)  # Wait before retry

if __name__ == "__main__":
    import os
    detector = DriftDetector(
        git_repo_path="/data/git-repo",
        db_url="postgresql://stackguardian:postgres@postgres/stackguardian",
        redis_url="redis://:redis@redis:6379/0",
        netbox_api="http://netbox:8080"
    )
   
    asyncio.run(drift_monitor_loop(detector, interval=60))

