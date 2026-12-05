"""UBL 2.1 binding for XRechnung 3.0 and Peppol BIS Billing 3.0."""

from base64 import b64encode

from lxml import etree

from .profiles import XRECHNUNG_ID, get_profile
from .snapshot import freeze_invoice
from .vat import exemption_details

# One definition for the identifier UBL emits and inbound routing matches.
CUSTOMIZATION_ID = XRECHNUNG_ID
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


def optional(parent, name, value):
    """Emit ``name`` only with a value: Peppol refuses empty elements (R008)."""
    if value is not None and str(value).strip():
        return element(parent, name, value)
    return None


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
    if prefix == "supplier" and invoice.payment_means_code == "59":
        # BT-90 has no element of its own: EN 16931 carries the SEPA creditor
        # identifier as a seller identification with schemeID "SEPA".
        element(
            element(party_node, "cac:PartyIdentification"),
            "cbc:ID",
            invoice.creditor_identifier,
            schemeID="SEPA",
        )
    address = element(party_node, "cac:PostalAddress")
    optional(address, "cbc:StreetName", value("street"))
    optional(address, "cbc:CityName", value("city"))
    optional(address, "cbc:PostalZone", value("postcode"))
    element(element(address, "cac:Country"), "cbc:IdentificationCode", value("country"))
    # Not subject to VAT means no VAT ID on either side (BR-O-02).
    identifiers = [] if invoice.outside_scope else [(value("vat_id"), "VAT")]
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
        # Only the seller has a contact (BG-6) in this app.
        contact = [
            ("cbc:Name", value("contact_name")),
            ("cbc:Telephone", value("contact_phone")),
            ("cbc:ElectronicMail", value("contact_email")),
        ]
        if any(text.strip() for _tag, text in contact):
            node = element(party_node, "cac:Contact")
            for tag, text in contact:
                optional(node, tag, text)


