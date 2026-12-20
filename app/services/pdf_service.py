
from pathlib import Path
import pymupdf


def extract_text_from_pdf(file_path: str | bytes) -> list[dict]:
    """
    Extract text from a PDF page by page.

    Returns:
        [
            {
                "page_number": 1,
                "text": "Extracted page content..."
            }
        ]
    """

    pdf_bytes = file_path if isinstance(file_path, bytes) else None
    pdf_path = None if pdf_bytes is not None else Path(file_path)

    if pdf_path is not None and not pdf_path.is_file():
        raise FileNotFoundError("PDF file not found")

    extracted_pages = []

    try:
        document_source = pymupdf.open(stream=pdf_bytes, filetype="pdf") if pdf_bytes is not None else pymupdf.open(str(pdf_path))
        with document_source as document:

            if not document.is_pdf:
                raise ValueError("The uploaded file is not a PDF.")

            if document.needs_pass:
                raise ValueError(
                    "Password-protected PDFs are not supported."
                )

            for page_index, page in enumerate(document):

                text = page.get_text("text").strip()

                if not text:
                    continue

                extracted_pages.append({
                    "page_number": page_index + 1,
                    "text": text
                })

    except pymupdf.FileDataError as exc:
        raise ValueError(
            "Invalid or corrupted PDF file."
        ) from exc

    return extracted_pages
