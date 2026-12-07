# Absolute performance operations

The shared runner executes approved real-operation bindings and checks raw wall
clock limits. It does not compute a reference ratio, scale a budget, discard a
slow observation, or repeat a failed cohort until one passes. The first profiles
require Python **3.11.9**, Linux x64, four available CPUs, at least 14 GiB memory,
and fixed generic resource probes. These implementations and their measured
availability must be qualified as a new shared package; earlier experimental
probe results do not automatically qualify changed code.

The approved prepared storage v2 profile uses Python **3.12.16** and the shared setup,
protected resource custody and paired admission described in
[Prepared native storage](prepared-storage.md). It supports small CI timing
checks with actual synchronization; existing product fault/custody/release
qualification remains separate.

## Approval and source

The required entrypoint also checks [current shared profile approval](profile-refresh.md).
A package pin or historical enrollment alone cannot authorize a suspended, stale
or changed implementation. Use `all-policy performance-status` to inspect it.

The protected workflow selects three independent inputs: the installed shared
`nashspence-all` revision, the approved contract revision, and the candidate
revision. Run the installed shared command in isolation, for example
`python -I -m all_policy performance`; do not import its authority or timer from
the candidate checkout. A full commit ID alone does not prove approval. Required
workflow protection and the owning repository's explicit approval policy determine
which commit is approved.

A maintainer may grant standing authority for fixture corrections, diagnostics and
corresponding binding-hash and authority-pin updates during initial performance
integration, without further approval or independent review for each correction.
That authority applies only while existing performance and verification
requirements remain unchanged and all original evidence, including failures, is
preserved. Substantive contract changes still require explicit maintainer review.
The delegated authority must be recorded by the owning repository; it does not
permit candidate code to select its own limits, profile, timer or acceptance rule.

Focused checks may precede exploratory diagnostic cohorts while complete CI runs
in parallel. Full passing CI for the exact final source remains required before
merge and final acceptance. A diagnostic run retains its exact source and original
outcome; running it early neither supplies missing qualification nor replaces a
failed observation. Current shared profile approval, actual admission, approved
Git-object bindings and all measurement and verification checks still apply.

At that approved commit, `.all/performance/limits.json` contains only schema,
operation IDs, fixed `max_wall_ns` numbers and shared profile IDs. Design does not
implement a benchmark or a reference program. The authorized
`.all/performance/bindings.json` names the real operation, exact completion
boundary, commands or adapter, fixture/verifier hashes and cold counterpart.
Integration may propose that binding but cannot approve its own easier boundary
or budget. A proposed candidate edit does not activate: the runner reads approved
Git objects and checks adapter/fixture/verifier hashes before and after use.

### Optional-work allowances

An approved `limits.json` may opt into schema 2. It keeps ordinary
`{profile, max_wall_ns}` rows and also accepts a declaration of this shape:

```json
{
  "schema": 2,
  "operations": {
    "publish": {
      "profile": "public-linux-x64-4cpu-native-api-v1",
      "core_ns": 100,
      "optional_ns": {"progress": 10, "resumability": null, "logging": 0}
    }
  }
}
```

These numbers are synthetic arithmetic examples, not proposed product budgets.
Design supplies the real values and explicitly considers all three features.
`null` means inapplicable; zero means applicable with no additional headroom.
The loader derives `publish_core` (100), `publish_progress` (110),
`publish_logging` (100), and `publish_all` (110) directly from the pinned
declaration. There is no second numeric table to maintain. Every applicable
singleton remains required even at zero allowance; the all-on case is omitted
only when it duplicates a configuration with zero or one applicable feature.
The complete expanded inventory, including ordinary operations, is limited to
32 cases. This declaration assumes the applicable features are jointly supported;
unsupported interactions need an owning decision and adaptation, not silent case
omission or an unconditional configuration cross-product.

