from enum import StrEnum


class FileStatus(StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"


class ProcessingStage(StrEnum):
    EXTRACTION = "extraction"
    ANALYSIS = "analysis"


class AgentStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = FileStatus.PROCESSING
    PROCESSED = FileStatus.PROCESSED
    FAILED = FileStatus.FAILED


class DeadlineStatus(StrEnum):
    CONFIRMED = "confirmed"
    DETECTED = "detected"
    NEEDS_CONFIRMATION = "needs_confirmation"
    UNDEFINED = "undefined"
