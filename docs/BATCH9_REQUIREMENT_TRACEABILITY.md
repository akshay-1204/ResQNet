# Batch 9 Requirement Traceability

> **Batch 9B superseding review:** The audit below records the pre-correction
> state. The “Batch 9B resolution and current evidence” section at the end is
> authoritative for current status and supersedes prior `Partial`/`Missing`
> labels that it explicitly resolves.

Review date: 2026-12-09. This audit checked the original 30-section Batch 9
prompt and all 54 requested scenarios. `P` is the final bounded PostgreSQL
regression run; `U` is the independent test run; `L` is the live NVIDIA smoke.
The latest numbers/results are recorded in `DEVELOPMENT_CHECKPOINT.md`.

Status means the behavior was traced to an executable path and evidence, not
that a similarly named module exists. `Partial` identifies a material gap.

## Coverage by prompt section

| § | Requirement | Implementation path | Evidence | Status / limitation |
|---:|---|---|---|---|
| 1 | Agentic coordination with human authority | `app/ai/agents/supervisor_agent.py`; `app/api/routes/approvals.py` | P: `test_supervisor_proposals.py`, `test_approval_gate.py` | Partial: current service integrations have several bypasses described below. |
| 2 | Existing project inspection/reuse | Existing Batch 1–8 models, APIs, services, agents and tests reused | P, U; prior checkpoint | Implemented; no duplicate agent/checkpoint subsystem added. |
| 3 | Accepted database and provider baseline | `alembic/versions/c9b7d51a4e20_batch9_workflow_execution_guards.py` | Read-only postflight; `alembic check` | Implemented; revision and empty data state verified. |
| 4 | Preserve nine agents | `app/ai/agents/{intake,location,policy,resource,shelter,volunteer,allocation,supervisor,notification}_agent.py` | P and import check | Partial: all are loaded, but several outputs do not use the authoritative Batch 7 matching/eligibility service. |
| 5 | Persist → analyze → approve → execute | `app/api/routes/supervisor.py`; `app/api/routes/approvals.py`; `app/api/routes/allocations.py` | P: proposal, approval, checkpoint and allocation tests | Partial: no representative live run covered policy, all matching data, approval, reservation, dispatch and notification together. |
| 6 | NVIDIA structured output/retry/safety | `app/ai/agents/intake_agent.py`; `app/core/nvidia_client.py` | U; L: one live Intake smoke | Partial: malformed JSON retry tested; provider timeout/fault behavior and live downstream workflow not tested. |
| 7 | Persist request before AI, preserve source facts | proposal route persists RUNNING `AgentRun` before provider call; Batch 6 owns request transaction | P: proposal/manual fallback tests; L | Implemented for Supervisor call; no live production request. |
| 8 | Intake categories, people, vulnerability, urgency, multilingual | `intake_agent.py`; `schemas/intake.py` | P: JSON normalization; Batch 6 Unicode cases | Partial: original Unicode text persists, but no English/Telugu/Hindi live structured-intake evaluation or vulnerability extraction proof. |
| 9 | Preserve deterministic priority | `intake_agent.priority_floor`; proposal route supplies persisted priority | U: three priority-floor cases; P | Implemented after review fix. Intake cannot lower a stronger persisted priority. |
| 10 | Authoritative location and disaster eligibility | `location_agent.analyze_request_location`; `services/disaster_operations.py` | P: integration now asserts persisted UNKNOWN/manual-review result; Batch 5 geospatial tests | Partial: current zone/eligibility is recalculated from stored context, but no current-version mismatch/history write is performed by read-only agent; safety/area cases remain service tests. |
| 11 | Deterministic fraud and semantic review | Batch 6 `services/relief_requests.py::fraud_signals`; Supervisor now returns persisted `FraudReview` signals | P: persisted fraud context assertion; Batch 6 tests | Partial: no bounded AI semantic similarity is implemented. Deterministic similarity is kept; AI similarity is omitted to avoid sending citizen complaints to a provider and mixing them with policy vectors. |
| 12 | Authorized active policy RAG and exact citations | `policy_agent.py`; `services/rag_service.py`; `services/proposal_policy.py` | P: policy agent and stale-citation cases | Partial: guarded code/tests exist, but no live Supervisor run retrieved a synthetic active policy and then revalidated it through approval. |
| 13 | Actual inventory/offer/resource constraints | `resource_agent.py`; `services/relief_operations.py::match_resources` | P: Resource Agent reads persisted inventory; API service tests | Partial: Supervisor’s Resource Agent directly queries `Inventory/Resource`, not the authoritative matching service; offers, expiry and NGO verification are therefore not fully applied at proposal time. |
| 14 | Shelter capacity/suitability | `shelter_agent.py`; allocation validator in `allocations.py` | P: shelter and allocation tests | Partial: recommendation path checks status/current occupancy but omits reserved occupancy, operational suitability and disaster offer; execution revalidates capacity/suitability. |
| 15 | Volunteer/NGO responder eligibility | `volunteer_agent.py`; `services/relief_operations.py`; allocation/dispatch validators | P: volunteer and revalidation tests | Partial: the legacy Volunteer Agent does not query disaster declarations, latest non-MOCK verification, workload or operational areas; allocation/dispatch checks some eligibility again. NGO/vehicle discovery is outside this agent. |
| 16 | Complete structured allocation proposal and shortages | `allocation_agent.py`; `schemas/allocation_agent.py`; proposal API | P: proposal validation and allocation tests | Partial: current contract does not carry all required proposal evidence (disaster/config version, fraud, NGO, vehicle candidate, capacity snapshots, partial fulfillment and quantitative shortage). |
| 17 | Supervisor orchestration/routing/validation | `supervisor_agent.py` graph; specialized agents | P: all agent tests | Partial: only Policy has conditional routing; Location, Shelter, Resource, Volunteer and Allocation run for every request. No fraud/policy-conflict/quantity cross-check stage. |
| 18 | Typed persistent LangGraph state | `schemas/supervisor_checkpoint.py`; `workflows/approval_checkpoint_service.py` | P: checkpoint reconnect and approval tests | Partial: durable request/workflow/approval identifiers are used, but state is not the full minimal structured context list from the prompt. |
| 19 | Persistent HITL interrupt and review | `workflows/persistent_approval_workflow.py`; approval routes | P: persistent interrupt/reject/approve cases | Implemented for persisted proposal and approved human decision; unverified as part of one live end-to-end run. |
| 20 | Bind decisions to exact proposal/version | approval decision route; `ApprovalRequest.id` version | P: modified-plan, reviewer, deadline, rejection/revision tests | Implemented in tested paths; proposal records do not preserve every requested policy/location snapshot field. |
| 21 | Post-approval revalidation | `proposal_policy.py`; `create_approved_allocation_transaction`; dispatch validators | P: stale evidence/changed operational condition tests | Partial: resource/shelter/responder checks exist, but there is no unified revalidation of every listed condition immediately before execution. |
| 22 | Transactional reservation/allocation/concurrency | `allocations.py`; migration guard indexes | P: reservation/rollback tests; new index race test | Partial: transactions and guards exist; no injected process-crash test at both commit boundaries. |
| 23 | Notification events and retry/delivery | `notification_agent.py`; `notification_service.py`; approval and dispatch routes | P: notification authorization/idempotency; dispatch enqueue regression | Partial: in-app/email queue record is persisted best effort; live SMTP and supervised retry worker are deferred to Batch 12. |
| 24 | Admin manual fallback | `/ai/supervisor/proposals/manual` | P: `test_admin_manual_fallback_does_not_call_nvidia` | Implemented for persisted facts and shared approval/execution path. |
| 25 | Security/privacy/observability | `intake_agent.py`; `supervisor_agent.py`; service/API role checks | P: role/privacy tests; U; L | Partial: known sensitive values are redacted and Supervisor graph tracing disabled; arbitrary free-text PII and LangSmith export behavior were not comprehensively verified. |
| 26 | Workflow/status/proposal APIs | Supervisor, approval and agent-run routes | P: HTTP authorization and workflow tests | Partial: failed-workflow retry API is absent; existing `agent-runs` GET endpoints are ADMIN-only, while citizen-scoped workflow summaries are not complete. |
| 27 | Incremental migration and preservation | `c9b7d51a4e20` | P: upgrade/downgrade/re-upgrade; permanent read-only check | Implemented; four indexes only, no new tables or checkpoint ownership changes. |
| 28 | 54 requested tests | Batch 9 tests plus Batch 1–8 tests already recorded in checkpoint | P/U/L and prior checkpoints | Partial: no single test plan covers all 54; concurrency tests were added for all four indexes, but crash, comprehensive matching and full live E2E remain unverified. |
| 29 | Reliability/scalability/availability/maintainability/security | existing DB transactions, services, bounded calls and fallback | P, U | Partial: manual fallback and persistence are supported; no load/worker-supervision test and some agents bypass central service contracts. |
| 30 | Documentation and truthful final report | this matrix; `DEVELOPMENT_CHECKPOINT.md`; plan/runbook | doc review and verification below | Implemented for audit/report; unresolved implementation gaps mean Batch 9 is not acceptance-ready. |

