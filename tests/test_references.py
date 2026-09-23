"""Document references and the delivery party: BT-11..BT-17, BG-13/BG-15 (plan 8B.1)."""

import pytest
from lxml import etree

from django_xrechnung.services import finalize_invoice, validate_invoice
from django_xrechnung.ubl import NS

pytestmark = pytest.mark.django_db

RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"

REFERENCES = {
    "order_reference": "PO-4711",
    "sales_order_reference": "SO-99",
    "contract_reference": "V-2026-08",
    "project_reference": "PRJ-17",
    "despatch_advice_reference": "LS-123",
    "receiving_advice_reference": "WE-456",
    "tender_reference": "LOS-3",
}

DELIVERY = {
    "delivery_name": "Lager Nord",
    "delivery_location_id": "LOC-7",
    "delivery_street": "Hafenstraße 9",
    "delivery_postcode": "20457",
    "delivery_city": "Hamburg",
}


def lines_of(invoice):
    return list(invoice.line_items.prefetch_related("allowance_charges").all())


def ubl_of(invoice):
    from django_xrechnung.ubl import render_ubl

    lines = lines_of(invoice)
    return etree.fromstring(render_ubl(invoice, lines, validate_invoice(invoice, lines)))


def cii_of(invoice):
    from django_xrechnung.cii import render_cii

    lines = lines_of(invoice)
    return etree.fromstring(render_cii(invoice, lines, validate_invoice(invoice, lines)))


# --- UBL -------------------------------------------------------------------


def test_ubl_writes_every_reference(invoice):
    for name, value in REFERENCES.items():
        setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    root = ubl_of(invoice)
    assert root.find("cac:OrderReference/cbc:ID", NS).text == "PO-4711"
    assert root.find("cac:OrderReference/cbc:SalesOrderID", NS).text == "SO-99"
    assert root.find("cac:ContractDocumentReference/cbc:ID", NS).text == "V-2026-08"
    assert root.find("cac:ProjectReference/cbc:ID", NS).text == "PRJ-17"
    assert root.find("cac:DespatchDocumentReference/cbc:ID", NS).text == "LS-123"
    assert root.find("cac:ReceiptDocumentReference/cbc:ID", NS).text == "WE-456"
    assert root.find("cac:OriginatorDocumentReference/cbc:ID", NS).text == "LOS-3"


def test_ubl_keeps_the_schema_order_of_the_reference_block(invoice):
    for name, value in REFERENCES.items():
        setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    names = [etree.QName(child).localname for child in ubl_of(invoice)]
    ordered = [
        n
        for n in names
        if n
        in {
            "BuyerReference",
            "OrderReference",
            "DespatchDocumentReference",
            "ReceiptDocumentReference",
            "OriginatorDocumentReference",
            "ContractDocumentReference",
            "ProjectReference",
            "AccountingSupplierParty",
        }
    ]
    assert ordered == [
        "BuyerReference",
        "OrderReference",
        "DespatchDocumentReference",
        "ReceiptDocumentReference",
        "OriginatorDocumentReference",
        "ContractDocumentReference",
        "ProjectReference",
        "AccountingSupplierParty",
    ]


def test_a_sales_order_alone_still_produces_a_valid_order_reference(invoice):
    """cbc:ID is mandatory inside cac:OrderReference even when only BT-14 is known."""
    invoice.sales_order_reference = "SO-99"
    invoice.save()
    invoice.refresh_from_db()
    order = ubl_of(invoice).find("cac:OrderReference", NS)
    assert order.find("cbc:ID", NS) is not None
    assert order.find("cbc:SalesOrderID", NS).text == "SO-99"


def test_ubl_omits_the_reference_elements_when_there_are_none(invoice):
    root = ubl_of(invoice)
    for path in [
        "cac:OrderReference",
        "cac:ContractDocumentReference",
        "cac:ProjectReference",
        "cac:DespatchDocumentReference",
        "cac:ReceiptDocumentReference",
        "cac:OriginatorDocumentReference",
    ]:
        assert root.find(path, NS) is None


# --- delivery --------------------------------------------------------------


def test_ubl_writes_the_delivery_party_and_address(invoice):
    for name, value in DELIVERY.items():
        setattr(invoice, name, value)
    invoice.save()
    invoice.refresh_from_db()
    delivery = ubl_of(invoice).find("cac:Delivery", NS)
    assert delivery.find("cbc:ActualDeliveryDate", NS) is not None
    address = delivery.find("cac:DeliveryLocation/cac:Address", NS)
    assert address.find("cbc:StreetName", NS).text == "Hafenstraße 9"
    assert address.find("cbc:CityName", NS).text == "Hamburg"
    assert address.find("cbc:PostalZone", NS).text == "20457"
    assert address.find("cac:Country/cbc:IdentificationCode", NS).text == "DE"
    assert delivery.find("cac:DeliveryLocation/cbc:ID", NS).text == "LOC-7"
    assert (
        delivery.find("cac:DeliveryParty/cac:PartyName/cbc:Name", NS).text
        == "Lager Nord"
    )
    # The date comes before the location, which comes before the party.
    names = [etree.QName(child).localname for child in delivery]
    assert names == ["ActualDeliveryDate", "DeliveryLocation", "DeliveryParty"]


def test_a_delivery_name_alone_needs_no_address(invoice):
    invoice.delivery_name = "Lager Nord"
    invoice.save()
    invoice.refresh_from_db()
    delivery = ubl_of(invoice).find("cac:Delivery", NS)
    assert delivery.find("cac:DeliveryLocation", NS) is None
    assert delivery.find("cac:DeliveryParty", NS) is not None


def test_the_country_default_alone_does_not_invent_an_address(invoice):
    """delivery_country defaults to DE, which must not make BG-15 appear."""
    assert invoice.delivery_country == "DE"
    assert invoice.has_delivery_address is False
    assert ubl_of(invoice).find("cac:Delivery/cac:DeliveryLocation", NS) is None


# --- CII -------------------------------------------------------------------


def test_cii_writes_the_same_references_and_delivery(invoice):
    pytest.importorskip("drafthorse")
    for name, value in {**REFERENCES, **DELIVERY}.items():
        setattr(invoice, name, value)
    invoice.xml_syntax = "cii"
    invoice.save()
    invoice.refresh_from_db()
    xml = etree.tostring(cii_of(invoice)).decode()
    for value in ["PO-4711", "SO-99", "V-2026-08", "PRJ-17", "LS-123", "WE-456"]:
        assert value in xml
    root = cii_of(invoice)
    ship_to = root.find(f".//{{{RAM}}}ShipToTradeParty")
    assert ship_to.find(f"{{{RAM}}}Name").text == "Lager Nord"


# --- the official validator -------------------------------------------------


@pytest.mark.kosit
@pytest.mark.parametrize("syntax", ["ubl", "cii"])
def test_kosit_accepts_references_and_a_delivery_address(invoice, syntax):
    if syntax == "cii":
        pytest.importorskip("drafthorse")
    for name, value in {**REFERENCES, **DELIVERY}.items():
        setattr(invoice, name, value)
    invoice.xml_syntax = syntax
    invoice.save()
    invoice.refresh_from_db()
    finished = finalize_invoice(invoice)
    assert finished.status == "finalized"
    assert "PO-4711" in finished.xml_content
    assert "Lager Nord" in finished.xml_content
