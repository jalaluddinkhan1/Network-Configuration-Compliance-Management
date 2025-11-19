from fastapi import FastAPI, Depends, HTTPException, BackgroundTasks, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, validator
from sqlalchemy.orm import Session
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from prometheus_client import Counter, Histogram, generate_latest
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from datetime import datetime
from typing import Optional, List, Dict
from uuid import UUID, uuid4
import logging
import httpx
import os
import sys

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

# Import core services
from core.infra_guardian import (
    ConfigManagementService, DeviceConfigModel, ComplianceResult,
    DeviceConfig, AuditLog, EOLPrediction, EOLPredictionResult
)
from core.drift_detector import DriftDetector, DriftReport
from core.translator import ConfigTranslator
from core.image_manager import ImageManager
from ml.eol_predictor import EOLPredictor

# Logging configuration
logging.basicConfig(
    level=logging.INFO,
    format='{"timestamp": "%(asctime)s", "level": "%(levelname)s", "span_id": "%(span_id)s", "message": "%(message)s"}'
)
logger = logging.getLogger(__name__)

# Database setup
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://stackguardian:postgres@postgres/stackguardian")
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# OpenTelemetry tracing
trace.set_tracer_provider(trace.TracerProvider())
tracer = trace.get_tracer(__name__)

# Prometheus metrics
drift_detected_counter = Counter('drift_detected_total', 'Total drift events', ['device_id', 'severity'])
config_applied_counter = Counter('config_applied_total', 'Config applications', ['status', 'vendor'])
compliance_checked_counter = Counter('compliance_checked_total', 'Compliance checks', ['standard', 'result'])
eol_prediction_histogram = Histogram('eol_prediction_days', 'EOL prediction distribution')

# FastAPI app
app = FastAPI(
    title="StackGuardian API",
    version="1.0.0",
    docs_url="/v1/docs",
    redoc_url="/v1/redoc",
    openapi_url="/v1/openapi.json"
)

# Middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # In production: set specific origins
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Dependency injection
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def get_service():
    return ConfigManagementService(
        db_url=DATABASE_URL,
        redis_url=os.getenv("REDIS_URL", "redis://:redis@redis:6379/0"),
        swift_endpoint=os.getenv("SWIFT_ENDPOINT", "http://swift:9000"),
        opa_api=os.getenv("OPA_API", "http://opa:8181"),
        st2_api=os.getenv("ST2_API", "http://st2api:9101")
    )

def get_drift_detector():
    return DriftDetector(
        git_repo_path=os.getenv("GIT_REPO_PATH", "/data/git-repo"),
        db_url=DATABASE_URL,
        redis_url=os.getenv("REDIS_URL", "redis://:redis@redis:6379/0"),
        netbox_api=os.getenv("NETBOX_API", "http://netbox:8080")
    )

def get_translator():
    return ConfigTranslator(netbox_api=os.getenv("NETBOX_API", "http://netbox:8080"))

def get_eol_predictor():
    return EOLPredictor(
        model_path=os.getenv("MODEL_PATH", "/models/eol_model.pkl"),
        swift_endpoint=os.getenv("SWIFT_ENDPOINT", "http://swift:9000"),
        db_url=DATABASE_URL
    )

def get_image_manager():
    return ImageManager(
        db_url=DATABASE_URL,
        redis_url=os.getenv("REDIS_URL", "redis://:redis@redis:6379/0"),
        swift_endpoint=os.getenv("SWIFT_ENDPOINT", "http://swift:9000"),
        st2_api=os.getenv("ST2_API", "http://st2api:9101")
    )

# Models
class ConfigApplyRequest(BaseModel):
    device_id: str = Field(..., min_length=3, max_length=64)
    config: str
    vendor: str = Field(..., regex=r"^(cisco|juniper|arista)$")
    user: str = Field(..., min_length=3)
    dry_run: bool = False

class ConfigApplyResponse(BaseModel):
    deployment_id: str
    status: str
    backup_id: Optional[str] = None
    message: str

class TranslateRequest(BaseModel):
    config: str
    target_vendor: str = Field(..., regex=r"^(cisco|juniper|arista)$")

class TranslateResponse(BaseModel):
    translated_config: str
    source_vendor: str
    target_vendor: str

class DriftScanResponse(BaseModel):
    scan_time: str
    devices: List[Dict]
    summary: Dict

# Health check
@app.get("/health", status_code=200)
async def health_check(
    service: ConfigManagementService = Depends(get_service)
):
    """Comprehensive health check of all services"""
    with tracer.start_as_current_span("health_check"):
        results = {
            "status": "healthy",
            "timestamp": datetime.utcnow().isoformat(),
            "services": {}
        }
       
        # Check database
        try:
            with SessionLocal() as db:
                db.execute("SELECT 1")
            results["services"]["database"] = "healthy"
        except Exception as e:
            results["services"]["database"] = f"unhealthy: {e}"
            results["status"] = "degraded"
       
        # Check Redis
        try:
            await service._init_redis()
            await service.redis.ping()
            results["services"]["redis"] = "healthy"
        except Exception as e:
            results["services"]["redis"] = f"unhealthy: {e}"
            results["status"] = "degraded"
       
        # Check OPA
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{service.opa_api}/health")
                results["services"]["opa"] = "healthy" if response.status_code == 200 else "unhealthy"
        except:
            results["services"]["opa"] = "unhealthy"
            results["status"] = "degraded"
       
        # Check Swift
        try:
            async with httpx.AsyncClient() as client:
                response = await client.get(f"{service.swift_endpoint}/minio/health/live")
                results["services"]["swift"] = "healthy" if response.status_code == 200 else "unhealthy"
        except:
            results["services"]["swift"] = "unhealthy"
            results["status"] = "degraded"
       
        return results