## Requested test scenarios (54)

`P` = latest tracked-disposable Batch 9 group. `U` = independent intake/model
tests. `L` = live NVIDIA smoke. Previously recorded evidence is called out
where a scenario was not in the latest focused group.

| # | Scenario | Implementation / test evidence | Actual result | Status / limitation |
|---:|---|---|---|---|
| 1 | Request persists before AI | proposal route commits RUNNING `AgentRun`; P: manual fallback and provider-path tests; L | P passed; L passed | Implemented; synthetic only. |
| 2 | Nine agents import | nine `app.ai.agents.*_agent` modules; import check | all 9 imported | Implemented. |
| 3 | Valid structured output | `test_intake_agent.py::test_nvidia_json_variants_are_normalized_and_private_location_discarded`; L | U passed; live smoke passed | Implemented. |
| 4 | Invalid LLM output | `test_invalid_structured_output_retries_once_then_fails` | U passed | Implemented. |
| 5 | Provider timeout and retry bounds | `nvidia_client.py` 60s timeout; no timeout fault injection | No targeted runtime timeout result | Partial. |
| 6 | Deterministic priority preservation | `test_intake_priority_never_downgrades_persisted_triage` (3 cases) | 3 passed in U/P | Implemented by this review. |
| 7 | Multilingual intake | Unicode persistence is Batch 6; no three-language live Intake evaluation | Previously recorded persistence tests; no live quality evidence | Partial. |
| 8 | Geographic eligibility | `location_agent.py` now calls `disaster_eligibility`; P integration | passed; unconfirmed test location classified UNKNOWN/manual review | Partial: no full eligibility boundary matrix through Supervisor. |
| 9 | Location uncertainty | Batch 5 `geospatial.py` tests; new persisted-context result | prior service tests passed; new P assertion passed | Partial: GPS freshness/accuracy change races not exercised through agent. |
| 10 | Fraud review without auto-denial | `fraud_signals` at request intake; Supervisor returns persisted review; P | persisted signal assertion passed; no denial path added | Implemented for review signal; semantic AI omitted. |
| 11 | Empty KB fallback | RAG empty-result path; manual proposal test | P policy/manual tests passed | Implemented; not part of live call. |
| 12 | Authorized policy citations | Policy Agent/RAG filters and citation checks; stale citation regression | P passed | Partial: no synthetic live RAG/proposal approval chain. |
| 13 | Prompt injection defense | RAG system prompt/quoted untrusted excerpts; policy/RAG regressions | mocked/unit evidence previously passed | Partial: no live injection red-team run in Supervisor workflow. |
| 14 | Actual inventory | Resource Agent DB query; `test_resource_agent.py` | P passed | Partial: recommendation ignores authoritative disaster-specific offer/expiry filters. |
| 15 | Actual shelter capacity | Shelter Agent SQL query; `test_shelter_agent.py` | P passed | Partial: reserved occupancy/operational suitability omitted in recommendation path. |
| 16 | Verified responder matching | `test_volunteer_agent.py`; allocation validators | P passed | Partial: proposal stage does not apply complete eligibility service. |
| 17 | Unavailable resource excluded | allocation quantity validation and Batch 7 resource tests | P passed for selected quantity limits | Partial: unoffered/expired stock can appear as a recommendation. |
| 18 | Suspended responder excluded | volunteer agent status filtering; Batch 4/7 tests | P and prior Batch 4 tests passed | Partial: latest identity provider record and disaster availability not checked by recommendation agent. |
| 19 | Full proposal | `test_supervisor_proposal_approval_and_allocation` | P passed | Partial: proposal evidence fields listed in §16 are incomplete. |
| 20 | Partial fulfillment | `AllocationAgent` current exact quantities | No partial-proposal test/result | Missing. |
| 21 | Explicit shortages | `ResourceAgent` marks missing categories; no quantitative shortfall | P passed for category absence only | Partial/missing quantitative shortage. |
| 22 | Proposal validation failure | schema validation; `test_modified_plan_rolls_back_decision` and invalid-plan tests | P passed | Implemented for approval binding, not all cross-agent inconsistencies. |
| 23 | Persistent HITL interrupt | approval checkpoint route and `test_supervisor_proposal_approval_and_allocation` | P passed | Implemented. |
| 24 | Checkpoint across processes | `test_supervisor_checkpoint.py::test_checkpoint_interrupt_and_resume`; approval reconnect test | P passed using separate PostgreSQL connections | Implemented across connection restart; process-manager restart not separately simulated. |
| 25 | Authorized resume after restart | `resume_approval_checkpoint`; approval gate tests | P passed with fresh connection | Partial: process restart plus full API authorization not exercised end-to-end. |
| 26 | Unauthorized workflow access | `test_checkpoint_citizen_access_rejected`, wrong-thread/request tests | P passed | Implemented. |
| 27 | Citizen cannot approve | `test_citizen_cannot_verify_approval` | P passed | Implemented. |
| 28 | Admin without MFA denied | approval gate/MFA tests | P passed | Implemented. |
| 29 | Exact proposal version | `test_modified_approval_proposal_blocks_resume` | P passed | Implemented. |
| 30 | Rejection reserves nothing | `test_rejection_resumes_and_blocks_allocation` | P passed | Implemented. |
| 31 | Revision creates new proposal version | `test_revision_decision_creates_new_reviewable_proposal` | P passed | Implemented. |
| 32 | Superseded proposal denied | exact-plan/latest-approval checks; proposal tests | P passed | Implemented. |
| 33 | Duplicate approval execution prevention | approval row locks, execution guard; proposal tests | P passed | Implemented; full resume race is still not covered. |
| 34 | Concurrent workflow-start protection | `uq_agent_runs_supervisor_running_request`; new index race test | one insert/one conflict in isolated DB | Implemented. |
| 35 | Concurrent approval/resume protection | `approval_checkpoint_service.py` DB lock; no paired concurrent resume test | No direct concurrent resume result | Partial. |
| 36 | Resource changed after approval | allocation revalidation; `test_operational_revalidation_failure_records_revision` | P passed | Implemented for tested inventory/responder conditions; not every resource class. |
| 37 | Policy changed after approval | `proposal_policy.py`; `test_stale_policy_citation_cannot_be_approved` | P passed | Implemented for citation/version applicability test. |
| 38 | Responder eligibility changed | allocation execution validation; operational revalidation regression | P passed | Partial: vehicle/NGO/volunteer all-state matrix not fully tested. |
| 39 | Disaster closed before execution | allocation service checks lifecycle; Batch 5 lifecycle tests | prior Batch 5 tests passed | Partial: no dedicated Batch 9 close-between-approval-and-resume race test. |
| 40 | Transactional reservation success | allocation reservation service; approved proposal integration | P passed | Implemented in mocked structured-agent flow. |
| 41 | Rollback on execution failure | transactional checkpoint tests and allocation rollback cases | P passed | Implemented for injected transactional errors. |
| 42 | Crash after approval | persisted decision/checkpoint and reconnect tests | Reconnect passed; crash-point injection absent | Partial. |
| 43 | Crash after allocation commit | allocation-per-approval unique index and idempotent existing allocation | unique index passes; crash recovery not injected | Partial. |
| 44 | Duplicate allocation prevention | `uq_allocations_approval_request`; new index race test | one insert/one conflict | Implemented. |
| 45 | Duplicate notifications | `create_notification` event key; dispatch event test | P test persisted one event after repeated call | Implemented. |
| 46 | Notification failure does not undo allocation | post-commit notification exception handler in approvals/dispatch | code path reviewed; no dedicated failure injection in latest P | Partial. |
| 47 | AI unavailable manual fallback | `test_admin_manual_fallback_does_not_call_nvidia` | P passed | Implemented. |
| 48 | RAG unavailable fallback | explicit empty-evidence and manual review behavior | P policy tests passed | Partial: no provider outage integrated through proposal route. |
| 49 | Manual proposal safeguards | manual route shares saved recommendation/checkpoint/approval path | P passed | Implemented. |
| 50 | Cross-role/citizen isolation | Supervisor role and approval ownership tests | P passed | Implemented for tested routes. |
| 51 | Sensitive info excluded from AI/traces | Intake redaction tests; tracing disabled in Supervisor | U/P passed for known values | Partial: arbitrary text PII and LangSmith sink absence were not proven. |
| 52 | Batch 1–8 regression coverage | documented prior batches and focused reused suites | prior checkpoint evidence reused | Partial: no complete cross-batch suite run in this QA pass. |
| 53 | Migration/schema consistency | runner upgrades/downgrades/re-upgrades; Alembic checks | P passed; permanent `alembic check` clean | Implemented. |
| 54 | Permanent DB remains synthetic-free | `scripts/verify_batch9_application_db.py` read-only | `resqnet_db`, c9b7d51a4e20, counts 0 | Implemented and verified. |

