"""
PrivateAI Alert System

Real-time alerting for security events:
- Slack notifications
- Email alerts
- Webhook integrations
- PagerDuty for critical events

Supports configurable alert routing based on severity and event type.
"""

import os
import json
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List, Callable
from dataclasses import dataclass
from enum import Enum
from abc import ABC, abstractmethod
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor

from .logger import get_logger
from .audit_system import AuditEvent, AuditEventType, Severity

logger = get_logger('privateai.alerts')


class AlertChannel(Enum):
    """Available alert channels."""
    SLACK = "slack"
    EMAIL = "email"
    WEBHOOK = "webhook"
    PAGERDUTY = "pagerduty"
    LOG = "log"


@dataclass
class AlertConfig:
    """Configuration for an alert channel."""
    channel: AlertChannel
    enabled: bool = True
    url: Optional[str] = None  # Webhook URL
    api_key: Optional[str] = None
    recipients: List[str] = None
    min_severity: Severity = Severity.WARNING
    event_types: List[AuditEventType] = None  # None = all types

    def __post_init__(self):
        if self.recipients is None:
            self.recipients = []
        if self.event_types is None:
            self.event_types = list(AuditEventType)


class AlertProvider(ABC):
    """Base class for alert providers."""

    @abstractmethod
    def send(self, event: AuditEvent, config: AlertConfig) -> bool:
        """Send an alert. Returns True if successful."""
        pass

    def format_message(self, event: AuditEvent) -> str:
        """Format event as human-readable message."""
        severity_emoji = {
            Severity.DEBUG: "🔍",
            Severity.INFO: "ℹ️",
            Severity.WARNING: "⚠️",
            Severity.ERROR: "🚨",
            Severity.CRITICAL: "🔴",
        }

        emoji = severity_emoji.get(event.severity, "📢")

        msg = f"{emoji} PrivateAI Security Alert\n\n"
        msg += f"Type: {event.event_type.value}\n"
        msg += f"Severity: {event.severity.value.upper()}\n"
        msg += f"Timestamp: {event.timestamp.isoformat()}\n"
        msg += f"Environment: {event.environment}\n"
        msg += f"Agent: {event.agent}\n"
        msg += f"Action: {event.action}\n"
        msg += f"Resource: {event.resource}\n"
        msg += f"Success: {'Yes' if event.success else 'No'}\n"

        if event.details:
            msg += f"\nDetails:\n"
            for key, value in event.details.items():
                msg += f"  • {key}: {value}\n"

        if event.request_id:
            msg += f"\nRequest ID: {event.request_id}"

        return msg


class SlackAlertProvider(AlertProvider):
    """Slack webhook alert provider."""

    def send(self, event: AuditEvent, config: AlertConfig) -> bool:
        if not config.url:
            logger.error("Slack webhook URL not configured")
            return False

        try:
            # Build Slack message payload
            severity_colors = {
                Severity.DEBUG: "#808080",
                Severity.INFO: "#2196F3",
                Severity.WARNING: "#FF9800",
                Severity.ERROR: "#F44336",
                Severity.CRITICAL: "#9C27B0",
            }

            payload = {
                "attachments": [
                    {
                        "color": severity_colors.get(event.severity, "#808080"),
                        "blocks": [
                            {
                                "type": "header",
                                "text": {
                                    "type": "plain_text",
                                    "text": f"🔒 PrivateAI Alert: {event.event_type.value}",
                                }
                            },
                            {
                                "type": "section",
                                "fields": [
                                    {"type": "mrkdwn", "text": f"*Severity:*\n{event.severity.value.upper()}"},
                                    {"type": "mrkdwn", "text": f"*Environment:*\n{event.environment}"},
                                    {"type": "mrkdwn", "text": f"*Agent:*\n{event.agent}"},
                                    {"type": "mrkdwn", "text": f"*Resource:*\n{event.resource or 'N/A'}"},
                                ]
                            },
                            {
                                "type": "section",
                                "text": {
                                    "type": "mrkdwn",
                                    "text": f"*Action:*\n{event.action}"
                                }
                            },
                        ]
                    }
                ]
            }

            # Add details if present
            if event.details:
                details_text = "\n".join([f"• {k}: {v}" for k, v in event.details.items()])
                payload["attachments"][0]["blocks"].append({
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"*Details:*\n```{details_text}```"
                    }
                })

            # Add timestamp footer
            payload["attachments"][0]["blocks"].append({
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": f"Request ID: {event.request_id} | {event.timestamp.isoformat()}"
                    }
                ]
            })

            # Send request
            data = json.dumps(payload).encode('utf-8')
            req = urllib.request.Request(
                config.url,
                data=data,
                headers={'Content-Type': 'application/json'}
            )
            urllib.request.urlopen(req, timeout=10)
            logger.info(f"Slack alert sent for {event.event_type.value}")
            return True

        except urllib.error.URLError as e:
            logger.error(f"Failed to send Slack alert: {e}")
            return False
        except Exception as e:
            logger.error(f"Slack alert error: {e}")
            return False


