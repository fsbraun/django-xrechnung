Give users access to invoices
=============================

For staff working in admin, grant the standard invoice view, add, change, and
delete permissions according to their tasks. Lines are part of the invoice: the
invoice permissions cover them, in the admin, the JSON API and the services, and
the separate line-item permissions are not needed for editing an invoice. Also
grant ``django_xrechnung.finalize_xrechnunginvoice`` to users allowed to issue
invoices. Finalization requires invoice change permission as well.

New admin invoices belong to their creator. Every supplied HTML, JSON, XML, and
PDF view requires ``django_xrechnung.view_xrechnunginvoice`` and limits ordinary
users to invoices they own or whose seller they belong to. See
:doc:`multiple-sellers` for seller membership. Grant
``django_xrechnung.manage_all_invoices`` to
administrators who need access across owners, including unassigned invoices;
normal model permissions still apply. Superusers have all these permissions.

The same rule decides what a user may *reference* on a draft. The admin and the
JSON API offer only active sellers the user belongs to, number series of those
sellers plus the legacy series, and finalized invoices the user can see as the
invoice a correction adjusts. Both use the querysets
``SellerProfile.objects.usable_by(user)``,
``InvoiceNumberSeries.objects.usable_by(user)`` and
``XRechnungInvoice.objects.adjustable_by(user)``; use them too when you let users
choose these in your own views. Independently of the user, a number series always
has to belong to the invoice's seller.

For your own views, ``django_xrechnung.policy`` names the permission sets every
supplied view uses (``VIEW``, ``CREATE``, ``EDIT``, ``FINALIZE``, ``ADJUST``) and
checks them the same way; see :doc:`../reference/python-api`.

To issue an invoice in admin, add its parties and payment details, add lines
inline, then follow **Review and finalize invoice** and submit **Validate and
finalize**. The review page lists what is still missing before that will succeed,
checked without running the validator, so a draft can be completed in one pass.
The list action **Validate and finalize selected invoices** also supports issuance,
for up to twenty invoices at a time: each one is validated and rendered while the
request is open. Errors leave the affected invoice as a draft.

For receipts, users see their own inboxes and the documents and attempts inside
them. Seller membership does not grant inbox access. Grant
``django_xrechnung.manage_all_inboxes`` to someone who
works a shared mailbox across owners, alongside the ordinary view permissions,
which still apply. Superusers have it.

For custom views or background jobs, check authorization before calling the
Python services. These services are trusted integration points and do not check
the calling user's permissions. The ownership model does not implement
organization-level multi-tenancy.
