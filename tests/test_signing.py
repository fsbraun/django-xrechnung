"""Detached XAdES signatures over issued XML (optional, off by default)."""

import base64
import hashlib
from datetime import datetime, timedelta, timezone
from io import StringIO

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.urls import reverse
from lxml import etree

from django_xrechnung.artifacts import read_artifact
from django_xrechnung.checks import check_configuration
from django_xrechnung.retention import retire
from django_xrechnung.services import finalize_invoice
from django_xrechnung.signing import (
    SignatureError,
    Signer,
    verify_detached,
    verify_invoice,
)
from tests.validation_helpers import accepted_validation

pytest.importorskip("signxml")

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec, rsa  # noqa: E402
from cryptography.hazmat.primitives.serialization import (  # noqa: E402
    BestAvailableEncryption,
    pkcs12,
)
from cryptography.x509.oid import NameOID  # noqa: E402

pytestmark = pytest.mark.django_db

DS = "{http://www.w3.org/2000/09/xmldsig#}"
PASSWORD = "geheim"


@pytest.fixture
def accepted(monkeypatch):
    monkeypatch.setattr(
        "django_xrechnung.validation.validate_generated", accepted_validation
    )


def make_certificate(key, *, days=(-1, 365)):
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Müller & Söhne GmbH")])
    now = datetime.now(timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(0x1234)
        .not_valid_before(now + timedelta(days=days[0]))
        .not_valid_after(now + timedelta(days=days[1]))
        .sign(key, hashes.SHA256())
    )


@pytest.fixture
def keystore(tmp_path):
    """Write a PKCS#12 file and return a function that does it again with changes."""

    def write(*, key=None, certificate=None, days=(-1, 365), name="signer.p12"):
        key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
        certificate = certificate or make_certificate(key, days=days)
        path = tmp_path / name
        path.write_bytes(
            pkcs12.serialize_key_and_certificates(
                b"signer",
                key,
                certificate,
                None,
                BestAvailableEncryption(PASSWORD.encode()),
            )
        )
        return path

    return write


def signing(settings, path, **options):
    settings.DJANGO_XRECHNUNG = {
        **settings.DJANGO_XRECHNUNG,
        "SIGNING": {
            "BACKEND": "django_xrechnung.signing.PKCS12Signer",
            "OPTIONS": {"PATH": str(path), "PASSWORD": PASSWORD, **options},
        },
    }


def test_unsigned_by_default(invoice, accepted):
    issued = finalize_invoice(invoice)
    assert not issued.signature
    assert issued.signature_sha256 == ""
    assert "signature" not in issued.evidence


@pytest.mark.parametrize("syntax", ["ubl", "cii"])
def test_issued_xml_is_signed_without_being_changed(
    invoice, accepted, settings, keystore, syntax
):
    if syntax == "cii":
        pytest.importorskip("drafthorse")
        invoice.xml_syntax = "cii"
        invoice.save()
    signing(settings, keystore())

    issued = finalize_invoice(invoice)

    xml = read_artifact(issued.xml)
    signature = read_artifact(issued.signature)
    # Detached: the XML is what was validated, and its hash still says so.
    assert issued.xml_sha256 == hashlib.sha256(xml).hexdigest()
    assert b"Signature" not in xml
    assert issued.signature_sha256 == hashlib.sha256(signature).hexdigest()
    recorded = issued.evidence["signature"]
    assert recorded["format"] == "XAdES-BES"
    assert recorded["packaging"] == "detached"
    assert recorded["sha256"] == issued.signature_sha256
    assert "Müller" in recorded["certificate_subject"]
    assert recorded["certificate_serial"] == "1234"
    # It refers to the XML by the name the XML downloads as.
    reference = etree.fromstring(signature).find(f".//{DS}Reference")
    assert reference.get("URI") == f"invoice_{issued.pk}.xml" == recorded["reference"]
    assert verify_invoice(issued) == recorded


def test_ec_keys_sign_too(invoice, accepted, settings, keystore):
    signing(settings, keystore(key=ec.generate_private_key(ec.SECP256R1())))
    issued = finalize_invoice(invoice)
    assert verify_invoice(issued)


