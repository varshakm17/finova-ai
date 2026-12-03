"""Anti-Hallucination & Claim-Level Answer Verification Module for Finova AI."""

from backend.verification.claim_extractor import ClaimExtractor
from backend.verification.contradiction_detector import ContradictionDetector
from backend.verification.evidence_verifier import EvidenceVerifier
from backend.verification.numeric_verifier import NumericVerifier
from backend.verification.period_verifier import PeriodVerifier, normalize_period
from backend.verification.verification_models import (
    ClaimExtractionResult,
    ClaimType,
    ClaimVerificationResult,
    ContradictionDetail,
    ExtractedClaim,
    NumericClaimValue,
    NumericVerificationDetail,
    OverallVerificationStatus,
    PeriodVerificationDetail,
    VerificationOutcome,
    VerificationRun,
)
from backend.verification.verification_service import (
    VerificationService,
    reconcile_claim_set_status,
    reconcile_company_verification_status,
)

__all__ = [
    "ClaimExtractionResult",
    "ClaimExtractor",
    "ClaimType",
    "ClaimVerificationResult",
    "ContradictionDetail",
    "ContradictionDetector",
    "EvidenceVerifier",
    "ExtractedClaim",
    "NumericClaimValue",
    "NumericVerificationDetail",
    "NumericVerifier",
    "OverallVerificationStatus",
    "PeriodVerificationDetail",
    "PeriodVerifier",
    "normalize_period",
    "reconcile_claim_set_status",
    "reconcile_company_verification_status",
    "VerificationOutcome",
    "VerificationRun",
    "VerificationService",
]
