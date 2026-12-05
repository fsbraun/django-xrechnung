"""Output profiles: what a specification adds on top of EN 16931.

``rules.validate_invoice`` checks what every invoice needs, whatever it is sent
as: EN 16931 and the invoice content Article 226 of the VAT Directive demands.
A profile adds what its own specification requires beyond that, such as
XRechnung's BR-DE rules, and says which syntaxes and PDF modes it can be issued
in. The official validator still has the last word; these checks exist so that a
user learns about a missing field while editing the draft, in their language,
instead of from a validation report at issue time.

Nothing here imports models, so the models and the rules can both use it.
"""

import re
from dataclasses import dataclass, field

from django.utils.translation import gettext_lazy as _

XRECHNUNG_ID = "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
EN16931_ID = "urn:cen.eu:en16931:2017"
PEPPOL_ID = "urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0"


def _no_reserved_hash(invoice, lines, instalments):
    """BR-DE-18 reads every line that starts with #, and everything between two
    #s, as cash discount syntax, wherever it appears in the payment terms."""
    texts = [invoice.payment_terms, *(row.note for row in instalments)]
    if any(re.search(r"(^|\n)\s*#|#.*#", text or "", re.MULTILINE) for text in texts):
        return {
            "payment_terms": _(
                "XRechnung reserves # in the payment terms for cash discounts "
                "(BR-DE-18). Remove it, and record a discount as a cash discount."
            )
        }
    return {}


def _complete_delivery_address(invoice, lines, instalments):
    """BR-DE-10 and BR-DE-11: a delivery address names its city and postcode."""
    if not invoice.has_delivery_address:
        return {}
    message = _("XRechnung requires the city and postcode of a delivery address.")
    return {
        name: message
        for name in ("delivery_city", "delivery_postcode")
        if not getattr(invoice, name).strip()
    }


def _no_outside_scope(invoice, lines, instalments):
    """BR-DE-14 wants a rate on every breakdown; BR-O-05/10 forbid one for O."""
    if any(line.tax_category == "O" for line in lines):
        return {
            "line_items": _(
                "XRechnung cannot express lines not subject to VAT (O): its rule "
                "BR-DE-14 requires a VAT rate that EN 16931 forbids for them. "
                "Issue the invoice as Factur-X."
            )
        }
    return {}


# XRechnung's BR-DE rules and Peppol's DE-R rules ask for the same fields.
GERMAN_REQUIRED = (
    "buyer_reference",  # BR-DE-15, DE-R-015
    "supplier_city",  # BR-DE-3, DE-R-003
    "supplier_postcode",  # BR-DE-4, DE-R-004
    "supplier_contact_name",  # BR-DE-5, DE-R-005
    "supplier_contact_phone",  # BR-DE-6, DE-R-006
    "supplier_contact_email",  # BR-DE-7, DE-R-007
    "buyer_city",  # BR-DE-8, DE-R-008
    "buyer_postcode",  # BR-DE-9, DE-R-009
)

# Peppol's list of electronic address schemes (PEPPOL-EN16931-CL008), from the
# pinned Peppol BIS 3.0.21 rules. It is EN 16931's list without e-mail (EM) and a
# few others: Peppol routes by a registered participant identifier, never by mail.
PEPPOL_SCHEMES = frozenset(
    """0002 0007 0009 0060 0088 0096 0097 0106 0130 0135 0142 0151 0183 0184 0188
    0190 0191 0192 0195 0196 0198 0199 0200 0201 0204 0208 0209 0210 0211 0216 0218
    0221 0225 0230 0235 0240 0242 0244 0245 0246 0248 9910 9913 9914 9915 9918 9919
    9920 9922 9923 9924 9925 9926 9927 9928 9929 9930 9931 9932 9933 9934 9935 9936
    9937 9938 9939 9940 9941 9942 9943 9944 9945 9946 9947 9948 9949 9950 9951 9952
    9953 9957 9959""".split()
)


def _both_german(invoice):
    """Peppol's German rules (DE-R-*) apply when seller and buyer are in Germany."""
    return invoice.supplier_country == "DE" and invoice.buyer_country == "DE"


def _peppol_addresses(invoice, lines, instalments):
    """PEPPOL-EN16931-CL008: both addresses in a scheme Peppol routes by."""
    message = _(
        "Peppol does not route by this electronic address scheme. Use the scheme "
        "the party is registered under in Peppol, such as 0204 (Leitweg-ID), 9930 "
        "(German VAT ID) or 0088 (GLN)."
    )
    return {
        f"{party}_endpoint_scheme": message
        for party in ("supplier", "buyer")
        if getattr(invoice, f"{party}_endpoint_scheme") not in PEPPOL_SCHEMES
    }


