from app.services.pdf_service import extract_text_from_pdf
from app.services.chunking_service import chunk_document_pages

# Extract text
pages = extract_text_from_pdf("sample.pdf")

# Split into chunks
chunks = chunk_document_pages(pages)

print(f"Extracted pages: {len(pages)}")
print(f"Generated chunks: {len(chunks)}")

for chunk in chunks[:3]:
    print(chunk)