# Adapter Workflow For Generated Runs

Author and audit the adapter as an independent API oracle before reading or testing generated
code. Do not tune mock behavior to the current Listener/Connector.

## Isolation

Phase A may read only `api_info.json`, `communication_model.md`, and this workflow.

Phase A may write only the per-run adapter and freeze. Do not read `generated/` or compile/e2e
logs. Phase B1/B3 treat adapter, contracts and freeze as read-only and may patch only
`runs/<job>/generated/`. Conditional Phase B2 may repair the adapter and replace the freeze only
under the evidence rules below; the two contracts remain read-only. Never use
`LLM_CC/AdaptixC2/` as a test deployment target.

Do not modify common harness files for a platform adapter. Staging belongs under
`test_layer/work/` and its derived WSL copies.

## Contract Sources

Use:

- `api_info.json.selected_apis` for routes, request fields, consumed success fields, errors,
  pagination and state effects;
- `api_info.json.credential_model` for operator, credential and runtime-derived fields;
- `api_info.json.mock_contract` for execution scenarios and validation;
- `api_info.json.feasibility.strict_audits.*.test_obligations` for mandatory fault scenarios;
- `communication_model.md` for registration, heartbeat, task/result, file transfer, recovery,
  the materialized topology, isolation and cleanup behavior.

Do not infer endpoints or response shapes from generated code. Implement only the reachable
contract execution slice, not the entire external API.

## Architecture

Generate one adapter module as one complete simulated third-party platform:

```text
api_info.json + communication contract
                   ↓
        routes + platform state machine
                   ↓
          one MockPlatform adapter
                   ↓
      TEST_VARIANTS configuration overlays
                   ↓
       Windows agent ↔ WSL listener tests
```

Routes, validation and response schemas belong to the platform and never vary by test point.
A variant may only initialize state, schedule contract-valid faults and declare expected
checks.

Platform time is part of request/response schema, not test decoration. Mirror
`api_info.temporal_contract` exactly in `PLATFORM_CONTRACT.temporal_contract`. Parse every time
field using its declared representation, unit and timezone; apply declared conversions and compare
relations only after normalization. The Mock must reject malformed units/formats and reversed
ranges with no state mutation. A conversion requires an observed `unit_conversion` Oracle case;
a relation requires both `valid_boundary` and `reversed_range` cases mapped to real variant checks.
Checking only that start/end keys exist is forbidden.

## Required Adapter Interface

```python
PROTOCOL = "<api_info.protocol>"

PLATFORM_CONTRACT = {
    "operation_keys": ["<every reachable selected_apis key>"],
    "temporal_contract": {"<exact api_info.temporal_contract>": "<value>"},
    "carrier_binding": {
        "selected_payload_binding": {"<exact api_info binding>": "<value>"},
        "minimum_safe_raw_bytes": 10240,
        "selected_safe_raw_payload_bytes": 10240,
    },
    "protected_bootstrap_operation_keys": ["<token/auth operation not faulted by canonical variants>"],
    "fault_plan": {
        "happy_path": [],
        "response_robustness": [
            {
                "fault": "retryable_response",
                "operation_key": "<target operation key>",
                "activate_after": "authentication",
            },
        ],
        "pagination_and_listener_restart_recovery": [],
        "resource_discovery": [],
        "delete_as_ack": [],
    },
    "test_obligation_map": {
        "<exact strict-audit obligation>": {
            "variant": "resource_discovery",
            "checks": ["eventual_visibility", "single_physical_resource"],
        },
    },
}

TEST_VARIANTS = {
    "happy_path": {
        "feature": "channel_lifecycle",
        "applicable": True,
        "faults": [],
        "checks": ["registration", "idle_heartbeat", "two_task_round_trips"],
    },
    "response_robustness": {
        "feature": "response_parsing_and_retry",
        "applicable": True,
        "faults": ["contract_valid_field_shuffle", "retryable_response"],
        "checks": ["robust_response_consumption", "retry_converged"],
    },
    "pagination_and_listener_restart_recovery": {
        "feature": "complete_traversal_and_listener_restart_recovery",
        "applicable": True,
        "faults": ["two_page_dataset", "listener_restart"],
        "checks": ["last_page_visited", "stable_id_dedupe", "stable_watermark", "same_agent_continues_polling"],
    },
    "resource_discovery": {
        "feature": "bootstrap_and_eventual_visibility",
        "applicable": True,
        "faults": ["delayed_list_visibility"],
        "checks": ["direct_get_verified", "single_physical_resource", "eventual_visibility", "single_writer_bootstrap"],
    },
    "delete_as_ack": {
        "feature": "durable_ack_and_cleanup",
        "applicable": True,
        "faults": ["contract_declared_terminal_observation"],
        "checks": ["ack_precondition_proved", "cleanup_converged"],
    },
}

def default_listener_config(ctx):
    ...

def initial_platform_state(ctx):
    # Complete platform model; independent of a test variant.
    return {"objects": {}, "tokens": {}, "observations": {}}

def configure_variant(ctx, state):
    # Apply only state/fault overlays for ctx.variant.
    return state

def handle_request(method, path, query, headers, body, state):
    ...

def evaluate_variant(ctx, state, runtime):
    # Return exactly the check IDs declared by TEST_VARIANTS[ctx.variant].
    return [{"id": "registration", "ok": True, "details": "..."}]
```

