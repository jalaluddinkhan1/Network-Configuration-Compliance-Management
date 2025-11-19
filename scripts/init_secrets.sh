#!/bin/bash
# Initialize secrets for StackGuardian

set -e

echo "Initializing StackGuardian secrets..."

# Create secrets directory
mkdir -p secrets

# Generate secrets
openssl rand -base64 32 > secrets/db_password.txt
openssl rand -base64 32 > secrets/redis_password.txt
openssl rand -base64 32 > secrets/swift_password.txt
openssl rand -base64 64 > secrets/netbox_secret.txt
openssl rand -base64 32 > secrets/grafana_password.txt

# Set permissions
chmod 600 secrets/*

echo "Secrets generated successfully"
echo "Secrets stored in: secrets/"


