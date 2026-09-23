"""UBL 2.1 binding for the supported XRechnung 3.0 invoice scenario."""

from lxml import etree

from .snapshot import freeze_invoice
from .vat import exemption_details

CUSTOMIZATION_ID = (
    "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
)
PROFILE_ID = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
NS = {
    None: "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
}


def element(parent, name, text=None, **attributes):
    prefix, local = name.split(":")
    child = etree.SubElement(parent, etree.QName(NS[prefix], local), **attributes)
    if text is not None:
        child.text = str(text)
    return child


def allowance_charge(parent, row, currency):
    """Emit BG-27 or BG-28 on a line, in the order UBL's schema requires."""
    node = element(parent, "cac:AllowanceCharge")
    element(node, "cbc:ChargeIndicator", "true" if row.is_charge else "false")
    if row.reason_code:
        element(node, "cbc:AllowanceChargeReasonCode", row.reason_code)
    if row.reason:
        element(node, "cbc:AllowanceChargeReason", row.reason)
    if row.percentage is not None:
        element(node, "cbc:MultiplierFactorNumeric", f"{row.percentage:.2f}")
    element(node, "cbc:Amount", f"{row.amount:.2f}", currencyID=currency)
    if row.base_amount is not None:
        element(node, "cbc:BaseAmount", f"{row.base_amount:.2f}", currencyID=currency)
    return node


def party(root, invoice, prefix, role):
    party_node = element(element(root, role), "cac:Party")

    def value(field):
        return getattr(invoice, f"{prefix}_{field}")

    element(
        party_node,
        "cbc:EndpointID",
        value("endpoint"),
        schemeID=value("endpoint_scheme"),
    )
    if prefix == "supplier" and invoice.supplier_identifier:
        element(
            element(party_node, "cac:PartyIdentification"),
            "cbc:ID",
            invoice.supplier_identifier,
        )
    address = element(party_node, "cac:PostalAddress")
    element(address, "cbc:StreetName", value("street"))
    element(address, "cbc:CityName", value("city"))
    element(address, "cbc:PostalZone", value("postcode"))
    element(element(address, "cac:Country"), "cbc:IdentificationCode", value("country"))
    identifiers = [(value("vat_id"), "VAT")]
    if prefix == "supplier":
        identifiers.append((value("tax_id"), "FC"))
    for identifier, scheme in identifiers:
        if identifier:
            tax = element(party_node, "cac:PartyTaxScheme")
            element(tax, "cbc:CompanyID", identifier)
            element(element(tax, "cac:TaxScheme"), "cbc:ID", scheme)
    element(
        element(party_node, "cac:PartyLegalEntity"),
        "cbc:RegistrationName",
        value("name"),
    )
    if prefix == "supplier":
        contact = element(party_node, "cac:Contact")
        element(contact, "cbc:Name", value("contact_name"))
        element(contact, "cbc:Telephone", value("contact_phone"))
        element(contact, "cbc:ElectronicMail", value("contact_email"))


def tax_category(parent, name, category, rate, reasons=None):
    node = element(parent, name)
    element(node, "cbc:ID", category)
    element(node, "cbc:Percent", f"{rate:.2f}")
    for key, tag in [
        ("exemption_reason_code", "TaxExemptionReasonCode"),
        ("exemption_reason", "TaxExemptionReason"),
    ]:
        if reasons and reasons.get(key):
            element(node, f"cbc:{tag}", reasons[key])
    element(element(node, "cac:TaxScheme"), "cbc:ID", "VAT")