class EmailAlertProvider(AlertProvider):
    """Email alert provider via SMTP."""

    def __init__(
        self,
        smtp_server: str = None,
        smtp_port: int = 587,
        smtp_user: str = None,
        smtp_password: str = None,
        from_address: str = None,
        use_tls: bool = True
    ):
        self.smtp_server = smtp_server or os.environ.get('SMTP_SERVER')
        self.smtp_port = smtp_port
        self.smtp_user = smtp_user or os.environ.get('SMTP_USER')
        self.smtp_password = smtp_password or os.environ.get('SMTP_PASSWORD')
        self.from_address = from_address or os.environ.get('SMTP_FROM', 'privateai@localhost')
        self.use_tls = use_tls

    def send(self, event: AuditEvent, config: AlertConfig) -> bool:
        if not self.smtp_server or not config.recipients:
            logger.error("Email not configured or no recipients")
            return False

        try:
            # Build email
            msg = MIMEMultipart('alternative')
            msg['Subject'] = f"[PrivateAI {event.severity.value.upper()}] {event.event_type.value}"
            msg['From'] = self.from_address
            msg['To'] = ', '.join(config.recipients)

            # Plain text version
            text_content = self.format_message(event)
            msg.attach(MIMEText(text_content, 'plain'))

            # HTML version
            html_content = self._format_html(event)
            msg.attach(MIMEText(html_content, 'html'))

            # Send
            with smtplib.SMTP(self.smtp_server, self.smtp_port) as server:
                if self.use_tls:
                    server.starttls()
                if self.smtp_user and self.smtp_password:
                    server.login(self.smtp_user, self.smtp_password)
                server.sendmail(self.from_address, config.recipients, msg.as_string())

            logger.info(f"Email alert sent to {len(config.recipients)} recipients")
            return True

        except Exception as e:
            logger.error(f"Failed to send email alert: {e}")
            return False

    def _format_html(self, event: AuditEvent) -> str:
        """Format event as HTML email."""
        severity_colors = {
            Severity.DEBUG: "#808080",
            Severity.INFO: "#2196F3",
            Severity.WARNING: "#FF9800",
            Severity.ERROR: "#F44336",
            Severity.CRITICAL: "#9C27B0",
        }
        color = severity_colors.get(event.severity, "#808080")

        html = f"""
        <html>
        <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
            <div style="background: {color}; color: white; padding: 20px; border-radius: 5px 5px 0 0;">
                <h2 style="margin: 0;">🔒 PrivateAI Security Alert</h2>
                <p style="margin: 5px 0 0 0;">{event.event_type.value}</p>
            </div>
            <div style="border: 1px solid #ddd; border-top: none; padding: 20px;">
                <table style="width: 100%; border-collapse: collapse;">
                    <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Severity:</strong></td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{event.severity.value.upper()}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Environment:</strong></td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{event.environment}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Agent:</strong></td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{event.agent}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Action:</strong></td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{event.action}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Resource:</strong></td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{event.resource or 'N/A'}</td>
                    </tr>
                    <tr>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;"><strong>Success:</strong></td>
                        <td style="padding: 8px; border-bottom: 1px solid #eee;">{'✅ Yes' if event.success else '❌ No'}</td>
                    </tr>
                </table>
        """

        if event.details:
            html += """
                <h3 style="margin-top: 20px;">Details</h3>
                <pre style="background: #f5f5f5; padding: 10px; border-radius: 3px; overflow-x: auto;">
            """
            html += json.dumps(event.details, indent=2)
            html += "</pre>"

        html += f"""
                <p style="color: #666; font-size: 12px; margin-top: 20px;">
                    Request ID: {event.request_id}<br>
                    Timestamp: {event.timestamp.isoformat()}
                </p>
            </div>
        </body>
        </html>
        """
        return html


