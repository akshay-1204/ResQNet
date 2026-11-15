
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from docx import Document as WordDocument
from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.database.db import get_db
from app.models.models import (
    Document,
    DocumentChunk,
    Organization,
    User,
)
from app.schemas.document import (
    DocumentUpdate,
    DocumentResponse,
    DocumentChunkResponse,
)
from app.core.dependencies import (
    get_current_user,
    require_roles,
)
from app.services.document_chunks import delete_document_chunks
from app.services.document_processing_service import process_document


router = APIRouter(
    prefix="/documents",
    tags=["Documents"],
)

# Store uploaded documents in resqnet/uploads/documents/
UPLOAD_DIRECTORY = (
    Path(__file__).resolve().parents[3]
    / "uploads"
    / "documents"
)

MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_DOCX_UNCOMPRESSED_SIZE = 100 * 1024 * 1024
MAX_DOCX_ENTRIES = 2000

ALLOWED_EXTENSIONS = {".pdf", ".docx"}

DOCUMENT_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".docx": (
        "application/vnd.openxmlformats-officedocument."
        "wordprocessingml.document"
    ),
}


# Helper 1: Check document access permissions
def check_document_access(
    document: Document,
    current_user: User,
):
    if current_user.role.upper() in [
        "ADMIN",
        "RELIEF_COORDINATOR",
    ]:
        return

    if document.uploaded_by != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to access this document",
        )


# Helper 2: Validate organization assignment
def validate_organization_assignment(
    db: Session,
    organization_id: int,
    current_user: User,
):
    if current_user.role.upper() not in [
        "ADMIN",
        "RELIEF_COORDINATOR",
    ]:
        raise HTTPException(
            status_code=403,
            detail=(
                "Only administrators and relief coordinators "
                "can assign an organization to a document"
            ),
        )

    organization = db.query(Organization).filter(
        Organization.id == organization_id
    ).first()

    if not organization:
        raise HTTPException(
            status_code=404,
            detail="Organization not found",
        )

    return organization


# Helper 3: Validate uploaded PDF or DOCX content
def validate_uploaded_document(
    file_content: bytes,
    extension: str,
):
    if extension == ".pdf":
        if not file_content.startswith(b"%PDF-"):
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is not a valid PDF",
            )
        return

    if extension == ".docx":
        try:
            with ZipFile(BytesIO(file_content)) as archive:
                entries = archive.infolist()

                if len(entries) > MAX_DOCX_ENTRIES:
                    raise ValueError("Too many DOCX archive entries")

                total_uncompressed = sum(
                    entry.file_size for entry in entries
                )

                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_SIZE:
                    raise ValueError("DOCX archive is too large")

                names = set(archive.namelist())

                if (
                    "[Content_Types].xml" not in names
                    or "word/document.xml" not in names
                ):
                    raise ValueError("Missing DOCX components")

            # Confirm that python-docx can open the document.
            WordDocument(BytesIO(file_content))

        except (BadZipFile, ValueError, KeyError, OSError) as exc:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is not a valid DOCX",
            ) from exc

        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is not a valid DOCX",
            ) from exc

        return

    raise HTTPException(
        status_code=400,
        detail="Only PDF and DOCX files are allowed",
    )


# 1. Upload a PDF or DOCX document
@router.post(
    "/upload",
    response_model=DocumentResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    file: UploadFile = File(...),
    document_name: str = Form(...),
    document_type: str = Form(...),
    access_level: str = Form(...),
    organization_id: int | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    # Validate file extension
    extension = (
        Path(file.filename).suffix.lower()
        if file.filename
        else ""
    )

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Only PDF and DOCX files are allowed",
        )

    # Validate optional organization assignment
    if organization_id is not None:
        validate_organization_assignment(
            db,
            organization_id,
            current_user,
        )

    # Read maximum allowed size + 1 byte
    file_content = await file.read(MAX_FILE_SIZE + 1)

    if len(file_content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="Document file size cannot exceed 20 MB",
        )

    # Validate document contents
    validate_uploaded_document(
        file_content,
        extension,
    )

    # Create upload directory
    UPLOAD_DIRECTORY.mkdir(
        parents=True,
        exist_ok=True,
    )

    # Generate unique filename with original extension
    stored_filename = f"{uuid4().hex}{extension}"
    file_path = UPLOAD_DIRECTORY / stored_filename

    # Save file
    try:
        file_path.write_bytes(file_content)

    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail="Could not store uploaded document",
        ) from exc

    # Save metadata
    document = Document(
        organization_id=organization_id,
        document_name=document_name,
        file_path=str(file_path),
        document_type=document_type,
        access_level=access_level,
        uploaded_by=current_user.id,
    )

    try:
        db.add(document)
        db.commit()
        db.refresh(document)

    except Exception as exc:
        db.rollback()

        try:
            if file_path.exists():
                file_path.unlink()
        except OSError:
            pass

        raise HTTPException(
            status_code=500,
            detail="Could not save document information",
        ) from exc

    return document