def render_ubl(invoice, lines=None, totals=None):
    """Serialize validated data. Public downloads use finalized artifacts only."""
    invoice = freeze_invoice(invoice, lines, totals)
    lines, totals = invoice.lines, invoice.totals
    credit = invoice.is_credit_note
    document = "CreditNote" if credit else "Invoice"
    namespaces = NS | {
        None: f"urn:oasis:names:specification:ubl:schema:xsd:{document}-2"
    }
    root = etree.Element(etree.QName(namespaces[None], document), nsmap=namespaces)
    element(root, "cbc:CustomizationID", CUSTOMIZATION_ID)
    element(root, "cbc:ProfileID", PROFILE_ID)
    element(root, "cbc:ID", invoice.invoice_number)
    element(root, "cbc:IssueDate", invoice.invoice_date.isoformat())
    if invoice.due_date and not credit:
        element(root, "cbc:DueDate", invoice.due_date.isoformat())
    element(
        root,
        "cbc:CreditNoteTypeCode" if credit else "cbc:InvoiceTypeCode",
        invoice.invoice_type,
    )
    if invoice.adjustment_reason:
        element(root, "cbc:Note", invoice.adjustment_reason)
    element(root, "cbc:DocumentCurrencyCode", invoice.currency)
    element(root, "cbc:BuyerReference", invoice.buyer_reference)
    if invoice.preceding_invoice_id:
        reference = element(
            element(root, "cac:BillingReference"), "cac:InvoiceDocumentReference"
        )
        element(reference, "cbc:ID", invoice.preceding_invoice.invoice_number)
        element(
            reference,
            "cbc:IssueDate",
            invoice.preceding_invoice.invoice_date.isoformat(),
        )
    party(root, invoice, "supplier", "cac:AccountingSupplierParty")
    party(root, invoice, "buyer", "cac:AccountingCustomerParty")
    if invoice.service_date:
        element(
            element(root, "cac:Delivery"),
            "cbc:ActualDeliveryDate",
            invoice.service_date.isoformat(),
        )
    payment = element(root, "cac:PaymentMeans")
    element(payment, "cbc:PaymentMeansCode", invoice.payment_means_code)
    if credit and invoice.due_date:
        element(payment, "cbc:PaymentDueDate", invoice.due_date.isoformat())
    element(payment, "cbc:PaymentID", invoice.invoice_number)
    account = element(payment, "cac:PayeeFinancialAccount")
    element(account, "cbc:ID", invoice.payment_account)
    if invoice.payment_account_name:
        element(account, "cbc:Name", invoice.payment_account_name)
    if invoice.payment_terms:
        element(element(root, "cac:PaymentTerms"), "cbc:Note", invoice.payment_terms)
    tax = element(root, "cac:TaxTotal")
    element(tax, "cbc:TaxAmount", f"{totals.tax:.2f}", currencyID=invoice.currency)
    for category, rate, taxable, amount in totals.breakdown:
        subtotal = element(tax, "cac:TaxSubtotal")
        element(
            subtotal, "cbc:TaxableAmount", f"{taxable:.2f}", currencyID=invoice.currency
        )
        element(subtotal, "cbc:TaxAmount", f"{amount:.2f}", currencyID=invoice.currency)
        tax_category(
            subtotal,
            "cac:TaxCategory",
            category,
            rate,
            exemption_details(invoice, category),
        )
    monetary = element(root, "cac:LegalMonetaryTotal")
    for name, amount in [
        ("LineExtensionAmount", totals.net),
        ("TaxExclusiveAmount", totals.net),
        ("TaxInclusiveAmount", totals.payable),
        ("PayableAmount", totals.payable),
    ]:
        element(monetary, f"cbc:{name}", f"{amount:.2f}", currencyID=invoice.currency)
    for line in lines:
        node = element(root, "cac:CreditNoteLine" if credit else "cac:InvoiceLine")
        element(node, "cbc:ID", line.position)
        element(
            node,
            "cbc:CreditedQuantity" if credit else "cbc:InvoicedQuantity",
            f"{line.quantity:.3f}",
            unitCode=line.unit_code,
        )
        element(
            node,
            "cbc:LineExtensionAmount",
            f"{line.line_total:.2f}",
            currencyID=invoice.currency,
        )
        # UBL orders cac:AllowanceCharge before cac:Item and cac:Price.
        for row in line.allowance_charges:
            allowance_charge(node, row, invoice.currency)
        item = element(node, "cac:Item")
        element(item, "cbc:Name", line.description)
        tax_category(
            item, "cac:ClassifiedTaxCategory", line.tax_category, line.tax_rate
        )
        element(
            element(node, "cac:Price"),
            "cbc:PriceAmount",
            f"{line.unit_price:.6f}",
            currencyID=invoice.currency,
        )
    return etree.tostring(
        root, encoding="UTF-8", xml_declaration=True, pretty_print=True
    )
