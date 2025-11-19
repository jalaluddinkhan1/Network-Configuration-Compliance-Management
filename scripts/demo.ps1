# StackGuardian Demo Script (PowerShell)
# This script demonstrates all 8 core features

$API_URL = "http://localhost:8000"
$DEVICE_ID = "demo-device-01"

Write-Host "StackGuardian Demo" -ForegroundColor Cyan
Write-Host "====================" -ForegroundColor Cyan
Write-Host ""

# Check if API is running
Write-Host "1. Checking API health..." -ForegroundColor Yellow
try {
    $health = Invoke-RestMethod -Uri "$API_URL/health" -Method Get
    Write-Host "[OK] API is healthy" -ForegroundColor Green
    Write-Host ($health | ConvertTo-Json -Depth 3)
} catch {
    Write-Host "[ERROR] API is not running. Please start with: docker-compose up -d" -ForegroundColor Red
    exit 1
}
Write-Host ""

# Feature 1: Multi-Vendor Config Translator
Write-Host "2. Multi-Vendor Config Translator (Feature 1)" -ForegroundColor Yellow
Write-Host "----------------------------------------------" -ForegroundColor Yellow
$ciscoConfig = @"
hostname CORE-R1
!
interface GigabitEthernet0/0
 ip address 10.0.0.1 255.255.255.0
!
end
"@

$body = @{
    config = $ciscoConfig
    target_vendor = "juniper"
} | ConvertTo-Json

Write-Host "Translating Cisco config to Juniper..."
try {
    $result = Invoke-RestMethod -Uri "$API_URL/v1/configs/translate" -Method Post -Body $body -ContentType "application/json"
    Write-Host $result.translated_config
    Write-Host "[OK] Translation complete" -ForegroundColor Green
} catch {
    Write-Host "[WARNING] Translation failed: $_" -ForegroundColor Yellow
}
Write-Host ""

# Feature 2-3: Config Drift Detector & Auto-Remediator
Write-Host "3. Config Drift Detection (Feature 2)" -ForegroundColor Yellow
Write-Host "--------------------------------------" -ForegroundColor Yellow
Write-Host "Registering device with golden config..."

$applyBody = @{
    device_id = $DEVICE_ID
    config = $ciscoConfig
    vendor = "cisco"
    user = "demo-user"
    dry_run = $false
} | ConvertTo-Json

try {
    $applyResult = Invoke-RestMethod -Uri "$API_URL/v1/configs/apply" -Method Post -Body $applyBody -ContentType "application/json"
    Write-Host ($applyResult | ConvertTo-Json -Depth 3)
    Write-Host "[OK] Device registered" -ForegroundColor Green
} catch {
    Write-Host "[WARNING] Registration failed: $_" -ForegroundColor Yellow
}
Write-Host ""

Write-Host "Triggering drift scan..."
try {
    $scanResult = Invoke-RestMethod -Uri "$API_URL/v1/drift/scan" -Method Post
    Write-Host ($scanResult | ConvertTo-Json -Depth 3)
    Start-Sleep -Seconds 2
    
    Write-Host "Getting drift results..."
    $driftResults = Invoke-RestMethod -Uri "$API_URL/v1/drift/scan" -Method Get
    Write-Host ($driftResults.summary | ConvertTo-Json -Depth 3)
    Write-Host "[OK] Drift scan complete" -ForegroundColor Green
} catch {
    Write-Host "[WARNING] Drift scan failed: $_" -ForegroundColor Yellow
}
Write-Host ""

# Feature 4: Compliance Auditor
Write-Host "4. Compliance Auditor (Feature 4)" -ForegroundColor Yellow
Write-Host "----------------------------------" -ForegroundColor Yellow

foreach ($standard in @("pci", "soc2", "iso27001")) {
    Write-Host "Checking $standard compliance..."
    try {
        $compliance = Invoke-RestMethod -Uri "$API_URL/v1/compliance/$DEVICE_ID/$standard" -Method Get
        Write-Host ($compliance | ConvertTo-Json -Depth 3)
    } catch {
        Write-Host "[WARNING] Compliance check failed: $_" -ForegroundColor Yellow
    }
}
Write-Host "[OK] Compliance checks complete" -ForegroundColor Green
Write-Host ""

