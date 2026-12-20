
from langchain_text_splitters import RecursiveCharacterTextSplitter


def chunk_document_pages(
    pages: list[dict],
    chunk_size: int = 1000,
    chunk_overlap: int = 200
) -> list[dict]:
    """
    Split extracted PDF pages into overlapping chunks.

    Each chunk retains its source page number.
    """

    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive.")

    if not 0 <= chunk_overlap < chunk_size:
        raise ValueError(
            "chunk_overlap must be >= 0 and < chunk_size."
        )

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=["\n\n", "\n", ". ", " ", ""]
    )

    chunks = []
    chunk_index = 0

    for page in pages:

        page_number = page["page_number"]
        text = page["text"]

        page_chunks = splitter.split_text(text)
        heading = page.get("section_heading")
        if not heading and page_number is not None:
            first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
            if first_line and len(first_line) <= 120 and not first_line.endswith((".", "!", "?")):
                heading = first_line

        for chunk_text in page_chunks:

            chunks.append({
                "chunk_index": chunk_index,
                "page_number": page_number,
                "chunk_content": chunk_text,
                "section_heading": heading,
                "source_locator": page.get("source_locator") or (f"page:{page_number}" if page_number is not None else None),
            })

            chunk_index += 1

    return chunks