Each derived row needs a reviewed binding with the exact `features` array, in
`progress`, `resumability`, `logging` order. The core array is empty. The parent
passes `ALL_PERFORMANCE_FEATURES` as a JSON object of all three booleans to
preparation, operation and verification processes. The real adapter must apply
and propagate that selection through the existing production path; the variable
does not itself suppress producers or implement [#67](https://github.com/nashspence/all/issues/67).
Warm and cold counterparts must use identical selections and profiles.

For these bindings, the existing command verifier emits one JSON witness, or the
warm adapter's `verify` returns it: `{"verified": true, "activity": {"progress": 0,
"resumability": 0, "logging": 0}}`. Each count is an exact nonnegative integer;
every enabled optional producer must have completed activity and every disabled
optional producer must have none. The parent validates and retains the witness
for each of the three observations. The command witness output must fit 64 KiB and contain only
that JSON on stdout; diagnostics may use stderr. Ordinary schema 1
bindings retain their existing verifier contract.

Activity counts cover additional optional work, not required core work that also
supports resuming. A necessary execution cursor, durable acknowledgement or
receipt remains in core even when it permits continuation after interruption.
Do not remove, duplicate or reroute that work to manufacture an all-off path or
zero activity counts. The verifier must still check its required outcome.

Applicability describes optional maintenance, not the mere ability to resume.
If core state naturally permits resuming and no additional optional maintenance
exists, `resumability: null` is appropriate. By contrast, zero allowance describes
an actual optional producer with no added time headroom; its enabled activity
still needs a witness. An existing optional producer cannot become inapplicable
merely because a fixture does not reach it. Review must justify the classification
from required outcomes and failure promises, not component names or the current
implementation's coupling. Required work can still contain avoidable repetition;
its cost remains inside the core limit and subject to simplification.

The approved verifier must extract real, complete per-observation producer facts
and independently check the required result. Echoing the requested flags,
hand-writing `exercised: true`, or counting stale fixture files is insufficient.
Review must establish provenance and the timed boundary: optional preparation,
periodic checkpoints, output, synchronization and completion belong inside the
declared production operation. A checkpoint that never occurs cannot qualify,
and useful work cannot move into excluded preparation or final teardown. Generic
count validation cannot establish these semantic facts by itself.

Only enabled features contribute allowance. These are absolute configuration
envelopes, not separate measured overhead caps: unused core headroom can hide a
feature costing more than its nominal allowance. A separately attributable real
operation may have its own approved ordinary cap; off/on subtraction does not
prove attribution. Recovery after an actual interruption likewise retains its
own operation, failure/reset semantics and budget. Normal resumability allowance
cannot weaken mandatory durable acknowledgement or revive retired recovery rules.
See [#68](https://github.com/nashspence/all/issues/68) and the executable examples in
`tests/test_allowances.py`. Consumer values, bindings and real admitted evidence
still require their own approval; these examples install no consumer gate.

The candidate source must be clean, including untracked and ignored files. Build
artifacts and installed dependencies belong outside that source checkout. The
reviewed binding must identify the actual candidate implementation and any
installed artifact it invokes; passing a source revision does not prove that an
arbitrary externally installed binary came from that revision. Use a dedicated
runner process. The gate owns child lifecycle, including detached descendants,
and rejects incomplete foreground command execution.

The evidence records candidate revision, approved contract revision and content
hashes, the installed shared module hashes, runtime, actual mount/options/device
and block topology, all raw probes, all observations and separate excluded costs.
This is a reviewed-code measurement boundary, not a hostile-code sandbox.

## Advisory operation-time diagnostics

The protected caller may add `--diagnostics PATH` to retain passive Linux
observations alongside the original result. Use a new output file outside the
candidate and measured storage. The existing single-threaded parent samples at
lifecycle boundaries and every two seconds while waiting; it buffers a bounded
record in memory and writes the sidecar only after receiving children and
removing operation workspaces. No observer thread, background benchmark or
streaming telemetry writer runs during the operation.

The sidecar binds the original result and source hashes, admitted resource roles
and guest device numbers. It records CPU ticks, pressure totals, layered block
counters, observed descendant CPU, waited-for child CPU, actual timer markers,
receiving and verification boundaries, sample gaps, collection cost, errors and
retention overflow. Reads are not atomic. Short-lived or other-thread-spawned
children may escape the observed CPU lower bound; waited-for CPU overlaps it.
Device layers also overlap and must not be added together. Preparation and
postflight outside this runner need their own evidence.

Counter or sidecar failure is explicit diagnostic unavailability; it does not
change a product verdict. Collection work inside a timer remains in its raw
elapsed time, with no overhead subtraction. Diagnostics cannot approve a
profile, identify an external contender, exclude a slow observation or excuse a
miss. Product work itself can cause high pressure, and guest counters may omit
hypervisor contention. A prospective environmental eligibility rule requires
its own qualification and authority.

## Two explicit timing boundaries

**Command:** the parent times process launch through completed foreground command
exit. A separately approved command then checks the output. Optional fixture
preparation is reported separately. The measured command must finish all work it
promises; background descendants do not make a completed command.

**Warm request:** a tiny shared wrapper loads the approved adapter. The adapter
provides `prepare(subject, work)`, `run(context, repeat)`, and
`verify(context, result, repeat) -> True`; `close(context)` is optional. The parent
times sending each request through receipt of its completed response. Child
durations, budgets and profile claims never affect acceptance. Startup,
verification and final resource teardown are reported separately. There are
exactly three observations, using repeat IDs 0, 1 and 2.

`run` must complete the whole promised unit before returning, including its
required synchronization, acknowledgements, per-request locks and joins.
`verify` must observe completed outputs, not wait for work omitted from `run`.
`close` must not supply deferred publication, flushes or useful operation work.
These are reviewed semantic requirements; a generic clock cannot infer them from
arbitrary application code. Warm verification is separate approved checking code
in the worker, not isolated native-storage qualification. Every warm binding must
name a command binding for the same semantic operation including startup and
completion costs; reviewers check that relationship.

For example, a checkpoint compare-and-swap must publish a new head on each repeat.
An already-held lock may be excluded only when the approved unit explicitly
begins inside that existing lock; a required per-request lock may not migrate
into fixture preparation. Qualify the resources that execute the operation: a
host temporary directory does not qualify a different guest's checkpoint store.

## Storage claims and outcomes

| Shared profile | What an admitted run can claim |
| --- | --- |
| `public-linux-x64-4cpu-native-api-v1` | CPU and native filesystem API latency; no persistence qualification. |
| `public-linux-x64-4cpu-native-sync-api-v1` | Native synchronization-call API latency; no automatic persistence qualification. |
| `public-linux-x64-4cpu-volatile-memory-v1` | Software-operation and synchronization-call latency on an actual tmpfs mount; no host-crash or power-loss persistence. |
| `public-linux-x64-4cpu-prepared-ext4-v2` | Approved configuration-admitted native ext4 pair with real synchronization and verified backing/loop identities; Python3.12.16. Probe times are diagnostic; actual operation limits remain authoritative. No fixed probe speed envelope or physical-persistence certificate. |
| `linux-x64-4cpu-qualified-durable-v1` | Reserved and unqualified until shared authority adopts infrastructure-specific evidence and a qualification mechanism. |

Storage paths are explicit workflow inputs. The runner never silently substitutes
tmpfs, disables synchronization, or promotes successful `fsync` calls into a
persistence claim. Native API evidence retains actual mount options even when
those options are unsuitable for stronger durability claims. Controlled native
qualification and the project's existing native correctness/recovery prerequisites
remain separate requirements; a metadata flag cannot approve physical durability.

Preflight admits or rejects a profile; it never changes the raw limit. All
preflights finish before candidate code runs. Every one of the three correct,
complete observations must fit its unchanged limit. `pass` exits 0; `miss` exits 1
and reports mixed versus all-over observations; `unqualified` exits 2 and is not a
pass; incorrect, incomplete, changed-source or invalid evidence is `failed` and
exits 3. A minimum or average is diagnostic only. Later environment measurements
cannot waive a miss.

### Bounded whole-operation qualification

Ordinary bindings retain at most 32 operations, a 300-second cohort watchdog and
30-second phase watchdogs. A separately reviewed `bindings.json` may add this
top-level declaration for complete operations that exceed those small-CI bounds:

```json
"watchdogs": {
  "operation_timeout_ns": 120000000000,
  "cohort_timeout_ns": 1200000000000
}
```

These example watchdogs allow a 120-second operation and a 20-minute cohort;
they approve no consumer budget, binding or profile. The numbers come only from
the approved Git object, participate in its binding hash and are recorded in the
result. Candidate edits and command-line inputs cannot increase them. Explicit
operation watchdogs must be greater than 30 seconds and at most 600 seconds;
cohort watchdogs must be greater than 300 seconds, greater than the operation
watchdog and at most 3,600 seconds. These finite shared guardrails support bounded
pre-release qualification; they are not product input limits. Larger qualification
needs its own reviewed path rather than an unlimited wait.

Only the timed complete command or warm `run` response gets the longer operation
watchdog. Probes, excluded preparation/startup, independent verification and drain
retain their 30-second control bounds; resource setup retains its own existing
bounds. All phases are also clipped by the one cohort deadline. An expired
cohort cannot launch new work. A timed-out original is retained as incomplete,
its children are stopped and received, and it is not replaced. A completed,
correct observation above `max_wall_ns` remains a raw miss even when it fits the
watchdog. The watchdog does not change that budget or subtract completion work.

For example, a separately approved 78-second operation can use these 120-second
and 1,200-second watchdogs. Warm and cold counterparts still each require three
original observations. Six observations at the raw limit consume 468 seconds;
reviewers must also allocate cohort time for actual probes, preparation,
verification, receiving and drain. No productive work may move outside the
complete-operation boundary to fit a control timeout. The control tests in
`tests/test_whole_operation.py` exercise completed observations between 30 and 78
seconds, and completed misses, using an explicit virtual parent clock around real
fixture processes; they are not empirical product performance evidence.

A workflow may stage named approved operations with repeated `--operation ID`
arguments. The result records the complete required inventory, selected names
and unselected names. Each selected operation still needs current shared approval,
actual resource admission, unchanged source/binding hashes and all three complete,
correct observations. Per-operation outcomes remain visible, but **partial
coverage cannot pass the suite**: it exits 2 (`unqualified`) if the selected work
otherwise passes; failures and misses retain their stronger verdicts. No flag
changes applicability, removes an applicable optional case or combines separate
partial packets into complete acceptance. Omit selection to qualify the entire
approved inventory. Core-first evidence can guide integration without claiming
that the eventual applicable optional inventory has passed.

The actual approved prepared-storage/runtime admission, independent verifier and
complete custody/receiving obligations remain required. These watchdogs grant no
profile approval, durability claim or numerical product authority. Material
shared implementation changes require the existing qualification and reviewed
profile reinstatement process before consumer acceptance. No scheduled workflow
is installed by this package.

## Controlled native storage qualification

Unprepared standard public-runner storage is not a qualified substitute for a project's
stronger acknowledged-storage promise. The v5 campaign observed relaxed root
mounts on all 24 workers, and generic sync probes did not predict the actual
operation misses. A volatile profile can expose software costs but cannot earn
the missing storage-inclusive qualification. Existing project failure-model
requirements remain authoritative; this package adds no universal power-loss
promise to projects that do not make one.

Shared infrastructure owns qualification of a suitable actual storage environment.
The projects' design owners still supply only their raw numbers and a profile.
Collect the common evidence on the actual target filesystem, from the trusted
installed shared package and its specified Python runtime:

```sh
python -I -B -m all_policy.performance.qualify_storage \
  --root /path/to/actual/native/storage \
  --output /path/to/new/storage-qualification.json
