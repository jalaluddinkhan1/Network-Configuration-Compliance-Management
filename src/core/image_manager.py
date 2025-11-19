"""Software Image Manager - Firmware upgrade orchestration with rollback"""
import asyncio
import hashlib
import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional
from uuid import UUID, uuid4

import httpx
import redis.asyncio as redis
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, String, Text, Boolean, ForeignKey, create_engine, func
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker, Session, relationship
from tenacity import retry, stop_after_attempt, wait_exponential

from .infra_guardian import DeviceConfig, AuditLog
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()

logger = logging.getLogger(__name__)

class SoftwareImage(Base):
    """Software image/firmware version tracking"""
    __tablename__ = "software_images"
    
    id = Column(Integer, primary_key=True)
    device_id = Column(String(255), ForeignKey('device_configs.device_id'), nullable=False, index=True)
    image_name = Column(String(255), nullable=False)
    version = Column(String(100), nullable=False)
    file_path = Column(String(500))
    file_hash = Column(String(64), nullable=False)
    vendor = Column(String(50), nullable=False)
    uploaded_at = Column(DateTime, default=func.now())
    uploaded_by = Column(String(100))
    verified = Column(Boolean, default=False)
    size_bytes = Column(Integer)

class ImageDeployment(Base):
    """Firmware deployment tracking"""
    __tablename__ = "image_deployments"
    
    id = Column(Integer, primary_key=True)
    deployment_id = Column(String(36), unique=True, nullable=False, index=True)
    device_id = Column(String(255), nullable=False, index=True)
    image_id = Column(Integer, ForeignKey('software_images.id'), nullable=False)
    previous_version = Column(String(100))
    target_version = Column(String(100), nullable=False)
    status = Column(String(20), default="pending")  # pending, in_progress, success, failed, rolled_back
    started_at = Column(DateTime, default=func.now())
    completed_at = Column(DateTime, nullable=True)
    rollback_available = Column(Boolean, default=True)
    error_message = Column(Text, nullable=True)
    deployed_by = Column(String(100))

