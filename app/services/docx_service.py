
from pathlib import Path
from io import BytesIO

from docx import Document as WordDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph


def extract_text_from_docx(file_path: str | bytes) -> list[dict]:
    """
    Extract text from a DOCX document.

    Extracts paragraphs and tables in document order.

    Returns:
        [
            {
                "page_number": None,
                "text": "Extracted document content..."
            }
        ]

    DOCX files do not provide reliable page numbers.
    """

    docx_bytes = file_path if isinstance(file_path, bytes) else None
    docx_path = None if docx_bytes is not None else Path(file_path)

    if docx_path is not None and not docx_path.is_file():
        raise FileNotFoundError("DOCX file not found")

    if docx_path is not None and docx_path.suffix.lower() != ".docx":
        raise ValueError("The provided file must be a DOCX document.")

    try:
        document = WordDocument(BytesIO(docx_bytes)) if docx_bytes is not None else WordDocument(str(docx_path))

        extracted_blocks = []
        paragraph_index = 0
        table_index = 0
        current_heading = None

        for block in document.iter_inner_content():

            if isinstance(block, Paragraph):
                paragraph_index += 1
                text = block.text.strip()

                if text:
                    if (block.style and block.style.name and "heading" in block.style.name.lower()):
                        current_heading = text[:500]
                    extracted_blocks.append({
                        "text": text,
                        "source_locator": f"paragraph:{paragraph_index}",
                        "section_heading": current_heading,
                    })

            elif isinstance(block, Table):
                table_index += 1
                for row in block.rows:
                    cells = [
                        cell.text.strip()
                        for cell in row.cells
                    ]

                    if any(cells):
                        extracted_blocks.append({
                            "text": " | ".join(cells),
                            "source_locator": f"table:{table_index}",
                            "section_heading": current_heading,
                        })

        if not extracted_blocks:
            return []
        return [
            {"page_number": None, **block}
            for block in extracted_blocks
        ]

    except (PackageNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(
            "Invalid or corrupted DOCX file."
        ) from exc
