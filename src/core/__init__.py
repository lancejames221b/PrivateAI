"""
PrivateAI Core Module

Privacy-first middleware for AI-powered development tools.
Protects sensitive data from cloud LLM providers while enabling
local credential usage by AI agents.

Core Components:
- credential_vault: Secure local credential storage
- agent_policy: Policy engine with read-only enforcement
- audit_system: Comprehensive audit logging
- alert_system: Real-time alerting
- logger: Structured logging
- pii_transform: PII detection and redaction
"""

from .logger import get_logger, PrivateAILogger
from .credential_vault import (
    CredentialVault,
    Credential,
    CredentialType,
    Environment,
    get_vault,
    init_vault,
    CredentialNotFoundError,
    CredentialExpiredError,
    VaultLockedError,
    EnvironmentAccessDenied
)
from .agent_policy import (
    AgentPolicyEngine,
    EnvironmentPolicy,
    PolicyMode,
    OperationType,
    ResourceType,
    OperationClassifier,
    PolicyViolation,
    get_policy_engine,
    init_policy_engine,
    is_read_only,
    set_read_only,
    check_allowed
)
from .audit_system import (
    AuditSystem,
    AuditEvent,
    AuditEventType,
    Severity,
    get_audit_system,
    init_audit_system,
    audit_log
)
from .alert_system import (
    AlertManager,
    AlertChannel,
    AlertConfig,
    get_alert_manager,
    send_alert,
    configure_slack,
    configure_pagerduty
)

__version__ = "1.0.0"

__all__ = [
    # Logger
    'get_logger',
    'PrivateAILogger',

    # Credential Vault
    'CredentialVault',
    'Credential',
    'CredentialType',
    'Environment',
    'get_vault',
    'init_vault',
    'CredentialNotFoundError',
    'CredentialExpiredError',
    'VaultLockedError',
    'EnvironmentAccessDenied',

    # Agent Policy
    'AgentPolicyEngine',
    'EnvironmentPolicy',
    'PolicyMode',
    'OperationType',
    'ResourceType',
    'OperationClassifier',
    'PolicyViolation',
    'get_policy_engine',
    'init_policy_engine',
    'is_read_only',
    'set_read_only',
    'check_allowed',

    # Audit System
    'AuditSystem',
    'AuditEvent',
    'AuditEventType',
    'Severity',
    'get_audit_system',
    'init_audit_system',
    'audit_log',

    # Alert System
    'AlertManager',
    'AlertChannel',
    'AlertConfig',
    'get_alert_manager',
    'send_alert',
    'configure_slack',
    'configure_pagerduty',
]
