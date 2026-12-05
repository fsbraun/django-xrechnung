"""Unit codes and electronic address schemes, from the rules down to the PDF."""

import os
import re
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.utils import translation
from pypdf import PdfReader

from django_xrechnung.codelists import (
    COMMON_UNITS,
    EAS_CODES,
    ENDPOINT_SCHEMES,
    UNIT_CODES,
    gln_valid,
    leitweg_id_valid,
    unit_label,
)
from django_xrechnung.defaults import get_seller_defaults
from django_xrechnung.models import SellerProfile, XRechnungLineItem
from django_xrechnung.services import finalize_invoice, validate_invoice


def lines_of(invoice):
    return list(invoice.line_items.all())


# Units


@pytest.mark.parametrize("code", ["MON", "ANN", "LS", "H87", "XPK", "MTK", "KWH", "E48"])
def test_any_recommendation_20_or_21_unit_is_accepted(invoice, code):
    line = invoice.line_items.get(position=1)
    line.unit_code = code
    line.save()
    validate_invoice(invoice, lines_of(invoice))


@pytest.mark.parametrize("code", ["QQQ", "hur", "", "ABC"])
def test_unknown_unit_codes_are_refused_when_saved(invoice, code):
    line = invoice.line_items.get(position=1)
    line.unit_code = code
    with pytest.raises(ValidationError) as error:
        line.save()
    assert "unit_code" in error.value.message_dict


def test_common_units_are_all_valid_codes():
    assert {code for code, _name, _short in COMMON_UNITS} <= UNIT_CODES


def test_unit_labels_follow_the_document_language():
    with translation.override("de"):
        assert str(unit_label("HUR")) == "Std."
        assert str(unit_label("MON")) == "Mon."
    with translation.override("en"):
        assert str(unit_label("HUR")) == "h"
    # Units without a short name print as their code, as every unit used to.
    assert unit_label("E48") == "E48"
    assert unit_label("KGM") == "kg"


# Electronic addresses

VALID_ADDRESSES = [
    ("EM", "eingang@example.org"),
    ("0204", "991-33333TEST-33"),
    ("0204", "04011000-12345-03"),
    ("9930", "DE987654321"),
    ("0088", "4000001000005"),
]


@pytest.mark.parametrize("scheme,value", VALID_ADDRESSES)
def test_supported_schemes_are_accepted_for_both_parties(invoice, scheme, value):
    for party in ("supplier", "buyer"):
        setattr(invoice, f"{party}_endpoint_scheme", scheme)
        setattr(invoice, f"{party}_endpoint", value)
    validate_invoice(invoice, lines_of(invoice))


@pytest.mark.parametrize(
    "scheme,value",
    [
        ("EM", "not-an-email"),
        ("0204", "eingang@example.org"),
        ("0204", "991-33333TEST-34"),  # wrong check digits
        ("0204", "991-33333test-33"),  # lowercase
        ("9930", "DE12345"),
        ("9930", "FR12345678901"),
        ("0088", "4000001000006"),  # wrong check digit
        ("0088", "400000100000"),
    ],
)
def test_addresses_that_do_not_fit_their_scheme_are_refused(invoice, scheme, value):
    invoice.buyer_endpoint_scheme = scheme
    invoice.buyer_endpoint = value
    with pytest.raises(ValidationError) as error:
        invoice.full_clean()
    assert list(error.value.message_dict) == ["buyer_endpoint"]


def test_unsupported_scheme_is_refused(invoice):
    invoice.buyer_endpoint_scheme = "0001"
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, lines_of(invoice))
    assert "buyer_endpoint_scheme" in error.value.message_dict


def test_a_draft_may_leave_the_address_empty_until_issued(invoice):
    invoice.buyer_endpoint_scheme = "0204"
    invoice.buyer_endpoint = ""
    invoice.full_clean()
    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, lines_of(invoice))
    assert "buyer_endpoint" in error.value.message_dict


def test_seller_profile_checks_its_address(db):
    profile = SellerProfile(
        name="Amt",
        supplier_endpoint_scheme="0204",
        supplier_endpoint="991-33333TEST-34",
    )
    with pytest.raises(ValidationError) as error:
        profile.full_clean()
    assert "supplier_endpoint" in error.value.message_dict


def test_seller_defaults_check_the_address_against_its_scheme(settings):
    settings.DJANGO_XRECHNUNG = {
        "SELLER_DEFAULTS": {
            "supplier_endpoint_scheme": "9930",
            "supplier_endpoint": "rechnung@example.org",
        }
    }
    with pytest.raises(ImproperlyConfigured, match="supplier_endpoint"):
        get_seller_defaults()
    settings.DJANGO_XRECHNUNG = {
        "SELLER_DEFAULTS": {
            "supplier_endpoint_scheme": "9930",
            "supplier_endpoint": "DE123456789",
        }
    }
    assert get_seller_defaults()["supplier_endpoint"] == "DE123456789"


def test_check_digit_helpers():
    assert leitweg_id_valid("992-90009-96")
    assert not leitweg_id_valid("992-90009-97")
    assert gln_valid("4000001000005")
    assert not gln_valid("40000010000O5")


def test_supported_schemes_are_all_valid_codes():
    assert {code for code, _label in ENDPOINT_SCHEMES} <= EAS_CODES


# Against the pinned rules


def rule_codes(rule):
    """The code list one BR-CL rule checks, read from the installed stylesheets."""
    home = Path(os.environ["KOSIT_HOME"])
    found = []
    for stylesheet in sorted(home.glob("resources/*/*/xsl/EN16931-*-validation.xsl")):
        text = stylesheet.read_text(encoding="utf-8")
        end = text.index(f"[{rule}]")
        test = text[text.rindex('test="', 0, end) : end]
        found.append(frozenset(re.search(r"contains\('\s([^']*)\s'", test)[1].split()))
    assert len(found) == 2, "expected the UBL and the CII rules"
    return found


@pytest.mark.kosit
def test_code_lists_match_the_pinned_rules():
    assert rule_codes("BR-CL-23") == [UNIT_CODES, UNIT_CODES]
    assert rule_codes("BR-CL-25") == [EAS_CODES, EAS_CODES]


@pytest.mark.kosit
@pytest.mark.parametrize("syntax", ["ubl", "cii"])
@pytest.mark.parametrize("scheme,value", VALID_ADDRESSES[1:])
def test_kosit_accepts_each_scheme_and_new_units(invoice, syntax, scheme, value):
    if syntax == "cii":
        pytest.importorskip("drafthorse")
    invoice.xml_syntax = syntax
    invoice.buyer_endpoint_scheme = scheme
    invoice.buyer_endpoint = value
    invoice.save()
    XRechnungLineItem.objects.create(
        invoice=invoice,
        position=2,
        description="Wartungsvertrag",
        quantity=Decimal("12"),
        unit_code="MON",
        unit_price=Decimal("10"),
    )
    XRechnungLineItem.objects.create(
        invoice=invoice,
        position=3,
        description="Einrichtung",
        unit_code="LS",
        unit_price=Decimal("250"),
    )
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert f'schemeID="{scheme}"' in finished.xml_content
    assert 'unitCode="MON"' in finished.xml_content
    pdf = PdfReader(BytesIO(bytes(finished.pdf_content)))
    text = " ".join(" ".join(page.extract_text() for page in pdf.pages).split())
    assert f"{value} (" in text
    assert "Mon." in text
    assert "pauschal" in text
