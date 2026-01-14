"""
PrivateAI Audit System

Comprehensive audit logging for all sensitive operations:
- Credential access
- Policy violations
- PII detection events
- Agent operations
- Read-only enforcement

Supports multiple storage backends and compliance requirements.
"""

import sqlite3
import json
import os
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List, Callable
from dataclasses import dataclass, asdict, field
from enum import Enum
from contextlib import contextmanager
from pathlib import Path
import hashlib

from .logger import get_logger

logger = get_logger('privateai.audit')


class AuditEventType(Enum):
    """Types of audit events."""
    # Credential events
    CREDENTIAL_ACCESS = "credential_access"
    CREDENTIAL_ADD = "credential_add"
    CREDENTIAL_DELETE = "credential_delete"
    CREDENTIAL_ROTATE = "credential_rotate"

    # Policy events
    POLICY_VIOLATION = "policy_violation"
    POLICY_CHANGE = "policy_change"
    READ_ONLY_VIOLATION = "read_only_violation"

    # PII/Secret events
    PII_DETECTED = "pii_detected"
    SECRET_DETECTED = "secret_detected"
    DATA_REDACTED = "data_redacted"

    # Agent events
    AGENT_OPERATION = "agent_operation"
    AGENT_REQUEST = "agent_request"

    # System events
    VAULT_UNLOCK = "vault_unlock"
    VAULT_LOCK = "vault_lock"
    CONFIG_CHANGE = "config_change"
    ALERT_SENT = "alert_sent"


class Severity(Enum):
    """Severity levels for audit events."""
    DEBUG = "debug"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


@dataclass
class AuditEvent:
    """Represents an audit event."""
    event_type: AuditEventType
    severity: Severity
    timestamp: datetime
    agent: str
    environment: str
    action: str
    resource: str
    success: bool
    details: Dict[str, Any] = field(default_factory=dict)
    user: Optional[str] = None
    source_ip: Optional[str] = None
    request_id: Optional[str] = None
    session_id: Optional[str] = None

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.now(timezone.utc)
        # Generate request ID if not provided
        if self.request_id is None:
            self.request_id = hashlib.md5(
                f"{self.timestamp.isoformat()}{self.agent}{self.action}".encode()
            ).hexdigest()[:12]

    def to_dict(self) -> Dict[str, Any]:
        return {
            'event_type': self.event_type.value,
            'severity': self.severity.value,
            'timestamp': self.timestamp.isoformat(),
            'agent': self.agent,
            'environment': self.environment,
            'action': self.action,
            'resource': self.resource,
            'success': self.success,
            'details': self.details,
            'user': self.user,
            'source_ip': self.source_ip,
            'request_id': self.request_id,
            'session_id': self.session_id,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict())


