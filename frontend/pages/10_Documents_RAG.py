"""Upload and search authorized operational documents through the API."""

import streamlit as st

from components.top_navigation import render_top_navigation
from services.api_client import get_collection, request_api


st.set_page_config(page_title="Documents and RAG | ResQNet", page_icon="📄", layout="wide")
render_top_navigation()
role = str((st.session_state.get("user") or {}).get("role", "")).upper()
if not st.session_state.get("token") or role not in {"ADMIN", "RELIEF_COORDINATOR"}:
    st.error("Document search requires an authorized staff account.")
    st.stop()

st.title("Documents and RAG")
st.caption("Upload a PDF or DOCX, process it, then search its indexed text or ask a grounded question.")
st.info("Documents indexed with an older embedding model must be processed again before they appear in search.")
notice = st.session_state.pop("document_upload_notice", None)
if notice:
    st.success(notice)
documents, error = get_collection("/documents/")
upload_tab, process_tab, search_tab = st.tabs(["Upload", "Documents and processing", "Search and ask"])

with upload_tab:
    with st.form("document_upload"):
        upload = st.file_uploader("Document", type=["pdf", "docx"], max_upload_size=20)
        name = st.text_input("Document name")
        document_type = st.text_input("Document type", value="POLICY")
        access_level = st.selectbox("Access level", ["PRIVATE", "INTERNAL", "PUBLIC"])
        submitted = st.form_submit_button("Upload document")
    if submitted:
        if upload is None or not name.strip() or not document_type.strip():
            st.error("Choose a file and enter its name and type.")
        else:
            result, upload_error = request_api(
                "POST", "/documents/upload",
                form_data={"document_name": name.strip(), "document_type": document_type.strip(), "access_level": access_level},
                files={"file": (upload.name, upload.getvalue(), upload.type)}, timeout=60,
            )
            if upload_error:
                st.error(upload_error)
            else:
                st.session_state["document_upload_notice"] = (
                    f"Document #{result['id']} uploaded. Process it before searching."
                )
                st.rerun()

with process_tab:
    if error:
        st.warning(error)
    elif not documents:
        st.info("No accessible documents are available.")
    else:
        st.dataframe(documents, hide_index=True, use_container_width=True)
        options = {f"#{item['id']} · {item['document_name']}": item["id"] for item in documents}
        selected = options[st.selectbox("Document to process", list(options))]
        st.caption("Processing replaces the document's existing indexed chunks after successful embedding generation.")
        if st.button("Process document"):
            result, process_error = request_api("POST", f"/documents/{selected}/process", timeout=120)
            if process_error:
                st.error(process_error)
            else:
                st.success(f"Processed {result['chunks_created']} chunks.")

with search_tab:
    if error:
        st.warning(error)
    else:
        document_options = {"All accessible documents": None}
        document_options.update({f"#{item['id']} · {item['document_name']}": item["id"] for item in (documents or [])})
        selected_document = document_options[st.selectbox("Search within", list(document_options))]
        question = st.text_area("Search text or question", max_chars=2000)
        count = st.number_input("Maximum sources", min_value=1, max_value=20, value=5)
        left, right = st.columns(2)
        search = left.button("Search excerpts")
        ask = right.button("Ask documents")
        if search or ask:
            if not question.strip():
                st.error("Enter a search or question.")
            else:
                payload = {"top_k": int(count), "document_id": selected_document}
                payload["query" if search else "question"] = question.strip()
                result, query_error = request_api("POST", "/rag/search" if search else "/rag/ask", payload=payload, timeout=120)
                if query_error:
                    st.error(query_error)
                elif search:
                    if not result.get("results"):
                        st.info("No matching excerpts found.")
                    for item in result.get("results", []):
                        with st.container(border=True):
                            st.write(f"**{item['document_name']}** · Page {item.get('page_number') or 'unknown'}")
                            st.write(item["chunk_content"])
                else:
                    st.write(result.get("answer", ""))
                    for source in result.get("sources", []):
                        st.caption(f"{source['reference']} {source['document_name']} · Page {source.get('page_number') or 'unknown'}")