class WebhookAlertProvider(AlertProvider):
    """Generic webhook alert provider."""

    def send(self, event: AuditEvent, config: AlertConfig) -> bool:
        if not config.url:
            logger.error("Webhook URL not configured")
            return False

        try:
            payload = {
                'event': event.to_dict(),
                'timestamp': datetime.now(timezone.utc).isoformat(),
                'source': 'privateai'
            }

            data = json.dumps(payload).encode('utf-8')
            headers = {'Content-Type': 'application/json'}

            if config.api_key:
                headers['Authorization'] = f'Bearer {config.api_key}'

            req = urllib.request.Request(config.url, data=data, headers=headers)
            urllib.request.urlopen(req, timeout=10)

            logger.info(f"Webhook alert sent to {config.url}")
            return True

        except Exception as e:
            logger.error(f"Failed to send webhook alert: {e}")
            return False


class PagerDutyAlertProvider(AlertProvider):
    """PagerDuty alert provider for critical events."""

    def send(self, event: AuditEvent, config: AlertConfig) -> bool:
        if not config.api_key:
            logger.error("PagerDuty API key not configured")
            return False

        try:
            # PagerDuty Events API v2
            payload = {
                "routing_key": config.api_key,
                "event_action": "trigger",
                "dedup_key": event.request_id,
                "payload": {
                    "summary": f"PrivateAI: {event.event_type.value} - {event.action}",
                    "severity": self._map_severity(event.severity),
                    "source": event.agent,
                    "component": "privateai",
                    "group": event.environment,
                    "class": event.event_type.value,
                    "custom_details": event.details
                }
            }

            data = json.dumps(payload).encode('utf-8')
            req = urllib.request.Request(
                "https://events.pagerduty.com/v2/enqueue",
                data=data,
                headers={'Content-Type': 'application/json'}
            )
            urllib.request.urlopen(req, timeout=10)

            logger.info(f"PagerDuty alert triggered for {event.event_type.value}")
            return True

        except Exception as e:
            logger.error(f"Failed to send PagerDuty alert: {e}")
            return False

    def _map_severity(self, severity: Severity) -> str:
        """Map PrivateAI severity to PagerDuty severity."""
        mapping = {
            Severity.DEBUG: "info",
            Severity.INFO: "info",
            Severity.WARNING: "warning",
            Severity.ERROR: "error",
            Severity.CRITICAL: "critical",
        }
        return mapping.get(severity, "info")


