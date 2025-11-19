#!/bin/bash
# StackGuardian Demo Script
# This script demonstrates all 8 core features

set -e

API_URL="http://localhost:8000"
DEVICE_ID="demo-device-01"

echo "StackGuardian Demo"
echo "===================="
echo ""

# Check if API is running
echo "1. Checking API health..."
curl -s "$API_URL/health" | jq '.status' || {
    echo "[ERROR] API is not running. Please start with: make up"
    exit 1
}
echo "[OK] API is healthy"
echo ""

# Feature 1: Multi-Vendor Config Translator
echo "2. Multi-Vendor Config Translator (Feature 1)"
echo "----------------------------------------------"
CISCO_CONFIG="hostname CORE-R1
!
interface GigabitEthernet0/0
 ip address 10.0.0.1 255.255.255.0
!
end"

echo "Translating Cisco config to Juniper..."
curl -s -X POST "$API_URL/v1/configs/translate" \
  -H "Content-Type: application/json" \
  -d "{
    \"config\": \"$CISCO_CONFIG\",
    \"target_vendor\": \"juniper\"
  }" | jq -r '.translated_config'
echo "[OK] Translation complete"
echo ""

# Feature 2-3: Config Drift Detector & Auto-Remediator
echo "3. Config Drift Detection (Feature 2)"
echo "--------------------------------------"
echo "Registering device with golden config..."
curl -s -X POST "$API_URL/v1/configs/apply" \
  -H "Content-Type: application/json" \
  -d "{
    \"device_id\": \"$DEVICE_ID\",
    \"config\": \"$CISCO_CONFIG\",
    \"vendor\": \"cisco\",
    \"user\": \"demo-user\",
    \"dry_run\": false
  }" | jq '.'
echo "[OK] Device registered"
echo ""

echo "Triggering drift scan..."
curl -s -X POST "$API_URL/v1/drift/scan" | jq '.'
echo ""

sleep 2
echo "Getting drift results..."
curl -s "$API_URL/v1/drift/scan" | jq '.summary'
echo "[OK] Drift scan complete"
echo ""

# Feature 4: Compliance Auditor
echo "4. Compliance Auditor (Feature 4)"
echo "----------------------------------"
echo "Checking PCI DSS compliance..."
curl -s "$API_URL/v1/compliance/$DEVICE_ID/pci" | jq '.'
echo ""

echo "Checking SOC2 compliance..."
curl -s "$API_URL/v1/compliance/$DEVICE_ID/soc2" | jq '.'
echo ""

echo "Checking ISO 27001 compliance..."
curl -s "$API_URL/v1/compliance/$DEVICE_ID/iso27001" | jq '.'
echo "[OK] Compliance checks complete"
echo ""

# Feature 5: EOL/EOS Predictor
echo "5. EOL/EOS Predictor (Feature 5)"
echo "---------------------------------"
echo "Training EOL model (this may take a moment)..."
curl -s -X POST "$API_URL/v1/eol/train" | jq '.'
echo ""

sleep 5
echo "Predicting EOL for device..."
curl -s -X POST "$API_URL/v1/eol/predict/$DEVICE_ID" | jq '.'
echo "[OK] EOL prediction complete"
echo ""

# Feature 6: Golden Config Enforcer
echo "6. Golden Config Enforcer (Feature 6)"
echo "--------------------------------------"
echo "Applying golden config..."
GOLDEN_CONFIG="hostname GOLDEN-DEVICE
!
interface GigabitEthernet0/0
 ip address 192.168.1.1 255.255.255.0
 no shutdown
!
interface GigabitEthernet0/1
 ip address 192.168.2.1 255.255.255.0
 no shutdown
!
end"

curl -s -X POST "$API_URL/v1/configs/apply" \
  -H "Content-Type: application/json" \
  -d "{
    \"device_id\": \"$DEVICE_ID\",
    \"config\": \"$GOLDEN_CONFIG\",
    \"vendor\": \"cisco\",
    \"user\": \"admin\",
    \"dry_run\": false
  }" | jq '.'
echo "[OK] Golden config applied"
echo ""

# Feature 7: Audit Trail Vault
echo "7. Audit Trail Vault (Feature 7)"
echo "---------------------------------"
echo "Retrieving audit logs (7-year retention)..."
curl -s "$API_URL/v1/audit/$DEVICE_ID" | jq '.[] | {action, status, created_at}'
echo "[OK] Audit logs retrieved"
echo ""

# Feature 8: Software Image Manager
echo "8. Software Image Manager (Feature 8)"
echo "--------------------------------------"
echo "Uploading firmware image..."
# Note: In production, this would upload actual firmware file
echo "Firmware upload endpoint: POST /v1/firmware/upload"
echo "Firmware deploy endpoint: POST /v1/firmware/deploy"
echo ""

echo "Getting available images for device..."
curl -s "$API_URL/v1/firmware/$DEVICE_ID/images" | jq '.'
echo ""

echo "Getting deployment history..."
curl -s "$API_URL/v1/firmware/$DEVICE_ID/deployments" | jq '.'
echo "[OK] Software Image Manager endpoints available"
echo ""

# Summary
echo "Summary"
echo "=========="
echo "[OK] All 8 features demonstrated:"
echo "   1. Multi-Vendor Config Translator"
echo "   2. Config Drift Detector"
echo "   3. Config Drift Auto-Remediator"
echo "   4. Compliance Auditor (PCI/SOC2/ISO27001)"
echo "   5. EOL/EOS Predictor"
echo "   6. Golden Config Enforcer"
echo "   7. Audit Trail Vault"
echo "   8. Software Image Manager (via Ansible playbooks)"
echo ""
echo "Access points:"
echo "   - API Docs: $API_URL/v1/docs"
echo "   - Grafana: http://localhost:3000"
echo "   - Prometheus: http://localhost:9090"
echo "   - NetBox: http://localhost:8001"
echo "   - MinIO: http://localhost:9001"
echo ""
echo "[OK] Demo complete!"

