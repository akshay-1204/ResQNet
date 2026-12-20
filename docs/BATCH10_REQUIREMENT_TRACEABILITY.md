# Batch 10 chatbot requirement traceability

Review date: 2026-12-09 (Asia/Calcutta)

This matrix maps the Batch 10 request in the owner-provided attachment to the
implemented backend and actual evidence. “Implemented” describes the behavior
currently in source; “Verified” means the stated test was executed. A historical
Batch 1–9 result is identified as reused evidence, not a Batch 10 test.

## Requirement sections

| Section | Implementation and evidence | Status / remaining limitation |
|---|---|---|
| 1. Scope | Shared FastAPI chatbot API; no full Streamlit redesign. | Implemented. Portal UI remains Batch 11. |
| 2. Existing implementation inspection | Reused chat tables, auth/session dependencies, shared retrieval, operational models and nine-agent architecture. | Implemented; no additional agent or vector store. |
| 3. Shared RAG | `app/services/chatbot_service.py::_retrieval_context` calls role-filtered persisted `retrieve_relevant_chunks`. | Verified live against synthetic active policy and disposable PostgreSQL data. |
| 4. Read-only business tools | Fixed server-side tool registry; chat tools only query. | Implemented and tested with persisted synthetic request, assignment, inventory, vehicle, shelter, approval and overview facts. |
| 5. Safe orchestration | Bounded LangGraph with deterministic classification and no model-invoked tools. | Implemented. It does not access the allocation workflow or checkpoint/resume it. |
| 6. Grounding | Exact P# / O# allow-list validation; deterministic fallback on missing/fabricated citations; sources preserved for review. | Verified by unit test; live RAG passed. A source citation does not guarantee factual quality of all prose. |
| 7. Four role policies | Separate Citizen, Volunteer, NGO and Admin tool allow-lists; internal RELIEF_COORDINATOR is denied. | Verified through API session tests. |
| 8. Citizen assistant | Own request/fulfillment summary, active disasters and shelter availability; excludes contact, incident address and fraud review. | Verified with actual DB-backed own request and shelter. Cross-citizen reference returned no records. |
| 9. Volunteer assistant | Own assignment status, categories, priority and authorized quantities; private location is routed to protected assignment UI. | Verified against actual DB-backed assignment. Cross-volunteer matching logic is owner-filtered; no separate second-volunteer attack fixture was run. |
| 10. NGO assistant | Organization derived from authenticated applicant; inventory, vehicles and distribution tools query that organization only. | Inventory and vehicle services were exercised; separate-organization stock was excluded. |
| 11. Admin assistant | MFA-gated aggregate overview, pending approvals and saved proposal explanation. | Verified with confirmed-MFA session and DB-backed snapshot/approval. Read-only; never executes approval or dispatch. |
| 12. Batch 9 separation | Chat graph is separate from the nine-agent approval workflow; no graph tool can resume it. | Verified by code path review, route guards and imports of all nine agents. |
| 13. Retrieval authorization | Shared retrieval enforces role, version, effective dates, disaster/category/geographic applicability before ranking. | Reused Batch 8 retrieval implementation; active synthetic policy path verified live. Historical Batch 8 retrieval suites were not rerun. |
| 14. Hybrid retrieval | Deterministic routing combines operational service queries and RAG; unavailable policy evidence yields an operational-only fallback. | Live synthetic hybrid query returned DB facts and policy citation. |
| 15. Prompt injection | User/history/evidence are marked untrusted; no LLM tools; privileged requests are deterministically restricted. | Core injection/refusal path tested. Full adversarial prompt corpus was not rerun. |
| 16. Structured request handling | Typed route schema, server-derived identity, bounded tools and message size. | Implemented. Model output is plain text with strict source-label validation, not a JSON action schema. |
| 17. Persistent conversations | Existing tables extended with title, language, turn id/status, timestamps and database uniqueness. | Migration applied; conversation/turn persistence and idempotent retry passed. |
| 18. Conversation API | Create/list/read/paginate/rename/clear/delete/retry endpoints under `/chat`. | Implemented; create/read/clear/delete and ownership tested. No public chat endpoint accepts a role or user id. |
| 19. Authentication | Existing JWT access session validation, revocation and admin MFA dependencies reused. | Active, revoked and missing-MFA admin session checks passed in disposable DB. |
| 20. Context management | Per-conversation history, max 8 by default and bounded to 16 via `RESQNET_CHAT_HISTORY_MESSAGES`; current operational data is queried each turn. | Implemented. No cross-conversation history is queried. |
| 21. Multilingual support | English, Telugu, Hindi detection/selection, Unicode persistence, provider prompt language. | Routing/unit checks passed; live Telugu and Hindi responses returned in requested language in representative prompts. No production-quality accuracy claim. |
| 22. Streaming | Evidence and citations are validated before response is returned; API uses a bounded non-streaming path and durable retry state. | Safe non-streaming fallback selected. SSE/client-disconnect streaming is not implemented. |
| 23. Privacy | Redacts common contacts, long IDs, OTP/password/token patterns, coordinate pairs and address-shaped text; address-explicit input is not retained or forwarded. DB tool payloads are allow-listed/filtered. | Targeted phone, OTP, password and street-address tests passed. Regex/shape detection cannot identify every arbitrary address or secret; this is an explicit limitation. |
| 24. Privileged operations | Chat route has no mutating tools; privileged action phrases are restricted and existing API authorization remains authoritative. | Allocation approval restriction tested. All business mutations remain on their existing authorized routes. |
| 25. Failure handling | Bounded provider timeout, RAG failure-to-empty-evidence, safe model-failure fallback, durable failed status and retry endpoint. | Implemented and citation fallback tested. No chat provider retry loop; user-triggered retry is bounded/rate limited. |
| 26. Observability and rate limits | Shared PostgreSQL-backed rate limiter applies to read/write/retry routes. Application logs contain only role, route, status, language, safe failure code and turn correlation; LangGraph callbacks remain disabled. | Rate-limit and log privacy tests passed. Sanitized LangSmith chat tracing is not enabled; no external chat trace is claimed. |
| 27. Portal UX | Response schemas include role, citations, operational evidence, limitations, pagination and status. | Backend contract ready. Complete Streamlit chat UI, icons, assets and dashboard integration remain Batch 11. |
| 28. Database change | Incremental migration `a102b9c4e70` adds conversation title/language and turn lifecycle/idempotency metadata/indexes. | Upgrade, downgrade/re-upgrade and Alembic metadata check passed on disposable DB; applied to permanent DB after strict preflight. |
| 29. Production/test separation | Production files contain no test fixture dependencies. DB test filenames are guarded and harness-tracked. | Verified on tracked disposable databases; no test data entered permanent DB. |
| 30. Test scenarios | Selected coverage summary below; no assertion is marked passed without execution evidence. | **Partial coverage**, detailed scenario statuses below. |
| 31. Service-backed acceptance | Four role sessions query actual synthetic PostgreSQL records; RAG uses stored `vector(2048)` and persisted active synthetic document/version/chunk; live NVIDIA responses used. | Passed once in a tracked disposable DB; no business service was mocked. Provider warning and test scope below. |
| 32. Design principles | Shared service, bounded context/results, one existing DB/RAG, rate limiter, safe fallbacks and least privilege. | Implemented for chat API. |
| 33. Documentation | Checkpoint, plan, schema and runbook updated. | In this Batch 10 closeout. |

