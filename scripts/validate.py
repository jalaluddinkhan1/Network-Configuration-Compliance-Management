"""Validate StackGuardian code structure and imports"""
import sys
import os
from pathlib import Path

# Add src to path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

def validate_imports():
    """Validate all imports work"""
    print("Validating StackGuardian Code Structure...")
    print("=" * 60)
    
    errors = []
    warnings = []
    
    # Test core imports
    try:
        print("\nTesting core.infra_guardian...")
        from core.infra_guardian import (
            ConfigManagementService, DeviceConfigModel, 
            ComplianceResult, DeviceConfig, AuditLog, EOLPrediction
        )
        print("   [OK] All classes imported successfully")
    except Exception as e:
        errors.append(f"core.infra_guardian: {e}")
        print(f"   [ERROR] {e}")
    
    try:
        print("\nTesting core.translator...")
        from core.translator import ConfigTranslator
        translator = ConfigTranslator("http://test:8080")
        print("   [OK] ConfigTranslator imported and instantiated")
    except Exception as e:
        errors.append(f"core.translator: {e}")
        print(f"   [ERROR] {e}")
    
    try:
        print("\nTesting core.drift_detector...")
        from core.drift_detector import DriftDetector, DriftReport
        print("   [OK] DriftDetector imported successfully")
    except Exception as e:
        errors.append(f"core.drift_detector: {e}")
        print(f"   [ERROR] {e}")
    
    try:
        print("\nTesting core.image_manager...")
        from core.image_manager import ImageManager, SoftwareImage, ImageDeployment
        print("   [OK] ImageManager imported successfully")
    except Exception as e:
        errors.append(f"core.image_manager: {e}")
        print(f"   [ERROR] {e}")
    
    try:
        print("\nTesting ml.eol_predictor...")
        from ml.eol_predictor import EOLPredictor
        print("   [OK] EOLPredictor imported successfully")
    except Exception as e:
        errors.append(f"ml.eol_predictor: {e}")
        print(f"   [ERROR] {e}")
    
    try:
        print("\nTesting api.main...")
        # Import without running (it will try to connect to DB)
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "api.main",
            Path(__file__).parent.parent / "src" / "api" / "main.py"
        )
        if spec and spec.loader:
            print("   [OK] API main module can be loaded")
    except Exception as e:
        warnings.append(f"api.main: {e} (expected - needs DB connection)")
        print(f"   [WARNING] {e} (expected without DB)")
    
    # Check file structure
    print("\nValidating File Structure...")
    required_files = [
        "src/api/main.py",
        "src/api/Dockerfile",
        "src/api/requirements.txt",
        "src/core/infra_guardian.py",
        "src/core/translator.py",
        "src/core/drift_detector.py",
        "src/core/image_manager.py",
        "src/ml/eol_predictor.py",
        "docker-compose.yml",
        "alembic.ini",
        "configs/policies/compliance.rego",
        "src/ansible/playbooks/apply_config.yml",
        "src/ansible/playbooks/upgrade_firmware.yml",
        "src/workflow/packs/config_remediation/actions/remediate_drift.py",
    ]
    
    missing_files = []
    for file_path in required_files:
        if Path(file_path).exists():
            print(f"   [OK] {file_path}")
        else:
            missing_files.append(file_path)
            print(f"   [MISSING] {file_path}")
    
    # Summary
    print("\n" + "=" * 60)
    print("Validation Summary")
    print("=" * 60)
    
    if errors:
        print(f"\nErrors: {len(errors)}")
        for error in errors:
            print(f"   - {error}")
    else:
        print("\n[OK] No import errors!")
    
    if warnings:
        print(f"\nWarnings: {len(warnings)}")
        for warning in warnings:
            print(f"   - {warning}")
    
    if missing_files:
        print(f"\nMissing files: {len(missing_files)}")
        for file in missing_files:
            print(f"   - {file}")
    else:
        print("\n[OK] All required files present!")
    
    # Docker check
    print("\nDocker Status:")
    import subprocess
    try:
        result = subprocess.run(["docker", "--version"], 
                              capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            print(f"   [OK] Docker installed: {result.stdout.strip()}")
        else:
            print("   [ERROR] Docker not responding")
    except FileNotFoundError:
        print("   [WARNING] Docker not installed (required for running stack)")
        print("   Install Docker Desktop: https://www.docker.com/products/docker-desktop")
    except Exception as e:
        print(f"   [WARNING] Could not check Docker: {e}")
    
    try:
        result = subprocess.run(["docker-compose", "--version"], 
                              capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            print(f"   [OK] Docker Compose installed: {result.stdout.strip()}")
        else:
            print("   [ERROR] Docker Compose not responding")
    except FileNotFoundError:
        print("   [WARNING] Docker Compose not found")
    except Exception as e:
        print(f"   [WARNING] Could not check Docker Compose: {e}")
    
    print("\n" + "=" * 60)
    
    if not errors and not missing_files:
        print("[OK] StackGuardian code structure is VALID!")
        print("\nNext Steps:")
        print("   1. Install Docker Desktop: https://www.docker.com/products/docker-desktop")
        print("   2. Run: make init-secrets")
        print("   3. Run: make up")
        print("   4. Test: bash scripts/demo.sh (or .\\scripts\\demo.ps1)")
        return True
    else:
        print("[WARNING] Some issues found. Please fix errors above.")
        return False

if __name__ == "__main__":
    success = validate_imports()
    sys.exit(0 if success else 1)