# Metrics endpoint
@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type="text/plain")

# Main API endpoints
@app.post("/v1/configs/apply", response_model=ConfigApplyResponse, status_code=202)
async def apply_config(
    request: ConfigApplyRequest,
    background_tasks: BackgroundTasks,
    service: ConfigManagementService = Depends(get_service)
):
    """Apply golden config to device"""
    with tracer.start_as_current_span("apply_config"):
        try:
            config_model = DeviceConfigModel(
                device_id=request.device_id,
                config_text=request.config,
                vendor=request.vendor
            )
           
            if request.dry_run:
                # Validate only
                await service._validate_config(config_model)
                await service._validate_policy_compliance(config_model)
                return ConfigApplyResponse(
                    deployment_id=str(uuid4()),
                    status="validated",
                    message="Dry run successful - config is valid"
                )
           
            deployment_id = await service.apply_golden_config(
                device_id=request.device_id,
                config=config_model,
                user=request.user
            )
           
            config_applied_counter.labels(status="success", vendor=request.vendor).inc()
           
            return ConfigApplyResponse(
                deployment_id=str(deployment_id),
                status="deployed",
                message="Config applied successfully"
            )
        except ValueError as e:
            config_applied_counter.labels(status="validation_failed", vendor=request.vendor).inc()
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            config_applied_counter.labels(status="error", vendor=request.vendor).inc()
            logger.error(f"Config apply failed: {e}")
            raise HTTPException(status_code=500, detail=f"Internal error: {str(e)}")

@app.get("/v1/configs/{device_id}", response_model=DeviceConfigModel)
async def get_config(
    device_id: str,
    service: ConfigManagementService = Depends(get_service)
):
    """Get device configuration"""
    config = await service.get_device_config(device_id)
    if not config:
        raise HTTPException(status_code=404, detail=f"Device {device_id} not found")
    return config

