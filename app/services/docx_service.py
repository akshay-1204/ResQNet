
from pathlib import Path

from docx import Document as WordDocument
from docx.opc.exceptions import PackageNotFoundError
from docx.table import Table
from docx.text.paragraph import Paragraph


def extract_text_from_docx(file_path: str) -> list[dict]:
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

    docx_path = Path(file_path)

    if not docx_path.is_file():
        raise FileNotFoundError(
            f"DOCX file not found: {file_path}"
        )

    if docx_path.suffix.lower() != ".docx":
        raise ValueError(
            "The provided file must be a DOCX document."
        )

    try:
        document = WordDocument(str(docx_path))

        extracted_blocks = []

        for block in document.iter_inner_content():

            if isinstance(block, Paragraph):
                text = block.text.strip()

                if text:
                    extracted_blocks.append(text)

            elif isinstance(block, Table):
                for row in block.rows:
                    cells = [
                        cell.text.strip()
                        for cell in row.cells
                    ]

                    if any(cells):
                        extracted_blocks.append(
                            " | ".join(cells)
                        )

        full_text = "\n\n".join(extracted_blocks).strip()

        if not full_text:
            return []

        return [
            {
                "page_number": None,
                "text": full_text
            }
        ]

    except (PackageNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(
            "Invalid or corrupted DOCX file."
        ) from exc