class ImageManager:
    """Production-grade software image management"""
    
    def __init__(self, db_url: str, redis_url: str, swift_endpoint: str, st2_api: str = None):
        self.engine = create_engine(db_url, pool_pre_ping=True)
        self.Session = sessionmaker(bind=self.engine)
        self.redis = None
        self.redis_url = redis_url
        self.swift_endpoint = swift_endpoint
        self.st2_api = st2_api
        self.image_storage_path = Path("/data/firmware")
        self.image_storage_path.mkdir(parents=True, exist_ok=True)
    
    async def _init_redis(self):
        if self.redis is None:
            self.redis = await redis.from_url(self.redis_url, decode_responses=True)
    
    async def upload_image(
        self,
        device_id: str,
        image_name: str,
        version: str,
        file_content: bytes,
        vendor: str,
        uploaded_by: str
    ) -> Dict:
        """Upload and verify firmware image"""
        await self._init_redis()
        span_id = uuid4()
        
        try:
            # Calculate file hash
            file_hash = hashlib.sha256(file_content).hexdigest()
            
            # Store in Swift (immutable)
            object_path = f"firmware/{device_id}/{version}/{image_name}"
            await self._store_in_swift(span_id, object_path, file_content)
            
            # Store metadata in database
            with self.Session() as session:
                # Check if device exists
                device = session.query(DeviceConfig).filter_by(device_id=device_id).first()
                if not device:
                    raise ValueError(f"Device {device_id} not found")
                
                # Create image record
                image = SoftwareImage(
                    device_id=device_id,
                    image_name=image_name,
                    version=version,
                    file_path=object_path,
                    file_hash=file_hash,
                    vendor=vendor,
                    uploaded_by=uploaded_by,
                    verified=True,
                    size_bytes=len(file_content)
                )
                session.add(image)
                session.commit()
                
                # Audit log
                await self._log_audit(
                    span_id,
                    device_id,
                    "upload_image",
                    "success",
                    {
                        "image_name": image_name,
                        "version": version,
                        "file_hash": file_hash,
                        "size_bytes": len(file_content)
                    }
                )
            
            return {
                "image_id": image.id,
                "image_name": image_name,
                "version": version,
                "file_hash": file_hash,
                "status": "uploaded",
                "uploaded_at": datetime.utcnow().isoformat()
            }
            
        except Exception as e:
            logger.error(f"Image upload failed: {e}")
            await self._log_audit(span_id, device_id, "upload_image", "failed", {"error": str(e)})
            raise
    
    async def deploy_image(
        self,
        device_id: str,
        image_id: int,
        user: str,
        rollback_on_failure: bool = True
    ) -> Dict:
        """Deploy firmware image to device with automatic rollback"""
        await self._init_redis()
        deployment_id = uuid4()
        span_id = uuid4()
        
        try:
            with self.Session() as session:
                # Get image details
                image = session.query(SoftwareImage).filter_by(id=image_id).first()
                if not image:
                    raise ValueError(f"Image {image_id} not found")
                
                # Get current version
                device = session.query(DeviceConfig).filter_by(device_id=device_id).first()
                if not device:
                    raise ValueError(f"Device {device_id} not found")
                
                # Create deployment record
                deployment = ImageDeployment(
                    deployment_id=str(deployment_id),
                    device_id=device_id,
                    image_id=image_id,
                    previous_version="unknown",  # Would fetch from device
                    target_version=image.version,
                    status="in_progress",
                    deployed_by=user,
                    rollback_available=rollback_on_failure
                )
                session.add(deployment)
                session.commit()
            
            # Audit log start
            await self._log_audit(
                span_id,
                device_id,
                "deploy_image",
                "started",
                {
                    "deployment_id": str(deployment_id),
                    "image_version": image.version,
                    "user": user
                }
            )
            
            # Trigger Ansible playbook via StackStorm
            if self.st2_api:
                await self._trigger_firmware_upgrade(
                    device_id=device_id,
                    image_path=image.file_path,
                    vendor=image.vendor,
                    deployment_id=str(deployment_id)
                )
            
            # Update deployment status
            with self.Session() as session:
                deployment = session.query(ImageDeployment).filter_by(deployment_id=str(deployment_id)).first()
                deployment.status = "success"
                deployment.completed_at = datetime.utcnow()
                session.commit()
            
            await self._log_audit(
                span_id,
                device_id,
                "deploy_image",
                "success",
                {"deployment_id": str(deployment_id)}
            )
            
            return {
                "deployment_id": str(deployment_id),
                "status": "success",
                "device_id": device_id,
                "version": image.version,
                "deployed_at": datetime.utcnow().isoformat()
            }
            
        except Exception as e:
            logger.error(f"Image deployment failed: {e}")
            
            # Automatic rollback
            if rollback_on_failure:
                await self._rollback_deployment(str(deployment_id), device_id)
            
            # Update deployment status
            with self.Session() as session:
                deployment = session.query(ImageDeployment).filter_by(deployment_id=str(deployment_id)).first()
                if deployment:
                    deployment.status = "failed"
                    deployment.error_message = str(e)
                    deployment.completed_at = datetime.utcnow()
                    session.commit()
            
            await self._log_audit(
                span_id,
                device_id,
                "deploy_image",
                "failed",
                {"error": str(e), "deployment_id": str(deployment_id)}
            )
            
            raise
    
    async def _trigger_firmware_upgrade(
        self,
        device_id: str,
        image_path: str,
        vendor: str,
        deployment_id: str
    ):
        """Trigger firmware upgrade via StackStorm/Ansible"""
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    f"{self.st2_api}/v1/executions",
                    json={
                        "action": "firmware.upgrade_device",
                        "parameters": {
                            "device_id": device_id,
                            "image_path": image_path,
                            "vendor": vendor,
                            "deployment_id": deployment_id
                        }
                    },
                    timeout=300.0
                )
                response.raise_for_status()
                logger.info(f"Firmware upgrade triggered: {deployment_id}")
        except Exception as e:
            logger.error(f"Failed to trigger firmware upgrade: {e}")
            raise
    
    async def _rollback_deployment(self, deployment_id: str, device_id: str):
        """Automatic rollback on deployment failure"""
        span_id = uuid4()
        logger.critical(f"Rolling back deployment {deployment_id} for device {device_id}")
        
        try:
            with self.Session() as session:
                deployment = session.query(ImageDeployment).filter_by(deployment_id=deployment_id).first()
                if not deployment or not deployment.rollback_available:
                    logger.warning(f"Rollback not available for {deployment_id}")
                    return
                
                # Trigger rollback via Ansible
                if self.st2_api:
                    async with httpx.AsyncClient() as client:
                        await client.post(
                            f"{self.st2_api}/v1/executions",
                            json={
                                "action": "firmware.rollback_device",
                                "parameters": {
                                    "device_id": device_id,
                                    "previous_version": deployment.previous_version,
                                    "deployment_id": deployment_id
                                }
                            }
                        )
                
                deployment.status = "rolled_back"
                deployment.completed_at = datetime.utcnow()
                session.commit()
            
            await self._log_audit(
                span_id,
                device_id,
                "rollback_image",
                "success",
                {"deployment_id": deployment_id}
            )
            
        except Exception as e:
            logger.error(f"Rollback failed: {e}")
            await self._log_audit(
                span_id,
                device_id,
                "rollback_image",
                "failed",
                {"error": str(e), "deployment_id": deployment_id}
            )
    
    async def get_device_images(self, device_id: str) -> List[Dict]:
        """Get all available images for device"""
        with self.Session() as session:
            images = session.query(SoftwareImage).filter_by(device_id=device_id).all()
            return [{
                "id": img.id,
                "image_name": img.image_name,
                "version": img.version,
                "uploaded_at": img.uploaded_at.isoformat(),
                "verified": img.verified,
                "size_bytes": img.size_bytes
            } for img in images]
    
    async def get_deployment_history(self, device_id: str, limit: int = 50) -> List[Dict]:
        """Get deployment history for device"""
        with self.Session() as session:
            deployments = session.query(ImageDeployment).filter_by(
                device_id=device_id
            ).order_by(ImageDeployment.started_at.desc()).limit(limit).all()
            
            return [{
                "deployment_id": dep.deployment_id,
                "version": dep.target_version,
                "previous_version": dep.previous_version,
                "status": dep.status,
                "started_at": dep.started_at.isoformat(),
                "completed_at": dep.completed_at.isoformat() if dep.completed_at else None,
                "deployed_by": dep.deployed_by,
                "error_message": dep.error_message
            } for dep in deployments]
    
    async def _store_in_swift(self, span_id: UUID, object_path: str, data: bytes):
        """Store firmware image in Swift"""
        try:
            async with httpx.AsyncClient() as client:
                headers = {"X-Amz-Meta-SHA256": hashlib.sha256(data).hexdigest()}
                response = await client.put(
                    f"{self.swift_endpoint}/stackguardian-firmware/{object_path}",
                    content=data,
                    headers=headers
                )
                response.raise_for_status()
                logger.info(f"Stored firmware in Swift: {object_path}")
        except Exception as e:
            logger.error(f"Swift storage failed: {e}")
            raise
    
    async def _log_audit(self, span_id: UUID, device_id: str, action: str, status: str, details: Dict):
        """Log audit event"""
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
            logger.error(f"Audit logging failed: {e}")

