"""Private subprocess entry point: inspect untrusted XML or limit a validator."""

import json
import math
import os
import sys
from pathlib import Path


def inspect_xml(source, limits, *, snapshot_path=None):
    from lxml import etree

    parser = etree.XMLPullParser(
        events=("start", "end"),
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        huge_tree=False,
    )
    depth = count = expanded = 0
    tags = []
    profile = ""
    root_tag = ""
    with source.open("rb") as stream:
        while chunk := stream.read(4096):
            expanded += len(chunk)
            if expanded > limits["expanded_bytes"]:
                raise ValueError("Expanded XML exceeds the configured limit.")
            parser.feed(chunk)
            for event, element in parser.read_events():
                if event == "start":
                    depth += 1
                    tags.append(element.tag)
                    root_tag = root_tag or element.tag
                    if depth > limits["xml_depth"]:
                        raise ValueError("XML nesting exceeds the configured limit.")
                else:
                    local = etree.QName(element).localname
                    if local == "EmbeddedDocumentBinaryObject":
                        count += 1
                        if count > limits["attachments"]:
                            raise ValueError(
                                "Attachment count exceeds the configured limit."
                            )
                        expanded += len(element.text or "") * 3 // 4
                        if expanded > limits["expanded_bytes"]:
                            raise ValueError(
                                "Embedded data exceeds the expanded-size limit."
                            )
                    cbc = "{urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2}"
                    rsm = (
                        "{urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100}"
                    )
                    ram = "{urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100}"
                    if (
                        element.tag == cbc + "CustomizationID" and depth == 2
                    ) or tags == [
                        rsm + "CrossIndustryInvoice",
                        rsm + "ExchangedDocumentContext",
                        ram + "GuidelineSpecifiedDocumentContextParameter",
                        ram + "ID",
                    ]:
                        if profile:
                            raise ValueError(
                                "Multiple profile identifiers are ambiguous."
                            )
                        profile = element.text or ""
                    if len(profile) > 500:
                        raise ValueError("Profile identifier is too long.")
                    depth -= 1
                    tags.pop()
    root = parser.close()
    if root.getroottree().docinfo.doctype:
        raise ValueError("DTD and entity declarations are not supported.")
    syntaxes = {
        "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice": "ubl_invoice",
        "{urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2}CreditNote": "ubl_credit_note",
        "{urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100}CrossIndustryInvoice": "cii",
    }
    syntax = syntaxes.get(root_tag, "unknown_xml")
    if syntax != "unknown_xml" and snapshot_path is not None:
        from .inbound_values import parse_values

        try:
            parsed = parse_values(root, syntax)
        except ImportError:
            parsed = {
                "parsed": {},
                "reconciliation": {},
                "parsing_state": "unavailable",
                "reconciliation_state": "not_run",
                "findings": ["Install django-xrechnung[inbound] for CII parsing."],
            }
        except (ValueError, ArithmeticError, TypeError) as exc:
            parsed = {
                "parsed": {},
                "reconciliation": {},
                "parsing_state": "rejected",
                "reconciliation_state": "not_run",
                "findings": [str(exc)[:1000]],
            }
        snapshot_path.write_text(json.dumps(parsed))
    return {
        "syntax": syntax,
        "profile": profile,
        "detected_media_type": "application/xml",
    }


def main():
    # Limits are set inside a fresh process, never via preexec_fn in a Django thread.
    import resource

    task = json.loads(Path(sys.argv[1]).read_text())
    limits = task["limits"]
    file_limit = (
        limits["report_bytes"]
        if task["mode"] == "validator"
        else max(limits["report_bytes"], limits["expanded_bytes"])
    )
    resource.setrlimit(resource.RLIMIT_FSIZE, (file_limit, file_limit))
    if task["mode"] == "validator":
        # The JVM is capped by -Xmx on its command line. The Java-free validator
        # has no such flag, so its writable memory is capped here. Not its address
        # space: SaxonC reserves far more than it uses and does not start under
        # RLIMIT_AS. Linux only, where RLIMIT_DATA counts private mappings.
        memory = task.get("memory_bytes")
        if memory and sys.platform == "linux":
            resource.setrlimit(resource.RLIMIT_DATA, (memory, memory))
        os.execvp(task["command"][0], task["command"])
    # macOS refuses an address-space limit below the size it already reserves for
    # any process, and would not enforce one anyway. The other bounds still apply
    # there; production hosts that receive untrusted documents should be Linux.
    if sys.platform != "darwin":
        memory = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    cpu = max(1, math.ceil(limits["seconds"]))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    result = {}
    try:
        source = Path(task["source"])
        result = {}
        if task["mode"] == "hybrid":
            from .hybrid import check_structure

            result = check_structure(source, Path(task["expected"]), limits)
        elif task["mode"] == "pdf":
            from .inbound_pdf import extract_xml

            extracted = source.with_name("extracted.xml")
            result = extract_xml(source, extracted, limits)
            if "unsupported" not in result:
                # Count extracted XML only once, plus any inline expansion.
                xml_limits = {
                    **limits,
                    "expanded_bytes": limits["expanded_bytes"]
                    - result["expanded_bytes"]
                    + extracted.stat().st_size,
                }
                result.update(
                    inspect_xml(
                        extracted,
                        xml_limits,
                        snapshot_path=source.with_name("parsed.json"),
                    )
                )
        else:
            result = inspect_xml(
                source, limits, snapshot_path=source.with_name("parsed.json")
            )
    except ImportError:
        result = {
            "unavailable": (
                "Install django-xrechnung[hybrid] for hybrid checking."
                if task["mode"] == "hybrid"
                else "Install django-xrechnung[inbound] for PDF extraction."
            )
        }
    except Exception as exc:
        result["error"] = str(exc)[:1000]
    print(json.dumps(result))


if __name__ == "__main__":
    main()
