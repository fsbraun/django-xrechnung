"""Detached XAdES signatures over issued invoice XML.

Off unless ``DJANGO_XRECHNUNG["SIGNING"]`` names a backend. German law does not
require an e-invoice to be signed; this is for archives, customers or other
jurisdictions that ask for one.

The signature is **detached**: a separate ``ds:Signature`` document that refers to
the invoice by name and digest. The invoice bytes stay exactly as the validator
accepted them, so ``xml_sha256`` and the validation evidence keep meaning what
they meant, and CII, whose schema has no place for a signature, is signed the same
way as UBL.

The private key is reached only through a :class:`Signer`. The bundled
:class:`PKCS12Signer` reads a ``.p12`` file. A host with an HSM or a remote
signing service implements its own, returning a ``cryptography`` private-key
object whose ``sign()`` delegates to wherever the key really lives.
"""

import base64
import hashlib
import os
from datetime import datetime, timezone

from django.core.exceptions import ImproperlyConfigured
from django.utils.module_loading import import_string

INSTALL_HINT = "Install it with: pip install 'django-xrechnung[signing]'"
SIGNING_KEYS = {"BACKEND", "OPTIONS"}


class SignatureError(Exception):
    """A signature does not verify against the document it claims to sign."""


class Signer:
    """Where the signing key and its certificate come from.

    ``key()`` returns a ``cryptography`` RSA or EC private key, or any object that
    implements that interface. ``certificates()`` returns the signing certificate
    first, followed by any intermediates that should travel with the signature.
    """

    def key(self):
        raise NotImplementedError

    def certificates(self):
        raise NotImplementedError


class PKCS12Signer(Signer):
    """A key and certificate chain from a PKCS#12 file.

    ``PATH`` is the file. The password comes from the environment variable named by
    ``PASSWORD_ENV``, so it does not have to be written into settings, or from
    ``PASSWORD`` directly.
    """

    def __init__(self, PATH, PASSWORD=None, PASSWORD_ENV=None):
        from cryptography.hazmat.primitives.serialization import pkcs12

        if PASSWORD_ENV:
            if PASSWORD_ENV not in os.environ:
                raise ImproperlyConfigured(
                    f"SIGNING: the environment variable {PASSWORD_ENV} is not set."
                )
            PASSWORD = os.environ[PASSWORD_ENV]
        try:
            with open(PATH, "rb") as stream:
                data = stream.read()
        except OSError as exc:
            raise ImproperlyConfigured(
                f"SIGNING: cannot read the PKCS#12 file {PATH}"
            ) from exc
        try:
            key, certificate, chain = pkcs12.load_key_and_certificates(
                data, PASSWORD.encode() if isinstance(PASSWORD, str) else PASSWORD
            )
        except ValueError as exc:
            raise ImproperlyConfigured(
                f"SIGNING: cannot open {PATH}; is the password right?"
            ) from exc
        if key is None or certificate is None:
            raise ImproperlyConfigured(
                f"SIGNING: {PATH} must hold a private key and its certificate."
            )
        self._key = key
        self._certificates = [certificate, *(chain or [])]

    def key(self):
        return self._key

    def certificates(self):
        return list(self._certificates)


def settings(values):
    """The ``SIGNING`` mapping from a configuration snapshot, checked."""
    configured = values.get("SIGNING") or {}
    if not isinstance(configured, dict):
        raise ImproperlyConfigured("SIGNING must be a mapping.")
    unknown = configured.keys() - SIGNING_KEYS
    if unknown:
        raise ImproperlyConfigured(
            "Unsupported SIGNING keys: " + ", ".join(sorted(unknown))
        )
    options = configured.get("OPTIONS", {})
    if not isinstance(options, dict):
        raise ImproperlyConfigured("SIGNING['OPTIONS'] must be a mapping.")
    return {"BACKEND": configured.get("BACKEND", ""), "OPTIONS": options}


def require_signxml():
    # find_spec rather than an import: the system check calls this, and importing
    # signxml costs every manage.py command about a seventh of a second.
    from importlib.util import find_spec

    if find_spec("signxml") is None:
        raise ImproperlyConfigured(
            "Signing invoices needs the signxml package. " + INSTALL_HINT
        )


def get_signer(values):
    """The configured :class:`Signer`, or ``None`` when signing is off.

    Resolved before anything is rendered, so a missing package, a wrong password or
    an expired certificate stops the issuance before a validator run is spent.
    """
    options = settings(values)
    if not options["BACKEND"]:
        return None
    require_signxml()
    try:
        backend = import_string(options["BACKEND"])
    except ImportError as exc:
        raise ImproperlyConfigured(
            f"SIGNING['BACKEND'] cannot be imported: {options['BACKEND']}"
        ) from exc
    try:
        signer = backend(**options["OPTIONS"])
    except TypeError as exc:
        raise ImproperlyConfigured(
            f"SIGNING['OPTIONS'] do not fit {options['BACKEND']}: {exc}"
        ) from exc
    check_signer(signer)
    return signer