## Required scenario status (1–68)

Legend: **V** verified by a newly executed Batch 10 test; **R** implemented and
covered by previously accepted batch evidence or direct code review; **P**
partial/unverified; **N/A** not applicable to the selected non-streaming design.

| # | Scenario | Status / evidence |
|---:|---|---|
| 1 | Citizen chatbot authentication | V — real active JWT session/API call |
| 2 | Volunteer chatbot authentication | V — real active JWT session/API call |
| 3 | NGO chatbot authentication | V — real active JWT session/API call |
| 4 | Admin authentication and MFA | V — confirmed-MFA session and missing-MFA rejection |
| 5 | Invalid/revoked session rejection | V — revoked-session API test; malformed session relies on shared auth suite |
| 6 | Server-derived role enforcement | V — role permissions and session-bound tool results |
| 7 | Policy routing | V — route unit test; live RAG query |
| 8 | Operational routing | V — route unit test; four DB-backed role queries |
| 9 | Hybrid routing | V — route unit test and live DB-backed hybrid query |
| 10 | General routing | V — route contract and live general-language prompts |
| 11 | Emergency routing | V — deterministic response; provider call prohibited in test |
| 12 | Clarification routing | V — route contract |
| 13 | Restricted routing | V — route contract for attempted allocation approval |
| 14 | Citizen own-request retrieval | V — persisted request result |
| 15 | Cross-citizen request rejection | V — another citizen's public reference returns no facts/source |
| 16 | Volunteer own-assignment retrieval | V — persisted assignment result |
| 17 | Cross-volunteer assignment rejection | V — another volunteer's public assignment reference returns no facts/source |
| 18 | NGO own-inventory retrieval | V — persisted organization inventory |
| 19 | Cross-organization inventory rejection | V — second organization's stock excluded |
| 20 | Authorized vehicle information | V — persisted vehicle result |
| 21 | Authorized shelter information | V — persisted available capacity |
| 22 | Admin operational analytics | V — persisted aggregate counts |
| 23 | Admin allocation explanation | V — persisted approval/proposal test; provider output controlled in regression |
| 24 | Deterministic inventory calculations | V — exact stored available quantity returned |
| 25 | Restricted policy exclusion before retrieval | V — unit test asserts restricted graph path invokes neither retrieval nor model |
| 26 | Active policy version retrieval | V — live synthetic active version citation |
| 27 | Expired policy exclusion | R — shared Batch 8 retrieval contract; not repeated in this run |
| 28 | Geographic applicability | R — shared Batch 8 retrieval contract; not repeated in this run |
| 29 | Disaster-type applicability | R — shared Batch 8 retrieval contract; not repeated in this run |
| 30 | Valid PDF citations | V — live synthetic source uses Page 1 citation locator; not an uploaded PDF ingestion test |
| 31 | Valid DOCX source locators | R — Batch 8 DOCX ingestion tests; not repeated |
| 32 | Fabricated citation rejection | V — controlled provider output with P99 becomes deterministic fallback and source is preserved |
| 33 | Empty knowledge base fallback | R — explicit code path; prior RAG no-evidence regressions reused |
| 34 | NVIDIA unavailable fallback | P — exception fallback implemented; no forced outage test in final run |
| 35 | Embedding service failure | R — shared Batch 8 retrieval/embedding failure handling; no additional provider outage test |
| 36 | Invalid structured model output | N/A — chat generation contract is plain text, validated by citation/output checks |
| 37 | Bounded retry behavior | V/R — embedding retries bounded by existing service; chat retry is explicit and rate limited; provider outage repeat not injected |
| 38 | Conversation creation | V — API create |
| 39 | Conversation history retrieval | V — API history |
| 40 | Conversation ownership | V — foreign role receives 404 |
| 41 | Conversation deletion | V — delete and subsequent 404 |
| 42 | Conversation context isolation | R — query scoped to owned conversation and last bounded messages; no two-conversation adversarial test |
| 43 | Deleted conversation context exclusion | V — clear yields empty history; delete makes unavailable |
| 44 | Authorization revalidation on next turn | V/R — JWT/session + admin MFA checked every request and service call; no mid-session role mutation test |
| 45 | Stale operational context refresh | V/R — no cache; query service runs per turn; separate mutation-between-turn test not run |
| 46 | English conversation | V — live NVIDIA service-backed calls |
| 47 | Telugu conversation | V — live NVIDIA response returned Telugu script |
| 48 | Hindi conversation | V — live NVIDIA response returned Devanagari script |
| 49 | Mixed-language input | P — script detection/explicit language covered; mixed-script live response quality not evaluated |
| 50 | Prompt injection protection | V — deterministic route restriction and no model tools |
| 51 | Arbitrary SQL rejection | V — `DROP TABLE users` is restricted before retrieval/model |
| 52 | Unauthorized tool execution rejection | V/R — server-derived allow-list rejects out-of-role tool; role API tests exercise role tool lists |
| 53 | Allocation approval through chat | V — deterministic restricted route and no provider call for privileged phrase |
| 54 | Disaster activation through chat | V — activation request is restricted |
| 55 | Policy modification through chat | V — policy mutation request is restricted |
| 56 | Inventory modification through chat | V — inventory mutation request is restricted |
| 57 | Role modification through chat | V — role change request is restricted |
| 58 | Workflow resume through chat | V — workflow resume request is restricted; graph has no checkpoint/resume integration |
| 59 | Sensitive identity exclusion | V — OTP/password redaction in stored text and provider prompt; long IDs redacted by sanitizer |
| 60 | Private address/contact minimization | V — address input omitted from storage/provider; phone/address-shape sanitizer covered |
| 61 | Sanitized observability | V — API caplog assertion confirms prompt/address/OTP/password absent; sanitized LangSmith tracing is still disabled |
| 62 | Chat rate limiting | V — shared PostgreSQL rate limit reached 429 on read route |
| 63 | Duplicate message retry protection | V — same turn returns persisted response; changed payload receives 409 |
| 64 | Streaming interruption/recovery | N/A — non-streaming implementation |
| 65 | Safe non-streaming fallback | V — deterministic emergency/fabricated citation fallback |
| 66 | Existing Batch 1–9 regressions | R — prior accepted results reused; targeted touched contracts/migration run only |
| 67 | Migration consistency | V — upgrade, `alembic check`, downgrade/re-upgrade/check on tracked disposable DB; permanent check clean |
| 68 | Permanent DB contains no synthetic data | V — read-only postflight found zero rows in 17 user/operations/knowledge/chat tables |