## Four Batch 9 index guards

The migration adds four database uniqueness safeguards; none adds tables or
changes checkpoint ownership:

1. `uq_agent_runs_supervisor_running_request`: only one `RUNNING` Supervisor
   execution per non-null request.
2. `uq_allocations_approval_request`: one allocation execution per approval
   record.
3. `uq_approval_requests_workflow`: one approval row per workflow ID.
4. `uq_approval_requests_active_request_type`: one pending or approved
   proposal of a given type per request; rejected/revision-requested history
   remains available.

A new isolated two-connection race regression attempts both inserts
simultaneously for each guard; each race must yield exactly one commit and one
unique conflict. The four names are also checked after migration upgrade.

## Agent execution audit

| Agent | Actual path | Review result |
|---|---|---|
| Intake | `supervisor.py` invokes the configured NVIDIA client before graph analysis; normalized Pydantic output is stored in the `AgentRun`. | Real provider smoke passes. It does not extract all prompt-requested vulnerability/quantity details. Deterministic persisted priority now acts as a floor. |
| Location | Supervisor graph invokes `analyze_request_location`; it uses stored coordinates and now calls Batch 5 `disaster_eligibility` for current zone/context. | It does not persist a new classification-history record (appropriate for a read-only agent); full mismatch/config-history matrix is not tested here. |
| Policy | Runs only when both `policy_document_id` and question are supplied; calls shared authorized RAG with persisted request ID. | Code path is conditional and citations are checked; not live-run together with the new full service chain. |
| Resource | Runs for every request; directly joins `Inventory` and `Resource`. | Defect/limitation: bypasses `relief_operations.match_resources`, so verified disaster support offers, expiry, area and NGO validity are not uniformly applied before ranking. |
| Shelter | Runs for every request; reads active shelters and calculates distance. | Defect/limitation: does not use the authoritative operational matching rules or account for every existing reservation/suitability field at recommendation time. |
| Volunteer | Runs for every request; filters basic volunteer status, user active/phone and matching profile skills. | Defect/limitation: no disaster-specific availability/workload/latest non-MOCK identity check in candidate query. Execution validation is stricter but proposal can be misleading. |
| Allocation | Calls the three legacy agents, checks explicitly requested quantities against returned inventory, and returns a recommendation only. | Correctly does not reserve. It does not produce requested partial fulfillment/shortage/capacity and full evidence snapshot contract. |
| Supervisor | Validates persisted user role/request, then sequentially calls Location, Shelter, Resource, Volunteer, Allocation; Policy alone is conditionally skipped. | Defect/limitation: category-irrelevant agents still execute; fraud indicators are now surfaced from persisted review but no cross-agent consistency/policy-conflict validator exists. |
| Notification | Validates persisted events and recipient relationships; approval and now dispatch routes call it post-commit and dedupe with stable event keys. | In-app/email queue record only. No SMTP claim; delivery and worker retries remain unverified/Batch 12. |

