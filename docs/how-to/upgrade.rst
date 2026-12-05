Upgrade an existing installation
================================

From 0.6.0 to 0.7.0 (2026-12-05)
--------------------------------

Back up the database before applying migrations ``0033`` to ``0036``. They add
fields and widen choices, change no stored values, and leave issued XML, PDFs and
validation evidence untouched.

1. Run ``python manage.py migrate``.
2. If you override the PDF template, compare it with the bundled one. Numbers and
   dates now arrive formatted for the document language (``1.234,50`` and
   ``09.09.2026`` in German), so remove any formatting your copy applies, and
   take the heading, the address lines and the dates from the new ``title``,
   ``supplier_address``, ``buyer_address``, ``delivery_address`` and ``dates``;
   see :doc:`customize-pdf`. Check direct debit and card invoices too: the
   bundled template now shows their own payment details.
3. Factur-X hybrids are now issued without Java unless ``VERAPDF_JAR`` is set.
   Projects that set it are checked as before. To keep requiring veraPDF, set
   ``PDFA_CHECK`` to ``"verapdf"``; see :ref:`pdfa-check`.
4. To issue or receive Peppol invoices, rerun ``python -m django_xrechnung.kosit
   DIRECTORY`` (add ``--rules-only`` for the Java-free backend) and point
   ``KOSIT_HOME`` at the new installation. An installation from 0.6 keeps
   validating XRechnung and Factur-X. See :doc:`peppol`.
5. Review code that relied on German-only checks. VAT IDs, postcodes and IBANs
   are now checked against their own country's format, and XRechnung's own rules
   apply to XRechnung output only. A standard rate other than 7 or 19 percent is a
   warning instead of an error.

Reversing these migrations changes no data, but 0.6.0 refuses the new countries,
currencies, schemes, categories, languages and the Peppol profile, so drafts using
them cannot be issued after a downgrade. Restore a tested backup rather than
downgrading after using the new features.

From 0.3.0 to 0.4.0 (2026-10-03)
--------------------------------

Back up the database before applying migrations ``0030`` and ``0031``. They change
no stored values and leave issued XML, PDFs and validation evidence untouched.

1. Run ``python manage.py migrate``. Migration ``0030`` turns
   ``supplier_endpoint`` and ``buyer_endpoint`` from email fields into text
   fields, on invoices and seller profiles, and widens the unit code check to the
   full UN/ECE lists. Migration ``0031`` adds the cash discount table.
2. Review code that relied on the address fields being ``EmailField``\ s. Model
   forms now render a text input. Email addresses are still validated when the
   scheme is ``EM``, through ``clean()`` rather than the field; see
   :doc:`electronic-addresses`.
3. If your code posts the invoice admin form directly, add the management form
   of the new cash discount inline (``cash_discounts-TOTAL_FORMS`` and its
   siblings), as for the other inlines. Browsers send it on their own.
4. If you override the PDF template, consider printing ``line.unit_label``
   instead of ``line.unit_code`` and the new ``discounts``; see
   :doc:`customize-pdf`. Your template keeps working unchanged.
5. Check the user your integration calls the JSON write API as. It may now only
   set a ``seller`` it belongs to (or any, with ``manage_all_invoices``), a
   ``series`` of such a seller, and a ``preceding_invoice`` it can see; anything
   else returns ``400``. Grant the missing seller memberships before upgrading.
   In the admin, the number series choice is limited the same way. Drafts whose
   series belongs to a different seller than the draft itself can no longer be
   finalized; assign the matching series. See :doc:`permissions`.
6. XRechnung drafts whose payment terms contain a line starting with ``#``, or text
   between two ``#``, are now refused with an explanation at finalization. The
   validator rejected them before as well (BR-DE-18), with a less clear message.

Reversing ``0031`` drops cash discounts. Reversing ``0030`` changes nothing in
the database, but 0.3.0 refuses to validate stored addresses that are not email
addresses and unit codes outside its four, so drafts using them cannot be issued
after a downgrade. Restore a tested backup rather than downgrading after using
the new features.

