# Frozen paired recovery protocol (Chinook / SQLite)

Protocol ID: `chinook-admin-journal-v1`

This protocol is frozen before the first paired run. The runner records this file's SHA-256 in
`result.json`; changes require a new protocol ID and a new result. It is a local software benchmark,
not an independent human, organization, or production evaluation.

## Source and scope

- Public fixture: `lerocha/chinook-database`, commit
  `7f67772503d71ba90f19283c38e93923addb43fa`, file
  `ChinookDatabase/DataSources/Chinook_Sqlite.sqlite`, SHA-256
  `7651ba378ac2fcd0dfc3c66fb101f7a7eed3ba39a612ec642b96e20702061f15`.
- Fixture table: `Invoice`; source fields used are `CustomerId`, `InvoiceId`, `InvoiceDate`, and
  `Total`. The data is a published sample store with fictitious customer data and generated sales.
- One target is each invoiced customer whose integer `CustomerId` is divisible by five. Expected
  request input is fixed from the upstream fixture before each arm runs.
- Stores under test: `records`, `projection`, `managed_snapshot`. A row is matched on the
  composite `(subject_id, record_id)` key. Exact retained comparison checks owner, ID, date, and
  amount represented in `payload`; target rows and unexpected keys are counted separately.
- Copies across stores are not summed. The final retention statement refers to unique source
  invoices in each store, not bytes, physical erasure, or real-person records.

## Arms and equal work

For every trial both arms start from the same bytes of one pre-deletion backup containing all
source invoices and a managed snapshot. The same eleven deletion requests are applied to a fresh
live workspace outside the timed interval. The EraSeMap arm exports its executed deletion ledger
as a signed journal bound to those backup bytes. The administrator baseline receives a plain JSON
deletion journal containing the same customer IDs and the same SHA-256 checkpoint. Both timed
paths restore the same backup, apply the journal across all three stores, perform exactly one
managed-snapshot replay, and pass the resulting workspace to the same independent source-SQL
oracle. The baseline uses SQLite's standard backup API and explicit SQL over the known schema; it
rejects an absent/malformed journal, wrong checkpoint, integrity failure, schema mismatch, or
unrecognized store before publishing a result. It is intended as a competent local administrator
procedure, not a straw-man full restore.

The EraSeMap arm calls the current public `LocalErasureWorkspace.restore_from_journal` API and
`LocalErasureWorkspace.replay`. It does not time subprocess startup or CLI parsing. The baseline
uses the same Python process and `sqlite3` standard library. Both timing intervals include reading
and validating the journal/checkpoint, restore, one replay, and the same oracle; they exclude fixture
construction, deletion-plan approval/execution, journal/key generation, interpreter startup,
installation, and human/operator time. Setup, CLI, and human-time costs are not measured. These
results therefore describe in-process library procedure time only and make no speed claim.

## Trials and order

Twelve valid paired trials are run on the same host. Trial order alternates EraSeMap-first and
baseline-first, beginning with EraSeMap-first. Every pair gets a fresh live workspace and output
files while reusing the identical pinned backup bytes. The result records every elapsed duration
and paired difference. Summaries are descriptive only (median and range); no statistical or
superiority inference is made.

## Negative probes and failure rule

The same two fail-closed probes are applied to both arms using the same valid starting backup and
target set:

1. **Missing evidence:** remove/omit the deletion journal. The operation must reject before
   publishing a restored workspace.
2. **Stale checkpoint:** alter the backup by appending one byte while leaving the signed/pinned
   checkpoint unchanged. The operation must reject before publishing a restored workspace.

Any arm that returns success, publishes a workspace, or fails to satisfy the common SQL oracle is
a failed case. The oracle is independently derived from the immutable Chinook source, not either
arm's report. A runner exception, fixture hash mismatch, result-count mismatch, or protocol hash
mismatch aborts the experiment rather than being counted as a pass.

## Reproduction and limits

`verify.py` constructs the fixture and executes all trials. It requires Python >=3.11, the pinned
Chinook SQLite file, this EraSeMap source tree, and the project's declared `cryptography>=43`
dependency. It records exact runtime versions and relevant source hashes. No network is needed when
the public fixture and source tree are already present. For external reproduction, obtain the
specified upstream commit and use a clean checkout of the exact EraSeMap source revision recorded
in the result; this local run uses a dirty checkout, so the recorded file hashes are authoritative
for the measured code. The local deletion mapping, baseline SQL and oracle are project-authored.
No independent operator, hidden fixture, production system, legal-compliance outcome, or physical
SQLite/WAL byte-erasure claim is established.
