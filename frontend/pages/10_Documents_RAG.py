"""Administrator-only policy knowledge management and retrieval testing."""
import json

import streamlit as st

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api
from components.presentation import render_record_table
from components.page_access import require_page_user

st.set_page_config(page_title="Documents and RAG | ResQNet", page_icon="📄", layout="wide")
user = require_page_user({"ADMIN"}, portal_hint="Administrator")
role = str(user.get("role", "")).upper()
render_top_navigation()

st.title("Official knowledge base")
st.caption("Only administrator-approved documents are managed here. Uploading creates a review candidate; it does not make a policy active.")
st.info("Ingestion runs when an administrator starts it. No always-on background worker is implied by this screen.")
notice = st.session_state.pop("document_upload_notice", None)
if notice:
    st.success(notice)
documents, document_error = get_collection("/documents/")
embedding_info, embedding_error = request_api("GET", "/documents/embedding-provider")
target_provider = "NVIDIA"
target_model = "nvidia/nemotron-3.5-embed-1b"
if embedding_error:
    st.warning(f"Embedding provider status unavailable: {embedding_error}")
else:
    current_provider = embedding_info.get("provider", "NVIDIA")
    current_model = embedding_info.get("model", target_model)
    health = embedding_info.get("health", {})
    target_provider = st.selectbox("Embedding provider target", ["NVIDIA", "GEMINI"],
                                   index=0 if current_provider == "NVIDIA" else 1,
                                   key="embedding_provider_target")
    target_model = st.text_input("Embedding model target",
                                 value="gemini-embedding-001" if target_provider == "GEMINI" else current_model,
                                 key=f"embedding_model_target_{target_provider}")
    st.caption(f"Selected provider: {current_provider} · {current_model} · {embedding_info.get('dimensions', 2048)} dimensions · AI health: {health.get('status', 'UNKNOWN')} ({health.get('category', 'UNKNOWN')})")
    with st.expander("Provider switching and recovery"):
        st.info("Prepare a complete target-provider embedding set for every active policy before switching. Partial sets are not retrievable. Original documents, existing vectors and citations are retained.")
        if st.button("Switch active embedding provider", key="switch_embedding_provider"):
            _, switch_error = request_api("PUT", "/documents/embedding-provider",
                payload={"provider": target_provider, "model": target_model.strip(), "dimensions": 2048})
            if switch_error:
                st.error(switch_error)
            else:
                st.success("Embedding provider switched. Check its safe health status before ingestion or retrieval.")
                st.rerun()
upload_tab, processing_tab, retrieval_tab = st.tabs(["Upload policies", "Versions and ingestion", "Test retrieval"])

