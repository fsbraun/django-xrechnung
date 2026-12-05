"""Peppol BIS Billing 3.0: the profile, its output, its route and its rules.

The tests marked ``kosit`` need an installation that holds the Peppol rules, which
every installation made by ``python -m django_xrechnung.kosit`` since they were
pinned does. With ``--require-kosit`` an older one fails instead of skipping.
"""

import json
import os
import re
from datetime import date
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError
from lxml import etree

from django_xrechnung.artifacts import read_artifact
from django_xrechnung.inbound_profiles import (
    PEPPOL_CONFIG,
    build_repository,
    has_peppol,
    route,
    scenario_repository,
)
from django_xrechnung.kosit import PEPPOL_VERSION, VALIDATOR_LABEL, digest
from django_xrechnung.kosit_runner import ValidatorUnavailable
from django_xrechnung.models import XRechnungLineAllowanceCharge
from django_xrechnung.profiles import (
    PEPPOL_BIS,
    PEPPOL_ID,
    PEPPOL_SCHEMES,
    XRECHNUNG_ID,
)
from django_xrechnung.services import create_adjustment, finalize_invoice
from django_xrechnung.ubl import NS, render_ubl
from django_xrechnung.validation import validate_generated
from tests.validation_helpers import fake_kosit_home, require_validator_jar

UBL = {key: value for key, value in NS.items() if key}


def lines_of(invoice):
    return list(invoice.line_items.all())


def messages(invoice):
    from django_xrechnung.rules import validate_invoice

    with pytest.raises(ValidationError) as error:
        validate_invoice(invoice, lines_of(invoice))
    return error.value.message_dict


def passes(invoice):
    from django_xrechnung.rules import validate_invoice

    return validate_invoice(invoice, lines_of(invoice))


def peppol(invoice, **values):
    """A German seller in Peppol under its VAT ID, a German authority by Leitweg-ID."""
    invoice.output_format = "peppol_ubl"
    invoice.supplier_endpoint_scheme = "9930"
    invoice.supplier_endpoint = "DE123456789"
    invoice.buyer_endpoint_scheme = "0204"
    invoice.buyer_endpoint = "991-33333TEST-33"
    for name, value in values.items():
        setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    return invoice


def dutch_buyer(invoice, **values):
    """A Dutch company, reached by its KvK number, that gave a purchase order."""
    return peppol(
        invoice,
        **{
            "buyer_name": "Voorbeeld B.V.",
            "buyer_street": "Damrak 1",
            "buyer_postcode": "1012 LG",
            "buyer_city": "Amsterdam",
            "buyer_country": "NL",
            "buyer_vat_id": "NL123456789B01",
            "buyer_endpoint_scheme": "0106",
            "buyer_endpoint": "12345678",
            "buyer_reference": "",
            "order_reference": "PO-4711",
            **values,
        },
    )


def american_buyer(invoice, **values):
    """A US company in Peppol under its D-U-N-S number."""
    return peppol(
        invoice,
        buyer_name="Example Inc.",
        buyer_street="1 Main Street",
        buyer_postcode="10001",
        buyer_city="New York",
        buyer_country="US",
        buyer_vat_id="",
        buyer_endpoint_scheme="0060",
        buyer_endpoint="123456789",
        **values,
    )


def categorize(invoice, category, rate="0"):
    line = invoice.line_items.get()
    line.tax_category = category
    line.tax_rate = Decimal(rate)
    line.save()
    invoice.refresh_from_db()
    return invoice


def ubl_of(invoice):
    lines = lines_of(invoice)
    return etree.fromstring(render_ubl(invoice, lines, passes(invoice)))


# --- the profile ------------------------------------------------------------------


def test_peppol_is_an_output_format(invoice):
    peppol(invoice)
    assert (invoice.xml_syntax, invoice.xml_profile) == ("ubl", "peppol_bis_3")
    assert ubl_of(invoice).findtext("cbc:CustomizationID", namespaces=UBL) == PEPPOL_ID


def test_peppol_is_not_offered_in_cii(invoice):
    peppol(invoice)
    invoice.xml_syntax = "cii"
    with pytest.raises(ValidationError) as error:
        invoice.full_clean()
    assert "xml_profile" in error.value.message_dict


