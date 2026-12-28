"""Observability adapters (Langfuse). Only infrastructure code imports the SDK."""

from nexus.infrastructure.observability.langfuse_tracer import build_tracer

__all__ = ["build_tracer"]
