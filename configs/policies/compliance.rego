package compliance

# PCI DSS Compliance Checks (12 Requirements)
pci[msg] {
    input.config != ""
    contains_plaintext_password(input.config)
    msg := "PCI-DSS 8.2.1: Passwords must not be in plaintext"
}

pci[msg] {
    input.config != ""
    not has_encryption(input.config)
    msg := "PCI-DSS 4.1: Encryption must be enabled for data transmission"
}

pci[msg] {
    input.config != ""
    not has_access_control(input.config)
    msg := "PCI-DSS 7.1: Access control lists must be configured"
}

pci[msg] {
    input.config != ""
    not has_firewall_rules(input.config)
    msg := "PCI-DSS 1.1: Firewall rules must be configured"
}

pci[msg] {
    input.config != ""
    not has_secure_management(input.config)
    msg := "PCI-DSS 2.1: Secure management protocols (SSH/TLS) required"
}

# SOC2 Compliance Checks (5 Trust Service Criteria)
soc2[msg] {
    input.config != ""
    not has_logging(input.config)
    msg := "SOC2 CC6.1: Logging must be enabled for security events"
}

soc2[msg] {
    input.config != ""
    not has_change_tracking(input.config)
    msg := "SOC2 CC7.2: Change tracking and approval process required"
}

soc2[msg] {
    input.config != ""
    not has_access_review(input.config)
    msg := "SOC2 CC6.2: Access review and monitoring required"
}

soc2[msg] {
    input.config != ""
    not has_backup_config(input.config)
    msg := "SOC2 CC7.4: Backup and recovery procedures required"
}

soc2[msg] {
    input.config != ""
    not has_incident_response(input.config)
    msg := "SOC2 CC7.3: Incident response procedures required"
}

# ISO 27001 Compliance Checks (14 Control Domains)
iso27001[msg] {
    input.config != ""
    not has_security_controls(input.config)
    msg := "ISO27001 A.9: Security controls must be present"
}

iso27001[msg] {
    input.config != ""
    not has_audit_logging(input.config)
    msg := "ISO27001 A.12.4: Audit logging must be configured"
}

iso27001[msg] {
    input.config != ""
    not has_access_management(input.config)
    msg := "ISO27001 A.9.1: Access management required"
}

iso27001[msg] {
    input.config != ""
    not has_cryptographic_controls(input.config)
    msg := "ISO27001 A.10.1: Cryptographic controls required"
}

iso27001[msg] {
    input.config != ""
    not has_network_security(input.config)
    msg := "ISO27001 A.13.1: Network security controls required"
}

# Validation endpoint
validate[result] {
    violations := {msg | msg := pci[_]}
    violations := violations | {msg | msg := soc2[_]}
    violations := violations | {msg | msg := iso27001[_]}
    
    result := {
        "allow": count(violations) == 0,
        "violations": violations
    }
}

# Helper functions
contains_plaintext_password(config) {
    contains(config, "password 7")
    contains(config, "enable secret")
    not contains(config, "password 5")  # MD5 is not plaintext
}

has_encryption(config) {
    contains(config, "crypto")
    contains(config, "encrypt")
    contains(config, "ipsec")
    contains(config, "ssl")
}

has_access_control(config) {
    contains(config, "access-list")
    contains(config, "firewall")
    contains(config, "acl")
}

has_firewall_rules(config) {
    contains(config, "access-list")
    contains(config, "firewall")
    contains(config, "security")
}

has_secure_management(config) {
    contains(config, "ssh")
    contains(config, "transport input ssh")
    not contains(config, "telnet")
}

has_logging(config) {
    contains(config, "logging")
    contains(config, "syslog")
    contains(config, "log")
}

has_change_tracking(config) {
    contains(config, "aaa")
    contains(config, "accounting")
    contains(config, "tacacs")
}

has_access_review(config) {
    contains(config, "aaa")
    contains(config, "authentication")
    contains(config, "authorization")
}

has_backup_config(config) {
    contains(config, "archive")
    contains(config, "backup")
}

has_incident_response(config) {
    contains(config, "logging")
    contains(config, "snmp")
}

has_security_controls(config) {
    contains(config, "security")
    contains(config, "firewall")
    contains(config, "access-list")
}

has_audit_logging(config) {
    contains(config, "logging")
    contains(config, "audit")
    contains(config, "syslog")
}

has_access_management(config) {
    contains(config, "aaa")
    contains(config, "authentication")
    contains(config, "authorization")
}

has_cryptographic_controls(config) {
    contains(config, "crypto")
    contains(config, "encrypt")
    contains(config, "ipsec")
}

has_network_security(config) {
    contains(config, "access-list")
    contains(config, "firewall")
    contains(config, "security")
}


