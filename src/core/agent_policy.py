"""
PrivateAI Agent Policy Engine

Granular access control for AI agents with support for:
- Read-only mode enforcement for production systems
- Environment-based policy scoping
- Operation classification and blocking
- Audit logging for all policy decisions
"""

import re
from enum import Enum
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List, Set, Callable
from datetime import datetime, timezone
import yaml
import os
from pathlib import Path

from .logger import get_logger

logger = get_logger('privateai.policy')


class PolicyMode(Enum):
    """Policy enforcement modes."""
    READ_ONLY = "read_only"          # Only read operations allowed
    READ_WRITE = "read_write"        # All operations allowed
    RESTRICTED = "restricted"         # Only whitelisted operations
    AUDIT_ONLY = "audit_only"        # Log everything, block nothing
    BLOCKED = "blocked"              # Block all operations


class OperationType(Enum):
    """Types of operations that can be classified."""
    READ = "read"
    WRITE = "write"
    DELETE = "delete"
    EXECUTE = "execute"
    ADMIN = "admin"
    UNKNOWN = "unknown"


class ResourceType(Enum):
    """Types of resources that policies can apply to."""
    DATABASE = "database"
    API = "api"
    FILE_SYSTEM = "file_system"
    NETWORK = "network"
    CLOUD_RESOURCE = "cloud_resource"
    CREDENTIAL = "credential"
    SYSTEM = "system"
    ALL = "all"


@dataclass
class PolicyViolation:
    """Represents a policy violation event."""
    policy_name: str
    environment: str
    operation: str
    operation_type: OperationType
    resource_type: ResourceType
    resource: str
    agent: str
    timestamp: datetime
    blocked: bool
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'policy_name': self.policy_name,
            'environment': self.environment,
            'operation': self.operation,
            'operation_type': self.operation_type.value,
            'resource_type': self.resource_type.value,
            'resource': self.resource,
            'agent': self.agent,
            'timestamp': self.timestamp.isoformat(),
            'blocked': self.blocked,
            'reason': self.reason,
            'details': self.details
        }


@dataclass
class EnvironmentPolicy:
    """Policy configuration for a specific environment."""
    name: str
    mode: PolicyMode = PolicyMode.READ_WRITE
    allowed_operations: Set[str] = field(default_factory=set)
    blocked_operations: Set[str] = field(default_factory=set)
    allowed_resources: Set[str] = field(default_factory=set)
    blocked_resources: Set[str] = field(default_factory=set)
    alert_on_violation: bool = True
    block_on_violation: bool = True
    require_approval: bool = False
    time_restrictions: Optional[Dict[str, Any]] = None