From 0.2.0 to 0.3.0 (2026-10-02)
--------------------------------

Back up both the database and artifact storage, and test the upgrade on a copy of
your deployment before applying migrations ``0012``–``0029``. These migrations add
invoice data and integration features without regenerating issued XML, PDFs or
validation evidence.

1. Run ``python manage.py migrate`` with your deployment's settings. The new
   tables cover line allowances, seller profiles, instalments, attachments,
   numbering and API request keys. Other migrations add payment, reference,
   provenance, VAT-category and document-language fields.
2. Review seller assignments. Migration ``0014`` creates a profile when
   ``DJANGO_XRECHNUNG['SELLER_DEFAULTS']`` supplies a seller name, but leaves
   existing invoices and inboxes unassigned. Map records explicitly after
   verifying which legal entity they belong to; see :doc:`multiple-sellers`.
   Seller membership also grants outbound invoice visibility, alongside ownership
   and the existing manage-all permissions.
3. Review any code that looks up an invoice by ``invoice_number`` alone.
   Nonblank numbers are now unique within a series; separate series can reuse
   the same number. Use the invoice primary key or the series and number
   together. Migration ``0024`` places existing numbered invoices in a
   ``LEGACY`` series without changing their numbers or assigning a seller.
   Unnumbered drafts are allowed; nonblank numbers without a series remain
   unique among invoices without a series.
4. If you want automatic numbering, configure a seller's default series before
   creating drafts with blank numbers. Manually supplied numbers remain
   supported. Use PostgreSQL for concurrent issuance; see :doc:`numbering`.
5. Review PDF overrides and document languages. Migration ``0029`` sets
   ``document_locale`` to ``de`` on existing invoices. New drafts can use any
   document language; see :doc:`customize-pdf`. Since the document languages
   were added, numbers and dates reach the template already formatted for the
   document language, so a copied template must not format them again. Stored
   PDFs keep their original bytes.
6. If using the new :doc:`JSON write endpoints <../reference/http-api>`, grant
   the required invoice permissions and retain session authentication and CSRF
   protection. Apply migration ``0028`` before using creation idempotency keys.

Reversing these migrations drops the new fields and tables, including line
provenance, API request keys and numbering counters. After numbers have been
reused across series, restoring the earlier global uniqueness constraint can
also fail. For rollback after using the new features, restore a tested,
consistent database and storage backup with the matching application version;
do not treat unapplying migrations as a lossless downgrade.

From 0.1.0 and prototype installations
--------------------------------------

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

Migration ``0010`` moves issued documents and received originals out of the
database into a Django storage. The blob columns are renamed aside, every document
is written to the storage configured by ``ARTIFACTS`` (by default ``MEDIA_ROOT``
under ``xrechnung/{kind}/{year}/``), and only then are the columns dropped, so no
document is lost. Reversing ``0010`` copies the files back into the columns; it
does not delete them from storage, because an invoice or receipt may be the only
record of one. Configure ``ARTIFACTS`` **before** migrating if the default location
is not where these documents belong: the migration writes to whatever is configured
when it runs, and re-configuring afterwards does not move what was already written.
Back up both the database and the storage before and after.

Code reading ``invoice.xml_content`` or ``invoice.pdf_content`` keeps working; both
are read-only properties over the stored files now. Code reading
``bytes(receipt.original)``, ``bytes(attempt.report)`` or ``attempt.extracted_xml``
directly must use ``django_xrechnung.artifacts.read_artifact()`` instead, which
reopens the file so repeated reads return the same bytes. A download of a document
whose file is missing from storage answers ``410 Gone`` rather than an error page.
See :doc:`retention` for moving and retiring stored documents.

PDF template overrides receive frozen invoice values instead of a live ORM model;
field access and choice display labels remain available. Replace related-object
queries or model-method calls in overrides with the supplied values. The existing
``render_ubl(invoice, lines, totals)``, ``render_pdf(invoice, lines, totals)`` and
``validate_xml(xml)`` calling conventions remain supported. Finalization now uses
bounded POSIX validation workers for every output syntax.
