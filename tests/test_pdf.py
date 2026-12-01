
from pathlib import Path

from app.services.pdf_service import extract_text_from_pdf
from app.services.chunking_service import chunk_document_pages


def test_pdf_extraction_and_chunking():
    """Verify PDF extraction and document chunking."""

    pdf_path = Path(__file__).parent / "fixtures" / "synthetic_relief_policy.pdf"

    assert pdf_path.is_file(), (
        f"Test PDF not found: {pdf_path}"
    )

    pages = extract_text_from_pdf(str(pdf_path))

    assert isinstance(pages, list)
    assert len(pages) > 0

    for page in pages:
        assert "page_number" in page
        assert "text" in page
        assert isinstance(page["text"], str)
        assert page["text"].strip()

    chunks = chunk_document_pages(pages)

    assert isinstance(chunks, list)
    assert len(chunks) > 0
