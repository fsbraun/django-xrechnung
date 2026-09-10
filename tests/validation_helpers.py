"""Explicit validation substitute for non-validator workflow tests."""

from django_xrechnung.inbound_processing import ReceiptResult
from django_xrechnung.inbound_profiles import XRECHNUNG_PROFILE


def accepted_validation(xml, **kwargs):
    return ReceiptResult(
        validation_state="accepted",
        report=b"accepted-report",
        profile=XRECHNUNG_PROFILE,
        evidence={"test_substitute": True},
    )