class OperationClassifier:
    """
    Classifies operations as read, write, delete, execute, or admin.
    Supports SQL, HTTP, file system, and shell operations.
    """

    # SQL operation patterns
    SQL_READ_PATTERNS = [
        r'^\s*SELECT\b',
        r'^\s*SHOW\b',
        r'^\s*DESCRIBE\b',
        r'^\s*EXPLAIN\b',
        r'^\s*WITH\s+.*\s+SELECT\b',
    ]

    SQL_WRITE_PATTERNS = [
        r'^\s*INSERT\b',
        r'^\s*UPDATE\b',
        r'^\s*UPSERT\b',
        r'^\s*MERGE\b',
        r'^\s*REPLACE\b',
        r'^\s*CREATE\s+(?!.*\bVIEW\b)',  # CREATE except views
        r'^\s*ALTER\b',
    ]

    SQL_DELETE_PATTERNS = [
        r'^\s*DELETE\b',
        r'^\s*DROP\b',
        r'^\s*TRUNCATE\b',
        r'^\s*REMOVE\b',
    ]

    SQL_ADMIN_PATTERNS = [
        r'^\s*GRANT\b',
        r'^\s*REVOKE\b',
        r'^\s*CREATE\s+USER\b',
        r'^\s*ALTER\s+USER\b',
        r'^\s*DROP\s+USER\b',
        r'^\s*CREATE\s+ROLE\b',
        r'^\s*CREATE\s+DATABASE\b',
        r'^\s*DROP\s+DATABASE\b',
    ]

    # HTTP method classifications
    HTTP_READ_METHODS = {'GET', 'HEAD', 'OPTIONS'}
    HTTP_WRITE_METHODS = {'POST', 'PUT', 'PATCH'}
    HTTP_DELETE_METHODS = {'DELETE'}

    # File system operation patterns
    FS_READ_PATTERNS = [
        r'\bcat\b', r'\bless\b', r'\bmore\b', r'\bhead\b', r'\btail\b',
        r'\bgrep\b', r'\bfind\b', r'\bls\b', r'\bstat\b', r'\bfile\b',
        r'\bwc\b', r'\bdu\b', r'\bdf\b', r'\bread\b',
    ]

    FS_WRITE_PATTERNS = [
        r'\becho\s+.*>', r'\bprintf\s+.*>',
        r'\btee\b', r'\bsed\s+-i\b', r'\bawk\s+-i\b',
        r'\bcp\b', r'\bmv\b', r'\btouch\b', r'\bmkdir\b',
        r'\bchmod\b', r'\bchown\b', r'\bln\b',
        r'>\s*\S+', r'>>\s*\S+',  # Redirections
    ]

    FS_DELETE_PATTERNS = [
        r'\brm\b', r'\brmdir\b', r'\bunlink\b', r'\bshred\b',
    ]

    FS_EXECUTE_PATTERNS = [
        r'\bbash\b', r'\bsh\b', r'\bzsh\b', r'\bexec\b',
        r'\bpython\b', r'\bnode\b', r'\bruby\b', r'\bperl\b',
        r'\b\./\S+', r'\bsource\b', r'\beval\b',
    ]

    @classmethod
    def classify_sql(cls, query: str) -> OperationType:
        """Classify a SQL query."""
        query_upper = query.upper().strip()

        for pattern in cls.SQL_ADMIN_PATTERNS:
            if re.search(pattern, query_upper, re.IGNORECASE):
                return OperationType.ADMIN

        for pattern in cls.SQL_DELETE_PATTERNS:
            if re.search(pattern, query_upper, re.IGNORECASE):
                return OperationType.DELETE

        for pattern in cls.SQL_WRITE_PATTERNS:
            if re.search(pattern, query_upper, re.IGNORECASE):
                return OperationType.WRITE

        for pattern in cls.SQL_READ_PATTERNS:
            if re.search(pattern, query_upper, re.IGNORECASE):
                return OperationType.READ

        return OperationType.UNKNOWN

    @classmethod
    def classify_http(cls, method: str) -> OperationType:
        """Classify an HTTP method."""
        method_upper = method.upper()

        if method_upper in cls.HTTP_READ_METHODS:
            return OperationType.READ
        if method_upper in cls.HTTP_WRITE_METHODS:
            return OperationType.WRITE
        if method_upper in cls.HTTP_DELETE_METHODS:
            return OperationType.DELETE

        return OperationType.UNKNOWN

    @classmethod
    def classify_filesystem(cls, command: str) -> OperationType:
        """Classify a file system command."""
        for pattern in cls.FS_DELETE_PATTERNS:
            if re.search(pattern, command, re.IGNORECASE):
                return OperationType.DELETE

        for pattern in cls.FS_EXECUTE_PATTERNS:
            if re.search(pattern, command, re.IGNORECASE):
                return OperationType.EXECUTE

        for pattern in cls.FS_WRITE_PATTERNS:
            if re.search(pattern, command, re.IGNORECASE):
                return OperationType.WRITE

        for pattern in cls.FS_READ_PATTERNS:
            if re.search(pattern, command, re.IGNORECASE):
                return OperationType.READ

        return OperationType.UNKNOWN

    @classmethod
    def classify(
        cls,
        operation: str,
        resource_type: ResourceType = ResourceType.ALL
    ) -> OperationType:
        """
        Classify any operation.

        Args:
            operation: The operation string (SQL query, HTTP method, command)
            resource_type: Type of resource for context-aware classification

        Returns:
            OperationType
        """
        if resource_type == ResourceType.DATABASE:
            return cls.classify_sql(operation)
        elif resource_type == ResourceType.API:
            return cls.classify_http(operation)
        elif resource_type == ResourceType.FILE_SYSTEM:
            return cls.classify_filesystem(operation)
        else:
            # Try all classifiers
            result = cls.classify_sql(operation)
            if result != OperationType.UNKNOWN:
                return result

            result = cls.classify_http(operation)
            if result != OperationType.UNKNOWN:
                return result

            result = cls.classify_filesystem(operation)
            if result != OperationType.UNKNOWN:
                return result

            return OperationType.UNKNOWN