with upload_tab:
    st.subheader("Upload one or multiple files")
    files = st.file_uploader("PDF or DOCX files", type=["pdf", "docx"], accept_multiple_files=True, max_upload_size=20)
    st.caption("Each source is stored as a new version and must be processed and activated separately.")
    with st.form("policy_metadata"):
        document_type = st.text_input("Document type", value="POLICY")
        category = st.text_input("Policy category", value="GENERAL")
        access_level = st.selectbox("Access level", ["PUBLIC_POLICY", "INTERNAL", "PRIVATE"])
        authority = st.text_input("Issuing authority")
        description = st.text_area("Description", max_chars=4000)
        source_url = st.text_input("Official source URL (HTTPS)")
        date_col1, date_col2, date_col3 = st.columns(3)
        publication_date = date_col1.date_input(
            "Publication date (optional)", value=None, format="YYYY-MM-DD",
            help="Leave blank when the reviewed source does not state a publication date.",
        )
        effective_date = date_col2.date_input(
            "Effective date (optional)", value=None, format="YYYY-MM-DD",
            help="Leave blank only when the source has no effective date.",
        )
        expiry_date = date_col3.date_input(
            "Expiry date (optional)", value=None, format="YYYY-MM-DD",
            help="Leave blank only when the source has no expiry date.",
        )
        language = st.selectbox("Document language", ["en", "te", "hi"])
        scope = st.selectbox("Applicability scope", ["NATIONAL", "GLOBAL", "STATE", "DISTRICT", "LOCAL"])
        state = st.text_input("State, if applicable")
        district = st.text_input("District, if applicable")
        locality = st.text_input("Locality, if applicable")
        disaster_types = st.multiselect("Applicable disaster types", ["FLOOD", "CYCLONE", "EARTHQUAKE", "LANDSLIDE", "FIRE", "HEATWAVE", "OTHER"])
        roles = st.multiselect("Authorized chatbot roles", ["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"], default=["CITIZEN", "VOLUNTEER", "NGO", "ADMIN"])
        submitted = st.form_submit_button("Upload files as review candidates", type="primary")
    if submitted:
        if effective_date and expiry_date and expiry_date <= effective_date:
            st.error("Expiry date must be later than the effective date.")
        elif not files or not document_type.strip() or not category.strip() or not roles:
            st.error("Choose a source file and provide a category, type, and at least one permitted role.")
        elif source_url and not source_url.startswith("https://"):
            st.error("Official source URLs must use HTTPS.")
        else:
            metadata = {"document_name": "Batch policy upload", "document_type": document_type.strip(), "access_level": access_level, "issuing_authority": authority.strip() or None, "description": description.strip() or None, "source_url": source_url.strip() or None, "publication_date": publication_date.isoformat() + "T00:00:00Z" if publication_date else None, "effective_date": effective_date.isoformat() + "T00:00:00Z" if effective_date else None, "expiry_date": expiry_date.isoformat() + "T00:00:00Z" if expiry_date else None, "category": category.strip(), "language": language, "scope_level": scope, "state": state.strip() or None, "district": district.strip() or None, "locality": locality.strip() or None, "disaster_types": disaster_types, "authorized_roles": roles}
            if scope in {"STATE", "DISTRICT", "LOCAL"} and not metadata["state"]:
                st.error("State scope requires a state.")
            elif scope in {"DISTRICT", "LOCAL"} and not metadata["district"]:
                st.error("District scope requires a district.")
            elif scope == "LOCAL" and not metadata["locality"]:
                st.error("Local scope requires a locality.")
            else:
                parts = [("files", (item.name, item.getvalue(), item.type or "application/octet-stream")) for item in files]
                if len(parts) == 1:
                    single_metadata = {**metadata, "document_name": files[0].name.rsplit(".", 1)[0][:200]}
                    result, upload_error = request_api("POST", "/documents/upload", form_data={"document_name": single_metadata["document_name"], "document_type": document_type.strip(), "access_level": access_level, "metadata_json": json.dumps(single_metadata)}, files={"file": parts[0][1]}, timeout=60)
                else:
                    result, upload_error = request_api("POST", "/documents/upload-batch", form_data={"metadata_json": json.dumps(metadata)}, files=parts, timeout=90)
                if upload_error:
                    st.error(upload_error)
                else:
                    st.success(f"Uploaded {len(parts)} review candidate(s). Process and validate each before activation.")
                    st.rerun()