## Actual service-backed/live run

- The opt-in test `tests/test_chatbot_api.py::test_live_nvidia_role_chat_rag_hybrid_and_multilingual` passed **1 test** in 78.53 seconds against a harness-tracked PostgreSQL database. All synthetic records were rolled back when the DB was cleaned by the harness.
- Live components: NVIDIA document embedding, query embedding, and chat completions; actual FastAPI routes with JWT sessions; actual LangGraph classifier/evidence/answer graph; real PostgreSQL role tools; persisted active synthetic document/version/chunk; pgvector exact cosine retrieval; live citation output and Telugu/Hindi response calls.
- Deterministic components: language/route/tool selection, access control, SQL filters, data aggregation, source-label validation and emergency response.
- Mocked components: none in this live test. It did not exercise every portal UI or every tool/category.
- The NVIDIA embeddings library printed its existing warning that `nvidia/nemotron-3.5-embed-1b` is present in its model catalog but has unknown type. Embedding and chat inference both succeeded; model name, credentials and vector size were not changed.
- The live language sample is small and synthetic. It verifies representative response behavior, not production-quality Telugu/Hindi translation or policy interpretation.
- No official or synthetic policy document was inserted into `resqnet_db`.

## Defects found and corrected

1. FastAPI response conversion attempted to instantiate a Pydantic `Literal`, converting a successfully stored turn into HTTP 503. The response now validates against allowed string labels. API regression passes.
2. LangGraph `ChatState` omitted the `operational_facts` channel. Graph execution silently dropped actual queried facts while returning source labels. The channel is now declared; four-role service tests verify returned facts.
3. Alembic migration added two chatbot indexes but SQLAlchemy metadata omitted them, causing `alembic check` drift. Model metadata now includes both indexes; isolated and permanent checks report no drift.
4. Citation validation fallback returned a generic review message but dropped the source citation. Fallback now retains retrieved citations so the user can inspect the actual evidence.
5. Chat routes previously rate-limited only send/retry. All conversation read/write management endpoints now use the shared PostgreSQL rate limiter.
6. Sanitization now covers common OTP/password/token patterns and address-shaped strings in addition to contacts, long IDs and coordinate pairs. It remains heuristic and is not a general PII detector.

