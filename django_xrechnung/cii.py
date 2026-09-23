"""CII output through the maintained drafthorse binding, without recalculation."""

from importlib.metadata import version

from .inbound_profiles import XRECHNUNG_PROFILE
from .kosit_runner import ValidatorUnavailable
from .snapshot import freeze_invoice
from .ubl import PROFILE_ID
from .vat import exemption_details

FACTURX_PROFILE = "urn:cen.eu:en16931:2017"
PROFILES = {"xrechnung_3": XRECHNUNG_PROFILE, "facturx_en16931": FACTURX_PROFILE}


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
    document.trade.delivery.event.occurrence = invoice.service_date
    settlement = document.trade.settlement
    settlement.currency_code = invoice.currency
    settlement.payment_reference = invoice.invoice_number
    payment = PaymentMeans()
    payment.type_code = invoice.payment_means_code
    payment.payee_account.iban = invoice.payment_account
    if invoice.payment_account_name:
        payment.payee_account.account_name = invoice.payment_account_name
    settlement.payment_means.add(payment)
    terms = PaymentTerms()
    if invoice.payment_terms:
        terms.description = invoice.payment_terms
    if invoice.due_date:
        terms.due = invoice.due_date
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
    amounts.grand_total = invoice.totals.payable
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
        tax.rate_applicable_percent = source.tax_rate
        for row in source.allowance_charges:
            line.settlement.allowance_charge.add(line_allowance_charge(row))
        line.settlement.monetary_summation.total_amount = source.line_total
        document.trade.items.add(line)
    # The selected, pinned KoSIT route supplies authoritative schema/business checks.
    return document.serialize(schema=None)