```

This finite collector refuses volatile filesystems, relaxed mount settings,
unknown mount identity and unreviewed loop backing. It never mounts, formats,
changes filesystem flags, or substitutes another path. On a suitable observed
configuration it runs the common preflight and eight fixed native-operation
witnesses three times, retaining all raw results and verification. The workloads
include complete atomic replacements at parallelism 1/2/4 and individually
synchronized versus batch-acknowledged transactions. Batch success does not
qualify individually acknowledged commits.

A separate parent process enforces a total deadline of at most 300 seconds,
including preparation, probes, verification and cleanup. It checkpoints valid
partial evidence as collection proceeds. A timeout or interruption retains
completed observations and the unfinished stage, reports collection failure and
does not wait indefinitely for a worker stuck in kernel I/O. Keep the output,
installed package and interpreter on responsive control storage; use a separate
healthy filesystem when investigating storage stalls. An existing output packet
is never reused or overwritten by a new invocation.

The result is an **unapproved qualification packet**, not profile enrollment or
a product acceptance result. Exit 2 retains that status even when every numeric
screen passes; exit 3 reports collection failure. Shared review must establish
the backing storage/cache contract, fresh-run/date applicability and scope before
registering an accepted profile. Applicable existing product native fault and
custody evidence remains necessary. No new physical-power-loss test is imposed
unless the project's existing failure model requires that claim.

The presently reserved durable profile therefore fails closed. A real controlled
storage target is an infrastructure prerequisite; editing a metadata boolean,
rerunning an unsuitable public worker or passing on tmpfs cannot supply it.

The versioned prepared-ext4 profile is a separate, concrete timing resource;
its approval is governed by #66's prospective campaign and enrollment record.
A branch containing this implementation is not itself approval. Its setup enables barriers on the
backing root and both loop filesystems, retains the real file/directory sync
path, and disables optional ext4 synchronous batching delay. Its protected
manifest and actual configuration are rechecked at admission, and both storage
locations must complete the same fixed probes correctly, with three positive integer raw durations each. In prepared v2 those durations are diagnostic, not latency-admission caps; custody/configuration/runtime and bounded execution still determine admission. The fixed CPU/sync probe speed envelope is withdrawn, while the actual operation limits remain unchanged. Prepared v1 failed its declared campaign and was not approved; v2 has a distinct prospective campaign and cannot retroactively approve v1. It does not activate the reserved
physical-durability claim. See the linked setup/operation recipe and the shared
enrollment record for the exact approval, evidence and refresh boundary.

## Runnable adoption example

`examples/performance/` supplies a real `all_policy.check_repository` case: sixteen
repositories with valid, permission-invalid, job-invalid and missing workflows.
Its oracle comes from the existing protocol contract, and both warm and cold
paths call the actual candidate implementation. **20 ms warm and 125 ms cold are
predeclared demonstration budgets, not approved product requirements.**

For a reviewed adoption, place the example limits and bindings at the two
`.all/performance/` paths in the authority repository and obtain the approval
described above. Keep the approved fixture/adapter path in the candidate.
From a protected installed shared runner with Python 3.11.9, run:

```sh
python -I -m all_policy performance \
  --authority /work/approved-contract \
  --approved-revision APPROVED_FULL_COMMIT \
  --repository nashspence/all \
  --subject /work/candidate \
  --storage public-linux-x64-4cpu-native-api-v1=/work/performance-storage
```

The example does not install a required check or select an approval commit for
you. Its executable behavior and rejection controls are in
`tests/test_performance.py`.
