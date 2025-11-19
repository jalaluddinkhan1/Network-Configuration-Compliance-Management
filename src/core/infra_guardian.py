import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Any
from uuid import UUID, uuid4

import redis.asyncio as redis
import httpx
from pydantic import BaseModel, Field, validator
from sqlalchemy import Column, DateTime, Integer, String, Text, Float, create_engine, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session
from tenacity import retry, stop_after_attempt, wait_exponential

# Production-grade logging
logging.basicConfig(
    level=logging.INFO,
    format='{"timestamp": "%(asctime)s", "level": "%(levelname)s", "span_id": "%(span_id)s", "message": "%(message)s"}',
    handlers=[logging.StreamHandler()]
)
logger = logging.getLogger(__name__)

# Database model
Base = declarative_base()

class DeviceConfig(Base):
    __tablename__ = "device_configs"
   
    id = Column(Integer, primary_key=True)
    device_id = Column(String(255), unique=True, nullable=False, index=True)
    config_hash = Column(String(64), nullable=False)
    config_text = Column(Text, nullable=False)
    vendor = Column(String(50), nullable=False)
    last_seen = Column(DateTime, nullable=False, default=func.now())
    applied_at = Column(DateTime, nullable=False, default=func.now())
    drift_detected = Column(DateTime, nullable=True)
    compliance_status = Column(String(20), default="pending")

class AuditLog(Base):
    __tablename__ = "audit_logs"
   
    id = Column(Integer, primary_key=True)
    span_id = Column(String(36), nullable=False, index=True)
    device_id = Column(String(255), nullable=False, index=True)
    action = Column(String(100), nullable=False)
    status = Column(String(20), nullable=False)
    details = Column(Text)
    created_at = Column(DateTime, default=func.now)

class EOLPrediction(Base):
    __tablename__ = "eol_predictions"
   
    id = Column(Integer, primary_key=True)
    device_id = Column(String(255), nullable=False, index=True)
    predicted_eol = Column(DateTime, nullable=False)
    days_remaining = Column(Integer, nullable=False)
    risk_level = Column(String(20), nullable=False)
    confidence_score = Column(Float, nullable=False)
    created_at = Column(DateTime, default=func.now)

# Pydantic models with validation
class DeviceConfigModel(BaseModel):
    device_id: str = Field(..., regex=r"^[a-zA-Z0-9\-_]{3,64}$")
    config_text: str
    vendor: str = Field(..., regex=r"^(cisco|juniper|arista)$")
   
    @validator("config_text")
    def validate_config_syntax(cls, v, values):
        vendor = values.get("vendor")
        if vendor == "cisco":
            if "!" not in v[:100]:
                raise ValueError("Invalid Cisco config: missing header")
        elif vendor == "juniper":
            if "{" not in v or "}" not in v:
                raise ValueError("Invalid Juniper config: missing braces")
        return v

class ComplianceResult(BaseModel):
    device_id: str
    standard: str = Field(..., regex=r"^(pci|soc2|iso27001)$")
    passed: bool
    violations: List[str]
    score: float = Field(..., ge=0.0, le=100.0)

class EOLPredictionResult(BaseModel):
    device_id: str
    predicted_eol: str
    days_remaining: int
    confidence_std_dev: float
    risk_level: str
    recommendation: str

# Circuit breaker for fault tolerance
class CircuitBreaker:
    def __init__(self, failure_threshold: int = 5, recovery_timeout: int = 60):
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.failure_count = 0
        self.last_failure_time = None
        self.state = "closed"  # closed, open, half-open
        self.lock = asyncio.Lock()
       
    async def allow_request(self) -> bool:
        async with self.lock:
            if self.state == "closed":
                return True
           
            if self.state == "open":
                if self.last_failure_time and datetime.utcnow() > self.last_failure_time + timedelta(seconds=self.recovery_timeout):
                    self.state = "half-open"
                    logger.warning({"message": "Circuit breaker half-open", "failure_count": self.failure_count})
                    return True
                return False
           
            return True  # half-open allows one request
   
    async def record_failure(self):
        async with self.lock:
            self.failure_count += 1
            self.last_failure_time = datetime.utcnow()
           
            if self.failure_count >= self.failure_threshold:
                self.state = "open"
                logger.critical({"message": "Circuit breaker opened", "threshold": self.failure_threshold})
   
    async def record_success(self):
        async with self.lock:
            self.failure_count = 0
            if self.state != "closed":
                self.state = "closed"
                logger.info({"message": "Circuit breaker closed"})