class AlertManager:
    """
    Central alert manager.

    Routes alerts to appropriate channels based on configuration.
    Supports async alert sending to avoid blocking.
    """

    def __init__(self):
        self._configs: Dict[AlertChannel, AlertConfig] = {}
        self._providers: Dict[AlertChannel, AlertProvider] = {
            AlertChannel.SLACK: SlackAlertProvider(),
            AlertChannel.EMAIL: EmailAlertProvider(),
            AlertChannel.WEBHOOK: WebhookAlertProvider(),
            AlertChannel.PAGERDUTY: PagerDutyAlertProvider(),
        }
        self._executor = ThreadPoolExecutor(max_workers=4)

        # Load configuration from environment
        self._load_env_config()

    def _load_env_config(self):
        """Load alert configuration from environment variables."""
        # Slack
        slack_url = os.environ.get('PRIVATEAI_SLACK_WEBHOOK')
        if slack_url:
            self.configure(AlertChannel.SLACK, AlertConfig(
                channel=AlertChannel.SLACK,
                enabled=True,
                url=slack_url
            ))

        # PagerDuty
        pd_key = os.environ.get('PRIVATEAI_PAGERDUTY_KEY')
        if pd_key:
            self.configure(AlertChannel.PAGERDUTY, AlertConfig(
                channel=AlertChannel.PAGERDUTY,
                enabled=True,
                api_key=pd_key,
                min_severity=Severity.ERROR
            ))

        # Generic webhook
        webhook_url = os.environ.get('PRIVATEAI_ALERT_WEBHOOK')
        if webhook_url:
            self.configure(AlertChannel.WEBHOOK, AlertConfig(
                channel=AlertChannel.WEBHOOK,
                enabled=True,
                url=webhook_url,
                api_key=os.environ.get('PRIVATEAI_ALERT_WEBHOOK_KEY')
            ))

    def configure(self, channel: AlertChannel, config: AlertConfig):
        """Configure an alert channel."""
        self._configs[channel] = config
        logger.info(f"Alert channel configured: {channel.value}")

    def set_provider(self, channel: AlertChannel, provider: AlertProvider):
        """Set a custom provider for a channel."""
        self._providers[channel] = provider

    def send_alert(self, event: AuditEvent, async_send: bool = True):
        """
        Send alert to all configured channels.

        Args:
            event: The audit event to alert on
            async_send: Whether to send asynchronously (default True)
        """
        for channel, config in self._configs.items():
            if not config.enabled:
                continue

            # Check severity threshold
            severity_order = [Severity.DEBUG, Severity.INFO, Severity.WARNING, Severity.ERROR, Severity.CRITICAL]
            if severity_order.index(event.severity) < severity_order.index(config.min_severity):
                continue

            # Check event type filter
            if config.event_types and event.event_type not in config.event_types:
                continue

            provider = self._providers.get(channel)
            if not provider:
                continue

            if async_send:
                self._executor.submit(self._send_with_retry, provider, event, config)
            else:
                self._send_with_retry(provider, event, config)

    def _send_with_retry(
        self,
        provider: AlertProvider,
        event: AuditEvent,
        config: AlertConfig,
        max_retries: int = 3
    ):
        """Send alert with retry logic."""
        for attempt in range(max_retries):
            try:
                if provider.send(event, config):
                    return
            except Exception as e:
                logger.warning(f"Alert attempt {attempt + 1} failed: {e}")

        logger.error(f"Failed to send alert after {max_retries} attempts")

    def test_channel(self, channel: AlertChannel) -> bool:
        """Test an alert channel with a test event."""
        config = self._configs.get(channel)
        if not config:
            logger.error(f"Channel {channel.value} not configured")
            return False

        test_event = AuditEvent(
            event_type=AuditEventType.ALERT_SENT,
            severity=Severity.INFO,
            timestamp=datetime.now(timezone.utc),
            agent="privateai-test",
            environment="test",
            action="Test alert",
            resource="test",
            success=True,
            details={'message': 'This is a test alert from PrivateAI'}
        )

        provider = self._providers.get(channel)
        return provider.send(test_event, config) if provider else False

    def shutdown(self):
        """Shutdown the executor."""
        self._executor.shutdown(wait=True)


# Global alert manager instance
_alert_manager: Optional[AlertManager] = None


def get_alert_manager() -> AlertManager:
    """Get the global alert manager instance."""
    global _alert_manager
    if _alert_manager is None:
        _alert_manager = AlertManager()
    return _alert_manager


def send_alert(event: AuditEvent, async_send: bool = True):
    """Convenience function to send an alert."""
    get_alert_manager().send_alert(event, async_send)


def configure_slack(webhook_url: str, min_severity: Severity = Severity.WARNING):
    """Convenience function to configure Slack alerts."""
    get_alert_manager().configure(
        AlertChannel.SLACK,
        AlertConfig(
            channel=AlertChannel.SLACK,
            enabled=True,
            url=webhook_url,
            min_severity=min_severity
        )
    )


def configure_pagerduty(api_key: str, min_severity: Severity = Severity.ERROR):
    """Convenience function to configure PagerDuty alerts."""
    get_alert_manager().configure(
        AlertChannel.PAGERDUTY,
        AlertConfig(
            channel=AlertChannel.PAGERDUTY,
            enabled=True,
            api_key=api_key,
            min_severity=min_severity
        )
    )