## End-to-end evidence boundary

The actual live NVIDIA run is **not a full end-to-end workflow**. It called the
configured generation model for structured Intake, persisted that result, and
created a pending LangGraph human-review interrupt on a tracked disposable
database. The downstream Supervisor recommendation was mocked in that smoke.
The additional request to exercise real policy, offer-qualified inventory,
vehicle, shelter, volunteer eligibility, approval, transactional allocation,
dispatch and notifications together was not satisfied: the agent/service
trace above shows that several candidate agents bypass the accepted
authoritative matching service. A test claiming full actual service coverage
would hide the integration gap, so it is recorded as a blocker rather than
represented by a partially mocked run.

## Batch 9B resolution and current evidence — 2026-12-09

| Prior blocker | Production correction | Actual evidence | Current status / limitation |
|---|---|---|---|
| Resource Agent bypassed authoritative offer and inventory eligibility | `app/ai/agents/resource_agent.py` now consumes `services.relief_operations.match_resources`; availability includes verified NGO, disaster offer, area/time, expiration, reserved/dispatched/damaged stock and units. Recommendations do not reserve stock. | Full service-backed E2E plus resource agent regression; synthetic expired/unavailable and insufficient cases are excluded or reported. | Resolved. Cross-disaster commitments and all possible resource classes are constrained by the shared matcher; road safety/travel time are not inferred. |
| Shelter Agent omitted authoritative capacity/suitability | `app/ai/agents/shelter_agent.py` reuses the shared shelter candidate matcher, including operational state, capacity less occupancy/reservations, facilities/accessibility, disaster and incident suitability. | Full service-backed E2E persisted a suitable shelter; focused shelter regressions passed. | Resolved. |
| Volunteer Agent omitted verified disaster eligibility | `app/ai/agents/volunteer_agent.py` reuses authoritative responder matching for latest non-MOCK identity, approval/readiness, disaster availability, skills, operational area, workload/commitments and location uncertainty. | Full service-backed E2E persisted a verified, available volunteer assignment; focused volunteer regressions passed. | Resolved. Recommendations remain proposals; execution revalidates eligibility. |
| Proposal omitted shortages and evidence | `app/ai/agents/allocation_agent.py`, allocation schemas and `allocation_recommendation_plan()` now persist proposal/version/workflow references, deterministic priority, zone/config snapshot, requested/proposed quantities and units, concrete references, fulfillment state, shortages, unfulfilled requirements, policy citations, fraud signals, unresolved information and limitations. Vehicle use requires a concrete matched vehicle and an administrator-provided cargo weight validated against its actual capacity. | E2E asserted full fulfillment and a separate 60-requested/50-available/10-shortfall result without reservation. | Resolved for supported inventory, shelter, volunteer, vehicle and policy fields. Unknown quantities stay explicitly unknown; they are not silently fabricated. |
| Conditional routing ran irrelevant specialist agents | `app/ai/agents/supervisor_agent.py` conditionally routes resource, shelter and volunteer branches from persisted assistance categories/quantities, always runs location and policy safeguards, then validates a proposal. Result records executed and skipped agents with reasons. | Default Batch 9 suite (91 passed) and actual combined evacuation/water E2E. | Resolved. Combined requests may execute multiple relevant specialists. |
| RELIEF_COORDINATOR could not retrieve persisted request policy context | `app/services/retrieval_service.py` permits request-scoped coordinator retrieval while retaining role, active-document and applicability filters; arbitrary non-admin context remains restricted. | `tests/test_policy_agent.py` included in focused regression. | Resolved. |
| Proposal rejected a valid vehicle-backed plan without cargo information | `SupervisorProposalInput.vehicle_cargo_weight_kg` is explicit, finite and positive; server checks the selected vehicle is a real match and the declared payload fits its persisted cargo capacity. | Actual approval-to-dispatch E2E. | Resolved; cargo weight is an operational input and must be supplied when inventory is transported by vehicle. |
| Dispatch rejected a valid approved plan because execution metadata was compared to the whole review snapshot | `app/api/routes/allocations.py` verifies the exact approval reference/snapshot, then compares executable allocation fields separately. | E2E dispatch and repeated dispatch verified one movement and one assignment notification. | Resolved. |
| Automatic RAG policy schema required a manually selected document ID | `PolicyAgentResult.document_id` is optional when shared RAG selects applicable active evidence from persisted request context. | Live E2E retrieved a synthetic active policy and persisted actual citation/version. | Resolved. |

