"""Database-backed embedding acceptance in the nonce-attested ephemeral CI database."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

# Running this file by path makes tests/ the initial import directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BASE = make_url(os.environ["DATABASE_URL"])
EXPECTED_PORT = int(os.environ["RESQNET_CI_DATABASE_PORT"])
NONCE = os.environ.get("RESQNET_CI_DATABASE_NONCE", "")
DB_NAME = "resqnet_embedding_migration_db"
TARGET = BASE.set(database=DB_NAME)
if (
    BASE.host != "127.0.0.1"
    or BASE.port != EXPECTED_PORT
    or BASE.database != "resqnet_ci_app_db"
    or BASE.password is not None
    or len(NONCE) < 32
):
    raise SystemExit("EMBEDDING_DB_ISOLATION=ABORT; CI base target attestation failed")

engine = create_engine(TARGET, hide_parameters=True)
with engine.connect() as connection:
    actual = connection.execute(text("SELECT current_database()")).scalar_one()
    marker = connection.execute(
        text("SELECT nonce FROM public.resqnet_ci_identity_guard WHERE database_name = :name"),
        {"name": DB_NAME},
    ).scalar_one_or_none()
    if actual != DB_NAME or marker != NONCE:
        raise SystemExit("EMBEDDING_DB_ISOLATION=ABORT; target identity attestation failed")
engine.dispose()

migration_env = os.environ.copy()
migration_env["RESQNET_MIGRATION_DATABASE_URL"] = TARGET.render_as_string(hide_password=False)


def migrate(revision: str, *, expected_success: bool = True) -> subprocess.CompletedProcess[str]:
    command = (
        (sys.executable, "-m", "alembic", "downgrade", "d71a6c4f208e")
        if revision == "DOWNGRADE_D71"
        else (sys.executable, "-m", "alembic", "upgrade", revision)
    )
    result = subprocess.run(command, env=migration_env, capture_output=True, text=True)
    if (result.returncode == 0) != expected_success:
        raise SystemExit("EMBEDDING_MIGRATION=FAIL; safe migration outcome differed from expectation")
    return result


def revision_is(expected: str) -> bool:
    engine = create_engine(TARGET, hide_parameters=True)
    try:
        with engine.connect() as connection:
            actual = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        return actual == expected
    finally:
        engine.dispose()


migrate("d71a6c4f208e")
if not revision_is("d71a6c4f208e"):
    raise SystemExit("EMBEDDING_MIGRATION=FAIL; legacy revision not reached")

from app.models.models import (  # noqa: E402
    AdminMFACredential,
    Document,
    DocumentChunk,
    DocumentChunkEmbedding,
    DocumentEmbeddingSet,
    EmbeddingProviderSetting,
    DocumentVersion,
    User,
)

Session = sessionmaker(bind=create_engine(TARGET, hide_parameters=True), expire_on_commit=False)
session = Session()
admin = User(
    full_name="CI Synthetic Embedding Administrator",
    email="embedding-ci-admin@example.com",
    phone="9000000001",
    hashed_password="not-used-for-authentication",
    role="ADMIN",
    is_active=True,
)
session.add(admin)
session.flush()
from datetime import datetime, timezone
session.add(AdminMFACredential(
    user_id=admin.id,
    secret_ciphertext="synthetic-ci-placeholder",
    confirmed_at=datetime.now(timezone.utc),
    recovery_code_digests=[],
))
complete_doc = Document(
    document_name="CI synthetic legacy policy",
    file_path="synthetic-ci://complete",
    document_type="POLICY",
    access_level="PUBLIC_POLICY",
    uploaded_by=admin.id,
    sha256="a" * 64,
    document_status="READY",
    applicability={"category": "GENERAL", "scope_level": "NATIONAL"},
    authorized_roles=["ADMIN"],
)
partial_doc = Document(
    document_name="CI synthetic incomplete policy",
    file_path="synthetic-ci://incomplete",
    document_type="POLICY",
    access_level="PUBLIC_POLICY",
    uploaded_by=admin.id,
    sha256="b" * 64,
    document_status="READY",
    applicability={"category": "GENERAL", "scope_level": "NATIONAL"},
    authorized_roles=["ADMIN"],
)
archived_doc = Document(
    document_name="CI synthetic archived policy",
    file_path="synthetic-ci://archived",
    document_type="POLICY",
    access_level="PUBLIC_POLICY",
    uploaded_by=admin.id,
    sha256="e" * 64,
    document_status="ARCHIVED",
    archived_at=datetime.now(timezone.utc),
    applicability={"category": "GENERAL", "scope_level": "NATIONAL"},
    authorized_roles=["ADMIN"],
)
session.add_all([complete_doc, partial_doc, archived_doc])
session.flush()
complete_version = DocumentVersion(
    document_id=complete_doc.id,
    version_number=1,
    file_hash="c" * 64,
    original_filename="synthetic-policy.pdf",
    storage_path="synthetic-ci://complete",
    uploaded_by=admin.id,
    metadata_json={
        "document_name": "CI synthetic legacy policy",
        "authorized_roles": ["ADMIN"],
        "category": "GENERAL",
        "scope_level": "NATIONAL",
    },
    processing_status="COMPLETED",
    is_active=True,
    total_chunks=2,
    embedded_chunks=2,
)
partial_version = DocumentVersion(
    document_id=partial_doc.id,
    version_number=1,
    file_hash="d" * 64,
    original_filename="synthetic-incomplete.pdf",
    storage_path="synthetic-ci://incomplete",
    uploaded_by=admin.id,
    metadata_json={
        "document_name": "CI synthetic incomplete policy",
        "authorized_roles": ["ADMIN"],
        "category": "GENERAL",
        "scope_level": "NATIONAL",
    },
    processing_status="COMPLETED",
    is_active=True,
    total_chunks=2,
    embedded_chunks=1,
)
archived_version = DocumentVersion(
    document_id=archived_doc.id,
    version_number=1,
    file_hash="f" * 64,
    original_filename="synthetic-archived-policy.pdf",
    storage_path="synthetic-ci://archived",
    uploaded_by=admin.id,
    metadata_json={"document_name": "CI synthetic archived policy", "authorized_roles": ["ADMIN"],
                   "category": "GENERAL", "scope_level": "NATIONAL"},
    processing_status="ARCHIVED",
    is_active=False,
    total_chunks=1,
    embedded_chunks=1,
)
session.add_all([complete_version, partial_version, archived_version])
session.flush()
complete_doc.active_version_id = complete_version.id
partial_doc.active_version_id = partial_version.id
v1 = [1.0] + [0.0] * 2047
v2 = [0.0, 1.0] + [0.0] * 2046
session.add_all([
    DocumentChunk(
        document_id=complete_doc.id,
        document_version_id=complete_version.id,
        chunk_content="Synthetic policy paragraph one for source-locator preservation.",
        embedding=v1,
        page_number=1,
        chunk_index=0,
        chunk_metadata={"embedding_model": "nvidia/nemotron-3.5-embed-1b", "source_locator": "page:1"},
    ),
    DocumentChunk(
        document_id=complete_doc.id,
        document_version_id=complete_version.id,
        chunk_content="Synthetic policy paragraph two for source-locator preservation.",
        embedding=v2,
        page_number=2,
        chunk_index=1,
        chunk_metadata={"embedding_model": "nvidia/nemotron-3.5-embed-1b", "source_locator": "page:2"},
    ),
    DocumentChunk(
        document_id=partial_doc.id,
        document_version_id=partial_version.id,
        chunk_content="Synthetic incomplete policy paragraph.",
        embedding=v1,
        page_number=1,
        chunk_index=0,
        chunk_metadata={"embedding_model": "nvidia/nemotron-3.5-embed-1b", "source_locator": "page:1"},
    ),
    DocumentChunk(
        document_id=archived_doc.id,
        document_version_id=archived_version.id,
        chunk_content="Synthetic archived policy paragraph for restoration coverage.",
        embedding=v2,
        page_number=1,
        chunk_index=0,
        chunk_metadata={"embedding_model": "nvidia/nemotron-3.5-embed-1b", "source_locator": "page:archived"},
    ),
])
session.commit()
session.close()

migrate("head")
if not revision_is("e40f92c7186b"):
    raise SystemExit("EMBEDDING_MIGRATION=FAIL; new revision not reached")

engine = create_engine(TARGET, hide_parameters=True)
Session = sessionmaker(bind=engine, expire_on_commit=False)
session = Session()
legacy_sets = session.query(DocumentEmbeddingSet).filter_by(
    document_version_id=complete_version.id,
    provider="NVIDIA",
    model="nvidia/nemotron-3.5-embed-1b",
    dimensions=2048,
    status="READY",
    is_legacy_backfill=True,
).all()
if len(legacy_sets) != 1 or legacy_sets[0].expected_chunks != 2 or legacy_sets[0].embedded_chunks != 2:
    raise SystemExit("EMBEDDING_BACKFILL=FAIL; complete legacy set not backfilled exactly once")
if session.query(DocumentEmbeddingSet).filter_by(document_version_id=partial_version.id).count() != 0:
    raise SystemExit("EMBEDDING_BACKFILL=FAIL; incomplete historical version was backfilled")
archived_sets = session.query(DocumentEmbeddingSet).filter_by(
    document_version_id=archived_version.id, provider="NVIDIA",
    model="nvidia/nemotron-3.5-embed-1b", dimensions=2048,
    status="READY", is_legacy_backfill=True,
).all()
if len(archived_sets) != 1 or archived_sets[0].embedded_chunks != 1:
    raise SystemExit("EMBEDDING_BACKFILL=FAIL; complete archived legacy version was not preserved")
sidecars = session.query(DocumentChunkEmbedding).filter_by(embedding_set_id=legacy_sets[0].id).order_by(
    DocumentChunkEmbedding.document_chunk_id
).all()
legacy_chunks = session.query(DocumentChunk).filter_by(document_version_id=complete_version.id).order_by(
    DocumentChunk.chunk_index
).all()
if len(sidecars) != 2 or len(legacy_chunks) != 2:
    raise SystemExit("EMBEDDING_BACKFILL=FAIL; vector counts changed")
for sidecar, chunk in zip(sidecars, legacy_chunks):
    if list(sidecar.embedding) != list(chunk.embedding):
        raise SystemExit("EMBEDDING_BACKFILL=FAIL; legacy vector was not preserved")
    if (chunk.chunk_metadata or {}).get("source_locator") not in {"page:1", "page:2"}:
        raise SystemExit("EMBEDDING_BACKFILL=FAIL; citation locator was not preserved")

# A legacy-only backfill is safely reversible: schema additions are removed,
# while original document/version/chunk/vector/citation data remains intact.
session.close()
engine.dispose()
migrate("DOWNGRADE_D71")
if not revision_is("d71a6c4f208e"):
    raise SystemExit("EMBEDDING_DOWNGRADE=FAIL; legacy-only downgrade did not complete")
engine = create_engine(TARGET, hide_parameters=True)
with engine.connect() as connection:
    if connection.execute(text("SELECT COUNT(*) FROM documents")).scalar_one() != 3:
        raise SystemExit("EMBEDDING_DOWNGRADE=FAIL; original documents changed")
    if connection.execute(text("SELECT COUNT(*) FROM document_versions")).scalar_one() != 3:
        raise SystemExit("EMBEDDING_DOWNGRADE=FAIL; original versions changed")
    if connection.execute(text("SELECT COUNT(*) FROM document_chunks")).scalar_one() != 4:
        raise SystemExit("EMBEDDING_DOWNGRADE=FAIL; original chunks changed")
    locators = connection.execute(text("SELECT metadata->>'source_locator' FROM document_chunks ORDER BY id")).scalars().all()
    if not {"page:1", "page:2", "page:archived"}.issubset(set(locators)):
        raise SystemExit("EMBEDDING_DOWNGRADE=FAIL; citations changed")
engine.dispose()
migrate("head")
if not revision_is("e40f92c7186b"):
    raise SystemExit("EMBEDDING_MIGRATION=FAIL; re-upgrade did not complete")
engine = create_engine(TARGET, hide_parameters=True)
Session = sessionmaker(bind=engine, expire_on_commit=False)
session = Session()
legacy_sets = session.query(DocumentEmbeddingSet).filter_by(
    document_version_id=complete_version.id, provider="NVIDIA",
    model="nvidia/nemotron-3.5-embed-1b", dimensions=2048,
    status="READY", is_legacy_backfill=True,
).all()
if len(legacy_sets) != 1 or session.query(DocumentChunkEmbedding).filter_by(
    embedding_set_id=legacy_sets[0].id
).count() != 2:
    raise SystemExit("EMBEDDING_BACKFILL=FAIL; re-upgrade was not idempotent")
legacy_chunks = session.query(DocumentChunk).filter_by(
    document_version_id=complete_version.id
).order_by(DocumentChunk.chunk_index).all()

os.environ["RESQNET_EMBEDDING_PROVIDER"] = "NVIDIA"
os.environ["NVIDIA_EMBEDDING_MODEL"] = "nvidia/nemotron-3.5-embed-1b"

import app.services.retrieval_service as retrieval_service  # noqa: E402
query_profiles = []
def deterministic_query(query, *, profile=None, db=None):
    query_profiles.append(profile)
    return v1
retrieval_service.generate_query_embedding = deterministic_query
result = retrieval_service.retrieve_relevant_chunks(
    session, "synthetic policy", admin, document_id=complete_doc.id, top_k=5
)
if not result or any(row["document_id"] != complete_doc.id for row in result):
    raise SystemExit("EMBEDDING_RETRIEVAL=FAIL; selected NVIDIA set was not returned")
if any(row["source_locator"] not in {"page:1", "page:2"} for row in result):
    raise SystemExit("EMBEDDING_RETRIEVAL=FAIL; citation metadata missing")
if not query_profiles or any(
    item.provider != "NVIDIA" or item.model != "nvidia/nemotron-3.5-embed-1b"
    or item.dimensions != 2048 for item in query_profiles
):
    raise SystemExit("EMBEDDING_RETRIEVAL=FAIL; query profile mismatch")
calls = []
def tracking_query(query, *, profile=None, db=None):
    calls.append(True)
    query_profiles.append(profile)
    return v1
retrieval_service.generate_query_embedding = tracking_query
incomplete = retrieval_service.retrieve_relevant_chunks(
    session, "synthetic policy", admin, document_id=partial_doc.id, top_k=5
)
if incomplete or calls:
    raise SystemExit("EMBEDDING_RETRIEVAL=FAIL; incomplete set reached query embedding")

# A wrong provider and a wrong model are both excluded by retrieval profile.
wrong_sets = []
for provider, model in (("GEMINI", "gemini-embedding-001"), ("NVIDIA", "nvidia/other-test-model")):
    wrong = DocumentEmbeddingSet(
        document_version_id=complete_version.id, provider=provider, model=model,
        dimensions=2048, status="READY", expected_chunks=2, embedded_chunks=2,
        is_legacy_backfill=False,
    )
    session.add(wrong)
    session.flush()
    wrong_sets.append(wrong)
    for chunk in legacy_chunks:
        session.add(DocumentChunkEmbedding(
            embedding_set_id=wrong.id, document_chunk_id=chunk.id,
            dimensions=2048, embedding=v2,
        ))
session.commit()
result = retrieval_service.retrieve_relevant_chunks(
    session, "synthetic policy", admin, document_id=complete_doc.id, top_k=5
)
if not result or any(row["document_id"] != complete_doc.id for row in result):
    raise SystemExit("EMBEDDING_RETRIEVAL=FAIL; cross-profile data affected selected result")
setting = EmbeddingProviderSetting(
    id=1, provider="GEMINI", model="gemini-embedding-001", dimensions=2048,
    updated_by=admin.id,
)
session.add(setting)
session.commit()
result = retrieval_service.retrieve_relevant_chunks(
    session, "synthetic policy", admin, document_id=complete_doc.id, top_k=5
)
if not result or not query_profiles or query_profiles[-1].provider != "GEMINI" or query_profiles[-1].model != "gemini-embedding-001":
    raise SystemExit("EMBEDDING_RETRIEVAL=FAIL; administrator-selected provider profile was not isolated")
session.delete(setting)
for row in wrong_sets:
    session.query(DocumentChunkEmbedding).filter_by(embedding_set_id=row.id).delete()
    session.delete(row)
session.commit()

import app.services.knowledge_service as knowledge_service  # noqa: E402
from app.services.embedding_service import EmbeddingProfile  # noqa: E402
provider_calls = []
def fake_embeddings(texts, *, profile=None, db=None):
    provider_calls.append((profile.provider, profile.model, len(texts)))
    return [v1 for _ in texts]
knowledge_service.generate_document_embeddings = fake_embeddings
gemini = EmbeddingProfile("GEMINI", "gemini-embedding-001", 2048)
knowledge_service.reembed_document_version(
    session, complete_doc.id, complete_version.id, actor_user_id=admin.id, target_profile=gemini
)
first_count = session.query(DocumentChunkEmbedding).join(DocumentEmbeddingSet).filter(
    DocumentEmbeddingSet.document_version_id == complete_version.id,
    DocumentEmbeddingSet.provider == "GEMINI",
    DocumentEmbeddingSet.model == "gemini-embedding-001",
).count()
calls_after_first = len(provider_calls)
knowledge_service.reembed_document_version(
    session, complete_doc.id, complete_version.id, actor_user_id=admin.id, target_profile=gemini
)
second_count = session.query(DocumentChunkEmbedding).join(DocumentEmbeddingSet).filter(
    DocumentEmbeddingSet.document_version_id == complete_version.id,
    DocumentEmbeddingSet.provider == "GEMINI",
    DocumentEmbeddingSet.model == "gemini-embedding-001",
).count()
if first_count != 2 or second_count != first_count or calls_after_first != 1 or len(provider_calls) != calls_after_first:
    raise SystemExit("EMBEDDING_RETRY=FAIL; re-embedding was not idempotent")

# Runtime provider data must block downgrade and remain unchanged.
migrate("DOWNGRADE_D71", expected_success=False)
if not revision_is("e40f92c7186b"):
    raise SystemExit("EMBEDDING_DOWNGRADE=FAIL; refused downgrade changed revision")
with engine.connect() as connection:
    tables = set(connection.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'")).scalars())
    if not {"document_embedding_sets", "document_chunk_embeddings", "embedding_provider_settings"}.issubset(tables):
        raise SystemExit("EMBEDDING_DOWNGRADE=FAIL; refused downgrade removed provider tables")
if session.query(DocumentChunkEmbedding).join(DocumentEmbeddingSet).filter(
    DocumentEmbeddingSet.document_version_id == complete_version.id,
    DocumentEmbeddingSet.provider == "GEMINI",
).count() != 2:
    raise SystemExit("EMBEDDING_DOWNGRADE=FAIL; runtime provider vectors were changed")

session.rollback()
session.close()
engine.dispose()
print("CI_EMBEDDING_DATABASE_ACCEPTANCE=PASS; backfill, incomplete exclusion, vector/model isolation, retry idempotency, downgrade protection")
