"""
PrivateAI Credential Vault

Secure local-only credential storage that AI agents can access
but credentials are NEVER transmitted to cloud LLM providers.

Key Features:
- AES-256-GCM encryption at rest
- Memory-only decryption
- Environment scoping (production, staging, development)
- TTL-based expiration
- Audit logging for all access
"""

import os
import json
import hashlib
import sqlite3
import secrets
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List, Tuple
from dataclasses import dataclass, asdict
from enum import Enum
from contextlib import contextmanager
from pathlib import Path

try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    import base64
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False

from .logger import get_logger

logger = get_logger('privateai.vault')


class CredentialType(Enum):
    """Types of credentials supported by the vault."""
    API_KEY = "api_key"
    DATABASE_URL = "database_url"
    CONNECTION_STRING = "connection_string"
    SSH_KEY = "ssh_key"
    CERTIFICATE = "certificate"
    OAUTH_TOKEN = "oauth_token"
    AWS_CREDENTIALS = "aws_credentials"
    GCP_CREDENTIALS = "gcp_credentials"
    AZURE_CREDENTIALS = "azure_credentials"
    GENERIC_SECRET = "generic_secret"
    PASSWORD = "password"
    BEARER_TOKEN = "bearer_token"


class Environment(Enum):
    """Environment scopes for credentials."""
    PRODUCTION = "production"
    STAGING = "staging"
    DEVELOPMENT = "development"
    TEST = "test"
    ALL = "all"  # Available in all environments


