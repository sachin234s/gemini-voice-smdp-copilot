"""Domain and security exception hierarchy."""

from __future__ import annotations


class RspmError(Exception):
    """Base exception for all RSPM Voice NOC errors."""


class NotFoundError(RspmError):
    """Raised when a requested template, staging ID, or certificate does not exist."""


class ValidationError(RspmError):
    """Raised when TCA ASN.1 or GSMA SGP specification validation fails."""


class PolicyViolationError(RspmError):
    """Raised when an operation violates 3-Tier HITL or separation-of-duties policy."""


class TamperDetectedError(PolicyViolationError):
    """Raised when a staged payload hash no longer matches its approved MFA token."""


class AuthenticationError(RspmError):
    """Raised when L2 MFA PIN verification fails."""
