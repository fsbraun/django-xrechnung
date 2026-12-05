"""Compare the VAT rate table with the European Commission's TEDB.

``countries.VAT_RATES`` is what the app uses, offline, to warn about an unusual
rate. TEDB, the Commission's Taxes in Europe Database, is the official record of
the rates the member states report. This module asks TEDB's VAT retrieval
service for the rates in force on a date and lists where the two disagree, so a
maintainer learns about a rate change before a user does. Nothing in the
invoicing path calls it; the ``xrechnung_vat_rates`` management command does.

TEDB covers the 27 member states only. Switzerland, Norway and the United
Kingdom stay with the table and are not checked here.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from lxml import etree

from .countries import EU_MEMBER_STATES, vat_rates

TEDB_URL = "https://ec.europa.eu/taxation_customs/tedb/ws/"
SOAP_ACTION = "urn:ec.europa.eu:taxud:tedb:services:v1:VatRetrievalService/RetrieveVatRates"
SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
MESSAGES = "urn:ec.europa.eu:taxud:tedb:services:v1:IVatRetrievalService"
TYPES = MESSAGES + ":types"
# The rate kinds the table holds. TEDB also reports exemptions, zero rates and
# supplies out of scope, which are not rates a line carries under S.
RATE_KINDS = {"DEFAULT", "REDUCED_RATE", "SUPER_REDUCED_RATE", "PARKING_RATE"}

# TEDB names Greece by its VAT prefix, as the Commission does.
TEDB_CODES = {"GR": "EL"}

# Rates TEDB lists that the table leaves out on purpose, with the reason: rates of
# a region only, which a seller in the rest of the country never charges. A rate
# here is not reported. Checked against TEDB in December 2026.
KNOWN_OMISSIONS = {
    "AT": {Decimal("19"): "Jungholz and Mittelberg only"},
    "ES": {Decimal("7"): "Canary Islands IGIC, outside the EU VAT area"},
    "FR": {
        Decimal("0.9"): "Corsica only",
        Decimal("1.05"): "Martinique, Guadeloupe and Réunion only",
        Decimal("8.5"): "Martinique, Guadeloupe and Réunion only",
        Decimal("13"): "Corsica only",
    },
    "GR": {Decimal("17"): "Leros, Lesvos, Kos, Samos and Chios only"},
    "PT": {
        Decimal("16"): "Azores only",
        Decimal("22"): "Madeira only",
    },
}

# Rates the table has that TEDB does not list, with the source that has them.
KNOWN_EXTRAS = {
    "IE": {Decimal("4.8"): "livestock, VAT Consolidation Act 2010 s. 46(1)(d)"},
    "RO": {Decimal("9"): "housing until 31 July 2026, Law 141/2025"},
}

# TEDB's history is less reliable than its present: for August 2020 it lists
# Germany's 7 and 19 percent beside the 5 and 16 then in force. Compare dates in
# the past with care; the table itself starts each country where it was checked.


class TedbUnavailable(Exception):
    """TEDB gave no usable answer."""


@dataclass(frozen=True)
class Difference:
    country: str
    #: "standard", "missing" (in TEDB, not in the table), "extra" (the other way)
    #: "unknown" (no table entry at all) or "absent" (TEDB returned nothing).
    kind: str
    table: tuple
    tedb: tuple

    def __str__(self):
        def rates(values):
            return ", ".join(f"{value.normalize():f}" for value in values) or "-"

        label = {
            "standard": "standard rate differs",
            "missing": "TEDB has rates the table lacks",
            "extra": "the table has rates TEDB does not list",
            "unknown": "no table entry",
            "absent": "TEDB returned no rates",
        }[self.kind]
        return f"{self.country}: {label} (table: {rates(self.table)}; TEDB: {rates(self.tedb)})"


def request_body(countries, on):
    """The SOAP request for the rates in ``countries`` on ``on``."""
    envelope = etree.Element(etree.QName(SOAP, "Envelope"), nsmap={"soapenv": SOAP})
    etree.SubElement(envelope, etree.QName(SOAP, "Header"))
    body = etree.SubElement(envelope, etree.QName(SOAP, "Body"))
    message = etree.SubElement(
        body, etree.QName(MESSAGES, "retrieveVatRatesReqMsg"), nsmap={"m": MESSAGES}
    )
    states = etree.SubElement(
        message, etree.QName(TYPES, "memberStates"), nsmap={"t": TYPES}
    )
    for country in countries:
        etree.SubElement(states, etree.QName(TYPES, "isoCode")).text = TEDB_CODES.get(
            country, country
        )
    etree.SubElement(message, etree.QName(TYPES, "situationOn")).text = on.isoformat()
    return etree.tostring(envelope, xml_declaration=True, encoding="UTF-8")


def parse_rates(data):
    """``{country: (standard rates, other rates)}`` from a TEDB response.

    Both are sets of Decimals. Raises TedbUnavailable for a SOAP fault or a
    response that is not one.
    """
    try:
        root = etree.fromstring(
            data, etree.XMLParser(resolve_entities=False, no_network=True)
        )
    except etree.XMLSyntaxError as exc:
        raise TedbUnavailable(f"TEDB answered with malformed XML: {exc}") from exc
    fault = root.find(f".//{{{SOAP}}}Fault")
    if fault is not None:
        errors = [
            f"{error.findtext(f'{{{TYPES}}}code')}: "
            f"{error.findtext(f'{{{TYPES}}}description')}"
            for error in fault.iter(f"{{{TYPES}}}error")
        ]
        raise TedbUnavailable(
            "TEDB refused the request: "
            + ("; ".join(errors) or fault.findtext("faultstring") or "no detail")
        )
    if root.find(f".//{{{MESSAGES}}}retrieveVatRatesRespMsg") is None:
        raise TedbUnavailable("TEDB answered without a rates response.")
    rates = {}
    for result in root.iter(f"{{{TYPES}}}vatRateResults"):
        kind = result.findtext(f"{{{TYPES}}}rate/{{{TYPES}}}type")
        value = result.findtext(f"{{{TYPES}}}rate/{{{TYPES}}}value")
        if kind not in RATE_KINDS or value is None:
            continue
        rate = Decimal(value).normalize()
        if rate <= 0:
            continue
        state = result.findtext(f"{{{TYPES}}}memberState")
        country = {code: name for name, code in TEDB_CODES.items()}.get(state, state)
        standard, other = rates.setdefault(country, (set(), set()))
        (standard if kind == "DEFAULT" else other).add(rate)
    return rates


def fetch_rates(countries, on, *, timeout=60):
    """Ask TEDB for the rates in ``countries`` on ``on``."""
    import urllib.request

    request = urllib.request.Request(
        TEDB_URL,
        data=request_body(countries, on),
        headers={
            "Content-Type": "text/xml; charset=utf-8",
            "SOAPAction": f'"{SOAP_ACTION}"',
        },
        method="POST",
    )
    try:
        # A fixed https URL, never one taken from input.
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
            data = response.read()
    except OSError as exc:
        # urllib raises HTTPError for a SOAP fault's 500; its body has the detail,
        # which parse_rates() turns into the message.
        read = getattr(exc, "read", None)
        if read is not None:
            parse_rates(read())
        raise TedbUnavailable(f"TEDB could not be reached: {exc}") from exc
    return parse_rates(data)


def compare(tedb, on):
    """Where the table and ``tedb`` (from ``fetch_rates``) disagree on ``on``."""
    differences = []
    for country in sorted(tedb):
        tedb_standard, tedb_other = tedb[country]
        known = vat_rates(country, on)
        if known is None:
            differences.append(
                Difference(country, "unknown", (), tuple(sorted(tedb_standard | tedb_other)))
            )
            continue
        standard = {known[0].normalize()}
        reduced = {rate.normalize() for rate in known[1]}
        omitted = set(KNOWN_OMISSIONS.get(country, {}))
        tedb_standard = tedb_standard - omitted
        if standard != tedb_standard:
            differences.append(
                Difference(
                    country, "standard", tuple(sorted(standard)), tuple(sorted(tedb_standard))
                )
            )
        missing = tedb_other - reduced - standard - omitted
        if missing:
            differences.append(
                Difference(country, "missing", tuple(sorted(reduced)), tuple(sorted(missing)))
            )
        extra = reduced - tedb_other - set(KNOWN_EXTRAS.get(country, {}))
        if extra:
            differences.append(
                Difference(country, "extra", tuple(sorted(extra)), tuple(sorted(tedb_other)))
            )
    return differences


def check(on=None, *, countries=None, timeout=60):
    """Fetch TEDB's rates and compare them with the table; a list of differences."""
    on = on or date.today()
    countries = sorted(countries or EU_MEMBER_STATES)
    tedb = fetch_rates(countries, on, timeout=timeout)
    differences = compare(tedb, on)
    for country in countries:
        if country not in tedb:
            differences.append(Difference(country, "absent", (), ()))
    return differences
