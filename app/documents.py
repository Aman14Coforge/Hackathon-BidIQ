from __future__ import annotations

from pathlib import Path

from docx import Document


def load_docx_text(path: Path) -> str:
    document = Document(str(path))
    parts: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if text:
            parts.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n".join(parts)


def iter_docx(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*.docx")):
        if path.name.startswith("~$") or path.name.startswith("."):
            continue
        files.append(path)
    return files