`handle_request()` may return a payload, `(status, payload)`, or
`(status, headers, payload)`. Keep all mutable platform state in `state`.

Adapter 不声明、推导或审核 generated source 的 endpoint 符号。Mock server 固定由
runner 提供 `ctx.mock_base_url=http://127.0.0.1:<dynamic-port>`；第三阶段通过 codegen
统一生成的编译期端口开关把 Listener/Connector 指向该地址。Adapter 只按正式 API
path/query/header/body 契约处理请求，不提供 URL 字符串替换规则。

`initial_platform_state()` builds the simulated platform once per isolated test instance.
`configure_variant()` may mutate only data, clocks, visibility schedules, response ordering and
contract-valid faults; it must not replace route logic or schema. `evaluate_variant()` receives
the persisted mock state and the Windows/WSL runtime observation object as its third argument.
The runner rejects missing, extra or duplicate check IDs.

### Bootstrap and fault-scope invariant

- Identify token exchange, credential validation and every operation required to obtain the first
  usable authenticated client in `protected_bootstrap_operation_keys`. The list may be empty only
  when the contract proves there is no programmatic bootstrap operation.
- `fault_plan` has the same five ordered keys as `TEST_VARIANTS`. Every string in a variant's
  `faults` list appears exactly once as a plan entry and no undeclared plan entry is allowed.
- Each plan entry names one exact selected operation key (or `__runtime__` for a harness-only
  scenario) and an activation barrier: `authentication`, `registration`, or
  `first_success:<operation_key>`.
- None of the five canonical variants is an authentication-failure test. A plan may never target
  a protected bootstrap operation; authentication and all prerequisites before the activation
  barrier must use the same successful baseline as `happy_path`.
- `configure_variant()` records schedules but does not make them globally active. `handle_request()`
  applies a fault only when both its exact operation key and activation barrier match. A generic
  “if variant then return 404/429” branch before route selection is forbidden.

### Scope enforcement

- Mirror `api_info.auth.scopes`, `auth.scope_hierarchy` and `auth.scope_coverage` into
  `PLATFORM_CONTRACT`. Compute `effective(granted)` by downward closure (a granted
  superset covers its documented subsets).
- Any request to a selected endpoint whose `required_scopes` do not intersect
  `effective(granted)` must return HTTP 403 PERMISSION_DENIED with zero platform state
  change — the same rule the real platform enforces.
- Freeze must fail if `auth.scope_coverage.status != "covered"` or any selected
  operation is uncovered: the Oracle must not silently implement a broken scope grant.

### Executable-evidence rules

- Initialize every mutable state collection in `initial_platform_state()` and read it with
  missing-safe access. A check must not depend on a key that its driver cannot create.
- Canonical harness evidence is read directly from the third argument's top level. This includes
  `task_codec_ok`, `steady_state_ok`, `lifecycle_evidence`, `multipart_driver`,
  `listener_returncode`, `agent_count`, `heartbeat_count`, `tasks_queued`,
  `task_update_count`, `distinct_task_update_count`, `runtime_errors`, and runtime-driver
  `run_<sanitized_stable_id>` aliases. Each runtime-driver result is available both as
  `runtime_driver_evidence[stable_id]` and that direct alias. Stable IDs must match
  `^[a-z][a-z0-9_.-]*$`; `.` and `-` sanitize to `_`, alias collisions are rejected, and
  callable names (including `<lambda>`) never affect the runtime schema. Do not read these keys
  through `runtime.evidence` or `listener_result`.