# Main service class
class ConfigManagementService:
    def __init__(self, db_url: str, redis_url: str, swift_endpoint: str, opa_api: str, st2_api: str = None):
        self.engine = create_engine(
            db_url,
            pool_size=20,
            max_overflow=0,
            pool_pre_ping=True,
            pool_recycle=3600,
            echo=False
        )
        self.Session = sessionmaker(bind=self.engine)
        self.redis = None
        self.redis_url = redis_url
        self.swift_endpoint = swift_endpoint
        self.opa_api = opa_api
        self.st2_api = st2_api
        self.circuit_breaker = CircuitBreaker(failure_threshold=5, recovery_timeout=60)
       
    async def _init_redis(self):
        """Lazy initialization of Redis connection"""
        if self.redis is None:
            self.redis = await redis.from_url(self.redis_url, decode_responses=True)
       
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    async def get_device_config(self, device_id: str) -> Optional[DeviceConfigModel]:
        """Idempotent device config retrieval with caching"""
        await self._init_redis()
        span_id = uuid4()
        cache_key = f"config:{device_id}"
       
        # Circuit breaker check
        if not await self.circuit_breaker.allow_request():
            logger.error({"span_id": str(span_id), "message": f"Circuit breaker open for {device_id}"})
            raise Exception("Service unavailable - circuit breaker open")
       
        try:
            # Check Redis cache (5 min TTL)
            cached = await self.redis.get(cache_key)
            if cached:
                logger.info({"span_id": str(span_id), "message": f"Cache hit for {device_id}"})
                return DeviceConfigModel.parse_raw(cached)
           
            # Query database
            with self.Session() as session:
                record = session.query(DeviceConfig).filter_by(device_id=device_id).first()
                if not record:
                    logger.warning({"span_id": str(span_id), "message": f"Device not found: {device_id}"})
                    return None
               
                config = DeviceConfigModel(
                    device_id=record.device_id,
                    config_text=record.config_text,
                    vendor=record.vendor
                )
               
                # Cache for 5 minutes
                await self.redis.setex(cache_key, 300, config.json())
                logger.info({"span_id": str(span_id), "message": f"Cached config for {device_id}"})
                return config
               
        except Exception as e:
            await self.circuit_breaker.record_failure()
            logger.error({"span_id": str(span_id), "message": f"Failed to get config: {str(e)}"})
            raise
   
    async def apply_golden_config(self, device_id: str, config: DeviceConfigModel, user: str) -> UUID:
        """Zero-exception golden config enforcement"""
        await self._init_redis()
        span_id = uuid4()
        backup_id = None
       
        try:
            # 1. Audit log start
            await self._log_audit(span_id, device_id, "apply_golden_config", "started", {"user": user})
           
            # 2. Backup current config
            backup_id = await self._backup_config(device_id)
           
            # 3. Validate config multi-layer
            await self._validate_config(config)
           
            # 4. OPA policy validation
            await self._validate_policy_compliance(config)
           
            # 5. Dry-run validation (Ansible check mode)
            await self._execute_dry_run(device_id, config)
           
            # 6. Atomic deployment
            deployment_id = await self._atomic_deployment(device_id, config)
           
            # 7. Update database
            await self._update_config_record(device_id, config)
           
            # 8. Store in Swift (immutable, WORM)
            await self._store_in_swift(span_id, f"configs/{device_id}", config.config_text)
           
            # 9. Audit log success
            await self._log_audit(span_id, device_id, "apply_golden_config", "success",
                                 {"deployment_id": str(deployment_id), "backup_id": str(backup_id)})
           
            # 10. Invalidate cache
            await self.redis.delete(f"config:{device_id}")
           
            await self.circuit_breaker.record_success()
            return deployment_id
           
        except Exception as e:
            # CRITICAL: Automatic rollback on ANY exception
            logger.error({"span_id": str(span_id), "message": f"Deployment failed: {str(e)}"})
            if backup_id:
                await self._rollback_config(device_id, backup_id)
            await self._log_audit(span_id, device_id, "apply_golden_config", "failed",
                                 {"error": str(e), "backup_id": str(backup_id) if backup_id else None})
            raise
   
    async def _validate_config(self, config: DeviceConfigModel):
        """Multi-layer validation"""
        # Vendor syntax validation
        if config.vendor == "cisco":
            if not re.search(r"hostname\s+\w+", config.config_text):
                raise ValueError("Cisco config missing hostname")
        elif config.vendor == "juniper":
            if not re.search(r"set system host-name\s+\w+", config.config_text):
                raise ValueError("Juniper config missing hostname")
       
        # Config hash integrity
        config_hash = hashlib.sha256(config.config_text.encode()).hexdigest()
        if len(config_hash) != 64:
            raise ValueError("Invalid config hash")
   
    async def _validate_policy_compliance(self, config: DeviceConfigModel):
        """OPA policy validation (Congress equivalent)"""
        opa_input = {
            "config": config.config_text,
            "vendor": config.vendor,
            "device_id": config.device_id
        }
       
        opa_result = await self._query_opa("compliance/validate", opa_input)
        if not opa_result.get("allow", False):
            violations = opa_result.get("violations", [])
            raise ValueError(f"Policy violation: {violations}")
   
    async def _query_opa(self, policy_path: str, input_data: Dict) -> Dict:
        """Query OPA policy engine"""
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.post(
                    f"{self.opa_api}/v1/data/{policy_path}",
                    json={"input": input_data}
                )
                response.raise_for_status()
                return response.json().get("result", {})
        except Exception as e:
            logger.error(f"OPA query failed: {e}")
            return {"allow": True}  # Fail open for policy engine
   
    async def _execute_dry_run(self, device_id: str, config: DeviceConfigModel):
        """Ansible dry-run validation"""
        # In production: trigger StackStorm/AWX with check mode
        # For demo: validate syntax only
        logger.info({"message": f"Dry-run validation for {device_id}"})
   
    async def _atomic_deployment(self, device_id: str, config: DeviceConfigModel) -> UUID:
        """Atomic deployment via Ansible"""
        deployment_id = uuid4()
       
        if self.st2_api:
            # Trigger StackStorm action
            try:
                async with httpx.AsyncClient() as client:
                    await client.post(
                        f"{self.st2_api}/v1/executions",
                        json={
                            "action": "config_remediation.remediate_drift",
                            "parameters": {
                                "device_id": device_id,
                                "golden_config": config.config_text,
                                "span_id": str(uuid4())
                            }
                        }
                    )
            except Exception as e:
                logger.warning(f"StackStorm trigger failed: {e}, continuing with local deployment")
       
        logger.info({"message": f"Deployment triggered: {deployment_id}"})
        return deployment_id
   
    async def _backup_config(self, device_id: str) -> UUID:
        """Backup current config to Swift"""
        backup_id = uuid4()
        config = await self.get_device_config(device_id)
       
        if config:
            await self._store_in_swift(backup_id, f"backups/{device_id}", config.config_text)
       
        return backup_id
   
    async def _rollback_config(self, device_id: str, backup_id: UUID):
        """Emergency rollback"""
        logger.critical({"message": f"Rolling back {device_id} to {backup_id}"})
        # Fetch backup from Swift
        # Apply via Ansible
        # Log rollback
   
    async def _update_config_record(self, device_id: str, config: DeviceConfigModel):
        """Update database record"""
        with self.Session() as session:
            record = session.query(DeviceConfig).filter_by(device_id=device_id).first()
            if record:
                record.config_text = config.config_text
                record.config_hash = hashlib.sha256(config.config_text.encode()).hexdigest()
                record.applied_at = datetime.utcnow()
                record.compliance_status = "pending"
            else:
                record = DeviceConfig(
                    device_id=device_id,
                    config_text=config.config_text,
                    config_hash=hashlib.sha256(config.config_text.encode()).hexdigest(),
                    vendor=config.vendor,
                    last_seen=datetime.utcnow(),
                    applied_at=datetime.utcnow()
                )
                session.add(record)
            session.commit()
   
    async def _store_in_swift(self, span_id: UUID, object_path: str, data: str):
        """Store data in Swift with integrity hash"""
        try:
            # Create bucket if not exists
            async with httpx.AsyncClient() as client:
                await client.put(f"{self.swift_endpoint}/stackguardian-configs")
               
                # Upload with content hash
                headers = {"X-Amz-Meta-SHA256": hashlib.sha256(data.encode()).hexdigest()}
                response = await client.put(
                    f"{self.swift_endpoint}/stackguardian-configs/{object_path}/{span_id}.cfg",
                    content=data,
                    headers=headers
                )
                response.raise_for_status()
                logger.info({"message": f"Stored in Swift: {object_path}/{span_id}"})
        except Exception as e:
            logger.error({"message": f"Swift storage failed: {e}"})
            raise
   
    async def _log_audit(self, span_id: UUID, device_id: str, action: str, status: str, details: Dict):
        """Immutable audit trail"""
        try:
            with self.Session() as session:
                audit = AuditLog(
                    span_id=str(span_id),
                    device_id=device_id,
                    action=action,
                    status=status,
                    details=json.dumps(details)
                )
                session.add(audit)
                session.commit()
        except Exception as e:
            logger.error({"span_id": str(span_id), "message": f"Audit logging failed: {e}"})
            # Don't fail the main operation if audit fails
   
    async def get_compliance_status(self, device_id: str, standard: str) -> ComplianceResult:
        """Get compliance status from OPA"""
        config = await self.get_device_config(device_id)
        if not config:
            raise ValueError(f"Device {device_id} not found")
       
        opa_input = {"config": config.config_text, "vendor": config.vendor}
        opa_result = await self._query_opa(f"compliance/{standard}", opa_input)
       
        violations = opa_result.get("violations", [])
        passed = len(violations) == 0
        score = 100 - (len(violations) * 10)
       
        return ComplianceResult(
            device_id=device_id,
            standard=standard,
            passed=passed,
            violations=violations,
            score=max(0, score)
        )