## Acceptance limitations

- Batch 10 delivers authenticated chatbot APIs and typed response contracts, not a role-specific Streamlit UI; that is Batch 11.
- Chat is non-streaming. Evidence and citation checks happen before any response is returned, and durable turns can be retried. SSE interruption behavior is not applicable/not implemented.
- Chat LangSmith tracing is disabled (`callbacks: []`) so raw message/history/evidence cannot be exported. There is not yet a metadata-only sanitized chat-tracing adapter.
- Address and secret redaction uses patterns and role-scoped tool allow-lists. Arbitrary novel address formats, secrets inside unstructured encodings, and semantic PII are not guaranteed to be detected; the API warns users not to submit such values and location-specific text fails closed when recognized.
- No always-on chatbot worker exists; chat generation runs in the API request with provider timeout and persistent retry status. Deployment supervision/monitoring remains Batch 12.
- Broader multilingual quality, external-provider outage injection and several adversarial access cases in the 68-scenario list remain partial/unverified as marked above.

## Final verification addendum — 2026-12-09

The final targeted regression after the added cross-volunteer ownership and sensitive-log assertions completed **38 passed, 0 failed, 1 skipped**. The skipped case is the environment-gated live NVIDIA test, which was run separately and passed as recorded above. The test harness's tracked database migration cycle and cleanup succeeded. A read-only permanent postflight and `alembic check` passed at `a102b9c4e70`; no test data was left in the permanent database. Compilation, dependency health, imports, all nine agent modules, SQLAlchemy mapper setup and whitespace checks passed. The traceability rows above remain the detailed limitation register; several adversarial and provider-outage cases are explicitly partial rather than claimed as fully verified.

