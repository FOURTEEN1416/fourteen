from __future__ import annotations

from orchestrator.optimized_orchestrator import OptimizedOrchestrator
from orchestrator.session_locks import SessionLockManager
from orchestrator.voice_detector import detect_voice_request

Orchestrator = OptimizedOrchestrator
__all__ = [
    "OptimizedOrchestrator",
    "Orchestrator",
    "detect_voice_request",
    "SessionLockManager",
]
