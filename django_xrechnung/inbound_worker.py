"""Private subprocess entry point: inspect untrusted XML or limit a validator."""

import json
import math
import os
import sys
from pathlib import Path


def inspect_xml(source, limits):
    from lxml import etree

    parser = etree.XMLPullParser(
        events=("start", "end"),
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        huge_tree=False,
    )
    depth = count = expanded = 0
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
                    if local == "CustomizationID" and depth == 2:
                        profile = element.text or ""
                    if len(profile) > 500:
                        raise ValueError("Profile identifier is too long.")
                    depth -= 1
    root = parser.close()
    if root.getroottree().docinfo.doctype:
        raise ValueError("DTD and entity declarations are not supported.")
    syntaxes = {
        "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice": "ubl_invoice",
        "{urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2}CreditNote": "ubl_credit_note",
        "{urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100}CrossIndustryInvoice": "cii",
    }
    return {
        "syntax": syntaxes.get(root_tag, "unknown_xml"),
        "profile": profile,
        "detected_media_type": "application/xml",
    }


def main():
    # Limits are set inside a fresh process, never via preexec_fn in a Django thread.
    import resource

    task = json.loads(Path(sys.argv[1]).read_text())
    limits = task["limits"]
    resource.setrlimit(
        resource.RLIMIT_FSIZE, (limits["report_bytes"], limits["report_bytes"])
    )
    if task["mode"] == "validator":
        os.execvp(task["command"][0], task["command"])
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    cpu = max(1, math.ceil(limits["seconds"]))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    try:
        result = inspect_xml(Path(task["source"]), limits)
    except Exception as exc:
        result = {"error": str(exc)[:1000]}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