def test_ec_key_wrapper_signs_too():
    from django_xrechnung.signing import check_signer, sign_detached

    class RemoteKey:
        """Expose the public key while delegating signing to a private key."""

        def __init__(self, key):
            self._key = key
            self.curve = key.curve
            self.key_size = key.key_size

        def public_key(self):
            return self._key.public_key()

        def sign(self, data, signature_algorithm):
            return self._key.sign(data, signature_algorithm)

    class RemoteSigner(Signer):
        def __init__(self):
            key = ec.generate_private_key(ec.SECP256R1())
            self._key = RemoteKey(key)
            self._certificate = make_certificate(key)

        def key(self):
            return self._key

        def certificates(self):
            return [self._certificate]

    signer = RemoteSigner()
    check_signer(signer)
    xml = b"<invoice/>"
    signature, _ = sign_detached(xml, signer=signer, reference="invoice.xml")
    method = etree.fromstring(signature).find(f".//{DS}SignatureMethod")
    assert method.get("Algorithm") == "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256"
    verify_detached(signature, xml, certificate=signer.certificates()[0])


def test_a_changed_document_no_longer_verifies(invoice, accepted, settings, keystore):
    signing(settings, keystore())
    issued = finalize_invoice(invoice)
    embedded = etree.fromstring(read_artifact(issued.signature)).find(
        f".//{DS}X509Certificate"
    )
    certificate = x509.load_der_x509_certificate(base64.b64decode(embedded.text))
    xml = read_artifact(issued.xml)
    tampered = xml.replace(issued.invoice_number.encode(), b"FORGED-1", 1)
    assert tampered != xml
    with pytest.raises(SignatureError, match="Digest mismatch"):
        verify_detached(
            read_artifact(issued.signature), tampered, certificate=certificate
        )


def test_a_replaced_signature_file_is_noticed(invoice, accepted, settings, keystore):
    signing(settings, keystore())
    issued = finalize_invoice(invoice)
    with issued.signature.storage.open(issued.signature.name, "wb") as handle:
        handle.write(read_artifact(issued.signature) + b"\n")
    with pytest.raises(SignatureError, match="not the one issued"):
        verify_invoice(issued)


def test_verifying_an_unsigned_invoice_says_so(invoice, accepted):
    with pytest.raises(SignatureError, match="without a signature"):
        verify_invoice(finalize_invoice(invoice))


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"PASSWORD": "falsch"}, "is the password right"),
        ({"PATH": "/nonexistent/signer.p12"}, "cannot read"),
        ({"PASSWORD_ENV": "XRECHNUNG_TEST_UNSET"}, "is not set"),
        ({"UNKNOWN": 1}, "do not fit"),
    ],
)
def test_a_broken_signer_keeps_the_draft(
    invoice, accepted, settings, keystore, change, message
):
    signing(settings, keystore(), **change)
    with pytest.raises(ImproperlyConfigured, match=message):
        finalize_invoice(invoice)
    invoice.refresh_from_db()
    assert invoice.status == "draft"
    assert not invoice.xml


@pytest.mark.parametrize(
    ("days", "message"), [((-30, -1), "not valid now"), ((1, 30), "not valid now")]
)
def test_certificates_out_of_date_are_refused(
    invoice, accepted, settings, keystore, days, message
):
    signing(settings, keystore(days=days))
    with pytest.raises(ImproperlyConfigured, match=message):
        finalize_invoice(invoice)


class MismatchedSigner(Signer):
    """A host backend gone wrong: the key is not the certificate's."""

    def __init__(self):
        self._certificate = make_certificate(
            rsa.generate_private_key(public_exponent=65537, key_size=2048)
        )
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def key(self):
        return self._key

    def certificates(self):
        return [self._certificate]


def test_a_key_must_belong_to_its_certificate(invoice, accepted, settings):
    settings.DJANGO_XRECHNUNG = {
        **settings.DJANGO_XRECHNUNG,
        "SIGNING": {"BACKEND": "tests.test_signing.MismatchedSigner"},
    }
    with pytest.raises(ImproperlyConfigured, match="does not belong"):
        finalize_invoice(invoice)


