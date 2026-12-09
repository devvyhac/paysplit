"""Dependency-free text PDF writer for receipts and statements (Helvetica, A4)."""

from __future__ import annotations

_PAGE_W, _PAGE_H, _MARGIN, _LEADING = 595, 842, 50, 14
_LINES_PER_PAGE = (_PAGE_H - 2 * _MARGIN) // _LEADING


def _escape(text: str) -> str:
    # Helvetica (WinAnsi) cannot show arbitrary Unicode; replace what it cannot encode.
    safe = text.encode("cp1252", errors="replace").decode("cp1252")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def render_text_pdf(title: str, lines: list[str]) -> bytes:
    """Render a title and lines of text into a paginated PDF document."""
    body = [title, ""] + lines
    pages = [body[i : i + _LINES_PER_PAGE] for i in range(0, len(body), _LINES_PER_PAGE)] or [[]]
    objects: list[bytes] = []

    def add(data: str) -> int:
        objects.append(data.encode("cp1252", errors="replace"))
        return len(objects)

    add("<< /Type /Catalog /Pages 2 0 R >>")
    first_page_obj = 4
    kids = " ".join(f"{first_page_obj + 2 * i} 0 R" for i in range(len(pages)))
    add(f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>")
    add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    for index, page in enumerate(pages):
        content_obj = first_page_obj + 2 * index + 1
        add(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_obj} 0 R >>"
        )
        ops = [
            f"BT /F1 {16 if index == 0 else 10} Tf {_LEADING} TL {_MARGIN} {_PAGE_H - _MARGIN} Td"
        ]
        for n, line in enumerate(page):
            if index == 0 and n == 1:
                ops.append("/F1 10 Tf")
            ops.append(f"({_escape(line)}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops)
        length = len(stream.encode("cp1252", errors="replace"))
        add(f"<< /Length {length} >>\nstream\n{stream}\nendstream")

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, data in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + data + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)