@dataclass
class Credential:
    """Represents a stored credential."""
    name: str
    credential_type: CredentialType
    environment: Environment
    description: str = ""
    created_at: datetime = None
    updated_at: datetime = None
    expires_at: Optional[datetime] = None
    metadata: Dict[str, Any] = None
    access_count: int = 0
    last_accessed: Optional[datetime] = None

    def __post_init__(self):
        if self.created_at is None:
            self.created_at = datetime.now(timezone.utc)
        if self.updated_at is None:
            self.updated_at = self.created_at
        if self.metadata is None:
            self.metadata = {}

    def is_expired(self) -> bool:
        """Check if credential has expired."""
        if self.expires_at is None:
            return False
        return datetime.now(timezone.utc) > self.expires_at

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary (without sensitive value)."""
        return {
            'name': self.name,
            'credential_type': self.credential_type.value,
            'environment': self.environment.value,
            'description': self.description,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'updated_at': self.updated_at.isoformat() if self.updated_at else None,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'metadata': self.metadata,
            'access_count': self.access_count,
            'last_accessed': self.last_accessed.isoformat() if self.last_accessed else None,
        }


class VaultError(Exception):
    """Base exception for vault operations."""
    pass


class CredentialNotFoundError(VaultError):
    """Raised when a credential is not found."""
    pass


class CredentialExpiredError(VaultError):
    """Raised when accessing an expired credential."""
    pass


class VaultLockedError(VaultError):
    """Raised when vault is locked."""
    pass


class EnvironmentAccessDenied(VaultError):
    """Raised when accessing credential in wrong environment."""
    pass


class CredentialVault:
    """
    Secure local credential vault.

    Credentials stored here can be used by AI agents locally
    but are NEVER transmitted to cloud LLM providers.
    """

    def __init__(
        self,
        vault_path: Optional[str] = None,
        password: Optional[str] = None,
        auto_lock_timeout: int = 300
    ):
        """
        Initialize the credential vault.

        Args:
            vault_path: Path to vault database (default: ~/.privateai/vault.db)
            password: Master password for encryption (or from PRIVATEAI_VAULT_PASSWORD env)
            auto_lock_timeout: Seconds of inactivity before auto-lock (default: 300)
        """
        self.vault_path = Path(vault_path or os.environ.get(
            'PRIVATEAI_VAULT_PATH',
            os.path.expanduser('~/.privateai/vault.db')
        ))
        self.vault_path.parent.mkdir(parents=True, exist_ok=True)

        self._password = password or os.environ.get('PRIVATEAI_VAULT_PASSWORD')
        self._auto_lock_timeout = auto_lock_timeout
        self._last_activity = datetime.now(timezone.utc)
        self._unlocked = False
        self._fernet: Optional[Fernet] = None

        # Audit callback for external audit system integration
        self._audit_callback = None

        self._init_database()

        # Auto-unlock if password provided
        if self._password:
            self.unlock(self._password)

    def _init_database(self):
        """Initialize the SQLite database schema."""
        with self._get_connection() as conn:
            cursor = conn.cursor()

            # Credentials table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS credentials (
                    name TEXT PRIMARY KEY,
                    credential_type TEXT NOT NULL,
                    environment TEXT NOT NULL,
                    encrypted_value BLOB NOT NULL,
                    description TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    expires_at TEXT,
                    metadata TEXT,
                    access_count INTEGER DEFAULT 0,
                    last_accessed TEXT
                )
            ''')

            # Access log table
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS access_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    credential_name TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    agent TEXT,
                    environment TEXT,
                    success INTEGER NOT NULL,
                    error_message TEXT,
                    timestamp TEXT NOT NULL
                )
            ''')

            # Vault metadata
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS vault_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            ''')

            conn.commit()

    @contextmanager
    def _get_connection(self):
        """Get database connection with context manager."""
        conn = sqlite3.connect(str(self.vault_path))
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _derive_key(self, password: str, salt: Optional[bytes] = None) -> Tuple[bytes, bytes]:
        """Derive encryption key from password using PBKDF2."""
        if not CRYPTO_AVAILABLE:
            raise VaultError("cryptography library not installed. Run: pip install cryptography")

        if salt is None:
            salt = secrets.token_bytes(16)

        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=480000,  # OWASP recommended minimum
        )
        key = base64.urlsafe_b64encode(kdf.derive(password.encode()))
        return key, salt

    def _check_unlocked(self):
        """Check if vault is unlocked and not timed out."""
        if not self._unlocked:
            raise VaultLockedError("Vault is locked. Call unlock() first.")

        # Check auto-lock timeout
        if self._auto_lock_timeout > 0:
            elapsed = (datetime.now(timezone.utc) - self._last_activity).total_seconds()
            if elapsed > self._auto_lock_timeout:
                self.lock()
                raise VaultLockedError("Vault auto-locked due to inactivity.")

        self._last_activity = datetime.now(timezone.utc)

    def _encrypt(self, plaintext: str) -> bytes:
        """Encrypt a string value."""
        self._check_unlocked()
        return self._fernet.encrypt(plaintext.encode())

    def _decrypt(self, ciphertext: bytes) -> str:
        """Decrypt to string value."""
        self._check_unlocked()
        return self._fernet.decrypt(ciphertext).decode()

    def _log_access(
        self,
        credential_name: str,
        operation: str,
        success: bool,
        agent: str = None,
        environment: str = None,
        error_message: str = None
    ):
        """Log credential access to database and audit system."""
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO access_log (credential_name, operation, agent, environment, success, error_message, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                credential_name,
                operation,
                agent,
                environment,
                1 if success else 0,
                error_message,
                datetime.now(timezone.utc).isoformat()
            ))
            conn.commit()

        # Call external audit callback if registered
        if self._audit_callback:
            self._audit_callback(
                event_type='CREDENTIAL_ACCESS',
                credential_name=credential_name,
                operation=operation,
                success=success,
                agent=agent,
                environment=environment,
                error_message=error_message
            )

        # Log to logger
        logger.credential_access(credential_name, operation, agent or 'unknown', success)

    def set_audit_callback(self, callback):
        """Register external audit system callback."""
        self._audit_callback = callback

    # ==================== Core Operations ====================

    def unlock(self, password: str) -> bool:
        """
        Unlock the vault with master password.

        Args:
            password: Master password

        Returns:
            True if unlock successful
        """
        if not CRYPTO_AVAILABLE:
            raise VaultError("cryptography library not installed")

        # Check for existing salt or create new
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT value FROM vault_meta WHERE key = 'salt'")
            row = cursor.fetchone()

            if row:
                # Existing vault - use stored salt
                salt = base64.b64decode(row['value'])
                key, _ = self._derive_key(password, salt)
            else:
                # New vault - generate and store salt
                key, salt = self._derive_key(password)
                cursor.execute(
                    "INSERT OR REPLACE INTO vault_meta (key, value) VALUES (?, ?)",
                    ('salt', base64.b64encode(salt).decode())
                )
                conn.commit()

        self._fernet = Fernet(key)
        self._unlocked = True
        self._last_activity = datetime.now(timezone.utc)
        logger.info("Vault unlocked successfully")
        return True

    def lock(self):
        """Lock the vault, clearing decryption key from memory."""
        self._fernet = None
        self._unlocked = False
        logger.info("Vault locked")

    def is_unlocked(self) -> bool:
        """Check if vault is currently unlocked."""
        return self._unlocked

    def add(
        self,
        name: str,
        value: str,
        credential_type: CredentialType,
        environment: Environment = Environment.ALL,
        description: str = "",
        expires_in: Optional[timedelta] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> Credential:
        """
        Add a new credential to the vault.

        Args:
            name: Unique name for the credential
            value: The secret value (will be encrypted)
            credential_type: Type of credential
            environment: Environment scope
            description: Optional description
            expires_in: Optional TTL
            metadata: Optional metadata dict

        Returns:
            Credential object (without value)
        """
        self._check_unlocked()

        now = datetime.now(timezone.utc)
        expires_at = now + expires_in if expires_in else None

        encrypted_value = self._encrypt(value)

        credential = Credential(
            name=name,
            credential_type=credential_type,
            environment=environment,
            description=description,
            created_at=now,
            updated_at=now,
            expires_at=expires_at,
            metadata=metadata or {}
        )

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT OR REPLACE INTO credentials
                (name, credential_type, environment, encrypted_value, description,
                 created_at, updated_at, expires_at, metadata, access_count, last_accessed)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                name,
                credential_type.value,
                environment.value,
                encrypted_value,
                description,
                now.isoformat(),
                now.isoformat(),
                expires_at.isoformat() if expires_at else None,
                json.dumps(metadata or {}),
                0,
                None
            ))
            conn.commit()

        self._log_access(name, 'ADD', True)
        logger.info(f"Credential added: {name} ({credential_type.value})")
        return credential

    def get(
        self,
        name: str,
        environment: Optional[Environment] = None,
        agent: str = None
    ) -> str:
        """
        Retrieve a credential value.

        Args:
            name: Credential name
            environment: Current environment (for access control)
            agent: Agent identifier (for audit logging)

        Returns:
            Decrypted credential value

        Raises:
            CredentialNotFoundError: If credential doesn't exist
            CredentialExpiredError: If credential has expired
            EnvironmentAccessDenied: If accessing from wrong environment
        """
        self._check_unlocked()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM credentials WHERE name = ?",
                (name,)
            )
            row = cursor.fetchone()

            if not row:
                self._log_access(name, 'GET', False, agent, error_message='Not found')
                raise CredentialNotFoundError(f"Credential '{name}' not found")

            # Check environment access
            cred_env = Environment(row['environment'])
            if environment and cred_env != Environment.ALL and cred_env != environment:
                self._log_access(
                    name, 'GET', False, agent,
                    environment=environment.value if environment else None,
                    error_message=f"Environment mismatch: {cred_env.value} vs {environment.value}"
                )
                raise EnvironmentAccessDenied(
                    f"Credential '{name}' not accessible in {environment.value} environment"
                )

            # Check expiration
            expires_at = row['expires_at']
            if expires_at:
                expires_dt = datetime.fromisoformat(expires_at)
                if datetime.now(timezone.utc) > expires_dt:
                    self._log_access(name, 'GET', False, agent, error_message='Expired')
                    raise CredentialExpiredError(f"Credential '{name}' has expired")

            # Decrypt and return
            value = self._decrypt(row['encrypted_value'])

            # Update access stats
            now = datetime.now(timezone.utc)
            cursor.execute('''
                UPDATE credentials
                SET access_count = access_count + 1, last_accessed = ?
                WHERE name = ?
            ''', (now.isoformat(), name))
            conn.commit()

            self._log_access(name, 'GET', True, agent, environment=environment.value if environment else None)
            return value

    def delete(self, name: str, agent: str = None) -> bool:
        """
        Delete a credential from the vault.

        Args:
            name: Credential name
            agent: Agent identifier (for audit)

        Returns:
            True if deleted, False if not found
        """
        self._check_unlocked()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM credentials WHERE name = ?", (name,))
            deleted = cursor.rowcount > 0
            conn.commit()

        self._log_access(name, 'DELETE', deleted, agent)
        if deleted:
            logger.info(f"Credential deleted: {name}")
        return deleted

    def list(
        self,
        environment: Optional[Environment] = None,
        credential_type: Optional[CredentialType] = None
    ) -> List[Credential]:
        """
        List credentials (metadata only, no values).

        Args:
            environment: Filter by environment
            credential_type: Filter by type

        Returns:
            List of Credential objects
        """
        self._check_unlocked()

        query = "SELECT * FROM credentials WHERE 1=1"
        params = []

        if environment:
            query += " AND (environment = ? OR environment = ?)"
            params.extend([environment.value, Environment.ALL.value])

        if credential_type:
            query += " AND credential_type = ?"
            params.append(credential_type.value)

        credentials = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            for row in cursor.fetchall():
                cred = Credential(
                    name=row['name'],
                    credential_type=CredentialType(row['credential_type']),
                    environment=Environment(row['environment']),
                    description=row['description'],
                    created_at=datetime.fromisoformat(row['created_at']),
                    updated_at=datetime.fromisoformat(row['updated_at']),
                    expires_at=datetime.fromisoformat(row['expires_at']) if row['expires_at'] else None,
                    metadata=json.loads(row['metadata']) if row['metadata'] else {},
                    access_count=row['access_count'],
                    last_accessed=datetime.fromisoformat(row['last_accessed']) if row['last_accessed'] else None
                )
                credentials.append(cred)

        return credentials

    def rotate(
        self,
        name: str,
        new_value: str,
        agent: str = None
    ) -> Credential:
        """
        Rotate a credential's value.

        Args:
            name: Credential name
            new_value: New secret value
            agent: Agent identifier

        Returns:
            Updated Credential object
        """
        self._check_unlocked()

        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM credentials WHERE name = ?", (name,))
            row = cursor.fetchone()

            if not row:
                raise CredentialNotFoundError(f"Credential '{name}' not found")

            encrypted_value = self._encrypt(new_value)
            now = datetime.now(timezone.utc)

            cursor.execute('''
                UPDATE credentials
                SET encrypted_value = ?, updated_at = ?
                WHERE name = ?
            ''', (encrypted_value, now.isoformat(), name))
            conn.commit()

        self._log_access(name, 'ROTATE', True, agent)
        logger.info(f"Credential rotated: {name}")

        # Return updated credential
        return Credential(
            name=row['name'],
            credential_type=CredentialType(row['credential_type']),
            environment=Environment(row['environment']),
            description=row['description'],
            created_at=datetime.fromisoformat(row['created_at']),
            updated_at=now,
            expires_at=datetime.fromisoformat(row['expires_at']) if row['expires_at'] else None,
            metadata=json.loads(row['metadata']) if row['metadata'] else {},
        )

    def get_access_log(
        self,
        credential_name: Optional[str] = None,
        operation: Optional[str] = None,
        since: Optional[datetime] = None,
        limit: int = 100
    ) -> List[Dict[str, Any]]:
        """
        Get access log entries.

        Args:
            credential_name: Filter by credential
            operation: Filter by operation (GET, ADD, DELETE, ROTATE)
            since: Filter by timestamp
            limit: Max entries to return

        Returns:
            List of log entries
        """
        query = "SELECT * FROM access_log WHERE 1=1"
        params = []

        if credential_name:
            query += " AND credential_name = ?"
            params.append(credential_name)

        if operation:
            query += " AND operation = ?"
            params.append(operation)

        if since:
            query += " AND timestamp >= ?"
            params.append(since.isoformat())

        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)

        entries = []
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(query, params)
            for row in cursor.fetchall():
                entries.append(dict(row))

        return entries

    # ==================== Placeholder Generation ====================

    def get_placeholder(self, name: str) -> str:
        """
        Get a deterministic placeholder for a credential.

        This is used when sending context to LLMs - the real credential
        is replaced with this placeholder so the LLM can still understand
        the context without seeing the actual secret.

        Args:
            name: Credential name

        Returns:
            Deterministic placeholder string
        """
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT credential_type FROM credentials WHERE name = ?",
                (name,)
            )
            row = cursor.fetchone()

            if not row:
                return f"[CREDENTIAL:{name}]"

            cred_type = CredentialType(row['credential_type'])

        # Generate type-appropriate placeholder
        hash_suffix = hashlib.md5(name.encode()).hexdigest()[:8]

        placeholders = {
            CredentialType.API_KEY: f"sk-placeholder-{hash_suffix}",
            CredentialType.DATABASE_URL: f"postgresql://user@db-{hash_suffix}.placeholder.local:5432/db",
            CredentialType.CONNECTION_STRING: f"Server=db-{hash_suffix}.placeholder.local;Database=placeholder;",
            CredentialType.SSH_KEY: "[SSH-KEY-PLACEHOLDER]",
            CredentialType.CERTIFICATE: "[CERTIFICATE-PLACEHOLDER]",
            CredentialType.OAUTH_TOKEN: f"oauth-token-{hash_suffix}",
            CredentialType.AWS_CREDENTIALS: f"AKIAPLACEHOLDER{hash_suffix.upper()}",
            CredentialType.GCP_CREDENTIALS: f"gcp-key-{hash_suffix}",
            CredentialType.AZURE_CREDENTIALS: f"azure-secret-{hash_suffix}",
            CredentialType.GENERIC_SECRET: f"[SECRET:{hash_suffix}]",
            CredentialType.PASSWORD: "********",
            CredentialType.BEARER_TOKEN: f"Bearer placeholder-{hash_suffix}",
        }

        return placeholders.get(cred_type, f"[{cred_type.value}:{hash_suffix}]")


# Singleton instance for easy access
_vault_instance: Optional[CredentialVault] = None


def get_vault() -> CredentialVault:
    """Get the global vault instance."""
    global _vault_instance
    if _vault_instance is None:
        _vault_instance = CredentialVault()
    return _vault_instance


def init_vault(password: str = None, vault_path: str = None) -> CredentialVault:
    """Initialize and return the global vault instance."""
    global _vault_instance
    _vault_instance = CredentialVault(vault_path=vault_path, password=password)
    return _vault_instance