with processing_tab:
    if document_error:
        st.warning(document_error)
    elif not documents:
        st.info("No policy documents have been uploaded.")
    else:
        render_record_table(documents)
        selected = st.selectbox("Document", documents, format_func=lambda d: f"{d.get('document_name')} · #{d.get('id')}")
        versions, versions_error = request_api("GET", f"/documents/{selected['id']}/versions")
        if versions_error:
            st.warning(versions_error)
        elif versions:
            render_record_table(versions)
            version_options = {f"v{v['version_number']} · {v.get('processing_status')} · {v.get('total_chunks', 0)} chunks": v for v in versions}
            version = st.selectbox("Version", list(version_options))
            chosen = version_options[version]
            metadata = chosen.get("metadata") or {}
            st.caption("Authorized roles: " + ", ".join(metadata.get("authorized_roles", [])))
            if chosen.get("embedding_sets"):
                st.caption("Embedding sets (only complete READY sets are retrieval eligible):")
                render_record_table(chosen["embedding_sets"])
            # The list response may omit document_status in older running
            # API processes; the version endpoint is authoritative for this
            # review action. Fall back only when document status is absent,
            # while keeping an explicit non-archived status restrictive.
            document_archived = selected.get("document_status", "ARCHIVED") == "ARCHIVED"
            archived_inactive_version = (
                chosen.get("processing_status") == "ARCHIVED"
                and not chosen.get("is_active")
            )
            if document_archived and archived_inactive_version:
                st.warning("Restoring makes this verified version an inactive review candidate only. It will not become available to policy retrieval until separately reviewed and activated.")
                latest_number = max((int(item.get("version_number", 0)) for item in versions), default=0)
                if int(chosen.get("version_number", 0)) == latest_number and not chosen.get("is_active"):
                    if st.button("Restore latest version for review", type="secondary"):
                        _, restore_error = request_api(
                            "POST",
                            f"/documents/{selected['id']}/versions/{chosen['id']}/restore",
                        )
                        if restore_error:
                            st.error(restore_error)
                        else:
                            st.success("Version restored as an inactive review candidate. It has not been activated.")
                            st.rerun()
            if st.button("Process selected document", type="primary"):
                result, process_error = request_api("POST", f"/documents/{selected['id']}/process", timeout=180)
                if process_error:
                    st.error(process_error)
                else:
                    st.success("Processing completed. Review the version status before activation.")
                if not process_error: st.rerun()
            if chosen.get("processing_status") in {"FAILED", "RETRYABLE_FAILED"}:
                job_id = chosen.get("ingestion_job_id")
                if job_id and st.button("Retry failed ingestion"):
                    _, retry_error = request_api("POST", f"/documents/jobs/{job_id}/retry")
                    if retry_error:
                        st.error(retry_error)
                    else:
                        st.success("Ingestion retry queued for administrator-triggered processing.")
            if chosen.get("processing_status") == "COMPLETED":
                if st.button("Create or resume target-provider embeddings", key=f"reembed_{selected['id']}_{chosen['id']}"):
                    result, reembed_error = request_api(
                        "POST", f"/documents/{selected['id']}/versions/{chosen['id']}/reembed",
                        payload={"provider": target_provider, "model": target_model.strip(), "dimensions": 2048},
                        timeout=180,
                    )
                    if reembed_error:
                        st.error(reembed_error)
                    else:
                        st.success(f"Complete {result.get('provider')} embedding set is ready.")
                        st.rerun()
            if not chosen.get("is_active") and chosen.get("processing_status") == "COMPLETED":
                st.info("Review the original, issuing authority, policy category, applicability, dates, and authorized roles before choosing activation. Existing embeddings are retained.")
                if st.button("Activate this validated version"):
                    _, activation_error = request_api("POST", f"/documents/{selected['id']}/versions/{chosen['id']}/activate")
                    if activation_error:
                        st.error(activation_error)
                    else:
                        st.success("Policy version activated.")
                    if not activation_error: st.rerun()
        left, right = st.columns(2)
        with left:
            if st.button("Refresh version history"):
                st.rerun()
        with right:
            if selected.get("document_status") != "ARCHIVED" and st.button("Archive document", type="secondary"):
                _, archive_error = request_api("POST", f"/documents/{selected['id']}/archive")
                if archive_error:
                    st.error(archive_error)
                else:
                    st.success("Document archived; history is retained.")
                if not archive_error: st.rerun()

with retrieval_tab:
    st.caption("Retrieval test uses the authenticated admin role and backend access filters. Empty evidence is shown as such.")
    if document_error:
        st.warning(document_error)
    else:
        choices = {"All accessible active policies": None}
        choices.update({f"{d['document_name']} · #{d['id']}": d["id"] for d in (documents or [])})
        selected_id = choices[st.selectbox("Search scope", list(choices))]
        question = st.text_area("Question or search terms", max_chars=2000)
        top_k = st.number_input("Maximum sources", min_value=1, max_value=20, value=5)
        search_col, ask_col = st.columns(2)
        search = search_col.button("Search source excerpts")
        ask = ask_col.button("Ask with citations", type="primary")
        if search or ask:
            if not question.strip():
                st.error("Enter a question or search terms.")
            else:
                payload = {"top_k": int(top_k), "document_id": selected_id}
                payload["query" if search else "question"] = question.strip()
                result, error = request_api("POST", "/rag/search" if search else "/rag/ask", payload=payload, timeout=120)
                if error:
                    st.warning(error)
                elif search:
                    matches = result.get("results", [])
                    if not matches: st.info("No matching active policy evidence was found.")
                    for item in matches:
                        with st.container(border=True):
                            st.markdown(f"**{item.get('document_name', 'Official source')}** · {item.get('locator') or ('Page ' + str(item.get('page_number')) if item.get('page_number') else 'Source locator unavailable')}")
                            st.write(item.get("chunk_content", ""))
                else:
                    st.write(result.get("answer") or "No answer was returned.")
                    sources = result.get("sources", [])
                    if not sources: st.info("The response contains no policy citations.")
                    for source in sources:
                        st.caption(f"{source.get('reference', '')} · {source.get('document_name', 'Official source')} · {source.get('locator') or ('Page ' + str(source.get('page_number')) if source.get('page_number') else 'Source locator unavailable')}")