### Current nine-agent execution result

All nine existing agents remain in use. Intake used the configured live NVIDIA
model in the opt-in acceptance test. Location, policy retrieval, inventory,
shelter, volunteer, vehicle, allocation and notification data came from actual
services and synthetic PostgreSQL rows in the tracked disposable database.
Allocation and notification drafting remain deterministic where an LLM adds no
value. No recommendation path reserves stock. The full proposal was interrupted
for human review; the authorized administrator approval, locked reservation,
allocation, assignment, separate dispatch and deduplicated notification event
were executed through application operations.

### Recovery and approval guarantees

The approval API locks the approval row and records decision, request history,
allocation work and LangGraph checkpoints using the same SQLAlchemy/psycopg
connection and transaction. A failure before commit rolls back both checkpoint
and business writes. After commit, an identical retry reads the committed
allocation instead of executing it again. The database unique allocation-per-
approval index is the final duplicate guard. Persistent interrupt/reconnect is
verified with an independent PostgreSQL connection; repeated approval/dispatch
and unique-index races are tested. A forced operating-system process kill at
each commit instruction was not performed; atomic database transaction
semantics and idempotent retry are the recovery mechanism, not a claim of a
separate crash-injection test.

Post-approval checks bind the exact approval/proposal version, current request
and disaster eligibility/configuration, current cited policy rows under lock,
and matched inventory, offer, volunteer, shelter and vehicle candidates before
reservation. A changed material condition returns the proposal for new review;
resources are not substituted silently. Dispatch remains a separate
administrator-authorized operation.

### Current scope and limits

- AI semantic duplicate analysis remains intentionally omitted: deterministic
  Batch 6 fraud signals stay authoritative and review-only; sending complaint
  narratives to an external model or the policy vector collection is not
  justified without a separate privacy-reviewed design. It is not used to deny
  or lower emergency assistance.
- English, Telugu and Hindi original request text is persisted/retrieved as
  Unicode in Batch 6. The Batch 9 E2E used an English synthetic request; a live
  multilingual LLM quality evaluation was not run, and translation is not
  claimed.
- Live SMTP and always-on notification worker supervision remain Batch 12.
  The E2E verified a deduplicated persisted notification event, not delivery.
- Four role-specific chatbot UI and complete Streamlit portal integration
  remain Batches 10 and 11.
- The NVIDIA endpoint emitted a compatibility-catalog warning that the model
  type was unknown. Actual embedding, query embedding, RAG and Intake succeeded
  live at the configured 2048 dimension; the model and configuration were not
  changed.
