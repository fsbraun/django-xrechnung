"""Private PDF extraction, called only inside the resource-limited worker."""

import hashlib
from importlib.metadata import version


def extract_xml(source, destination, limits):
    from pypdf import PdfReader, overwrite_configuration
    from pypdf.generic import EmbeddedFile

    if version("pypdf") != "6.18.0":
        raise ImportError("Install the pinned pypdf dependency from [inbound].")
    cap = limits["expanded_bytes"]
    overwrite_configuration(
        maximum_declared_stream_length=cap,
        array_based_stream_maximum_output_length=cap,
        zlib_maximum_output_length=cap,
        lzw_maximum_output_length=cap,
        run_length_maximum_output_length=cap,
        image_maximum_buffer_size=cap,
    )
    reader = PdfReader(source, strict=True)
    if reader.is_encrypted:
        return {"unsupported": "Encrypted PDFs are retained without extraction."}
    specs = []
    visited = set()

    def names_tree(node, depth=0):
        node = node.get_object()
        if id(node) in visited or depth > limits["xml_depth"]:
            raise ValueError("Cyclic or excessively nested PDF attachment tree.")
        visited.add(id(node))
        names = node.get("/Names", [])
        if len(names) % 2:
            raise ValueError("Malformed PDF attachment name tree.")
        for i in range(0, len(names), 2):
            add(str(names[i]), names[i + 1].get_object())
        for child in node.get("/Kids", []):
            names_tree(child, depth + 1)

    def add(name, spec):
        # A filespec may occur in both /Names and /AF; it is one attachment.
        if any(item[1] is spec for item in specs):
            return
        if len(specs) >= limits["attachments"]:
            raise ValueError("Attachment count exceeds the configured limit.")
        if len(name) > 500:
            raise ValueError("PDF attachment name is too long.")
        specs.append((name, spec))

    root = reader.root_object
    names = root.get("/Names", {}).get_object() if "/Names" in root else {}
    if "/EmbeddedFiles" in names:
        names_tree(names["/EmbeddedFiles"])
    for ref in root.get("/AF", []):
        spec = ref.get_object()
        add(str(spec.get("/UF", spec.get("/F", ""))), spec)

    attachments = []
    candidates = []
    expanded = 0
    for index, (name, spec) in enumerate(specs):
        attachment = EmbeddedFile(name, spec)
        stream = attachment._embedded_file
        filters = stream.get("/Filter", [])
        if isinstance(filters, str):
            filters = [filters]
        if any(
            f
            not in {
                "/FlateDecode",
                "/LZWDecode",
                "/RunLengthDecode",
                "/ASCIIHexDecode",
                "/ASCII85Decode",
            }
            for f in filters
        ):
            raise ValueError("Unsupported PDF attachment compression filter.")
        content = attachment.content
        expanded += len(content)
        if expanded > cap:
            raise ValueError("PDF attachments exceed the expanded-size limit.")
        # Include malformed XML-labelled attachments in ambiguity checks too.
        candidate = (
            name.lower().endswith(".xml")
            or content.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<")
            or content.startswith((b"\xff\xfe", b"\xfe\xff"))
        )
        attachments.append(
            {
                "index": index,
                "name": name,
                "relationship": str(attachment.associated_file_relationship),
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
                "xml_candidate": candidate,
            }
        )
        if candidate:
            candidates.append(content)
    result = {"attachments": attachments, "extractor": "pypdf 6.18.0"}
    if len(candidates) != 1:
        result["unsupported"] = (
            "Multiple XML attachments require review; none was selected."
            if candidates
            else "No embedded XML invoice found."
        )
        return result
    destination.write_bytes(candidates[0])
    result["selected_attachment"] = next(
        a["index"] for a in attachments if a["xml_candidate"]
    )
    result["expanded_bytes"] = expanded
    return result