class AuditStorage:
    """Base class for audit storage backends."""

    def store(self, event: AuditEvent):
        raise NotImplementedError

    def query(
        self,
        event_type: Optional[AuditEventType] = None,
        severity: Optional[Severity] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        agent: Optional[str] = None,
        environment: Optional[str] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[AuditEvent]:
        raise NotImplementedError

    def count(
        self,
        event_type: Optional[AuditEventType] = None,
        since: Optional[datetime] = None,
    ) -> int:
        raise NotImplementedError


class SQLiteAuditStorage(AuditStorage):
    """SQLite-based audit storage."""

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = Path(db_path or os.environ.get(
            'PRIVATEAI_AUDIT_DB',
            os.path.expanduser('~/.privateai/audit.db')
        ))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_database()

    def _init_database(self):
        """Initialize the audit database schema."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_type TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    agent TEXT,
                    environment TEXT,
                    action TEXT,
                    resource TEXT,
                    success INTEGER NOT NULL,
                    details TEXT,
                    user_id TEXT,
                    source_ip TEXT,
                    request_id TEXT,
                    session_id TEXT
                )
            ''')

            # Create indexes for common queries
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_audit_timestamp
                ON audit_events(timestamp)
            ''')
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_audit_event_type
                ON audit_events(event_type)
            ''')
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_audit_environment
                ON audit_events(environment)
            ''')
            cursor.execute('''
                CREATE INDEX IF NOT EXISTS idx_audit_severity
                ON audit_events(severity)
            ''')

            conn.commit()

    @contextmanager
    def _get_connection(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def store(self, event: AuditEvent):
        """Store an audit event."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO audit_events
                (event_type, severity, timestamp, agent, environment, action,
                 resource, success, details, user_id, source_ip, request_id, session_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                event.event_type.value,
                event.severity.value,
                event.timestamp.isoformat(),
                event.agent,
                event.environment,
                event.action,
                event.resource,
                1 if event.success else 0,
                json.dumps(event.details),
                event.user,
                event.source_ip,
                event.request_id,
                event.session_id,
            ))
            conn.commit()

    def query(
        self,
        event_type: Optional[AuditEventType] = None,
        severity: Optional[Severity] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        agent: Optional[str] = None,
        environment: Optional[str] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[AuditEvent]:
        """Query audit events."""
        query = "SELECT * FROM audit_events WHERE 1=1"
        params = []

        if event_type:
            query += " AND event_type = ?"
            params.append(event_type.value)

        if severity:
            query += " AND severity = ?"
            params.append(severity.value)

        if since:
            query += " AND timestamp >= ?"
            params.append(since.isoformat())

        if until:
            query += " AND timestamp <= ?"
            params.append(until.isoformat())

        if agent:
            query += " AND agent = ?"
            params.append(agent)

        if environment:
            query += " AND environment = ?"
            params.append(environment)

        query += " ORDER BY timestamp DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])

        events = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            for row in cursor.fetchall():
                events.append(AuditEvent(
                    event_type=AuditEventType(row['event_type']),
                    severity=Severity(row['severity']),
                    timestamp=datetime.fromisoformat(row['timestamp']),
                    agent=row['agent'],
                    environment=row['environment'],
                    action=row['action'],
                    resource=row['resource'],
                    success=bool(row['success']),
                    details=json.loads(row['details']) if row['details'] else {},
                    user=row['user_id'],
                    source_ip=row['source_ip'],
                    request_id=row['request_id'],
                    session_id=row['session_id'],
                ))

        return events

    def count(
        self,
        event_type: Optional[AuditEventType] = None,
        since: Optional[datetime] = None,
    ) -> int:
        """Count audit events matching criteria."""
        query = "SELECT COUNT(*) as cnt FROM audit_events WHERE 1=1"
        params = []

        if event_type:
            query += " AND event_type = ?"
            params.append(event_type.value)

        if since:
            query += " AND timestamp >= ?"
            params.append(since.isoformat())

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            return cursor.fetchone()['cnt']

    def purge(self, older_than: datetime) -> int:
        """Delete audit events older than specified date."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM audit_events WHERE timestamp < ?",
                (older_than.isoformat(),)
            )
            deleted = cursor.rowcount
            conn.commit()
        return deleted


class AuditSystem:
    """
    Main audit system interface.

    Provides a unified API for:
    - Logging audit events
    - Querying audit history
    - Generating compliance reports
    - Integrating with external systems
    """

    def __init__(
        self,
        storage: Optional[AuditStorage] = None,
        retention_days: int = 90
    ):
        """
        Initialize the audit system.

        Args:
            storage: Storage backend (default: SQLite)
            retention_days: How long to retain audit logs
        """
        self.storage = storage or SQLiteAuditStorage()
        self.retention_days = retention_days

        # Alert callbacks
        self._alert_callbacks: List[Callable[[AuditEvent], None]] = []

        # Current session info
        self._session_id: Optional[str] = None

    def set_session(self, session_id: str):
        """Set the current session ID for correlation."""
        self._session_id = session_id

    def register_alert_callback(self, callback: Callable[[AuditEvent], None]):
        """Register a callback for alertable events."""
        self._alert_callbacks.append(callback)

    def _send_alerts(self, event: AuditEvent):
        """Send alerts for critical events."""
        # Only alert on certain event types and severities
        alert_types = {
            AuditEventType.POLICY_VIOLATION,
            AuditEventType.READ_ONLY_VIOLATION,
            AuditEventType.CREDENTIAL_DELETE,
            AuditEventType.SECRET_DETECTED,
        }
        alert_severities = {Severity.ERROR, Severity.CRITICAL}

        if event.event_type in alert_types or event.severity in alert_severities:
            for callback in self._alert_callbacks:
                try:
                    callback(event)
                except Exception as e:
                    logger.error(f"Alert callback failed: {e}")

    def log(
        self,
        event_type: AuditEventType,
        action: str,
        resource: str = "",
        success: bool = True,
        severity: Severity = Severity.INFO,
        agent: str = "unknown",
        environment: str = "unknown",
        details: Optional[Dict[str, Any]] = None,
        user: str = None,
        source_ip: str = None,
    ):
        """
        Log an audit event.

        Args:
            event_type: Type of event
            action: Action being performed
            resource: Resource being accessed
            success: Whether the action succeeded
            severity: Event severity
            agent: Agent/tool identifier
            environment: Environment name
            details: Additional details dict
            user: User identifier
            source_ip: Source IP address
        """
        event = AuditEvent(
            event_type=event_type,
            severity=severity,
            timestamp=datetime.now(timezone.utc),
            agent=agent,
            environment=environment,
            action=action,
            resource=resource,
            success=success,
            details=details or {},
            user=user,
            source_ip=source_ip,
            session_id=self._session_id,
        )

        # Store the event
        self.storage.store(event)

        # Send alerts if needed
        self._send_alerts(event)

        # Log to standard logger
        log_level = {
            Severity.DEBUG: logger.debug,
            Severity.INFO: logger.info,
            Severity.WARNING: logger.warning,
            Severity.ERROR: logger.error,
            Severity.CRITICAL: logger.critical,
        }.get(severity, logger.info)

        log_level(
            f"Audit: {event_type.value} - {action}",
            context=event.to_dict()
        )

    # Convenience methods for common events

    def log_credential_access(
        self,
        credential_name: str,
        operation: str,
        success: bool,
        agent: str,
        environment: str,
        error: str = None
    ):
        """Log credential access attempt."""
        self.log(
            event_type=AuditEventType.CREDENTIAL_ACCESS,
            action=f"{operation} credential",
            resource=credential_name,
            success=success,
            severity=Severity.WARNING if not success else Severity.INFO,
            agent=agent,
            environment=environment,
            details={'error': error} if error else {}
        )

    def log_policy_violation(
        self,
        policy: str,
        operation: str,
        resource: str,
        agent: str,
        environment: str,
        blocked: bool,
        reason: str
    ):
        """Log a policy violation."""
        self.log(
            event_type=AuditEventType.POLICY_VIOLATION,
            action=operation,
            resource=resource,
            success=False,
            severity=Severity.ERROR if blocked else Severity.WARNING,
            agent=agent,
            environment=environment,
            details={
                'policy': policy,
                'blocked': blocked,
                'reason': reason
            }
        )

    def log_read_only_violation(
        self,
        operation: str,
        resource: str,
        agent: str,
        environment: str
    ):
        """Log a read-only mode violation."""
        self.log(
            event_type=AuditEventType.READ_ONLY_VIOLATION,
            action=operation,
            resource=resource,
            success=False,
            severity=Severity.ERROR,
            agent=agent,
            environment=environment,
            details={'mode': 'read_only'}
        )

    def log_pii_detected(
        self,
        pii_type: str,
        destination: str,
        action_taken: str,
        agent: str
    ):
        """Log PII detection event."""
        self.log(
            event_type=AuditEventType.PII_DETECTED,
            action=f"PII detected: {pii_type}",
            resource=destination,
            success=True,
            severity=Severity.WARNING,
            agent=agent,
            environment="",
            details={
                'pii_type': pii_type,
                'action_taken': action_taken
            }
        )

    def log_secret_detected(
        self,
        secret_type: str,
        destination: str,
        redacted: bool,
        agent: str
    ):
        """Log secret detection event."""
        self.log(
            event_type=AuditEventType.SECRET_DETECTED,
            action=f"Secret detected: {secret_type}",
            resource=destination,
            success=redacted,
            severity=Severity.WARNING,
            agent=agent,
            environment="",
            details={
                'secret_type': secret_type,
                'redacted': redacted
            }
        )

    # Query methods

    def get_events(
        self,
        event_type: Optional[AuditEventType] = None,
        severity: Optional[Severity] = None,
        since: Optional[datetime] = None,
        until: Optional[datetime] = None,
        agent: Optional[str] = None,
        environment: Optional[str] = None,
        limit: int = 100,
        offset: int = 0
    ) -> List[AuditEvent]:
        """Query audit events."""
        return self.storage.query(
            event_type=event_type,
            severity=severity,
            since=since,
            until=until,
            agent=agent,
            environment=environment,
            limit=limit,
            offset=offset
        )

    def get_violations(
        self,
        since: Optional[datetime] = None,
        environment: Optional[str] = None,
        limit: int = 100
    ) -> List[AuditEvent]:
        """Get policy violations."""
        violations = []
        for event_type in [AuditEventType.POLICY_VIOLATION, AuditEventType.READ_ONLY_VIOLATION]:
            violations.extend(
                self.storage.query(
                    event_type=event_type,
                    since=since,
                    environment=environment,
                    limit=limit
                )
            )
        return sorted(violations, key=lambda e: e.timestamp, reverse=True)[:limit]

    def get_statistics(
        self,
        since: Optional[datetime] = None
    ) -> Dict[str, Any]:
        """Get audit statistics."""
        if since is None:
            since = datetime.now(timezone.utc) - timedelta(days=7)

        stats = {
            'period_start': since.isoformat(),
            'period_end': datetime.now(timezone.utc).isoformat(),
            'counts': {}
        }

        for event_type in AuditEventType:
            stats['counts'][event_type.value] = self.storage.count(
                event_type=event_type,
                since=since
            )

        return stats

    def purge_old_events(self) -> int:
        """Purge events older than retention period."""
        cutoff = datetime.now(timezone.utc) - timedelta(days=self.retention_days)
        deleted = self.storage.purge(cutoff)
        logger.info(f"Purged {deleted} audit events older than {cutoff.isoformat()}")
        return deleted


# Global audit system instance
_audit_system: Optional[AuditSystem] = None


def get_audit_system() -> AuditSystem:
    """Get the global audit system instance."""
    global _audit_system
    if _audit_system is None:
        _audit_system = AuditSystem()
    return _audit_system


def init_audit_system(
    storage: AuditStorage = None,
    retention_days: int = 90
) -> AuditSystem:
    """Initialize and return the global audit system."""
    global _audit_system
    _audit_system = AuditSystem(storage=storage, retention_days=retention_days)
    return _audit_system


# Convenience function for quick logging
def audit_log(
    event_type: AuditEventType,
    action: str,
    **kwargs
):
    """Quick audit log function."""
    get_audit_system().log(event_type, action, **kwargs)