class AgentPolicyEngine:
    """
    Central policy engine for agent access control.

    Determines what agents can and cannot do based on:
    - Environment (production, staging, development)
    - Operation type (read, write, delete, execute)
    - Resource type (database, API, file system)
    - Time-based restrictions
    """

    def __init__(self, config_path: Optional[str] = None):
        """
        Initialize the policy engine.

        Args:
            config_path: Path to YAML config file
        """
        self.config_path = Path(config_path or os.environ.get(
            'PRIVATEAI_CONFIG_PATH',
            os.path.expanduser('~/.privateai/config/privateai.yaml')
        ))

        # Environment policies
        self._policies: Dict[str, EnvironmentPolicy] = {}

        # Violation callbacks for alerting
        self._violation_callbacks: List[Callable[[PolicyViolation], None]] = []

        # Default policies
        self._setup_default_policies()

        # Load from config if exists
        if self.config_path.exists():
            self._load_config()

    def _setup_default_policies(self):
        """Setup default policies for common environments."""
        # Production: Read-only by default
        self._policies['production'] = EnvironmentPolicy(
            name='production',
            mode=PolicyMode.READ_ONLY,
            allowed_operations={'SELECT', 'GET', 'HEAD', 'OPTIONS', 'ls', 'cat', 'find', 'grep'},
            blocked_operations={'INSERT', 'UPDATE', 'DELETE', 'DROP', 'POST', 'PUT', 'PATCH', 'rm', 'mv'},
            alert_on_violation=True,
            block_on_violation=True
        )

        # Staging: Read-write with alerts
        self._policies['staging'] = EnvironmentPolicy(
            name='staging',
            mode=PolicyMode.READ_WRITE,
            alert_on_violation=True,
            block_on_violation=False
        )

        # Development: Unrestricted
        self._policies['development'] = EnvironmentPolicy(
            name='development',
            mode=PolicyMode.READ_WRITE,
            alert_on_violation=False,
            block_on_violation=False
        )

        # Test: Unrestricted
        self._policies['test'] = EnvironmentPolicy(
            name='test',
            mode=PolicyMode.READ_WRITE,
            alert_on_violation=False,
            block_on_violation=False
        )

    def _load_config(self):
        """Load policies from YAML config file."""
        try:
            with open(self.config_path, 'r') as f:
                config = yaml.safe_load(f)

            if not config or 'policies' not in config:
                return

            policies_config = config.get('policies', {})
            environments = policies_config.get('environments', {})

            for env_name, env_config in environments.items():
                mode = PolicyMode(env_config.get('mode', 'read_write'))
                self._policies[env_name] = EnvironmentPolicy(
                    name=env_name,
                    mode=mode,
                    allowed_operations=set(env_config.get('allowed_operations', [])),
                    blocked_operations=set(env_config.get('blocked_operations', [])),
                    allowed_resources=set(env_config.get('allowed_resources', [])),
                    blocked_resources=set(env_config.get('blocked_resources', [])),
                    alert_on_violation=env_config.get('alert_on_violation', True),
                    block_on_violation=env_config.get('block_on_violation', True),
                    require_approval=env_config.get('require_approval', False),
                    time_restrictions=env_config.get('time_restrictions')
                )

            logger.info(f"Loaded {len(environments)} environment policies from config")

        except Exception as e:
            logger.error(f"Failed to load policy config: {e}")

    def register_violation_callback(self, callback: Callable[[PolicyViolation], None]):
        """Register a callback for policy violations."""
        self._violation_callbacks.append(callback)

    def _notify_violation(self, violation: PolicyViolation):
        """Notify all registered callbacks of a violation."""
        for callback in self._violation_callbacks:
            try:
                callback(violation)
            except Exception as e:
                logger.error(f"Violation callback error: {e}")

    def set_policy(self, environment: str, policy: EnvironmentPolicy):
        """Set or update policy for an environment."""
        self._policies[environment] = policy
        logger.info(f"Policy updated for {environment}: mode={policy.mode.value}")

    def get_policy(self, environment: str) -> Optional[EnvironmentPolicy]:
        """Get policy for an environment."""
        return self._policies.get(environment)

    def set_mode(self, environment: str, mode: PolicyMode):
        """Convenience method to set just the mode for an environment."""
        if environment in self._policies:
            self._policies[environment].mode = mode
        else:
            self._policies[environment] = EnvironmentPolicy(name=environment, mode=mode)
        logger.info(f"Policy mode for {environment} set to {mode.value}")

    def check_operation(
        self,
        environment: str,
        operation: str,
        resource: str = "",
        resource_type: ResourceType = ResourceType.ALL,
        agent: str = "unknown"
    ) -> tuple[bool, Optional[PolicyViolation]]:
        """
        Check if an operation is allowed.

        Args:
            environment: Current environment
            operation: The operation being attempted
            resource: Resource being accessed
            resource_type: Type of resource
            agent: Identifier of the agent/user

        Returns:
            Tuple of (allowed: bool, violation: PolicyViolation or None)
        """
        policy = self._policies.get(environment)

        # No policy = allow but log
        if not policy:
            logger.warning(f"No policy for environment '{environment}', defaulting to allow")
            return True, None

        # Classify the operation
        op_type = OperationClassifier.classify(operation, resource_type)

        # Check policy mode
        allowed = True
        reason = ""

        if policy.mode == PolicyMode.BLOCKED:
            allowed = False
            reason = f"Environment '{environment}' is blocked"

        elif policy.mode == PolicyMode.READ_ONLY:
            if op_type in (OperationType.WRITE, OperationType.DELETE, OperationType.ADMIN):
                allowed = False
                reason = f"Write/delete/admin operations not allowed in read-only mode"

        elif policy.mode == PolicyMode.RESTRICTED:
            # Check explicit allow/block lists
            op_upper = operation.upper().split()[0] if operation else ""
            if policy.blocked_operations and op_upper in policy.blocked_operations:
                allowed = False
                reason = f"Operation '{op_upper}' is blocked"
            elif policy.allowed_operations and op_upper not in policy.allowed_operations:
                allowed = False
                reason = f"Operation '{op_upper}' is not in allowed list"

        # Check blocked operations even in other modes
        if allowed and policy.blocked_operations:
            op_upper = operation.upper().split()[0] if operation else ""
            if op_upper in policy.blocked_operations:
                allowed = False
                reason = f"Operation '{op_upper}' is explicitly blocked"

        # Check blocked resources
        if allowed and policy.blocked_resources:
            for blocked in policy.blocked_resources:
                if blocked in resource:
                    allowed = False
                    reason = f"Resource '{resource}' matches blocked pattern '{blocked}'"
                    break

        # Create violation record if not allowed or if audit mode
        violation = None
        if not allowed or policy.mode == PolicyMode.AUDIT_ONLY:
            violation = PolicyViolation(
                policy_name=policy.name,
                environment=environment,
                operation=operation,
                operation_type=op_type,
                resource_type=resource_type,
                resource=resource,
                agent=agent,
                timestamp=datetime.now(timezone.utc),
                blocked=not allowed and policy.block_on_violation,
                reason=reason if not allowed else "Audit mode - logged only"
            )

            # Log and notify
            if not allowed:
                logger.policy_violation(policy.name, operation, environment, agent)
                if policy.alert_on_violation:
                    self._notify_violation(violation)

        # In audit mode, always allow
        if policy.mode == PolicyMode.AUDIT_ONLY:
            return True, violation

        # If blocking is disabled, allow but return violation
        if not allowed and not policy.block_on_violation:
            return True, violation

        return allowed, violation


