"""
PrivateAI Logger Module

Provides structured logging with context, security event tracking,
and integration with audit systems.
"""

import logging
import sys
import json
import os
from datetime import datetime, timezone
from typing import Optional, Dict, Any
from functools import wraps
import traceback


class SecurityEventFilter(logging.Filter):
    """Filter to tag security-relevant log events."""

    SECURITY_KEYWORDS = [
        'credential', 'secret', 'password', 'token', 'key', 'auth',
        'pii', 'redact', 'violation', 'blocked', 'alert', 'audit'
    ]

    def filter(self, record):
        message_lower = record.getMessage().lower()
        record.is_security_event = any(
            keyword in message_lower for keyword in self.SECURITY_KEYWORDS
        )
        return True


class StructuredFormatter(logging.Formatter):
    """JSON structured formatter for production logging."""

    def format(self, record):
        log_entry = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'level': record.levelname,
            'logger': record.name,
            'message': record.getMessage(),
            'module': record.module,
            'function': record.funcName,
            'line': record.lineno,
        }

        # Add security event flag if present
        if hasattr(record, 'is_security_event'):
            log_entry['security_event'] = record.is_security_event

        # Add extra context if provided
        if hasattr(record, 'context'):
            log_entry['context'] = record.context

        # Add exception info if present
        if record.exc_info:
            log_entry['exception'] = {
                'type': record.exc_info[0].__name__ if record.exc_info[0] else None,
                'message': str(record.exc_info[1]) if record.exc_info[1] else None,
                'traceback': traceback.format_exception(*record.exc_info) if record.exc_info[0] else None
            }

        return json.dumps(log_entry)


class ConsoleFormatter(logging.Formatter):
    """Human-readable formatter for development/console output."""

    COLORS = {
        'DEBUG': '\033[36m',      # Cyan
        'INFO': '\033[32m',       # Green
        'WARNING': '\033[33m',    # Yellow
        'ERROR': '\033[31m',      # Red
        'CRITICAL': '\033[35m',   # Magenta
        'RESET': '\033[0m'
    }

    def format(self, record):
        color = self.COLORS.get(record.levelname, self.COLORS['RESET'])
        reset = self.COLORS['RESET']

        timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        security_tag = ' [SECURITY]' if getattr(record, 'is_security_event', False) else ''

        formatted = f"{color}{timestamp} [{record.levelname}]{security_tag}{reset} {record.name}: {record.getMessage()}"

        if record.exc_info:
            formatted += '\n' + ''.join(traceback.format_exception(*record.exc_info))

        return formatted


class PrivateAILogger:
    """
    Enhanced logger with security context and audit integration.
    """

    _instances: Dict[str, 'PrivateAILogger'] = {}

    def __init__(self, name: str, level: Optional[str] = None):
        self.name = name
        self._logger = logging.getLogger(name)

        # Set level from environment or parameter
        level = level or os.environ.get('PRIVATEAI_LOG_LEVEL', 'INFO')
        self._logger.setLevel(getattr(logging, level.upper(), logging.INFO))

        # Prevent duplicate handlers
        if not self._logger.handlers:
            self._setup_handlers()

        # Add security filter
        self._logger.addFilter(SecurityEventFilter())

    def _setup_handlers(self):
        """Configure logging handlers based on environment."""
        env = os.environ.get('PRIVATEAI_ENV', 'development')

        # Console handler (always present)
        console_handler = logging.StreamHandler(sys.stdout)
        if env == 'production':
            console_handler.setFormatter(StructuredFormatter())
        else:
            console_handler.setFormatter(ConsoleFormatter())
        self._logger.addHandler(console_handler)

        # File handler for production
        log_file = os.environ.get('PRIVATEAI_LOG_FILE')
        if log_file:
            file_handler = logging.FileHandler(log_file)
            file_handler.setFormatter(StructuredFormatter())
            self._logger.addHandler(file_handler)

    def _log_with_context(self, level: int, message: str, context: Optional[Dict[str, Any]] = None, **kwargs):
        """Log with optional context dictionary."""
        extra = {'context': context} if context else {}
        self._logger.log(level, message, extra=extra, **kwargs)

    def debug(self, message: str, context: Optional[Dict[str, Any]] = None, **kwargs):
        self._log_with_context(logging.DEBUG, message, context, **kwargs)

    def info(self, message: str, context: Optional[Dict[str, Any]] = None, **kwargs):
        self._log_with_context(logging.INFO, message, context, **kwargs)

    def warning(self, message: str, context: Optional[Dict[str, Any]] = None, **kwargs):
        self._log_with_context(logging.WARNING, message, context, **kwargs)

    def error(self, message: str, context: Optional[Dict[str, Any]] = None, **kwargs):
        self._log_with_context(logging.ERROR, message, context, **kwargs)

    def critical(self, message: str, context: Optional[Dict[str, Any]] = None, **kwargs):
        self._log_with_context(logging.CRITICAL, message, context, **kwargs)

    def exception(self, message: str, context: Optional[Dict[str, Any]] = None, **kwargs):
        self._log_with_context(logging.ERROR, message, context, exc_info=True, **kwargs)

    # Security-specific logging methods
    def security_event(self, event_type: str, details: Dict[str, Any], severity: str = 'INFO'):
        """Log a security-relevant event."""
        context = {
            'event_type': event_type,
            'severity': severity,
            **details
        }
        level = getattr(logging, severity.upper(), logging.INFO)
        self._log_with_context(level, f"Security Event: {event_type}", context)

    def credential_access(self, credential_name: str, operation: str, agent: str, allowed: bool):
        """Log credential access attempt."""
        self.security_event(
            'CREDENTIAL_ACCESS',
            {
                'credential': credential_name,
                'operation': operation,
                'agent': agent,
                'allowed': allowed
            },
            severity='WARNING' if not allowed else 'INFO'
        )

    def policy_violation(self, policy: str, operation: str, environment: str, agent: str):
        """Log policy violation."""
        self.security_event(
            'POLICY_VIOLATION',
            {
                'policy': policy,
                'operation': operation,
                'environment': environment,
                'agent': agent
            },
            severity='ERROR'
        )

    def pii_detected(self, pii_type: str, destination: str, action: str):
        """Log PII detection event."""
        self.security_event(
            'PII_DETECTED',
            {
                'pii_type': pii_type,
                'destination': destination,
                'action': action
            },
            severity='WARNING'
        )


def get_logger(name: str = 'privateai') -> PrivateAILogger:
    """
    Get or create a logger instance.

    Args:
        name: Logger name (module name recommended)

    Returns:
        PrivateAILogger instance
    """
    if name not in PrivateAILogger._instances:
        PrivateAILogger._instances[name] = PrivateAILogger(name)
    return PrivateAILogger._instances[name]


def log_function_call(logger_name: str = 'privateai'):
    """Decorator to log function entry/exit."""
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            logger = get_logger(logger_name)
            func_name = func.__name__
            logger.debug(f"Entering {func_name}", context={'args_count': len(args), 'kwargs_keys': list(kwargs.keys())})
            try:
                result = func(*args, **kwargs)
                logger.debug(f"Exiting {func_name} successfully")
                return result
            except Exception as e:
                logger.exception(f"Exception in {func_name}: {str(e)}")
                raise
        return wrapper
    return decorator


# Convenience exports
__all__ = ['get_logger', 'PrivateAILogger', 'log_function_call']
