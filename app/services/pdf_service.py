
from pathlib import Path
import pymupdf


def extract_text_from_pdf(file_path: str) -> list[dict]:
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

    pdf_path = Path(file_path)

    if not pdf_path.is_file():
        raise FileNotFoundError(
            f"PDF file not found: {file_path}"
        )

    extracted_pages = []

    try:
        with pymupdf.open(str(pdf_path)) as document:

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