# Global policy engine instance
_policy_engine: Optional[AgentPolicyEngine] = None


def get_policy_engine() -> AgentPolicyEngine:
    """Get the global policy engine instance."""
    global _policy_engine
    if _policy_engine is None:
        _policy_engine = AgentPolicyEngine()
    return _policy_engine


def init_policy_engine(config_path: str = None) -> AgentPolicyEngine:
    """Initialize and return the global policy engine."""
    global _policy_engine
    _policy_engine = AgentPolicyEngine(config_path=config_path)
    return _policy_engine


# Convenience functions
def is_read_only(environment: str) -> bool:
    """Check if an environment is in read-only mode."""
    engine = get_policy_engine()
    policy = engine.get_policy(environment)
    return policy is not None and policy.mode == PolicyMode.READ_ONLY


def set_read_only(environment: str, enabled: bool = True):
    """Set read-only mode for an environment."""
    engine = get_policy_engine()
    mode = PolicyMode.READ_ONLY if enabled else PolicyMode.READ_WRITE
    engine.set_mode(environment, mode)


def check_allowed(
    environment: str,
    operation: str,
    resource: str = "",
    resource_type: ResourceType = ResourceType.ALL,
    agent: str = "unknown"
) -> bool:
    """
    Simple check if an operation is allowed.

    Args:
        environment: Environment name
        operation: Operation string
        resource: Optional resource identifier
        resource_type: Type of resource
        agent: Agent/user identifier

    Returns:
        True if allowed, False if blocked
    """
    engine = get_policy_engine()
    allowed, _ = engine.check_operation(
        environment=environment,
        operation=operation,
        resource=resource,
        resource_type=resource_type,
        agent=agent
    )
    return allowed
