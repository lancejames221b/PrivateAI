"""
PrivateAI SDK Context Manager

Provides a context-aware wrapper for AI agent operations that:
- Automatically enforces policies
- Protects credentials from cloud transmission
- Logs all operations for audit
- Supports read-only mode enforcement
"""

import os
import functools
from typing import Optional, Dict, Any, Callable
from datetime import datetime, timezone
from contextlib import contextmanager

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.credential_vault import (
    CredentialVault,
    get_vault,
    Environment,
    CredentialType,
    CredentialNotFoundError,
    VaultLockedError
)
from core.agent_policy import (
    AgentPolicyEngine,
    get_policy_engine,
    PolicyMode,
    OperationType,
    ResourceType,
    OperationClassifier,
    PolicyViolation
)
from core.audit_system import (
    AuditSystem,
    get_audit_system,
    AuditEventType,
    Severity
)
from core.alert_system import get_alert_manager
from core.logger import get_logger

logger = get_logger('privateai.sdk')


class PolicyViolationError(Exception):
    """Raised when an operation violates policy."""
    def __init__(self, violation: PolicyViolation):
        self.violation = violation
        super().__init__(f"Policy violation: {violation.reason}")


class AgentContext:
    """
    Context manager for policy-aware agent operations.

    Automatically:
    - Enforces environment policies
    - Protects credentials from cloud LLM transmission
    - Logs operations for audit
    - Blocks write operations in read-only mode

    Usage:
        with AgentContext(environment="production") as ctx:
            # Get credential (safe for local use, redacted for cloud)
            db = ctx.get_credential("prod-db")

            # Execute query (policy-checked)
            result = ctx.query("SELECT * FROM users")

            # This would raise PolicyViolationError in read-only mode:
            # ctx.execute("DELETE FROM users WHERE id = 1")
    """

    def __init__(
        self,
        environment: str = "development",
        agent_name: str = "unknown",
        user: str = None,
        strict: bool = True,
        vault: CredentialVault = None,
        policy_engine: AgentPolicyEngine = None,
        audit_system: AuditSystem = None
    ):
        """
        Initialize agent context.

        Args:
            environment: Environment name (production, staging, development)
            agent_name: Identifier for the agent
            user: User identifier for audit
            strict: If True, raise exceptions on violations. If False, log only.
            vault: Optional custom vault instance
            policy_engine: Optional custom policy engine
            audit_system: Optional custom audit system
        """
        self.environment = environment
        self.agent_name = agent_name
        self.user = user or os.environ.get('USER', 'unknown')
        self.strict = strict

        self._vault = vault or get_vault()
        self._policy = policy_engine or get_policy_engine()
        self._audit = audit_system or get_audit_system()

        self._session_id = None
        self._operations_count = 0
        self._violations_count = 0
        self._start_time = None

    def __enter__(self):
        """Enter the context."""
        self._session_id = f"{self.agent_name}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
        self._start_time = datetime.now(timezone.utc)
        self._operations_count = 0
        self._violations_count = 0

        # Set session in audit system
        self._audit.set_session(self._session_id)

        # Log context start
        self._audit.log(
            event_type=AuditEventType.AGENT_OPERATION,
            action="context_start",
            resource=self.environment,
            agent=self.agent_name,
            environment=self.environment,
            details={
                'session_id': self._session_id,
                'strict_mode': self.strict
            }
        )

        logger.info(
            f"Agent context started: {self.agent_name} in {self.environment}",
            context={'session_id': self._session_id}
        )

        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """Exit the context."""
        duration = (datetime.now(timezone.utc) - self._start_time).total_seconds()

        # Log context end
        self._audit.log(
            event_type=AuditEventType.AGENT_OPERATION,
            action="context_end",
            resource=self.environment,
            agent=self.agent_name,
            environment=self.environment,
            success=exc_type is None,
            details={
                'session_id': self._session_id,
                'duration_seconds': duration,
                'operations_count': self._operations_count,
                'violations_count': self._violations_count,
                'error': str(exc_val) if exc_val else None
            }
        )

        logger.info(
            f"Agent context ended: {self._operations_count} operations, {self._violations_count} violations",
            context={'session_id': self._session_id, 'duration': duration}
        )

        return False  # Don't suppress exceptions

    def _check_policy(
        self,
        operation: str,
        resource: str,
        resource_type: ResourceType = ResourceType.ALL
    ) -> Optional[PolicyViolation]:
        """
        Check if an operation is allowed by policy.

        Raises PolicyViolationError in strict mode if blocked.
        """
        self._operations_count += 1

        allowed, violation = self._policy.check_operation(
            environment=self.environment,
            operation=operation,
            resource=resource,
            resource_type=resource_type,
            agent=self.agent_name
        )

        if violation:
            self._violations_count += 1

            # Log to audit
            self._audit.log_policy_violation(
                policy=violation.policy_name,
                operation=operation,
                resource=resource,
                agent=self.agent_name,
                environment=self.environment,
                blocked=violation.blocked,
                reason=violation.reason
            )

        if not allowed and self.strict:
            raise PolicyViolationError(violation)

        return violation

    # ==================== Credential Operations ====================

    def get_credential(self, name: str) -> str:
        """
        Get a credential value for local use.

        The credential is available for local operations but will be
        automatically redacted if sent to cloud LLMs.

        Args:
            name: Credential name

        Returns:
            Decrypted credential value
        """
        env = Environment(self.environment) if self.environment in [e.value for e in Environment] else Environment.ALL

        try:
            value = self._vault.get(name, environment=env, agent=self.agent_name)
            return value
        except (CredentialNotFoundError, VaultLockedError) as e:
            self._audit.log_credential_access(
                credential_name=name,
                operation='GET',
                success=False,
                agent=self.agent_name,
                environment=self.environment,
                error=str(e)
            )
            raise

    def get_credential_placeholder(self, name: str) -> str:
        """
        Get a placeholder for a credential.

        Use this when you need to include credential context in
        messages sent to cloud LLMs without exposing the actual value.

        Args:
            name: Credential name

        Returns:
            Safe placeholder string
        """
        return self._vault.get_placeholder(name)

    # ==================== Database Operations ====================

    def query(
        self,
        sql: str,
        resource: str = "database",
        params: tuple = None
    ) -> Any:
        """
        Execute a read query (policy-checked).

        Args:
            sql: SQL query
            resource: Resource identifier for audit
            params: Query parameters

        Returns:
            Query result (implementation dependent)

        Raises:
            PolicyViolationError: If query violates policy
        """
        # Check if this is a read operation
        op_type = OperationClassifier.classify_sql(sql)

        if op_type != OperationType.READ:
            logger.warning(f"query() called with non-read operation: {op_type.value}")

        self._check_policy(sql, resource, ResourceType.DATABASE)

        # Log the operation
        self._audit.log(
            event_type=AuditEventType.AGENT_OPERATION,
            action="database_query",
            resource=resource,
            agent=self.agent_name,
            environment=self.environment,
            details={'operation_type': op_type.value}
        )

        # Note: Actual execution would be handled by the caller
        # This method just performs policy checking
        return {'policy_checked': True, 'operation_type': op_type.value}

    def execute(
        self,
        operation: str,
        resource: str = "database",
        resource_type: ResourceType = ResourceType.DATABASE
    ) -> Any:
        """
        Execute a write operation (policy-checked).

        In read-only environments, this will raise PolicyViolationError.

        Args:
            operation: The operation to execute
            resource: Resource identifier
            resource_type: Type of resource

        Raises:
            PolicyViolationError: If operation violates policy
        """
        self._check_policy(operation, resource, resource_type)

        # Log the operation
        op_type = OperationClassifier.classify(operation, resource_type)
        self._audit.log(
            event_type=AuditEventType.AGENT_OPERATION,
            action="execute",
            resource=resource,
            agent=self.agent_name,
            environment=self.environment,
            details={'operation_type': op_type.value}
        )

        return {'policy_checked': True, 'operation_type': op_type.value}

    # ==================== API Operations ====================

    def api_call(
        self,
        method: str,
        url: str,
        body: Dict[str, Any] = None
    ) -> Any:
        """
        Make an API call (policy-checked).

        Args:
            method: HTTP method (GET, POST, etc.)
            url: API URL
            body: Request body

        Raises:
            PolicyViolationError: If call violates policy
        """
        self._check_policy(method, url, ResourceType.API)

        op_type = OperationClassifier.classify_http(method)
        self._audit.log(
            event_type=AuditEventType.AGENT_REQUEST,
            action=f"api_{method.lower()}",
            resource=url,
            agent=self.agent_name,
            environment=self.environment,
            details={'operation_type': op_type.value}
        )

        return {'policy_checked': True, 'operation_type': op_type.value}

    # ==================== File Operations ====================

    def file_operation(
        self,
        command: str,
        path: str
    ) -> Any:
        """
        Perform a file system operation (policy-checked).

        Args:
            command: Shell command
            path: File path

        Raises:
            PolicyViolationError: If operation violates policy
        """
        self._check_policy(command, path, ResourceType.FILE_SYSTEM)

        op_type = OperationClassifier.classify_filesystem(command)
        self._audit.log(
            event_type=AuditEventType.AGENT_OPERATION,
            action="file_operation",
            resource=path,
            agent=self.agent_name,
            environment=self.environment,
            details={'command': command, 'operation_type': op_type.value}
        )

        return {'policy_checked': True, 'operation_type': op_type.value}

    # ==================== Utility Methods ====================

    def is_read_only(self) -> bool:
        """Check if the current environment is read-only."""
        policy = self._policy.get_policy(self.environment)
        return policy is not None and policy.mode == PolicyMode.READ_ONLY

    def get_session_id(self) -> str:
        """Get the current session ID."""
        return self._session_id

    def get_statistics(self) -> Dict[str, Any]:
        """Get statistics for this context session."""
        return {
            'session_id': self._session_id,
            'environment': self.environment,
            'agent': self.agent_name,
            'operations_count': self._operations_count,
            'violations_count': self._violations_count,
            'start_time': self._start_time.isoformat() if self._start_time else None,
            'duration_seconds': (datetime.now(timezone.utc) - self._start_time).total_seconds() if self._start_time else 0
        }


class PolicyEnforced:
    """
    Decorator for policy-enforced functions.

    Usage:
        @PolicyEnforced(environment="production")
        def my_agent_function(ctx):
            # ctx is automatically provided
            db = ctx.get_credential("prod-db")
            return ctx.query("SELECT * FROM users")
    """

    def __init__(
        self,
        environment: str = "development",
        agent_name: str = None,
        strict: bool = True
    ):
        self.environment = environment
        self.agent_name = agent_name
        self.strict = strict

    def __call__(self, func: Callable) -> Callable:
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            agent = self.agent_name or func.__name__

            with AgentContext(
                environment=self.environment,
                agent_name=agent,
                strict=self.strict
            ) as ctx:
                # Pass context as first argument
                return func(ctx, *args, **kwargs)

        return wrapper


# Convenience context manager
@contextmanager
def production_context(agent_name: str = "agent"):
    """Quick context manager for production environment."""
    with AgentContext(environment="production", agent_name=agent_name, strict=True) as ctx:
        yield ctx


@contextmanager
def development_context(agent_name: str = "agent"):
    """Quick context manager for development environment."""
    with AgentContext(environment="development", agent_name=agent_name, strict=False) as ctx:
        yield ctx
