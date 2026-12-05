"""The TEDB comparison, offline: a recorded response stands in for the service.

tests/fixtures/tedb_at_el_2026-12-04.xml is TEDB's answer for Austria and Greece
on 4 December 2026, with the CN/CPA codes, categories and comments removed to
keep it small.
"""

from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from lxml import etree

from django_xrechnung import tedb

RECORDED = Path(__file__).parent / "fixtures" / "tedb_at_el_2026-12-04.xml"
ON = date(2026, 12, 4)


def rates(*values):
    return {Decimal(value) for value in values}


def test_the_recorded_answer_is_read_by_kind():
    parsed = tedb.parse_rates(RECORDED.read_bytes())
    assert parsed == {
        "AT": (rates("20"), rates("4.9", "10", "13", "19")),
        # TEDB calls Greece EL; the app calls it GR, as ISO 3166 does.
        "GR": (rates("24"), rates("4", "6", "13", "17")),
    }


def test_the_table_matches_the_recorded_answer():
    assert tedb.compare(tedb.parse_rates(RECORDED.read_bytes()), ON) == []


def test_a_rate_change_is_reported():
    changed = {"AT": (rates("21"), rates("10", "13", "4.9", "12"))}
    assert [str(row) for row in tedb.compare(changed, ON)] == [
        "AT: standard rate differs (table: 20; TEDB: 21)",
        "AT: TEDB has rates the table lacks (table: 4.9, 10, 13; TEDB: 12)",
    ]


def test_a_rate_the_table_has_and_tedb_dropped_is_reported():
    dropped = {"AT": (rates("20"), rates("10", "13"))}
    (difference,) = tedb.compare(dropped, ON)
    assert difference.kind == "extra" and difference.table == (Decimal("4.9"),)


def test_regional_rates_are_known_omissions():
    regional = {"PT": (rates("23"), rates("6", "13", "16", "22"))}
    assert tedb.compare(regional, ON) == []


def test_the_request_names_greece_el():
    body = etree.fromstring(tedb.request_body(["AT", "GR"], ON))
    codes = body.xpath("//*[local-name()='isoCode']/text()")
    assert codes == ["AT", "EL"]
    assert body.xpath("//*[local-name()='situationOn']/text()") == ["2026-12-04"]


def test_a_soap_fault_is_reported_with_its_reason():
    fault = f"""<env:Envelope xmlns:env="{tedb.SOAP}"><env:Body><env:Fault>
      <faultcode>env:Client</faultcode><faultstring>Bad request</faultstring>
      <detail><m:retrieveVatRatesFaultMsg xmlns:m="{tedb.MESSAGES}" xmlns:t="{tedb.TYPES}">
        <t:error><t:code>TEDB-101</t:code><t:description>Unknown member state</t:description></t:error>
      </m:retrieveVatRatesFaultMsg></detail></env:Fault></env:Body></env:Envelope>"""
    with pytest.raises(tedb.TedbUnavailable, match="TEDB-101: Unknown member state"):
        tedb.parse_rates(fault.encode())


def test_an_http_error_carries_the_fault(monkeypatch):
    import urllib.error

    fault = f"""<env:Envelope xmlns:env="{tedb.SOAP}"><env:Body><env:Fault>
      <faultstring>Validation failed</faultstring></env:Fault></env:Body></env:Envelope>"""

    def urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 500, "Internal Server Error", {}, BytesIO(fault.encode())
        )

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    with pytest.raises(tedb.TedbUnavailable, match="Validation failed"):
        tedb.fetch_rates(["AT"], ON)


def test_malformed_answers_are_refused():
    with pytest.raises(tedb.TedbUnavailable):
        tedb.parse_rates(b"<html>maintenance</html>")
    with pytest.raises(tedb.TedbUnavailable):
        tedb.parse_rates(b"not xml")


def test_the_command_reports_a_match(monkeypatch):
    monkeypatch.setattr(
        tedb, "fetch_rates", lambda countries, on, timeout: tedb.parse_rates(RECORDED.read_bytes())
    )
    out = StringIO()
    call_command(
        "xrechnung_vat_rates", "--date", "2026-12-04", "--country", "AT",
        "--country", "GR", stdout=out,
    )
    assert "matches TEDB for 2 member states on 2026-12-04" in out.getvalue()


def test_the_command_fails_on_a_difference(monkeypatch):
    monkeypatch.setattr(
        tedb,
        "fetch_rates",
        lambda countries, on, timeout: {"AT": (rates("21"), rates("4.9", "10", "13"))},
    )
    out = StringIO()
    with pytest.raises(CommandError, match="1 difference"):
        call_command("xrechnung_vat_rates", "--country", "AT", stdout=out)
    assert "AT: standard rate differs" in out.getvalue()


def test_the_command_refuses_countries_outside_tedb():
    with pytest.raises(CommandError, match="EU member states only, not CH"):
        call_command("xrechnung_vat_rates", "--country", "CH")


def test_a_country_tedb_leaves_out_is_reported(monkeypatch):
    monkeypatch.setattr(tedb, "fetch_rates", lambda countries, on, timeout: {})
    (difference,) = tedb.check(ON, countries=["AT"])
    assert difference.kind == "absent"
