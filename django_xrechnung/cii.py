"""CII output through the maintained drafthorse binding, without recalculation."""

from base64 import b64encode
from importlib.metadata import version

from .kosit_runner import ValidatorUnavailable
from .profiles import EN16931_ID
from .profiles import PROFILES as REGISTRY
from .snapshot import freeze_invoice
from .ubl import PROFILE_ID
from .vat import exemption_details

FACTURX_PROFILE = EN16931_ID
#: BT-24 by profile key. Derived from the registry, kept for existing importers.
PROFILES = {key: profile.identifier for key, profile in REGISTRY.items()}


class CIIUnavailable(ValidatorUnavailable):
    pass


def require_cii():
    try:
        from drafthorse.models.document import Document

        if version("drafthorse") != "2025.2.0":
            raise ImportError("Unsupported drafthorse version")
    except ImportError as exc:
        raise CIIUnavailable(
            "Install django-xrechnung[cii] with pinned drafthorse 2025.2.0."
        ) from exc
    return Document


def line_allowance_charge(row):
    """Build a line-level BG-27/BG-28 for CII, matching what the UBL binding emits."""
    from drafthorse.models.accounting import TradeAllowanceCharge

    node = TradeAllowanceCharge()
    node.indicator = row.is_charge
    if row.percentage is not None:
        node.calculation_percent = row.percentage
    if row.base_amount is not None:
        node.basis_amount = row.base_amount
    node.actual_amount = row.amount
    if row.reason_code:
        node.reason_code = row.reason_code
    if row.reason:
        node.reason = row.reason
    return node