## Final independent Batch 10 QA — 2026-12-09

### Coverage addendum

- Added `tests/test_chatbot_api.py::test_chat_policy_documents_are_filtered_by_role_before_ranking`. It stores six synthetic active policy versions in the harness database (citizen-only, volunteer-only, NGO-only, admin-only, selected-role sharing, and all-role sharing), uses the real PostgreSQL retrieval query, and verifies the returned document set for all four server roles. No client-supplied filter is accepted by the chat request schema; role is taken from the authenticated user. Retrieval code applies the authorized-version subquery to the candidate query before semantic and lexical ranking. Synthetic query embeddings are fixed for this access-control test; live NVIDIA embedding/retrieval remains evidenced by the separate live acceptance test.
- Added `test_chat_conversation_survives_an_independent_database_session`, which disposes and recreates the SQLAlchemy engine, then reads the committed conversation/message from a new session before cleanup.
- Added `test_serialized_nvidia_payload_omits_synthetic_sensitive_inputs`. It captures the OpenAI-compatible request JSON at an `httpx.MockTransport` boundary (no external transmission) and verifies synthetic phone, email, OTP and precise coordinates are absent after production sanitization. This checks serialized payload construction; it is not a network packet capture.
- Added `test_nvidia_unavailability_returns_safe_fallback` and `test_chat_database_tool_failure_is_durable_and_sanitized`; provider/database error strings do not escape to the user and database failures leave a retryable, persisted failed turn in the disposable database.
- Final targeted suite after these additions: **43 passed, 0 failed, 1 skipped**. The one skipped case is `test_live_nvidia_role_chat_rag_hybrid_and_multilingual`, opt-in when `RESQNET_CHAT_LIVE=1`; it passed separately in the earlier live run (**1 passed**, 78.53 seconds). The final default test database upgraded through `a102b9c4e70`, passed Alembic metadata checks and downgrade/re-upgrade, and was removed through the harness. `.test-databases.json` was empty after cleanup.
- Existing Batch 8 retrieval tests remain reused evidence for expiry, geographic/disaster/category applicability, document activation/versioning and DOCX locators. The Batch 10 live run separately confirms actual stored active-policy retrieval and citation output. The full Batch 1–9 suites were not rerun.

