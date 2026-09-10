"""Read-only, versioned JSON values; never outbound model instances.

Selectors use namespace-qualified paths. Every unconsumed XML leaf/attribute is
retained with its path, so tolerant extraction cannot hide unsupported content.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from lxml import etree

NS = {
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
    "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
    "qdt": "urn:un:unece:uncefact:data:standard:QualifiedDataType:100",
    "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
}


class Reader:
    def __init__(self, root):
        self.root = root
        self.used = set()
        self.ambiguous = False

    def nodes(self, node, path):
        return node.findall(path, NS) if node is not None else []

    def value(self, node, path, attribute=None):
        nodes = self.nodes(node, path)
        if len(nodes) > 1:
            self.ambiguous = True
        if not nodes:
            return None
        element = nodes[0]
        self.used.add((element, attribute))
        return element.get(attribute) if attribute else element.text

    def fields(self, node, mapping):
        return {key: self.value(node, path) for key, path in mapping.items()}

    def remaining(self):
        tree = self.root.getroottree()
        result = []
        for node in self.root.iter():
            if not isinstance(node.tag, str):
                continue
            path = tree.getpath(node)
            if (node, None) not in self.used and (
                not len(node) or (node.text or "").strip()
            ):
                result.append({"path": path, "value": node.text, "kind": "element"})
            for attr, value in node.attrib.items():
                if (node, attr) not in self.used:
                    result.append(
                        {
                            "path": path + "/@" + attr,
                            "value": value,
                            "kind": "attribute",
                        }
                    )
        return result


def parse_values(root, syntax):
    read = Reader(root)
    if syntax.startswith("ubl_"):
        values = parse_ubl(read)
    else:
        # Use the maintained CII reader, then project lexical values from the
        # original tree: binding normalization must not erase asserted precision
        # or unknown elements. Never serialize the binding back over the original.
        from drafthorse.models.document import Document

        Document.parse(etree.tostring(root), strict=False)
        values = parse_cii(read)
        values["reader"] = "drafthorse 2025.2.0"
    values["version"] = 1
    values["unsupported_calculation_fields"] = [
        root.getroottree().getpath(node)
        for node in root.iter()
        if isinstance(node.tag, str)
        and (
            etree.QName(node).namespace
            not in set(NS.values())
            | {
                "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
                "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2",
            }
            or (
                (node, None) not in read.used
                and not len(node)
                and any(
                    word in etree.QName(node).localname
                    for word in ("Amount", "Quantity", "Tax", "Currency", "Discount")
                )
                and not (
                    node.tag == "{" + NS["ram"] + "}ChargeAmount"
                    and node.getparent().tag
                    == "{" + NS["ram"] + "}GrossPriceProductTradePrice"
                )
            )
        )
    ]
    values["unmodeled"] = read.remaining()
    values["namespaces"] = {
        key or "default": value for key, value in root.nsmap.items()
    }
    findings = []
    if values["unmodeled"]:
        findings.append(
            "Unmodeled XML fields are preserved in parsed.unmodeled with their paths."
        )
    if read.ambiguous:
        findings.append(
            "Repeated singleton fields are ambiguous; all original values remain in XML/unmodeled fields."
        )
    state, checks = reconcile(values, ambiguous=read.ambiguous)
    if state == "unsupported":
        findings.append("Reconciliation: " + checks["reason"])
    elif state == "rejected":
        findings.append(
            "Reconciliation mismatch; see the asserted/expected amount comparisons."
        )
    return {
        "parsed": values,
        "parsing_state": "rejected" if read.ambiguous else "accepted",
        "reconciliation_state": state,
        "reconciliation": checks,
        "findings": findings,
    }


def parse_ubl(r):
    root = r.root
    credit = etree.QName(root).localname == "CreditNote"
    data = r.fields(
        root,
        {
            "number": "cbc:ID",
            "type": "cbc:CreditNoteTypeCode" if credit else "cbc:InvoiceTypeCode",
            "issue_date": "cbc:IssueDate",
            "currency": "cbc:DocumentCurrencyCode",
            "buyer_reference": "cbc:BuyerReference",
            "due_date": "cbc:DueDate",
            "service_date": "cac:Delivery/cbc:ActualDeliveryDate",
            "profile": "cbc:CustomizationID",
            "business_process": "cbc:ProfileID",
            "note": "cbc:Note",
            "preceding_number": "cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID",
            "preceding_date": "cac:BillingReference/cac:InvoiceDocumentReference/cbc:IssueDate",
        },
    )
    for key, role in [
        ("supplier", "AccountingSupplierParty"),
        ("buyer", "AccountingCustomerParty"),
    ]:
        party = root.find(f"cac:{role}/cac:Party", NS)
        data[key] = r.fields(
            party,
            {
                "name": "cac:PartyLegalEntity/cbc:RegistrationName",
                "identifier": "cac:PartyIdentification/cbc:ID",
                "endpoint": "cbc:EndpointID",
                "street": "cac:PostalAddress/cbc:StreetName",
                "city": "cac:PostalAddress/cbc:CityName",
                "postcode": "cac:PostalAddress/cbc:PostalZone",
                "country": "cac:PostalAddress/cac:Country/cbc:IdentificationCode",
                "contact_name": "cac:Contact/cbc:Name",
                "contact_phone": "cac:Contact/cbc:Telephone",
                "contact_email": "cac:Contact/cbc:ElectronicMail",
            },
        )
        data[key]["endpoint_scheme"] = r.value(party, "cbc:EndpointID", "schemeID")
        data[key]["tax_identifiers"] = [
            r.fields(t, {"value": "cbc:CompanyID", "scheme": "cac:TaxScheme/cbc:ID"})
            for t in r.nodes(party, "cac:PartyTaxScheme")
        ]
    data["payment"] = r.fields(
        root,
        {
            "means": "cac:PaymentMeans/cbc:PaymentMeansCode",
            "reference": "cac:PaymentMeans/cbc:PaymentID",
            "account": "cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:ID",
            "account_name": "cac:PaymentMeans/cac:PayeeFinancialAccount/cbc:Name",
            "terms": "cac:PaymentTerms/cbc:Note",
            "due_date": "cac:PaymentMeans/cbc:PaymentDueDate",
        },
    )
    data["lines"] = []
    for node in r.nodes(root, "cac:CreditNoteLine" if credit else "cac:InvoiceLine"):
        quantity = "cbc:CreditedQuantity" if credit else "cbc:InvoicedQuantity"
        line = r.fields(
            node,
            {
                "id": "cbc:ID",
                "name": "cac:Item/cbc:Name",
                "quantity": quantity,
                "net": "cbc:LineExtensionAmount",
                "price": "cac:Price/cbc:PriceAmount",
                "base_quantity": "cac:Price/cbc:BaseQuantity",
                "category": "cac:Item/cac:ClassifiedTaxCategory/cbc:ID",
                "rate": "cac:Item/cac:ClassifiedTaxCategory/cbc:Percent",
                "tax_scheme": "cac:Item/cac:ClassifiedTaxCategory/cac:TaxScheme/cbc:ID",
            },
        )
        line["unit"] = r.value(node, quantity, "unitCode")
        data["lines"].append(line)
    data["taxes"] = [
        r.fields(
            node,
            {
                "net": "cbc:TaxableAmount",
                "tax": "cbc:TaxAmount",
                "category": "cac:TaxCategory/cbc:ID",
                "rate": "cac:TaxCategory/cbc:Percent",
                "tax_scheme": "cac:TaxCategory/cac:TaxScheme/cbc:ID",
                "exemption_reason": "cac:TaxCategory/cbc:TaxExemptionReason",
                "exemption_reason_code": "cac:TaxCategory/cbc:TaxExemptionReasonCode",
            },
        )
        for node in r.nodes(root, "cac:TaxTotal/cac:TaxSubtotal")
    ]
    data["amounts"] = r.fields(
        root,
        {
            key: "cac:LegalMonetaryTotal/cbc:" + name
            for key, name in {
                "line_net": "LineExtensionAmount",
                "net": "TaxExclusiveAmount",
                "gross": "TaxInclusiveAmount",
                "due": "PayableAmount",
                "prepaid": "PrepaidAmount",
                "rounding": "PayableRoundingAmount",
                "allowance": "AllowanceTotalAmount",
                "charge": "ChargeTotalAmount",
            }.items()
        },
    )
    data["amounts"]["tax"] = r.value(root, "cac:TaxTotal/cbc:TaxAmount")
    data["adjustments"] = bool(root.findall(".//cac:AllowanceCharge", NS))
    data["currencies"] = sorted(set(root.xpath("//@currencyID")))
    return data


def parse_cii(r):
    root = r.root
    transaction = root.find("rsm:SupplyChainTradeTransaction", NS)
    agreement = (
        transaction.find("ram:ApplicableHeaderTradeAgreement", NS)
        if transaction is not None
        else None
    )
    settlement = (
        transaction.find("ram:ApplicableHeaderTradeSettlement", NS)
        if transaction is not None
        else None
    )
    data = r.fields(
        root,
        {
            "number": "rsm:ExchangedDocument/ram:ID",
            "type": "rsm:ExchangedDocument/ram:TypeCode",
            "issue_date": "rsm:ExchangedDocument/ram:IssueDateTime/udt:DateTimeString",
            "profile": "rsm:ExchangedDocumentContext/ram:GuidelineSpecifiedDocumentContextParameter/ram:ID",
        },
    )
    data.update(
        r.fields(
            settlement,
            {
                "preceding_number": "ram:InvoiceReferencedDocument/ram:IssuerAssignedID",
                "preceding_date": "ram:InvoiceReferencedDocument/ram:FormattedIssueDateTime/qdt:DateTimeString",
            },
        )
    )
    data["service_date"] = r.value(
        transaction,
        "ram:ApplicableHeaderTradeDelivery/ram:ActualDeliverySupplyChainEvent/ram:OccurrenceDateTime/udt:DateTimeString",
    )
    data["notes"] = [
        r.value(node, "ram:Content")
        for node in r.nodes(root, "rsm:ExchangedDocument/ram:IncludedNote")
    ]
    data["currency"] = r.value(settlement, "ram:InvoiceCurrencyCode")
    data["buyer_reference"] = r.value(agreement, "ram:BuyerReference")
    for key, role in [("supplier", "SellerTradeParty"), ("buyer", "BuyerTradeParty")]:
        party = agreement.find("ram:" + role, NS) if agreement is not None else None
        data[key] = r.fields(
            party,
            {
                "name": "ram:Name",
                "identifier": "ram:ID",
                "street": "ram:PostalTradeAddress/ram:LineOne",
                "city": "ram:PostalTradeAddress/ram:CityName",
                "postcode": "ram:PostalTradeAddress/ram:PostcodeCode",
                "country": "ram:PostalTradeAddress/ram:CountryID",
                "endpoint": "ram:URIUniversalCommunication/ram:URIID",
                "contact_name": "ram:DefinedTradeContact/ram:PersonName",
                "contact_phone": "ram:DefinedTradeContact/ram:TelephoneUniversalCommunication/ram:CompleteNumber",
                "contact_email": "ram:DefinedTradeContact/ram:EmailURIUniversalCommunication/ram:URIID",
            },
        )
        data[key]["endpoint_scheme"] = r.value(
            party, "ram:URIUniversalCommunication/ram:URIID", "schemeID"
        )
        data[key]["tax_identifiers"] = [
            {"value": r.value(t, "ram:ID"), "scheme": r.value(t, "ram:ID", "schemeID")}
            for t in r.nodes(party, "ram:SpecifiedTaxRegistration")
        ]
    data["payment"] = r.fields(
        settlement,
        {
            "means": "ram:SpecifiedTradeSettlementPaymentMeans/ram:TypeCode",
            "reference": "ram:PaymentReference",
            "account": "ram:SpecifiedTradeSettlementPaymentMeans/ram:PayeePartyCreditorFinancialAccount/ram:IBANID",
            "account_name": "ram:SpecifiedTradeSettlementPaymentMeans/ram:PayeePartyCreditorFinancialAccount/ram:AccountName",
            "terms": "ram:SpecifiedTradePaymentTerms/ram:Description",
            "due_date": "ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/udt:DateTimeString",
        },
    )
    data["lines"] = []
    for node in r.nodes(transaction, "ram:IncludedSupplyChainTradeLineItem"):
        line = r.fields(
            node,
            {
                "id": "ram:AssociatedDocumentLineDocument/ram:LineID",
                "name": "ram:SpecifiedTradeProduct/ram:Name",
                "quantity": "ram:SpecifiedLineTradeDelivery/ram:BilledQuantity",
                "price": "ram:SpecifiedLineTradeAgreement/ram:NetPriceProductTradePrice/ram:ChargeAmount",
                "base_quantity": "ram:SpecifiedLineTradeAgreement/ram:NetPriceProductTradePrice/ram:BasisQuantity",
                "net": "ram:SpecifiedLineTradeSettlement/ram:SpecifiedTradeSettlementLineMonetarySummation/ram:LineTotalAmount",
                "category": "ram:SpecifiedLineTradeSettlement/ram:ApplicableTradeTax/ram:CategoryCode",
                "rate": "ram:SpecifiedLineTradeSettlement/ram:ApplicableTradeTax/ram:RateApplicablePercent",
                "tax_scheme": "ram:SpecifiedLineTradeSettlement/ram:ApplicableTradeTax/ram:TypeCode",
            },
        )
        line["unit"] = r.value(
            node, "ram:SpecifiedLineTradeDelivery/ram:BilledQuantity", "unitCode"
        )
        data["lines"].append(line)
    data["taxes"] = [
        r.fields(
            node,
            {
                "net": "ram:BasisAmount",
                "tax": "ram:CalculatedAmount",
                "category": "ram:CategoryCode",
                "rate": "ram:RateApplicablePercent",
                "tax_scheme": "ram:TypeCode",
                "exemption_reason": "ram:ExemptionReason",
                "exemption_reason_code": "ram:ExemptionReasonCode",
            },
        )
        for node in r.nodes(settlement, "ram:ApplicableTradeTax")
    ]
    data["amounts"] = r.fields(
        settlement,
        {
            key: "ram:SpecifiedTradeSettlementHeaderMonetarySummation/ram:" + name
            for key, name in {
                "line_net": "LineTotalAmount",
                "net": "TaxBasisTotalAmount",
                "gross": "GrandTotalAmount",
                "due": "DuePayableAmount",
                "tax": "TaxTotalAmount",
                "prepaid": "TotalPrepaidAmount",
                "rounding": "RoundingAmount",
                "allowance": "AllowanceTotalAmount",
                "charge": "ChargeTotalAmount",
            }.items()
        },
    )
    data["adjustments"] = bool(
        root.findall(".//ram:SpecifiedTradeAllowanceCharge", NS)
        or root.findall(".//ram:AppliedTradeAllowanceCharge", NS)
    )
    data["currencies"] = sorted(set(root.xpath("//@currencyID")))
    return data


def reconcile(values, *, ambiguous=False):
    """Compare asserted values, never replace them with calculated amounts."""
    checks = []

    def number(value):
        if value is None or len(value) > 50:
            raise ValueError("Missing or excessive numeric value")
        result = Decimal(value)
        if (
            not result.is_finite()
            or abs(result) > Decimal("1e18")
            or result.as_tuple().exponent < -12
        ):
            raise ValueError("Numeric value outside supported range")
        return result

    def compare(field, asserted, expected):
        actual = number(asserted)
        checks.append(
            {
                "field": field,
                "asserted": asserted,
                "expected": str(expected),
                "matches": actual == expected,
            }
        )

    def key(row):
        category, rate = row["category"], number(row["rate"])
        if (
            row["tax_scheme"] != "VAT"
            or category not in {"S", "E", "AE"}
            or (category == "S" and rate not in {Decimal("7"), Decimal("19")})
            or (category != "S" and rate != 0)
        ):
            raise ValueError("Unsupported VAT category/rate")
        return category, rate

    try:
        if values["unsupported_calculation_fields"]:
            raise ValueError(
                "not evaluated: unsupported calculation fields; see parsed.unsupported_calculation_fields"
            )
        if (
            ambiguous
            or values["type"] not in {"380", "381", "384"}
            or values["currency"] != "EUR"
            or set(values["currencies"]) - {"EUR"}
        ):
            raise ValueError("Unsupported or ambiguous document type/currency")
        amounts = values["amounts"]
        if values["adjustments"] or any(
            number(amounts[k]) != 0
            for k in ("allowance", "charge", "prepaid", "rounding")
            if amounts[k] is not None
        ):
            raise ValueError("not evaluated: unsupported adjustments")
        if not values["lines"] or not values["taxes"]:
            raise ValueError("Insufficient line/tax details for reconciliation")
        with localcontext() as context:
            context.prec = 60

            def money(value):
                return value.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)

            groups = {}
            for index, line in enumerate(values["lines"], 1):
                if (
                    line["base_quantity"] is not None
                    and number(line["base_quantity"]) != 1
                ):
                    raise ValueError("Unsupported price base quantity")
                expected = money(number(line["quantity"]) * number(line["price"]))
                compare(f"lines[{index}].net", line["net"], expected)
                group = key(line)
                groups[group] = groups.get(group, Decimal(0)) + number(line["net"])
            seen = set()
            tax_total = Decimal(0)
            for index, tax in enumerate(values["taxes"], 1):
                group = key(tax)
                if group in seen or group not in groups:
                    raise ValueError("Duplicate or unexpected tax group")
                seen.add(group)
                compare(f"taxes[{index}].net", tax["net"], groups[group])
                expected = money(groups[group] * group[1] / 100)
                compare(f"taxes[{index}].tax", tax["tax"], expected)
                tax_total += number(tax["tax"])
            if seen != groups.keys():
                raise ValueError("Missing tax group")
            net = sum(groups.values(), Decimal(0))
            for field, expected in [
                ("line_net", net),
                ("net", net),
                ("tax", tax_total),
                ("gross", net + tax_total),
                ("due", net + tax_total),
            ]:
                compare("amounts." + field, amounts[field], expected)
    except (ValueError, InvalidOperation) as exc:
        return "unsupported", {"reason": str(exc), "checks": checks}
    return ("accepted" if all(check["matches"] for check in checks) else "rejected"), {
        "checks": checks
    }