def test_email_addresses_do_not_reach_anyone_in_peppol(invoice):
    peppol(invoice, supplier_endpoint_scheme="EM", supplier_endpoint="a@example.org")
    errors = messages(invoice)
    assert "0204 (Leitweg-ID)" in errors["supplier_endpoint_scheme"][0]
    assert "buyer_endpoint_scheme" not in errors


def test_both_addresses_are_required(invoice):
    peppol(invoice, buyer_endpoint="")
    assert messages(invoice)["buyer_endpoint"] == ["Required to finalize a Peppol invoice."]


def test_a_purchase_order_can_stand_in_for_the_buyer_reference(invoice):
    dutch_buyer(invoice, order_reference="")
    assert "purchase order" in messages(invoice)["buyer_reference"][0]
    dutch_buyer(invoice)
    passes(invoice)


def test_the_german_rules_apply_between_german_parties_only(invoice):
    peppol(invoice, supplier_contact_phone="")
    assert "German rules" in messages(invoice)["supplier_contact_phone"][0]
    dutch_buyer(invoice, supplier_contact_phone="")
    passes(invoice)


def test_a_corrected_invoice_is_for_german_parties_only(invoice):
    # Asked of the profile directly: a 384 draft without its preceding invoice
    # stops at the core rules first.
    dutch_buyer(invoice, invoice_type="384")
    errors = PEPPOL_BIS.errors(invoice, lines_of(invoice), [])
    assert "credit note" in str(errors["invoice_type"])
    peppol(invoice, invoice_type="384", buyer_country="DE")
    assert "invoice_type" not in PEPPOL_BIS.errors(invoice, lines_of(invoice), [])


def test_a_base_amount_needs_a_percentage(invoice):
    dutch_buyer(invoice)
    XRechnungLineAllowanceCharge.objects.create(
        line=invoice.line_items.get(),
        amount=Decimal("10.00"),
        base_amount=Decimal("100.00"),
        reason="Rabatt",
    )
    invoice.refresh_from_db()
    assert "percentage" in messages(invoice)["line_1_allowance_1"][0]


def test_lines_not_subject_to_vat_may_go_abroad_but_not_within_germany(invoice):
    american_buyer(invoice, supplier_identifier="HRB 12345")
    categorize(invoice, "O")
    passes(invoice)
    peppol(invoice, buyer_country="DE", buyer_postcode="28195", buyer_city="Bremen")
    assert "DE-R-014" in messages(invoice)["line_items"][0]


# --- the output -------------------------------------------------------------------


def test_no_element_is_empty(invoice):
    """PEPPOL-EN16931-R008, with every optional value this app may leave blank."""
    dutch_buyer(invoice, supplier_contact_phone="", sales_order_reference="S-1")
    root = ubl_of(invoice)
    empty = [
        etree.QName(node).localname
        for node in root.iter()
        if isinstance(node.tag, str) and len(node) == 0 and not (node.text or "").strip()
    ]
    assert empty == []
    assert not root.xpath("//cbc:BuyerReference", namespaces=UBL)
    contact = root.find("cac:AccountingSupplierParty/cac:Party/cac:Contact", UBL)
    assert [etree.QName(node).localname for node in contact] == [
        "Name",
        "ElectronicMail",
    ]


def test_a_sales_order_alone_names_no_purchase_order(invoice):
    dutch_buyer(invoice, sales_order_reference="S-1")
    invoice.order_reference = ""
    invoice.buyer_reference = "Einkauf"
    invoice.save()
    order = ubl_of(invoice).find("cac:OrderReference", UBL)
    assert order.findtext("cbc:ID", namespaces=UBL) == "NA"
    assert order.findtext("cbc:SalesOrderID", namespaces=UBL) == "S-1"


def test_xrechnung_output_keeps_its_single_space(invoice):
    invoice.sales_order_reference = "S-1"
    invoice.save()
    order = ubl_of(invoice).find("cac:OrderReference", UBL)
    assert order.findtext("cbc:ID", namespaces=UBL) == " "