- `listener_result` remains available only for platform-specific raw details that have no
  canonical top-level harness key. It is not a compatibility container for common evidence.
- `multipart_driver` contains exactly `enabled`, `fixture_bytes`, `queued`, `result_verified`,
  `failure`, `payload_sha256`, `remote_path`, and `cat_task_id` (a retained compatibility name for
  the current download task ID). A happy-path bidirectional upload/download check must use only
  these fields. `ok`, chunk-count names, internal/source/received
  SHA names, and `payload_bytes` are not public evidence and receive no compatibility aliases.
- Before freezing, identify the concrete driver for every check and the exact state or runtime
  path it observes. Reject checks backed only by adapter-authored booleans, constants,
  nonexistent runtime fields, or events that no request path can produce.
- Do not require mutually exclusive outcomes. In particular, idempotency means one physical
  resource per idempotency key after retries; it does not mean both `create_count == 1` and a
  duplicate-create event that necessarily increments that count.
- Do not require more Agents, task types, or file transfers than the variant actually launches.
  A single-Agent driver may verify parent/direction ownership for the observed Agent, but may
  not claim a two-Agent runtime test.

## Listener Configuration And Authentication

- Include every `operator_supplied_fields` entry and irreducible selector in
  `default_listener_config()`.
- Omit every `runtime_derived_fields` entry. Return derived tokens/IDs only through mock
  authentication, discovery or resource APIs.
- Preserve every required member of each `operator_acquisition_groups` bundle. Reject missing
  or incorrect required members; field count is not operator effort.
- Allow non-secret runtime tuning fields only when the harness or frozen contract requires
  them. Do not introduce an operator encryption key or resource ID absent from the operator
  contract.

## Strict Request/Response Model

- Validate required headers, content type, route/path fields, query names/types/bounds,
  request body shape, encodings and mutually exclusive parameters from the execution slice.
- Build successful responses from `consumed_fields`: echo only entries whose `in` is
  `response`; never echo `in: path`/`query`/`header`/`request`/`derived` fields in the body
  (for example a get-by-id response omits the path-parameter ID), and do not add fields merely
  because generated code expects them. Record an executable check that the consumer derives
  non-response fields from the request path/query/context instead of the response body.
- Apply declared `state_effects` before later reads.
- Return declared `fatal`, `retryable` or `terminal_or_not_found` classes. Error-body detail is
  required only when the contract says the consumer reads it.
- Do not assume JSON field order unless official evidence guarantees it.
- Keep mock responses structurally faithful to official contracts and recorded evidence.
- Model request aliases and canonical response IDs as different values whenever the contract
  says the platform does so. For example, accept `"root"` in a request but return an opaque
  root ID in parent/resource response fields. Never echo an alias merely because generated
  code compares against it.

## Five Functional Test Points

Freeze schema 7 requires all five entries in `TEST_VARIANTS` and an exact temporal contract mirror. A test point may be
`applicable=false` only with a non-empty contract-backed `not_applicable_reason`; the runner
reports it as skipped instead of inventing behavior.

### `happy_path`

Exercise authentication/resource resolution, valid registration, repeated heartbeat and two
task/result cycles separated by a real idle Sleep. In every channel, first drive one Listener →
Agent and one Agent → Listener Carrier through the selected payload binding with at least 10240
raw bytes, then verify exact body/field surface, byte length, SHA-256, ACK and cleanup. Drive a
logical payload requiring at least two application chunks when `MAX_LOGICAL_SIZE >
CHUNK_RAW_SIZE` and the public driver can legally construct it. File-specific commit checks
remain conditional on a file-task contract, but chunk parse/decode/reassembly/ACK checks are
unconditional. Never lower production chunk capacity to force a multipart observation.

### `response_robustness`

Exercise only contract-relevant variations: optional consumed fields, unstable JSON field
order, empty/non-empty polls, multi-item batches, mixed directions and declared retryable
responses such as rate limits.

For every list/search/poll that may return unrelated platform objects, build a mixed dataset
from `carrier_contract.list_item_classification`. Place contract-proven non-candidates before,
between and after valid Carriers, including at least one non-candidate that omits
carrier-only required fields. The variant must prove:

- unrelated items are ignored and do not fail the containing page;
- no ACK, delete, update, Carrier dedupe entry or other channel side effect targets them;
- a positively matched but malformed Carrier is rejected or quarantined and remains unacked
  and undeleted;