def _peppol_reference(invoice, lines, instalments):
    """PEPPOL-EN16931-R003: a buyer reference or a purchase order reference."""
    if invoice.buyer_reference.strip() or invoice.order_reference.strip():
        return {}
    return {
        "buyer_reference": _(
            "Peppol requires a buyer reference or a purchase order reference."
        )
    }


def _peppol_corrected(invoice, lines, instalments):
    """PEPPOL-EN16931-P0112: code 384 only between two German parties."""
    if invoice.invoice_type == "384" and not _both_german(invoice):
        return {
            "invoice_type": _(
                "Peppol allows a corrected invoice (384) only between a German "
                "seller and a German buyer. Issue a credit note and a new invoice."
            )
        }
    return {}


def _peppol_allowances(invoice, lines, instalments):
    """PEPPOL-EN16931-R041/R042: a base amount and a percentage come together."""
    errors = {}
    for line in lines:
        for index, row in enumerate(line.allowance_charges.all(), start=1):
            if row.base_amount is not None and row.percentage is None:
                kind = "charge" if row.is_charge else "allowance"
                errors[f"line_{line.position}_{kind}_{index}"] = _(
                    "Peppol requires a percentage with a base amount."
                )
    return errors


def _peppol_german(invoice, lines, instalments):
    """DE-R-*: between German parties, Peppol asks what XRechnung asks."""
    if not _both_german(invoice):
        return {}
    message = _(
        "Required by Peppol's German rules when seller and buyer are both in "
        "Germany."
    )
    errors = {
        name: message
        for name in GERMAN_REQUIRED
        if not str(getattr(invoice, name) or "").strip()
    }
    for check in (_no_reserved_hash, _complete_delivery_address):
        errors.update(check(invoice, lines, instalments))
    if any(line.tax_category == "O" for line in lines):
        errors["line_items"] = _(
            "Peppol's German rules require a VAT rate on every breakdown (DE-R-014), "
            "which EN 16931 forbids for lines not subject to VAT (O). Issue the "
            "invoice as Factur-X."
        )
    return errors


@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    #: BT-24, the specification identifier the XML declares.
    identifier: str
    syntaxes: frozenset
    #: Whether the XML may be embedded in a Factur-X PDF/A-3.
    hybrid: bool
    #: Invoice fields this profile requires beyond the core.
    required: tuple = ()
    #: The message shown for a missing required field.
    required_message: str = ""
    #: Further checks: callables (invoice, lines, instalments) -> {field: message}.
    checks: tuple = field(default=())

    def errors(self, invoice, lines, instalments):
        errors = {}
        for name in self.required:
            if not str(getattr(invoice, name) or "").strip():
                errors[name] = self.required_message
        for check in self.checks:
            errors.update(check(invoice, lines, instalments))
        return errors


XRECHNUNG = Profile(
    key="xrechnung_3",
    label=_("XRechnung 3.0"),
    identifier=XRECHNUNG_ID,
    syntaxes=frozenset({"ubl", "cii"}),
    hybrid=False,
    required=(
        *GERMAN_REQUIRED,
        # Both electronic addresses are mandatory since XRechnung 3.0.
        "supplier_endpoint",
        "buyer_endpoint",
    ),
    required_message=_("Required to finalize an XRechnung invoice."),
    checks=(_no_reserved_hash, _complete_delivery_address, _no_outside_scope),
)

FACTURX_EN16931 = Profile(
    key="facturx_en16931",
    label=_("Factur-X EN 16931"),
    identifier=EN16931_ID,
    syntaxes=frozenset({"cii"}),
    hybrid=True,
)

PEPPOL_BIS = Profile(
    key="peppol_bis_3",
    label=_("Peppol BIS Billing 3.0"),
    identifier=PEPPOL_ID,
    syntaxes=frozenset({"ubl"}),
    hybrid=False,
    # PEPPOL-EN16931-R020 and R010.
    required=("supplier_endpoint", "buyer_endpoint"),
    required_message=_("Required to finalize a Peppol invoice."),
    checks=(
        _peppol_addresses,
        _peppol_reference,
        _peppol_corrected,
        _peppol_allowances,
        _peppol_german,
    ),
)

PROFILES = {
    profile.key: profile for profile in (XRECHNUNG, FACTURX_EN16931, PEPPOL_BIS)
}
PROFILE_CHOICES = [(profile.key, profile.label) for profile in PROFILES.values()]


def get_profile(key):
    try:
        return PROFILES[key]
    except KeyError:
        raise LookupError(f"Unknown output profile: {key}") from None