def tax_category(parent, name, category, rate, reasons=None):
    node = element(parent, name)
    element(node, "cbc:ID", category)
    # O has no rate at all, not a zero one (BR-O-05, BR-O-10).
    if category != "O":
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
    element(root, "cbc:CustomizationID", get_profile(invoice.xml_profile).identifier)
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
    if invoice.tax_currency:
        element(root, "cbc:TaxCurrencyCode", invoice.tax_currency)
    optional(root, "cbc:BuyerReference", invoice.buyer_reference)
    # UBL fixes this order: OrderReference, BillingReference, then the despatch,
    # receipt, originator, contract and project references.
    if invoice.order_reference or invoice.sales_order_reference:
        order = element(root, "cac:OrderReference")
        # cbc:ID is mandatory in cac:OrderReference, so a sales order on its own
        # still needs the element present. Peppol writes "NA" for "none" and
        # refuses an empty element; XRechnung has always had a single space.
        none = "NA" if invoice.xml_profile == "peppol_bis_3" else " "
        element(order, "cbc:ID", invoice.order_reference or none)
        if invoice.sales_order_reference:
            element(order, "cbc:SalesOrderID", invoice.sales_order_reference)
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
    for value, wrapper in [
        (invoice.despatch_advice_reference, "cac:DespatchDocumentReference"),
        (invoice.receiving_advice_reference, "cac:ReceiptDocumentReference"),
        (invoice.tender_reference, "cac:OriginatorDocumentReference"),
        (invoice.contract_reference, "cac:ContractDocumentReference"),
    ]:
        if value:
            element(element(root, wrapper), "cbc:ID", value)
    # cac:AdditionalDocumentReference sits after the contract reference and before
    # cac:ProjectReference.
    for row in invoice.attachments:
        node = element(root, "cac:AdditionalDocumentReference")
        element(node, "cbc:ID", row.reference)
        if row.description:
            element(node, "cbc:DocumentDescription", row.description)
        if row.content is not None:
            element(
                element(node, "cac:Attachment"),
                "cbc:EmbeddedDocumentBinaryObject",
                b64encode(row.content).decode("ascii"),
                mimeCode=row.mime_type,
                filename=row.filename,
            )
        elif row.external_uri:
            element(
                element(
                    element(node, "cac:Attachment"), "cac:ExternalReference"
                ),
                "cbc:URI",
                row.external_uri,
            )
    if invoice.project_reference:
        element(element(root, "cac:ProjectReference"), "cbc:ID", invoice.project_reference)
    party(root, invoice, "supplier", "cac:AccountingSupplierParty")
    party(root, invoice, "buyer", "cac:AccountingCustomerParty")
    if invoice.service_date or invoice.delivery_name or invoice.has_delivery_address:
        delivery = element(root, "cac:Delivery")
        if invoice.service_date:
            element(
                delivery, "cbc:ActualDeliveryDate", invoice.service_date.isoformat()
            )
        # UBL order inside cac:Delivery: the date, then the location, then the party.
        if invoice.delivery_location_id or invoice.has_delivery_address:
            location = element(delivery, "cac:DeliveryLocation")
            if invoice.delivery_location_id:
                element(location, "cbc:ID", invoice.delivery_location_id)
            if invoice.has_delivery_address:
                address = element(location, "cac:Address")
                optional(address, "cbc:StreetName", invoice.delivery_street)
                optional(address, "cbc:CityName", invoice.delivery_city)
                optional(address, "cbc:PostalZone", invoice.delivery_postcode)
                # BR-57: an address that exists must say which country.
                element(
                    element(address, "cac:Country"),
                    "cbc:IdentificationCode",
                    invoice.delivery_country,
                )
        if invoice.delivery_name:
            element(
                element(
                    element(delivery, "cac:DeliveryParty"), "cac:PartyName"
                ),
                "cbc:Name",
                invoice.delivery_name,
            )
    payment = element(root, "cac:PaymentMeans")
    element(payment, "cbc:PaymentMeansCode", invoice.payment_means_code)
    if credit and invoice.due_date:
        element(payment, "cbc:PaymentDueDate", invoice.due_date.isoformat())
    element(payment, "cbc:PaymentID", invoice.invoice_number)
    # UBL order inside cac:PaymentMeans: CardAccount, PayeeFinancialAccount,
    # PaymentMandate. Which one applies follows from the payment means code.
    if invoice.payment_means_code == "48":
        card = element(payment, "cac:CardAccount")
        element(card, "cbc:PrimaryAccountNumberID", invoice.card_account_number)
        # Mandatory in UBL's schema; this app does not model card networks, and
        # BT-87/BT-88 are all EN 16931 asks for.
        element(card, "cbc:NetworkID", "not-available")
        if invoice.card_holder_name:
            element(card, "cbc:HolderName", invoice.card_holder_name)
    elif invoice.payment_means_code == "58":
        account = element(payment, "cac:PayeeFinancialAccount")
        element(account, "cbc:ID", invoice.payment_account)
        if invoice.payment_account_name:
            element(account, "cbc:Name", invoice.payment_account_name)
    elif invoice.payment_means_code == "59":
        mandate = element(payment, "cac:PaymentMandate")
        element(mandate, "cbc:ID", invoice.mandate_reference)
        element(
            element(mandate, "cac:PayerFinancialAccount"),
            "cbc:ID",
            invoice.debited_account,
        )
    if invoice.payment_terms_note:
        element(
            element(root, "cac:PaymentTerms"), "cbc:Note", invoice.payment_terms_note
        )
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
    if invoice.tax_currency:
        # BT-111: a second TaxTotal with the amount alone, in the VAT accounting
        # currency; the breakdown stays in the invoice currency.
        element(
            element(root, "cac:TaxTotal"),
            "cbc:TaxAmount",
            f"{invoice.tax_in_accounting_currency:.2f}",
            currencyID=invoice.tax_currency,
        )
    monetary = element(root, "cac:LegalMonetaryTotal")
    # UBL fixes this order, and BT-112 is the tax-inclusive total before anything
    # already paid, which is only the same as BT-115 when nothing was.
    amounts = [
        ("LineExtensionAmount", totals.net),
        ("TaxExclusiveAmount", totals.net),
        ("TaxInclusiveAmount", totals.tax_inclusive),
    ]
    if totals.prepaid:
        amounts.append(("PrepaidAmount", totals.prepaid))
    if totals.rounding:
        amounts.append(("PayableRoundingAmount", totals.rounding))
    amounts.append(("PayableAmount", totals.payable))
    for name, amount in amounts:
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