- the adapter did not hardcode one platform's noise form: non-candidates may be system
  messages, user content, audit/control records, tombstones, hidden/deleted objects, files,
  events, pages or other contract-declared object variants.

### `pagination_and_listener_restart_recovery`

For every `pagination_required=true` operation:

- construct at least two pages using the real continuation contract;
- verify last-page access, stable-ID dedupe and complete ACK/processing;
- when mixed item types are contract-reachable, make at least one page contain only
  non-candidates while still returning continuation, then place a valid Carrier on a later
  page and verify it is processed;
- restart the Listener; verify the still-running Agent retains the same Listener Watermark and runtime AgentID, continues polling after bounded backoff, and the restarted Listener restores runtime state from that valid poll; bounded rescan is permitted only within one still-running process;
- exercise cursor repetition/expiry or offset drift only when declared by the contract.

Skip only when `pagination_required=false` includes an enforceable `single_page_proof`.

### `resource_discovery`

For each create-then-list/search initialization path, make direct get succeed while discovery
hides the new object for the contract-required bounded delay. Verify no fail-fast startup,
one physical resource per stable idempotency key after retries, and eventual exact discovery.
Do not combine a raw create-attempt count assertion with duplicate convergence. Cover zero/multiple
candidates and deterministic selection only when reachable in the contract.

When an initialization request uses an alias but responses use canonical IDs, this variant
must materialize a different opaque ID in create/list/direct-get responses and verify same-process
discovery reuses the physical resource. After Listener restart, require recovery from the same
Watermark/AgentID scope rather than a new handshake. Literal alias-to-response comparison and duplicate creation
must fail the variant.

For `listener_agent_direction_carrier`, delay list visibility of the Agent-created agent/uplink
containers independently while direct-get remains successful. Record every container create with
role, parent, physical ID and its position relative to a valid Agent poll. Require exactly this
order: Agent container/uplink exist → valid poll is accepted → one downlink is created →
the next poll can consume it. Fail on any downlink before a valid poll, any second uplink/downlink
under the same parent even if later canonical selection converges, or any create fallback caused
only by delayed discovery. This is a role-level uniqueness assertion, not merely one resource per
idempotency key.

### `delete_as_ack`

Exercise every terminal observation form enumerated by `mock_contract` for the selected ACK
transition. Converge only when current-session state contains the expected protocol-owned physical
ID, ownership evidence and recorded ACK/cleanup intent. Do not invent platform response forms not
present in the contract.

## Test Obligations And Executable Checks

- List every reachable `selected_apis` key in `PLATFORM_CONTRACT.operation_keys`; freeze rejects
  missing and extra keys.
- Map every `api_info.feasibility.strict_audits.*.test_obligations` entry exactly once in
  `PLATFORM_CONTRACT.test_obligation_map` to an applicable variant and declared check IDs.
- Check outcomes from observed requests and state transitions, not adapter-authored constants
  alone.
- Record idempotency keys and resulting physical IDs, continuation/checkpoint events, task/result IDs,
  ACK/cleanup intent and resource scopes needed to prove the contract.
- Record classified non-candidate IDs, positively matched malformed candidate IDs, and all
  mutation/ACK targets so checks can prove that unrelated objects had no side effects and
  malformed candidates remained unacked.
- Verify runtime-derived values were obtained through mock APIs rather than listener config.
- Verify targeting and cleanup against every Agent actually launched by the variant. Require a
  two-Agent runtime assertion only when the driver launches two Agents.

## Universal Chunk/Reassembly Checks

Apply to every selected communication model and make them executable from `happy_path`:

- derive the exact safe raw limit from the selected payload binding, platform, parser/stream and
  HTTP bounds, and reject any production chunk size below 10240 bytes;
- unconditionally drive a complete selected-binding Carrier of at least 10240 raw bytes in both
  directions through the generated code, verifying the exact write/read surface, length and
  SHA-256;
- when `MAX_LOGICAL_SIZE > CHUNK_RAW_SIZE` and the driver can construct a larger legal payload,
  also drive at least two chunks in both directions, with a nonfinal chunk exactly at the safe
  limit;
- only when the selected binding embeds payload in Base64+JSON, verify every serialized Envelope
  remains strictly below the JSON parser and platform-object limits; raw/media body bindings use
  their binary stream limits and do not inherit Base64-in-JSON expansion;
- deliver chunks out of order and repeat one identical chunk; require one logical delivery;
- inject the same sequence with conflicting size/hash/data; require bounded rejection without
  ACK and without corrupting another assembly;