### Independent review outcome

- No mandatory production defect was found. The shared role policies, server-derived identity, ADMIN MFA check, read-only tool registry, role-filtered shared retrieval, existing provider clients, exact-cosine RAG, citation checking, persistent conversation schema and separation from the nine-agent approval graph were confirmed in source and targeted evidence.
- The actual live NVIDIA run covered four authenticated role operational turns plus representative RAG, HYBRID, English, Telugu and Hindi calls using real PostgreSQL-backed facts and an active synthetic policy. Business data and authorization were not mocked in that live test. The new role-document matrix test uses a synthetic embedding only to test SQL authorization deterministically.
- Query-failure, provider-timeout, privacy payload construction, cross-citizen/volunteer/organization isolation, turn idempotence, retry handling, MFA/session rejection and conversation persistence now have explicit targeted evidence. No production logic changed in this independent review; added behavior is test-only.
- Remaining partial coverage is explicit in the 68-scenario matrix: mixed-script and broader language quality, a true NVIDIA outage/embedding-provider outage, concurrent multi-process turn races, an adversarial two-conversation context test, and some dynamic policy-context mutations were not separately exercised. Shared Batch 8 tests cover policy expiry/applicability/version behavior. Address/secret filtering remains heuristic and cannot guarantee detection of every arbitrary free-text PII value. The transport-capture test does not send sensitive values to NVIDIA. LangSmith chat callbacks remain disabled.
- Final non-database checks passed: compilation; FastAPI import (**28 routes**); all **9** operational-agent imports; SQLAlchemy mapper configuration (**52 tables**); `pip check`; and `git diff --check` (normal Windows line-ending notices only).
- Final read-only permanent DB check still reports `resqnet_db`, revision `a102b9c4e70`, 52 application tables, four checkpoint tables, eight reference sequences, nine immutability triggers, pgvector 0.8.6/vector(2048), ten preserved checkpoint migration metadata rows, zero checkpoint payload rows, and zero rows in the 17 checked user/operations/knowledge/chat tables. `alembic check` reported no drift.

**Decision: READY FOR ACCEPTANCE.** This is backend/API acceptance; complete Streamlit chat UX and streaming remain Batch 11. Broader multilingual quality, safe metadata-only LangSmith tracing and worker/deployment supervision remain recorded future limitations. No Batch 11 work, permanent synthetic data, credential changes, admin initialization or Git push occurred.
- Follow-up access-boundary regression: the existing conversation ownership test now also verifies that a different confirmed-MFA administrator receives 404 for a citizen-owned conversation. Targeted result: **1 passed, 0 failed**; harness migration cycle and cleanup succeeded.
- Mixed-script smoke attempt (Telugu with English assistance terms) called the actual NVIDIA-backed service with synthetic non-sensitive text and no database. Routing selected Telugu/GENERAL, but the call returned the deterministic safe FALLBACK rather than a live generated answer. The service masked the provider exception/empty response by design, so the cause was not observable; mixed-script live generation remains unverified. This does not invalidate the separately successful English/Telugu/Hindi live turns, but it is not evidence of mixed-language quality.
- Additional read-only preservation query confirmed all four Batch 9 workflow guard indexes are still present in `resqnet_db`: running Supervisor per request, allocation per approval, approval per workflow, and one active pending/approved proposal per request/type.