@app.post("/v1/configs/translate", response_model=TranslateResponse)
async def translate_config(
    request: TranslateRequest,
    translator: ConfigTranslator = Depends(get_translator)
):
    """Translate config between vendors"""
    with tracer.start_as_current_span("translate_config"):
        try:
            source_vendor, _ = translator.detect_vendor(request.config)
            translated = await translator.translate(request.config, request.target_vendor)
           
            return TranslateResponse(
                translated_config=translated,
                source_vendor=source_vendor,
                target_vendor=request.target_vendor
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        except Exception as e:
            logger.error(f"Translation failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

@app.post("/v1/drift/scan", response_model=DriftScanResponse)
async def scan_drift(
    background_tasks: BackgroundTasks,
    detector: DriftDetector = Depends(get_drift_detector)
):
    """Trigger drift scan for all devices"""
    with tracer.start_as_current_span("scan_drift"):
        try:
            # Run scan in background
            background_tasks.add_task(detector.scan_all_devices)
           
            return DriftScanResponse(
                scan_time=datetime.utcnow().isoformat(),
                devices=[],
                summary={"status": "scan_started", "message": "Drift scan initiated in background"}
            )
        except Exception as e:
            logger.error(f"Drift scan failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

@app.get("/v1/drift/scan", response_model=DriftScanResponse)
async def get_drift_scan_results(
    detector: DriftDetector = Depends(get_drift_detector)
):
    """Get latest drift scan results"""
    try:
        reports = await detector.scan_all_devices()
        summary = await detector.generate_drift_report()
       
        # Convert reports to dicts
        devices = [report.dict() for report in reports.values()]
       
        return DriftScanResponse(
            scan_time=datetime.utcnow().isoformat(),
            devices=devices,
            summary=summary
        )
    except Exception as e:
        logger.error(f"Failed to get drift results: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/v1/drift/{device_id}", response_model=DriftReport)
async def get_device_drift(
    device_id: str,
    detector: DriftDetector = Depends(get_drift_detector)
):
    """Get drift status for specific device"""
    with SessionLocal() as session:
        device = session.query(DeviceConfig).filter_by(device_id=device_id).first()
        if not device:
            raise HTTPException(status_code=404, detail=f"Device {device_id} not found")
       
        report = await detector._check_drift(device)
        return report

@app.get("/v1/compliance/{device_id}/{standard}", response_model=ComplianceResult)
async def get_compliance(
    device_id: str,
    standard: str,
    service: ConfigManagementService = Depends(get_service)
):
    """Get compliance status for device"""
    with tracer.start_as_current_span("get_compliance"):
        try:
            result = await service.get_compliance_status(device_id, standard)
            compliance_checked_counter.labels(standard=standard, result="passed" if result.passed else "failed").inc()
            return result
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:
            logger.error(f"Compliance check failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

@app.post("/v1/eol/predict/{device_id}")
async def predict_eol(
    device_id: str,
    predictor: EOLPredictor = Depends(get_eol_predictor)
):
    """Predict End-of-Life for device"""
    with tracer.start_as_current_span("predict_eol"):
        try:
            result = await predictor.predict(device_id)
            eol_prediction_histogram.observe(result["days_remaining"])
           
            return EOLPredictionResult(
                device_id=result["device_id"],
                predicted_eol=result["predicted_eol"],
                days_remaining=result["days_remaining"],
                confidence_std_dev=result["confidence_std_dev"],
                risk_level=result["risk_level"],
                recommendation=result["recommendation"]
            )
        except FileNotFoundError:
            raise HTTPException(status_code=503, detail="EOL model not trained. Run training first.")
        except Exception as e:
            logger.error(f"EOL prediction failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

@app.post("/v1/eol/train")
async def train_eol_model(
    background_tasks: BackgroundTasks,
    predictor: EOLPredictor = Depends(get_eol_predictor)
):
    """Train EOL prediction model"""
    try:
        # Train in background
        background_tasks.add_task(predictor.train)
        return {"status": "training_started", "message": "Model training initiated in background"}
    except Exception as e:
        logger.error(f"Model training failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/v1/audit/{device_id}")
async def get_audit_logs(
    device_id: str,
    limit: int = 100,
    years: int = 7,
    db: Session = Depends(get_db)
):
    """Get audit logs for device (7-year retention enforced)"""
    from datetime import timedelta
    with SessionLocal() as session:
        # Enforce 7-year retention - only return logs within retention period
        retention_date = datetime.utcnow() - timedelta(days=years * 365)
        logs = session.query(AuditLog).filter_by(device_id=device_id).filter(
            AuditLog.created_at >= retention_date
        ).order_by(AuditLog.created_at.desc()).limit(limit).all()
        return [{
            "span_id": log.span_id,
            "action": log.action,
            "status": log.status,
            "details": log.details,
            "created_at": log.created_at.isoformat()
        } for log in logs]

@app.get("/v1/devices")
async def list_devices(
    db: Session = Depends(get_db),
    limit: int = 100
):
    """List all devices"""
    with SessionLocal() as session:
        devices = session.query(DeviceConfig).limit(limit).all()
        return [{
            "device_id": d.device_id,
            "vendor": d.vendor,
            "last_seen": d.last_seen.isoformat(),
            "applied_at": d.applied_at.isoformat(),
            "drift_detected": d.drift_detected.isoformat() if d.drift_detected else None,
            "compliance_status": d.compliance_status
        } for d in devices]

# Feature 8: Software Image Manager Endpoints
@app.post("/v1/firmware/upload")
async def upload_firmware(
    device_id: str,
    image_name: str,
    version: str,
    vendor: str,
    uploaded_by: str,
    file: bytes = None,
    image_manager: ImageManager = Depends(get_image_manager)
):
    """Upload firmware image for device"""
    with tracer.start_as_current_span("upload_firmware"):
        try:
            if not file:
                raise HTTPException(status_code=400, detail="File content required")
            
            result = await image_manager.upload_image(
                device_id=device_id,
                image_name=image_name,
                version=version,
                file_content=file,
                vendor=vendor,
                uploaded_by=uploaded_by
            )
            return result
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:
            logger.error(f"Firmware upload failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

@app.post("/v1/firmware/deploy")
async def deploy_firmware(
    device_id: str,
    image_id: int,
    user: str,
    rollback_on_failure: bool = True,
    image_manager: ImageManager = Depends(get_image_manager)
):
    """Deploy firmware image to device with automatic rollback"""
    with tracer.start_as_current_span("deploy_firmware"):
        try:
            result = await image_manager.deploy_image(
                device_id=device_id,
                image_id=image_id,
                user=user,
                rollback_on_failure=rollback_on_failure
            )
            return result
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except Exception as e:
            logger.error(f"Firmware deployment failed: {e}")
            raise HTTPException(status_code=500, detail=str(e))

@app.get("/v1/firmware/{device_id}/images")
async def get_device_images(
    device_id: str,
    image_manager: ImageManager = Depends(get_image_manager)
):
    """Get all available firmware images for device"""
    try:
        images = await image_manager.get_device_images(device_id)
        return {"device_id": device_id, "images": images}
    except Exception as e:
        logger.error(f"Failed to get images: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/v1/firmware/{device_id}/deployments")
async def get_deployment_history(
    device_id: str,
    limit: int = 50,
    image_manager: ImageManager = Depends(get_image_manager)
):
    """Get firmware deployment history for device"""
    try:
        deployments = await image_manager.get_deployment_history(device_id, limit)
        return {"device_id": device_id, "deployments": deployments}
    except Exception as e:
        logger.error(f"Failed to get deployment history: {e}")
        raise HTTPException(status_code=500, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)


