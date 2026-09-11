"""Explicit validation substitute for non-validator workflow tests."""

from django_xrechnung.inbound_profiles import XRECHNUNG_PROFILE
from django_xrechnung.validation import ValidationOutcome


def accepted_validation(xml, **kwargs):
    """Stand in for validate_generated(); accepts its keyword-only arguments."""
    return ValidationOutcome(
        validation_state="accepted",
        report=b"accepted-report",
        profile=XRECHNUNG_PROFILE,
        evidence={"test_substitute": True},
    )
