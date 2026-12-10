"""Vendor-neutral vocabulary used by Luma domain contracts."""

from enum import StrEnum


class TenantStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    DISABLED = "disabled"


class Environment(StrEnum):
    PRODUCTION = "production"
    STAGING = "staging"
    DEVELOPMENT = "development"
    TEST = "test"


class Criticality(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class EventSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    HIGH = "high"
    CRITICAL = "critical"


class EventState(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class InvestigationState(StrEnum):
    RECEIVED = "received"
    ENRICHING = "enriching"
    INVESTIGATING = "investigating"
    REVIEWING = "reviewing"
    COMPLETED = "completed"
    INCONCLUSIVE = "inconclusive"
    ESCALATED = "escalated"
    CANCELLED = "cancelled"
    FAILED = "failed"


class EvidenceQuality(StrEnum):
    UNKNOWN = "unknown"
    PARTIAL = "partial"
    VALID = "valid"


class RedactionLevel(StrEnum):
    NONE = "none"
    MASKED = "masked"
    DROPPED = "dropped"


class Sensitivity(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    RESTRICTED = "restricted"


class HypothesisStatus(StrEnum):
    UNTESTED = "untested"
    SUPPORTED = "supported"
    REFUTED = "refuted"
    INCONCLUSIVE = "inconclusive"


class ConfidenceLevel(StrEnum):
    POSSIBLE = "possible"
    PROBABLE = "probable"
    CONFIRMED = "confirmed"
    INCONCLUSIVE = "inconclusive"



class IngestionSource(StrEnum):
    """Event sources whose webhook contract Luma accepts."""

    ZABBIX = "zabbix"
    ALERTMANAGER = "alertmanager"


class IntegrationStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