def render_cii(invoice, lines=None, totals=None):
    invoice = freeze_invoice(invoice, lines, totals)
    Document = require_cii()
    from drafthorse.models.accounting import ApplicableTradeTax
    from drafthorse.models.note import IncludedNote
    from drafthorse.models.party import TaxRegistration
    from drafthorse.models.payment import PaymentMeans, PaymentTerms
    from drafthorse.models.tradelines import LineItem

    document = Document()
    document.context.guideline_parameter.id = PROFILES[invoice.xml_profile]
    document.context.business_parameter.id = PROFILE_ID
    document.header.id = invoice.invoice_number
    document.header.type_code = invoice.invoice_type
    document.header.issue_date_time = invoice.invoice_date
    if invoice.adjustment_reason:
        note = IncludedNote()
        note.content = invoice.adjustment_reason
        document.header.notes.add(note)
    agreement = document.trade.agreement
    agreement.buyer_reference = invoice.buyer_reference
    for prefix, party in [("supplier", agreement.seller), ("buyer", agreement.buyer)]:
        party.name = getattr(invoice, prefix + "_name")
        party.address.line_one = getattr(invoice, prefix + "_street")
        party.address.postcode = getattr(invoice, prefix + "_postcode")
        party.address.city_name = getattr(invoice, prefix + "_city")
        party.address.country_id = getattr(invoice, prefix + "_country")
        party.electronic_address.uri_ID = (
            getattr(invoice, prefix + "_endpoint_scheme"),
            getattr(invoice, prefix + "_endpoint"),
        )
        for key, scheme in [("vat_id", "VA"), ("tax_id", "FC")]:
            value = getattr(invoice, prefix + "_" + key)
            if key == "vat_id" and invoice.outside_scope:
                continue  # BR-O-02: no VAT ID on an invoice not subject to VAT
            if value and (key == "vat_id" or prefix == "supplier"):
                registration = TaxRegistration()
                registration.id = (scheme, value)
                party.tax_registrations.add(registration)
    seller = agreement.seller
    if invoice.supplier_identifier:
        seller.id = invoice.supplier_identifier
    seller.contact.person_name = invoice.supplier_contact_name
    seller.contact.telephone.number = invoice.supplier_contact_phone
    seller.contact.email.address = invoice.supplier_contact_email
    for value, target in [
        (invoice.order_reference, agreement.buyer_order),
        (invoice.sales_order_reference, agreement.seller_order),
        (invoice.contract_reference, agreement.contract),
    ]:
        if value:
            target.issuer_assigned_id = value
    if invoice.project_reference:
        agreement.procuring_project_type.id = invoice.project_reference
        # CII requires a name beside the identifier; the reference is all this app
        # models, so it stands in for both rather than inventing a second field.
        agreement.procuring_project_type.name = invoice.project_reference
    for row in invoice.attachments:
        from drafthorse.models.references import AdditionalReferencedDocument

        reference = AdditionalReferencedDocument()
        reference.issuer_assigned_id = row.reference
        reference.type_code = "916"  # "related document", what BG-24 maps to
        if row.description:
            reference.name = row.description
        if row.content is not None:
            # drafthorse wants (mimeCode, filename, base64 text), already encoded.
            reference.attached_object = (
                row.mime_type,
                row.filename,
                b64encode(row.content).decode("ascii"),
            )
        elif row.external_uri:
            reference.uri_id = row.external_uri
        agreement.additional_references.add(reference)
    delivery = document.trade.delivery
    if invoice.despatch_advice_reference:
        delivery.despatch_advice.issuer_assigned_id = invoice.despatch_advice_reference
    if invoice.receiving_advice_reference:
        delivery.receiving_advice.issuer_assigned_id = invoice.receiving_advice_reference
    if invoice.delivery_name or invoice.has_delivery_address:
        ship_to = delivery.ship_to
        if invoice.delivery_name:
            ship_to.name = invoice.delivery_name
        if invoice.delivery_location_id:
            ship_to.id = invoice.delivery_location_id
        if invoice.has_delivery_address:
            ship_to.address.line_one = invoice.delivery_street
            ship_to.address.postcode = invoice.delivery_postcode
            ship_to.address.city_name = invoice.delivery_city
            ship_to.address.country_id = invoice.delivery_country
    document.trade.delivery.event.occurrence = invoice.service_date
    settlement = document.trade.settlement
    if invoice.tax_currency:
        settlement.tax_currency_code = invoice.tax_currency
    settlement.currency_code = invoice.currency
    settlement.payment_reference = invoice.invoice_number
    payment = PaymentMeans()
    payment.type_code = invoice.payment_means_code
    if invoice.payment_means_code == "48":
        payment.financial_card.id = invoice.card_account_number
        if invoice.card_holder_name:
            payment.financial_card.cardholder_name = invoice.card_holder_name
    elif invoice.payment_means_code == "59":
        payment.payer_account.iban = invoice.debited_account
        settlement.creditor_reference_id = invoice.creditor_identifier
    else:
        payment.payee_account.iban = invoice.payment_account
        if invoice.payment_account_name:
            payment.payee_account.account_name = invoice.payment_account_name
    settlement.payment_means.add(payment)
    terms = PaymentTerms()
    if invoice.payment_terms_note:
        terms.description = invoice.payment_terms_note
    if invoice.due_date:
        terms.due = invoice.due_date
    if invoice.payment_means_code == "59":
        terms.debit_mandate_id = invoice.mandate_reference
    settlement.terms.add(terms)
    if invoice.preceding_invoice_id:
        reference = settlement.invoice_referenced_document
        reference.issuer_assigned_id = invoice.preceding_invoice.invoice_number
        reference.issue_date_time = invoice.preceding_invoice.invoice_date
    for category, rate, taxable, amount in invoice.totals.breakdown:
        tax = ApplicableTradeTax()
        tax.calculated_amount = amount
        tax.type_code = "VAT"
        tax.basis_amount = taxable
        tax.category_code = category
        if category != "O":  # O has no rate at all (BR-O-10)
            tax.rate_applicable_percent = rate
        for name, value in exemption_details(invoice, category).items():
            setattr(tax, name, value)
        settlement.trade_tax.add(tax)
    amounts = settlement.monetary_summation
    amounts.line_total = invoice.totals.net
    amounts.charge_total = 0
    amounts.allowance_total = 0
    amounts.tax_basis_total = invoice.totals.net
    amounts.tax_total = (invoice.totals.tax, invoice.currency)
    if invoice.tax_currency:
        # BT-111, the same element again in the VAT accounting currency.
        amounts.tax_total_other_currency.add(
            (invoice.tax_in_accounting_currency, invoice.tax_currency)
        )
    # BT-112 is the total including VAT; BT-115 is what is left to pay after
    # anything already paid and the rounding adjustment.
    amounts.grand_total = invoice.totals.tax_inclusive
    if invoice.totals.prepaid:
        amounts.prepaid_total = invoice.totals.prepaid
    if invoice.totals.rounding:
        amounts.rounding_amount = invoice.totals.rounding
    amounts.due_amount = invoice.totals.payable
    for source in invoice.lines:
        line = LineItem()
        line.document.line_id = str(source.position)
        line.product.name = source.description
        line.agreement.net.amount = source.unit_price
        line.delivery.billed_quantity = (source.quantity, source.unit_code)
        # Header tax has calculated/basis amounts; line tax only category and rate.
        tax = line.settlement.trade_tax
        tax.type_code = "VAT"
        tax.category_code = source.tax_category
        if source.tax_category != "O":  # BR-O-05
            tax.rate_applicable_percent = source.tax_rate
        for row in source.allowance_charges:
            line.settlement.allowance_charge.add(line_allowance_charge(row))
        line.settlement.monetary_summation.total_amount = source.line_total
        document.trade.items.add(line)
    # The selected, pinned KoSIT route supplies authoritative schema/business checks.
    return document.serialize(schema=None)