- interleave heartbeat or another logical message between fragments and require the original
  assembly to survive;
- for JSON/Base64 bindings observe JSON parse and per-chunk Base64 decode; for raw/media bindings
  observe bounded binary stream reads/writes without routing payload through the JSON parser;
  in both cases observe checked 64-bit offset write on Agent receive, full length/hash
   verification, reassembly, current-session delivery record and only-then ACK;
- drive one object just beyond the selected binding's safe bound and require bounded rejection
  without ACK when that boundary is practical within the test cap;
- verify timeout/close cleanup removes local temp state while exact-owned remote fragments
  follow the contract's retry/orphan policy.

These checks may never be `applicable=false`; a feasible channel without an executable
bidirectional chunk driver cannot be frozen.

## Conditional File/Object Checks

Apply only when the selected communication model uses hierarchical file/object resources and
the variant has the required executable driver:

- represent Listener root, Agent and direction containers as parent-linked nodes;
- require a valid poll before registration/downlink creation;
- for `listener_agent_direction_carrier`, enforce the single creator split: Agent creates
  agent/uplink, Listener creates downlink only after a valid poll; delay uplink visibility
  and require one physical container per direction with no cross-side create fallback;
- verify per-Agent/per-direction list/read/delete isolation for all launched Agents; require at
  least two only in a variant that explicitly launches two Agents;
- implement resumable session, offset/range/alignment, progress, probe/retry/finalize/expiry
  when the contract selects resumable upload;
- add file atomic-commit, resumable-session and directory-isolation assertions when a real
  file task is driven; do not duplicate the universal chunk checks here;
- delete only the target Agent subtree on `agent_remove`; preserve hierarchy on transient
  disconnect and preserve Listener root on Stop unless the contract explicitly says otherwise; after a Listener restart the still-running Agent resumes by polling with the same Watermark and AgentID, while an Agent process restart uses its new runtime AgentID.

## Independent Audit And Freeze

Before freezing, verify:

- route and transition coverage;
- adapter 不含 generated-source URL patch 规则，Mock 路由只依据正式 API path/query；
- strict validation and official response/error shapes;
- pagination/checkpoint/fault schedules, exact `faults ↔ fault_plan` coverage, protected bootstrap
  operations, activation barriers, and a baseline proof that every applicable variant can finish
  authentication before its first fault;
- credential separation and runtime derivation;
- complete simulated-platform operation coverage;
- five test-point specs, applicability proofs and executable checks;
- a driver-to-check table proving every check has a reachable request/event and an observable
  persisted-state or documented runtime path;
- absence of contradictory predicates, uninitialized state keys, unsupported Agent counts,
  undriven file checks and free-form terminal-text matching;
- exact test-obligation mappings;
- candidate-classification coverage for mixed lists, noise-only continuation pages, malformed
  positive candidates and no-side-effect assertions;
- semantic invariants with no generated-code assumptions.

Freeze:

```powershell
python api2channel-mocking/test_layer/run.py adapter-freeze `
  --run API2Channel/runs/<job> `
  --audit-note "<independent contract evidence and audit result>"
```

For `test_required_feasible`, `visibility_consistency`, `pagination_contract` and
`listener_restart_recovery` may remain `test_required`. `capacity_continuity` may also remain
`test_required` only when `capacity_selection.evidence_status=secondary_test_required`, the
selected candidate has a secondary lower bound of at least 10240 bytes with a URL, and a bounded
real-platform probe obligation is non-empty. Every conditional audit needs non-empty unknowns,
bounded mitigations and executable obligations. Other hard audits must be `matched` with no
unknowns.

If independent evidence later invalidates the oracle, enter Oracle Evidence Repair. Repair only
when the defect is uniquely proven by contract fixtures, adapter data types, Mock state or request/
response traces without using generated behavior as the desired answer. Write the required
structured evidence JSON, re-audit, and replace the freeze explicitly:

```powershell
python api2channel-mocking/test_layer/run.py adapter-freeze `
  --run API2Channel/runs/<job> `
  --audit-note "<new independent evidence>" `
  --replace-existing `
  --repair-evidence <test_layer/work/job-oracle-repair/oracle_repair_evidence.json>
```

All previous compile/e2e results then become invalid. The replacement freeze embeds the repair
evidence and hashes; the final compile report must copy that history. Remove the temporary evidence
file and all other per-run test staging after the final run.