# 2. Get all accessible documents
@router.get(
    "/",
    response_model=list[DocumentResponse],
)
def get_documents(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    query = db.query(Document)

    if current_user.role.upper() not in [
        "ADMIN",
        "RELIEF_COORDINATOR",
    ]:
        query = query.filter(
            Document.uploaded_by == current_user.id
        )

    return query.order_by(
        Document.created_at.desc()
    ).all()


# 3. Get document by ID
@router.get(
    "/{document_id}",
    response_model=DocumentResponse,
)
def get_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise HTTPException(
            status_code=404,
            detail="Document not found",
        )

    check_document_access(
        document,
        current_user,
    )

    return document


# 4. Update document metadata
@router.put(
    "/{document_id}",
    response_model=DocumentResponse,
)
def update_document(
    document_id: int,
    payload: DocumentUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    ),
):
    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise HTTPException(
            status_code=404,
            detail="Document not found",
        )

    update_data = payload.model_dump(
        exclude_unset=True,
        exclude_none=True,
    )

    if "organization_id" in update_data:
        validate_organization_assignment(
            db,
            update_data["organization_id"],
            current_user,
        )

    for field, value in update_data.items():
        setattr(document, field, value)

    db.commit()
    db.refresh(document)

    return document


# 5. Download PDF or DOCX document
@router.get("/{document_id}/download")
def download_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise HTTPException(
            status_code=404,
            detail="Document not found",
        )

    check_document_access(
        document,
        current_user,
    )

    file_path = Path(document.file_path)

    if not file_path.is_file():
        raise HTTPException(
            status_code=404,
            detail="Stored document file not found",
        )

    extension = file_path.suffix.lower()

    if extension not in DOCUMENT_MEDIA_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported stored document format",
        )

    return FileResponse(
        path=str(file_path),
        media_type=DOCUMENT_MEDIA_TYPES[extension],
        filename=f"{document.document_name}{extension}",
    )


# 6. Get chunks belonging to a document
@router.get(
    "/{document_id}/chunks",
    response_model=list[DocumentChunkResponse],
)
def get_document_chunks(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise HTTPException(
            status_code=404,
            detail="Document not found",
        )

    check_document_access(
        document,
        current_user,
    )

    return db.query(DocumentChunk).filter(
        DocumentChunk.document_id == document_id
    ).order_by(
        DocumentChunk.page_number.asc(),
        DocumentChunk.id.asc(),
    ).all()


# 7. Delete document and its stored file
@router.delete("/{document_id}")
def delete_document(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN")
    ),
):
    document = db.query(Document).filter(
        Document.id == document_id
    ).first()

    if not document:
        raise HTTPException(
            status_code=404,
            detail="Document not found",
        )

    file_path = Path(document.file_path)

    try:
        # DocumentChunk rows use delete-orphan cascade
        db.delete(document)
        db.commit()

    except Exception as exc:
        db.rollback()

        raise HTTPException(
            status_code=500,
            detail="Could not delete document",
        ) from exc

    try:
        if file_path.is_file():
            file_path.unlink()

    except OSError as exc:
        raise HTTPException(
            status_code=500,
            detail=(
                "Document record deleted, but "
                "physical file cleanup failed"
            ),
        ) from exc

    return {
        "message": (
            "Document and its stored file "
            "deleted successfully"
        )
    }


# 8. Delete document chunks
@router.delete("/{document_id}/chunks")
def delete_document_chunks_endpoint(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN")
    ),
):
    try:
        deleted_count = delete_document_chunks(
            db=db,
            document_id=document_id,
        )

        db.commit()

        return {
            "message": "Document chunks deleted successfully",
            "document_id": document_id,
            "deleted_chunks": deleted_count,
        }

    except ValueError as error:
        db.rollback()

        raise HTTPException(
            status_code=404,
            detail=str(error),
        ) from error

    except Exception as exc:
        db.rollback()

        raise HTTPException(
            status_code=500,
            detail="Failed to delete document chunks",
        ) from exc


# 9. Process PDF or DOCX document for RAG
@router.post("/{document_id}/process")
def process_document_endpoint(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_roles("ADMIN", "RELIEF_COORDINATOR")
    ),
):
    """
    Extract PDF or DOCX text, generate chunks and NVIDIA
    embeddings, then store them in PostgreSQL.

    Only ADMIN and RELIEF_COORDINATOR can process documents.
    """

    try:
        result = process_document(
            db=db,
            document_id=document_id,
        )

        db.commit()

        return result

    except FileNotFoundError as exc:
        db.rollback()

        raise HTTPException(
            status_code=404,
            detail="Stored document file not found",
        ) from exc

    except ValueError as error:
        db.rollback()

        if str(error) == "Document not found":
            raise HTTPException(
                status_code=404,
                detail="Document not found",
            ) from error

        raise HTTPException(
            status_code=400,
            detail=str(error),
        ) from error

    except Exception as exc:
        db.rollback()

        # Do not expose provider credentials or
        # internal exception details to API clients.
        raise HTTPException(
            status_code=500,
            detail="Document processing failed",
        ) from exc