def test_password_from_the_environment(
    invoice, accepted, settings, keystore, monkeypatch
):
    monkeypatch.setenv("XRECHNUNG_TEST_SIGNING_PASSWORD", PASSWORD)
    signing(
        settings,
        keystore(),
        PASSWORD=None,
        PASSWORD_ENV="XRECHNUNG_TEST_SIGNING_PASSWORD",
    )
    assert finalize_invoice(invoice).signature_sha256


@pytest.mark.parametrize(
    ("supplied", "message"),
    [
        ("yes", "must be a mapping"),
        ({"MODE": "enveloped"}, "Unsupported SIGNING keys"),
        ({"BACKEND": "no.such.Signer"}, "cannot be imported"),
        ({"BACKEND": "x", "OPTIONS": []}, "OPTIONS'] must be a mapping"),
    ],
)
def test_configuration_is_checked_at_startup(settings, supplied, message):
    settings.DJANGO_XRECHNUNG = {"SIGNING": supplied}
    errors = [e for e in check_configuration(None) if e.id == "django_xrechnung.E009"]
    assert len(errors) == 1 and message in errors[0].msg


def test_a_missing_package_is_reported_with_the_extra(settings, monkeypatch, keystore):
    signing(settings, keystore())
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    errors = [e for e in check_configuration(None) if e.id == "django_xrechnung.E009"]
    assert "django-xrechnung[signing]" in errors[0].msg


def test_signature_downloads_next_to_the_xml(
    client, accountant, invoice, accepted, settings, keystore
):
    signing(settings, keystore())
    issued = finalize_invoice(invoice)
    client.force_login(accountant)
    response = client.get(
        reverse("django_xrechnung:api_invoice_signature", args=[issued.pk])
    )
    assert response.status_code == 200
    assert response["Content-Type"] == "application/xml"
    assert (
        f'filename="invoice_{issued.pk}.signature.xml"'
        in response["Content-Disposition"]
    )
    assert b"".join(response.streaming_content) == read_artifact(issued.signature)
    xml = client.get(reverse("django_xrechnung:api_invoice_xml", args=[issued.pk]))
    assert (
        f'filename="{issued.evidence["signature"]["reference"]}"'
        in xml["Content-Disposition"]
    )
    detail = client.get(
        reverse("django_xrechnung:api_invoice_detail", args=[issued.pk])
    )
    assert detail.json()["signature_sha256"] == issued.signature_sha256


def test_an_unsigned_invoice_has_no_signature_to_download(
    client, accountant, invoice, accepted
):
    issued = finalize_invoice(invoice)
    client.force_login(accountant)
    response = client.get(
        reverse("django_xrechnung:api_invoice_signature", args=[issued.pk])
    )
    assert response.status_code == 404


def test_retention_retires_the_signature_too(invoice, accepted, settings, keystore):
    signing(settings, keystore())
    issued = finalize_invoice(invoice)
    name = issued.signature.name
    assert retire(issued) == 4
    assert not issued.signature.storage.exists(name)


def test_the_signature_cannot_be_edited_after_issuance(
    invoice, accepted, settings, keystore
):
    from django.core.exceptions import ValidationError

    signing(settings, keystore())
    issued = finalize_invoice(invoice)
    issued.signature_sha256 = "0" * 64
    with pytest.raises(ValidationError):
        issued.save()


def test_doctor_signs_a_probe(settings, keystore):
    signing(settings, keystore())
    out = StringIO()
    try:
        call_command("xrechnung_doctor", "--skip-pdf", stdout=out, stderr=StringIO())
    except Exception:  # noqa: BLE001  (no validator here; only the signing line matters)
        pass
    line = next(row for row in out.getvalue().splitlines() if "Signing (XAdES)" in row)
    assert "OK" in line and "Müller" in line


def test_doctor_warns_before_the_certificate_expires(settings, keystore):
    signing(settings, keystore(days=(-1, 10)))
    out = StringIO()
    try:
        call_command("xrechnung_doctor", "--skip-pdf", stdout=out, stderr=StringIO())
    except Exception:  # noqa: BLE001
        pass
    assert "Renew the signing certificate" in out.getvalue()