# Feature 5: EOL/EOS Predictor
Write-Host "5. EOL/EOS Predictor (Feature 5)" -ForegroundColor Yellow
Write-Host "---------------------------------" -ForegroundColor Yellow
Write-Host "Training EOL model (this may take a moment)..."
try {
    $trainResult = Invoke-RestMethod -Uri "$API_URL/v1/eol/train" -Method Post
    Write-Host ($trainResult | ConvertTo-Json -Depth 3)
    Start-Sleep -Seconds 5
    
    Write-Host "Predicting EOL for device..."
    $eolResult = Invoke-RestMethod -Uri "$API_URL/v1/eol/predict/$DEVICE_ID" -Method Post
    Write-Host ($eolResult | ConvertTo-Json -Depth 3)
    Write-Host "[OK] EOL prediction complete" -ForegroundColor Green
} catch {
    Write-Host "[WARNING] EOL prediction failed: $_" -ForegroundColor Yellow
}
Write-Host ""

# Feature 6: Golden Config Enforcer
Write-Host "6. Golden Config Enforcer (Feature 6)" -ForegroundColor Yellow
Write-Host "--------------------------------------" -ForegroundColor Yellow
$goldenConfig = @"
hostname GOLDEN-DEVICE
!
interface GigabitEthernet0/0
 ip address 192.168.1.1 255.255.255.0
 no shutdown
!
end
"@

$goldenBody = @{
    device_id = $DEVICE_ID
    config = $goldenConfig
    vendor = "cisco"
    user = "admin"
    dry_run = $false
} | ConvertTo-Json

try {
    $goldenResult = Invoke-RestMethod -Uri "$API_URL/v1/configs/apply" -Method Post -Body $goldenBody -ContentType "application/json"
    Write-Host ($goldenResult | ConvertTo-Json -Depth 3)
    Write-Host "[OK] Golden config applied" -ForegroundColor Green
} catch {
    Write-Host "[WARNING] Golden config failed: $_" -ForegroundColor Yellow
}
Write-Host ""

# Feature 7: Audit Trail Vault
Write-Host "7. Audit Trail Vault (Feature 7)" -ForegroundColor Yellow
Write-Host "---------------------------------" -ForegroundColor Yellow
Write-Host "Retrieving audit logs (7-year retention)..."
try {
    $auditLogs = Invoke-RestMethod -Uri "$API_URL/v1/audit/$DEVICE_ID" -Method Get
    $auditLogs | ForEach-Object {
        Write-Host "Action: $($_.action), Status: $($_.status), Created: $($_.created_at)"
    }
    Write-Host "[OK] Audit logs retrieved" -ForegroundColor Green
} catch {
    Write-Host "[WARNING] Audit logs retrieval failed: $_" -ForegroundColor Yellow
}
Write-Host ""

# Feature 8: Software Image Manager
Write-Host "8. Software Image Manager (Feature 8)" -ForegroundColor Yellow
Write-Host "--------------------------------------" -ForegroundColor Yellow
Write-Host "Uploading firmware image..."
Write-Host "Firmware upload endpoint: POST /v1/firmware/upload"
Write-Host "Firmware deploy endpoint: POST /v1/firmware/deploy"
Write-Host ""

Write-Host "Getting available images for device..."
try {
    $images = Invoke-RestMethod -Uri "$API_URL/v1/firmware/$DEVICE_ID/images" -Method Get
    Write-Host ($images | ConvertTo-Json -Depth 3)
} catch {
    Write-Host "[WARNING] Images retrieval failed: $_" -ForegroundColor Yellow
}
Write-Host ""

Write-Host "Getting deployment history..."
try {
    $deployments = Invoke-RestMethod -Uri "$API_URL/v1/firmware/$DEVICE_ID/deployments" -Method Get
    Write-Host ($deployments | ConvertTo-Json -Depth 3)
    Write-Host "[OK] Software Image Manager endpoints available" -ForegroundColor Green
} catch {
    Write-Host "[WARNING] Deployment history failed: $_" -ForegroundColor Yellow
}
Write-Host ""

# Summary
Write-Host "Summary" -ForegroundColor Cyan
Write-Host "==========" -ForegroundColor Cyan
Write-Host "[OK] All 8 features demonstrated:"
Write-Host "   1. Multi-Vendor Config Translator"
Write-Host "   2. Config Drift Detector"
Write-Host "   3. Config Drift Auto-Remediator"
Write-Host "   4. Compliance Auditor (PCI/SOC2/ISO27001)"
Write-Host "   5. EOL/EOS Predictor"
Write-Host "   6. Golden Config Enforcer"
Write-Host "   7. Audit Trail Vault"
Write-Host "   8. Software Image Manager (via Ansible playbooks)"
Write-Host ""
Write-Host "Access points:" -ForegroundColor Cyan
Write-Host "   - API Docs: $API_URL/v1/docs"
Write-Host "   - Grafana: http://localhost:3000"
Write-Host "   - Prometheus: http://localhost:9090"
Write-Host "   - NetBox: http://localhost:8001"
Write-Host "   - MinIO: http://localhost:9001"
Write-Host ""
Write-Host "[OK] Demo complete!" -ForegroundColor Green

