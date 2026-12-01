
from pathlib import Path

from sqlalchemy.orm import Session

from app.models.models import Document

from app.services.pdf_service import extract_text_from_pdf
from app.services.docx_service import extract_text_from_docx
from app.services.chunking_service import chunk_document_pages
from app.services.embedding_service import generate_document_embeddings
from app.services.document_chunks import replace_document_chunks
from app.core.nvidia_client import NVIDIA_MODEL


def process_document(
    db: Session,
    document_id: int
) -> dict:
    """
    Process an uploaded PDF or DOCX document.

    Steps:
    1. Find document in PostgreSQL.
    2. Identify document format.
    3. Extract document text.
    4. Split text into chunks.
    5. Generate NVIDIA embeddings.
    6. Replace stored document chunks.

    The caller manages commit and rollback.
    """

    # Step 1: Find document
    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise ValueError("Document not found")

    # Step 2: Validate stored file path
    file_path = Path(document.file_path)

    if not file_path.is_file():
        raise FileNotFoundError(
            "Stored document file not found"
        )

    # Step 3: Extract text based on file format
    file_extension = file_path.suffix.lower()

    if file_extension == ".pdf":
        pages = extract_text_from_pdf(
            str(file_path)
        )

    elif file_extension == ".docx":
        pages = extract_text_from_docx(
            str(file_path)
        )

    else:
        raise ValueError(
            "Unsupported document format. Only PDF and DOCX are supported."
        )

    if not pages:
        raise ValueError(
            "Document contains no extractable text"
        )

    # Step 4: Split extracted text
    chunks = chunk_document_pages(
        pages=pages,
        chunk_size=1000,
        chunk_overlap=200
    )

    if not chunks:
        raise ValueError(
            "No text chunks were generated"
        )

    # Step 5: Prepare text for NVIDIA
    texts = [
        chunk["chunk_content"]
        for chunk in chunks
    ]

    # Step 6: Generate embeddings in batches
    batch_size = 20
    embeddings = []

    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]

        batch_vectors = generate_document_embeddings(
            batch
        )

        embeddings.extend(batch_vectors)

    if len(embeddings) != len(chunks):
        raise ValueError(
            "Embedding count does not match chunk count"
        )

    # Step 7: Attach embeddings and metadata
    prepared_chunks = []

    for chunk, embedding in zip(chunks, embeddings):
        prepared_chunks.append({
            "chunk_content": chunk["chunk_content"],
            "page_number": chunk["page_number"],
            "embedding": embedding,
            "chunk_metadata": {
                "chunk_index": chunk["chunk_index"],
                "embedding_model": NVIDIA_MODEL,
            }
        })

    # Step 8: Store chunks in PostgreSQL
    stored_chunks = replace_document_chunks(
        db=db,
        document_id=document.id,
        chunks=prepared_chunks
    )

    # The API endpoint handles commit or rollback.

    return {
        "document_id": document.id,
        "document_name": document.document_name,
        "pages_extracted": len(pages),
        "chunks_created": len(stored_chunks),
        "embedding_dimension": 2048,
        "message": "Document processed successfully"
    }