def check_signer(signer, *, at=None):
    """Refuse a key that does not match its certificate, or a certificate out of date."""
    certificates = signer.certificates()
    if not certificates:
        raise ImproperlyConfigured("SIGNING: the signer returned no certificate.")
    certificate = certificates[0]
    if certificate.public_key().public_numbers() != (
        signer.key().public_key().public_numbers()
    ):
        raise ImproperlyConfigured(
            "SIGNING: the private key does not belong to the signing certificate."
        )
    at = at or datetime.now(timezone.utc)
    if not certificate.not_valid_before_utc <= at <= certificate.not_valid_after_utc:
        raise ImproperlyConfigured(
            "SIGNING: the signing certificate is not valid now (valid "
            f"{certificate.not_valid_before_utc:%Y-%m-%d} to "
            f"{certificate.not_valid_after_utc:%Y-%m-%d})."
        )
    return certificate


def reference_name(invoice):
    """The file name the signature refers to: the name the XML is downloaded as."""
    return f"invoice_{invoice.pk}.xml"


def _fingerprint(certificate):
    from cryptography.hazmat.primitives.serialization import Encoding

    return hashlib.sha256(certificate.public_bytes(Encoding.DER)).hexdigest()


def sign_detached(xml, *, signer, reference, description=""):
    """A detached XAdES-BES signature over ``xml``, and the evidence describing it.

    The signature is verified against the same bytes before it is returned: a
    signer whose key and certificate disagree, or an HSM that signs the wrong thing,
    is found here and not by the recipient.
    """
    from lxml import etree
    from signxml import SignatureConstructionMethod
    from signxml.xades import XAdESDataObjectFormat, XAdESSigner

    certificates = signer.certificates()
    key = signer.key()
    xades = XAdESSigner(
        method=SignatureConstructionMethod.detached,
        signature_algorithm=_signature_method(key),
        data_object_format=XAdESDataObjectFormat(
            Description=description or reference, MimeType="application/xml"
        ),
    )
    element = xades.sign(
        etree.fromstring(xml),
        key=key,
        cert=certificates,
        reference_uri=[reference],
    )
    signature = etree.tostring(element, xml_declaration=True, encoding="UTF-8")
    verify_detached(signature, xml, certificate=certificates[0])
    certificate = certificates[0]
    return signature, {
        "format": "XAdES-BES",
        "packaging": "detached",
        "reference": reference,
        "certificate_sha256": _fingerprint(certificate),
        "certificate_subject": certificate.subject.rfc4514_string(),
        "certificate_issuer": certificate.issuer.rfc4514_string(),
        "certificate_serial": format(certificate.serial_number, "x"),
        "certificate_not_after": certificate.not_valid_after_utc.isoformat(),
        "signing_time": _signing_time(element),
        "signxml": _version("signxml"),
        "sha256": hashlib.sha256(signature).hexdigest(),
    }


def verify_detached(signature, xml, *, certificate):
    """Check that ``signature`` was made over ``xml`` with ``certificate``'s key.

    This proves integrity and which key signed. Whether that certificate is one
    to trust is a separate question this function does not answer.
    """
    from lxml import etree
    from signxml.exceptions import InvalidInput, InvalidSignature
    from signxml.xades import XAdESSignatureConfiguration, XAdESVerifier

    try:
        XAdESVerifier().verify(
            signature,
            x509_cert=certificate,
            uri_resolver=lambda uri: etree.fromstring(xml),
            # The invoice, the signed properties and the key info.
            expect_config=XAdESSignatureConfiguration(expect_references=3),
        )
    except (InvalidInput, InvalidSignature, etree.XMLSyntaxError) as exc:
        raise SignatureError(str(exc)) from exc


def verify_invoice(invoice):
    """Re-check an issued invoice's stored signature against its stored XML.

    The certificate is taken from the signature itself, and accepted only if its
    fingerprint is the one recorded in the evidence at issuance.
    """
    from cryptography import x509
    from lxml import etree

    from .artifacts import read_artifact

    recorded = (invoice.evidence or {}).get("signature")
    if not recorded or not invoice.signature:
        raise SignatureError("This invoice was issued without a signature.")
    signature = read_artifact(invoice.signature)
    if hashlib.sha256(signature).hexdigest() != invoice.signature_sha256:
        raise SignatureError("The stored signature is not the one issued.")
    embedded = etree.fromstring(signature).find(
        ".//{http://www.w3.org/2000/09/xmldsig#}X509Certificate"
    )
    if embedded is None:
        raise SignatureError("The signature carries no certificate.")
    certificate = x509.load_der_x509_certificate(base64.b64decode(embedded.text))
    if _fingerprint(certificate) != recorded["certificate_sha256"]:
        raise SignatureError("The signature names a different certificate.")
    verify_detached(signature, read_artifact(invoice.xml), certificate=certificate)
    return recorded


def _signature_method(key):
    """signxml defaults to RSA-SHA256 whatever the key is, so EC keys say so."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from signxml import SignatureMethod

    if isinstance(key.public_key(), ec.EllipticCurvePublicKey):
        return SignatureMethod.ECDSA_SHA256
    return SignatureMethod.RSA_SHA256


def _signing_time(element):
    found = element.find(".//{http://uri.etsi.org/01903/v1.3.2#}SigningTime")
    return found.text if found is not None else ""


def _version(package):
    from importlib.metadata import version

    return version(package)
