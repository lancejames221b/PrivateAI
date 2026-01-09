"""
PrivateAI SDK

Python SDK for building AI agents that respect privacy policies.

Usage:
    from privateai.sdk import AgentContext, PolicyEnforced

    # Context manager approach
    with AgentContext(environment="production") as ctx:
        # Credentials automatically protected
        db_conn = ctx.get_credential("prod-db")
        result = ctx.execute_query("SELECT * FROM users")

    # Decorator approach
    @PolicyEnforced(environment="production")
    def my_agent_function():
        # All operations automatically policy-checked
        pass
"""

from .context import AgentContext, PolicyEnforced

__all__ = ['AgentContext', 'PolicyEnforced']