# --- the route ----------------------------------------------------------------------


def test_peppol_ubl_is_routed_to_the_peppol_rules():
    assert route("ubl_invoice", PEPPOL_ID) == "peppol"
    assert route("ubl_credit_note", PEPPOL_ID) == "peppol"
    # Peppol BIS Billing is UBL only, and an extension has rules of its own.
    assert route("cii", PEPPOL_ID) is None
    assert route("ubl_invoice", PEPPOL_ID + "#conformant#urn:x") is None
    assert route("ubl_invoice", XRECHNUNG_ID) == "xrechnung"


def add_peppol(home):
    """Give a synthetic installation the Peppol configuration KoSIT ships."""
    directory = home / "peppol"
    (directory / "resources").mkdir(parents=True)
    (directory / "scenarios.xml").write_text(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<scenarios xmlns="http://www.xoev.de/de/validator/framework/1/scenarios"
           frameworkVersion="1.0.0">
  <name>Peppol</name>
  <scenario>
    <name>Peppol Billing BIS 3 - UBL Invoice</name>
    <namespace prefix="invoice">urn:oasis:names:specification:ubl:schema:xsd:Invoice-2</namespace>
    <match>/invoice:Invoice[starts-with(cbc:CustomizationID,'{PEPPOL_ID}')]</match>
    <validateWithXmlSchema><resource><name>x</name><location>resources/a.xsd</location></resource></validateWithXmlSchema>
    <validateWithSchematron><resource><name>x</name><location>resources/a.xslt</location></resource></validateWithSchematron>
    <createReport><resource><name>r</name><location>resources/xrechnung-report.xsl</location></resource></createReport>
  </scenario>
  <noScenarioReport>
    <resource><name>Default</name><location>resources/default-report.xsl</location></resource>
  </noScenarioReport>
</scenarios>
""",
        encoding="utf-8",
    )
    for name in ("a.xsd", "a.xslt", "xrechnung-report.xsl", "default-report.xsl"):
        (directory / "resources" / name).write_bytes(b"<x/>")
    files = {
        str(path.relative_to(home)): digest(path)
        for path in sorted(home.rglob("*"))
        if path.is_file() and path.name != "manifest.json"
    }
    (home / "manifest.json").write_text(
        json.dumps({"version": VALIDATOR_LABEL, "peppol": PEPPOL_VERSION, "files": files}),
        encoding="utf-8",
    )
    return home


def test_an_installation_from_before_peppol_says_what_to_do(tmp_path):
    home = fake_kosit_home(tmp_path / "kosit")
    assert not has_peppol(home)
    with pytest.raises(ValidatorUnavailable, match="predates them"):
        scenario_repository(home, "peppol")
    # Everything else still works.
    assert scenario_repository(home, "xrechnung").config.is_file()


def test_the_peppol_scenarios_find_their_resources(tmp_path):
    home = add_peppol(fake_kosit_home(tmp_path / "kosit"))
    assert has_peppol(home)
    destination = tmp_path / "repository"
    configs = build_repository(home, destination, rules=None)
    assert {"xrechnung", "peppol", "all"} <= set(configs)
    ns = {"s": "http://www.xoev.de/de/validator/framework/1/scenarios"}
    config = etree.parse(str(destination / PEPPOL_CONFIG))
    locations = config.xpath("//s:location/text()", namespaces=ns)
    assert locations and all(
        (destination / location).is_file() for location in locations
    )
    # A long-lived validator serves XRechnung and Peppol from one configuration.
    merged = etree.parse(str(destination / "scenarios-all.xml"))
    names = merged.xpath("//s:scenario/s:name/text()", namespaces=ns)
    assert "Peppol Billing BIS 3 - UBL Invoice" in names
    assert any("XRechnung" in name for name in names)


def test_the_evidence_names_the_peppol_rules(tmp_path):
    home = add_peppol(fake_kosit_home(tmp_path / "kosit"))
    evidence = scenario_repository(home, "peppol").evidence
    assert evidence["profile_rules"] == f"Peppol BIS Billing {PEPPOL_VERSION}"


# --- the official rules -------------------------------------------------------------


@pytest.fixture
def peppol_rules(request):
    from django_xrechnung.kosit_runner import validator_home

    home = validator_home(configured=os.environ["KOSIT_HOME"])
    if not has_peppol(home):
        message = "KOSIT_HOME predates the Peppol rules; reinstall it"
        if request.config.getoption("--require-kosit"):
            pytest.fail(message)
        pytest.skip(message)
    return home


@pytest.mark.kosit
def test_offered_schemes_are_peppols_own(peppol_rules):
    stylesheet = next(peppol_rules.glob("peppol/resources/peppol/*/*/PEPPOL-EN16931-UBL.xslt"))
    listed = re.search(
        r'name="eaid" select="tokenize\(\'([^\']*)\'', stylesheet.read_text("utf-8")
    )[1]
    assert PEPPOL_SCHEMES == set(listed.split())


SCENARIOS = {
    "within Germany": peppol,
    "to the Netherlands": dutch_buyer,
    "to the United States, in dollars": lambda invoice: american_buyer(
        invoice, currency="USD", tax_currency="EUR", tax_exchange_rate=Decimal("0.9123")
    ),
}


@pytest.mark.kosit
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_peppol_invoices_pass_the_official_rules(invoice, peppol_rules, scenario):
    SCENARIOS[scenario](invoice)
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert PEPPOL_ID in finished.xml_content
    # The report names the scenario that judged the invoice, whether a validator
    # process or a daemon ran it. Only a process run records which rules this app
    # selected: a daemon's own configuration cannot be inspected from here.
    report = read_artifact(finished.validation_report).decode()
    assert "Peppol Billing BIS 3 - UBL Invoice" in report
    validation = finished.evidence["validation"]
    if validation["transport"] == "cli":
        assert validation["profile_rules"] == f"Peppol BIS Billing {PEPPOL_VERSION}"


@pytest.mark.kosit
def test_outside_scope_passes_the_official_rules(invoice, peppol_rules):
    american_buyer(invoice, supplier_identifier="HRB 12345")
    categorize(invoice, "O")
    assert finalize_invoice(invoice).status == "finalized"


@pytest.mark.kosit
def test_a_peppol_credit_note_passes_the_official_rules(invoice, peppol_rules):
    source = finalize_invoice(dutch_buyer(invoice))
    draft = create_adjustment(
        source,
        invoice_number="CN-001",
        invoice_date=date(2026, 9, 10),
        invoice_type="381",
        adjustment_reason="Returned goods",
    )
    draft.payment_account = "NL91ABNA0417164300"
    draft.payment_account_name = "Voorbeeld B.V."
    draft.due_date = date(2026, 10, 10)
    draft.save()
    finished = finalize_invoice(draft)
    assert finished.xml_content.lstrip().startswith("<?xml")
    assert "<CreditNote" in finished.xml_content


def norwegian_buyer(invoice):
    """A Norwegian buyer whose organisation number fails its MOD11 check digit.

    The app checks the length only; the Peppol rules check the digit
    (PEPPOL-COMMON-R041), and they have the last word.
    """
    return peppol(
        invoice,
        buyer_name="Eksempel AS",
        buyer_street="Karl Johans gate 1",
        buyer_postcode="0154",
        buyer_city="Oslo",
        buyer_country="NO",
        buyer_vat_id="",
        buyer_endpoint_scheme="0192",
        buyer_endpoint="123456789",
    )


@pytest.mark.kosit
@pytest.mark.parametrize("backend", ["kosit", "python"])
def test_both_backends_judge_peppol_alike(invoice, peppol_rules, backend):
    from importlib.util import find_spec

    if backend == "kosit":
        require_validator_jar(peppol_rules)
    elif find_spec("saxonche") is None:
        pytest.skip("SaxonC-HE is not installed")
    settings = {
        "KOSIT_HOME": str(peppol_rules),
        "JAVA_BIN": os.environ.get("JAVA_BIN", "java"),
        "VALIDATOR_BACKEND": backend,
        "VALIDATOR_TIMEOUT": int(os.environ.get("XRECHNUNG_TEST_VALIDATOR_TIMEOUT", "60")),
    }
    for build, expected in [(dutch_buyer, "accepted"), (norwegian_buyer, "rejected")]:
        build(invoice)
        lines = lines_of(invoice)
        xml = render_ubl(invoice, lines, passes(invoice))
        outcome = validate_generated(xml, syntax="ubl", profile=PEPPOL_ID, settings=settings)
        assert outcome.validation_state == expected, outcome.findings
        assert outcome.evidence["backend"] == backend
    assert b"PEPPOL-COMMON-R041" in outcome.report


@pytest.mark.kosit
def test_a_received_peppol_invoice_is_validated_by_the_peppol_rules(
    invoice, peppol_rules
):
    from django_xrechnung.validation import validate_document

    finished = finalize_invoice(dutch_buyer(invoice))
    result = validate_document(finished.xml_content.encode())
    assert result.validation_state == "accepted", result.findings
    assert result.profile == PEPPOL_ID



# --- sending ------------------------------------------------------------------------


class RecordingTransport:
    """A provider that takes everything and remembers it."""

    sent = []

    def send(self, envelope):
        self.sent.append(envelope)
        return f"tx-{len(self.sent)}"

    def status(self, transmission_id):
        return "delivered"


class SendOnly:
    """Not a transport: a worker could never ask what became of a document."""

    def send(self, envelope):
        return "tx"


def issue(invoice, monkeypatch):
    from tests.validation_helpers import accepted_validation

    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )
    monkeypatch.setattr("django_xrechnung.pdf.render_pdf", lambda *args: b"pdf")
    return finalize_invoice(invoice)


def test_an_issued_invoice_is_addressed_by_its_endpoints(invoice, monkeypatch):
    from django_xrechnung.peppol import DOCUMENT_TYPES, PROCESS, envelope

    issued = issue(dutch_buyer(invoice), monkeypatch)
    letter = envelope(issued)
    assert letter.sender == "9930:DE123456789"
    assert letter.receiver == "0106:12345678"
    assert letter.receiver_id == "iso6523-actorid-upis::0106:12345678"
    assert letter.document_type == DOCUMENT_TYPES["Invoice"]
    assert letter.document_type.endswith(f"##{PEPPOL_ID}::2.1")
    assert letter.process == PROCESS
    assert letter.document == issued.xml_content.encode("utf-8")
    assert letter.sha256 == issued.evidence["xml_sha256"]
    # The process identifier is the one the document itself declares.
    root = etree.fromstring(letter.document)
    assert root.findtext("cbc:ProfileID", namespaces=UBL) == PROCESS


def test_only_issued_peppol_invoices_have_an_envelope(invoice, monkeypatch):
    from django_xrechnung.peppol import envelope

    with pytest.raises(ValueError, match="issued"):
        envelope(dutch_buyer(invoice))
    other = issue(invoice.__class__.objects.get(pk=invoice.pk), monkeypatch)
    other.xml_profile = "xrechnung_3"
    with pytest.raises(ValueError, match="Peppol"):
        envelope(other)


def test_a_changed_file_is_not_sent(invoice, monkeypatch):
    from django_xrechnung.peppol import envelope

    issued = issue(dutch_buyer(invoice), monkeypatch)
    issued.evidence["xml_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="does not match"):
        envelope(issued)


def test_the_transport_is_the_hosts(settings, invoice, monkeypatch):
    from django.core.exceptions import ImproperlyConfigured

    from django_xrechnung.peppol import Transport, envelope, get_transport

    with pytest.raises(ImproperlyConfigured, match="PEPPOL_TRANSPORT"):
        get_transport({})
    settings.DJANGO_XRECHNUNG = {
        **settings.DJANGO_XRECHNUNG,
        "PEPPOL_TRANSPORT": "tests.test_peppol.RecordingTransport",
    }
    transport = get_transport()
    assert isinstance(transport, Transport)
    issued = issue(dutch_buyer(invoice), monkeypatch)
    assert transport.send(envelope(issued)) == f"tx-{len(RecordingTransport.sent)}"
    with pytest.raises(ImproperlyConfigured, match="send"):
        get_transport({"PEPPOL_TRANSPORT": "tests.test_peppol.SendOnly"})
