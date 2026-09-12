Upgrade prototype data
======================

Back up your database before deploying and running ``python manage.py migrate``.
Migration ``0002`` preserves existing records and XML, marks invoices as drafts,
and leaves their owner unassigned. Historical manually entered totals are not
silently recalculated.

Using an account with ``manage_all_invoices`` and the required model permissions:

1. Assign owners to existing invoices.
2. Fill the required party, contact, service-date, buyer-reference, and payment fields.
3. Move seller VAT IDs formerly stored in ``supplier_tax_id`` to ``supplier_vat_id``.
   The former field represents national tax registration. Use ``buyer_vat_id``
   for buyer VAT IDs; legacy ``buyer_tax_id`` is retained but not exported as VAT.
4. Save each line to recalculate its amount, then save the invoice to recalculate totals.
5. Review and finalize each invoice that should be issued through the new workflow.

Legacy XML is not treated as validated and cannot be downloaded until finalization.
Mixed VAT rates and seller defaults require no additional migration beyond the
current supplied migrations.

Migration ``0003`` adds credit-note and corrected-invoice types, a nullable
preceding-invoice reference, and an adjustment reason. Run migrations before
using the adjustment workflow. Existing document types, artifacts, and statuses
are unchanged.

Migration ``0004`` adds ``tax_exemption_reason`` and E/AE line categories. Existing
lines remain standard-rated and existing finalized documents stay unchanged.
Apply the migration before using exemptions and reverse charge.

Migration ``0005`` adds inboxes, immutable received documents, and validation
attempts. It does not alter existing outbound invoices or their artifacts. Run
it before calling the receipt services. Reversing this migration drops inbound
evidence tables; retain database backups and do not unapply it to a populated
receipt store.

Migration ``0006`` adds extracted XML bytes and hashes to validation attempts.
Existing receipts and reports remain unchanged; old attempts have empty extraction
fields. Install the optional ``inbound`` extra and explicitly retry a receipt to
produce new extraction/validation evidence. Reversing ``0006`` discards extracted
XML evidence; back up the database before changing the migration state.

Migration ``0007`` adds immutable parsed-value and reconciliation snapshots. Old
attempts retain empty snapshots and their original outcomes; use explicit retry
to parse previously received invoices. Install the ``inbound`` extra for CII parsing.

Migration ``0008`` adds translated field and model labels. It changes no stored
data: only the names the admin and forms display.

Migration ``0009`` adds output selections and issuance evidence. Existing documents
keep UBL/XRechnung/plain-PDF selections; finalized records are marked
``legacy-unattested``. Original XML, PDF and reports are unchanged, and no historical
hash or hybrid conformance is invented. New issuance records hashes and evidence.
Reversing ``0009`` drops the format selections, hashes and the hybrid report. Once you
have issued CII or hybrid documents, retain this schema and use a tested backup
restore procedure when rolling back the application.

PDF template overrides receive frozen invoice values instead of a live ORM model;
field access and choice display labels remain available. Replace related-object
queries or model-method calls in overrides with the supplied values. The existing
``render_ubl(invoice, lines, totals)``, ``render_pdf(invoice, lines, totals)`` and
``validate_xml(xml)`` calling conventions remain supported. Finalization now uses
bounded POSIX validation workers for every output syntax.
