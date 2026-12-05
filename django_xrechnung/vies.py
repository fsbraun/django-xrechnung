"""A VAT ID check against the European Commission's VIES service.

Nothing calls this unless a host names it in the ``VAT_ID_CHECK`` setting:
checking sends the buyer's VAT ID, and the seller's, to an external service, which
is the host's decision to make. Any callable with the same signature works in its
place, for example one that goes through a host's own HTTP client or proxy.

A check function takes the VAT ID to check and the seller's VAT ID as
``requester_vat_id``, and returns a mapping with at least ``valid``. It may add
``name``, ``address`` and ``request_identifier``; the last is the consultation
number some tax authorities accept as proof that the ID was checked. It raises
:class:`VatCheckUnavailable` when it cannot give an answer, which is different
from answering "invalid".
"""

import json
import urllib.request

VIES_URL = "https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number"


class VatCheckUnavailable(Exception):
    """The check service gave no answer; the ID is neither valid nor invalid."""


def check_vat_id(vat_id, *, requester_vat_id="", timeout=15):
    """Ask VIES whether ``vat_id`` is valid. Northern Ireland uses XI, Greece EL."""
    body = {"countryCode": vat_id[:2], "vatNumber": vat_id[2:]}
    # With the requester's own EU VAT ID, VIES returns a consultation number.
    if requester_vat_id[:2].isalpha() and len(requester_vat_id) > 2:
        body["requesterMemberStateCode"] = requester_vat_id[:2]
        body["requesterNumber"] = requester_vat_id[2:]
    request = urllib.request.Request(
        VIES_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        # A fixed https URL, never one taken from input.
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
            data = json.load(response)
    except (OSError, ValueError) as exc:
        raise VatCheckUnavailable(str(exc)) from exc
    if "valid" not in data:
        # VIES reports an unavailable member state service as an error object,
        # for example MS_UNAVAILABLE or MS_MAX_CONCURRENT_REQ; both pass in time.
        codes = [
            str(wrapper.get("error", wrapper))
            for wrapper in data.get("errorWrappers") or []
        ] or [str(data.get("userError") or "no answer")]
        raise VatCheckUnavailable(f"VIES: {', '.join(codes)}; try again later")
    return {
        "valid": bool(data["valid"]),
        "name": (data.get("name") or "").strip("- "),
        "address": (data.get("address") or "").strip("- "),
        "request_identifier": data.get("requestIdentifier") or "",
    }
