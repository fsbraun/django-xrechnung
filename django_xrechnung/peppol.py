"""What sending an issued Peppol invoice takes, and the interface a sender meets.

This app issues Peppol BIS Billing 3.0 invoices; it does not send them. Sending
goes through a Peppol access point: a certified service that looks the receiver
up in the Peppol directory and delivers over AS4. Running one is a product of its
own, so a host contracts an access point provider and connects its API.

What every provider's API asks for is the same handful of values, and this module
derives them from an issued invoice: the sender and receiver participant
identifiers, the document type and process identifiers, and the exact bytes that
were validated. :func:`envelope` builds them; a host's :class:`Transport` hands
them to the provider.

Nothing here talks to the network, and nothing in the app calls a transport. A
host sends from its own worker, after ``invoice_finalized`` has recorded that
there is something to send: see ``django_xrechnung.hooks`` for why the hook itself
is no place for it.
"""

import hashlib
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

from .profiles import PEPPOL_ID

#: The identifier scheme of every Peppol participant (Peppol Policy for use of
#: identifiers, POLICY 1).
PARTICIPANT_SCHEME = "iso6523-actorid-upis"
DOCUMENT_TYPE_SCHEME = "busdox-docid-qns"
PROCESS_SCHEME = "cenbii-procid-ubl"
#: BT-23, which the UBL output already declares as its ProfileID.
PROCESS = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
DOCUMENT_TYPES = {
    "Invoice": (
        "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2::Invoice"
        f"##{PEPPOL_ID}::2.1"
    ),
    "CreditNote": (
        "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2::CreditNote"
        f"##{PEPPOL_ID}::2.1"
    ),
}


@dataclass(frozen=True)
class Envelope:
    """One issued invoice, addressed for an access point."""

    invoice_number: str
    #: Participant identifiers without their scheme, as ``0204:991-33333TEST-33``.
    #: Peppol compares them case-insensitively.
    sender: str
    receiver: str
    document_type: str
    process: str
    #: The issued XML, byte for byte the document the validator accepted.
    document: bytes
    sha256: str

    @property
    def sender_id(self):
        """The sender with its scheme, as some APIs want it."""
        return f"{PARTICIPANT_SCHEME}::{self.sender}"

    @property
    def receiver_id(self):
        return f"{PARTICIPANT_SCHEME}::{self.receiver}"


def envelope(invoice):
    """The envelope for an issued Peppol invoice.

    Refuses a draft and an invoice issued in another format: there is nothing an
    access point could deliver for them.
    """
    from .artifacts import read_artifact

    if invoice.status != "finalized":
        raise ValueError("Only an issued invoice can be sent.")
    if invoice.xml_profile != "peppol_bis_3":
        raise ValueError("Only an invoice issued as Peppol BIS Billing 3.0 can be sent.")
    document = read_artifact(invoice.xml)
    if hashlib.sha256(document).hexdigest() != invoice.evidence.get("xml_sha256"):
        # The stored file is not the one that was validated and recorded.
        raise ValueError("The stored XML does not match the issued invoice.")
    return Envelope(
        invoice_number=invoice.invoice_number,
        sender=f"{invoice.supplier_endpoint_scheme}:{invoice.supplier_endpoint}",
        receiver=f"{invoice.buyer_endpoint_scheme}:{invoice.buyer_endpoint}",
        document_type=DOCUMENT_TYPES["CreditNote" if invoice.is_credit_note else "Invoice"],
        process=PROCESS,
        document=document,
        sha256=invoice.evidence["xml_sha256"],
    )


@runtime_checkable
class Transport(Protocol):
    """A host's connection to its access point provider.

    ``send`` hands one envelope over and returns the provider's identifier for
    the transmission. It raises when the provider did not take the document, so a
    worker can retry; an access point's own retries and delivery happen after.

    ``status`` asks the provider what became of a transmission and returns its
    answer as text, such as "delivered" or a rejection reason. Providers word
    this differently, so the app does not interpret it.
    """

    def send(self, envelope: Envelope) -> str: ...

    def status(self, transmission_id: str) -> str: ...


def get_transport(settings=None):
    """The transport the ``PEPPOL_TRANSPORT`` setting names, ready to use."""
    from .config import config

    settings = config.snapshot() if settings is None else settings
    path = settings.get("PEPPOL_TRANSPORT", "")
    if not path:
        raise ImproperlyConfigured(
            "Set DJANGO_XRECHNUNG['PEPPOL_TRANSPORT'] to the dotted path of a "
            "Transport class to send Peppol invoices."
        )
    transport = import_string(path)()
    if not isinstance(transport, Transport):
        raise ImproperlyConfigured(f"{path} does not implement send() and status().")
    return transport
