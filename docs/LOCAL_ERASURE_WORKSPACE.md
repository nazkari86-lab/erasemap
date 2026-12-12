# Delete a workspace record with a chat client

EraSeMap can manage records in its own local SQLite database and expose a deletion workflow to a chat client over MCP. The client sends an opaque subject identifier and sees copy counts, a proposed plan and the verification result. Record values stay in the workspace. The owner approves the exact plan in an interactive terminal before the client can execute it.

## Use the browser dashboard

On macOS, double-click [open_dashboard_demo.command](../scripts/open_dashboard_demo.command)
in Finder, or run it from the repository root:

```bash
./scripts/open_dashboard_demo.command
```

The launcher opens a fresh synthetic workspace and prepares a backup for comparison.
Choose “Попробовать на примере”, prepare the plan, then click “Подтвердить удаление” in the browser.
The example automatically compares two recovery paths after successful deletion verification.
“Начать пример заново” creates a new synthetic database inside the example session.
“Проверить список архивов” checks a two-entry inventory with one expected file absent.
“Общий вывод” combines the workspace, single-backup and inventory findings. It withholds
overall confirmation when the archive registry is incomplete. “Печать отчёта” in that section
starts the PDF report with the same conclusion. “Скачать отчёт JSON” exports the conclusion
and individual check results. The original deletion-only JSON remains under “Детали отчёта”.
To stop the session, press Ctrl+C in its Terminal window.


Create a demo database for the browser on your own machine or point the dashboard at an existing EraSeMap workspace.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
mkdir -p work-demo
.venv/bin/erasemap workspace --db work-demo/browser.sqlite3 demo
.venv/bin/erasemap workspace --db work-demo/browser.sqlite3 dashboard
```

Open the URL printed by the command. Find the copies of `demo-subject`, prepare a plan,
and review the selected user. “Подтвердить удаление” applies that plan and checks the result.
The “Было / Осталось” table shows the counts from the plan next to the observed counts.
`demo-retained` is available for observing an unrelated record.

The browser session can confirm deletion for the workspace it was started with. Keep the full
session URL private. The server checks the plan digest and freshness in the same transaction
as the deletion. Plans executed through MCP still require terminal approval.

An existing plan can be opened by its ID, including a plan prepared by MCP. Both clients consult the same database. Keep the printed access URL between you and your browser. The server binds to the local loopback address. The browser shows metadata and evidence for its configured workspace, with no fields for
uploading backups, reading record contents, or entering private keys. For an existing workspace,
`--rehearsal-backup PATH` enables a single backup selected at server startup. The comparison
uses the whole executed deletion ledger and never publishes a recovered database. Stop the dashboard from its terminal when finished.

## Start with two synthetic subjects

Run these commands from the repository root.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[chat]'
mkdir -p work-demo
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 demo
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 mcp-config > work-demo/mcp.json
claude --tools "" --strict-mcp-config --mcp-config work-demo/mcp.json
```

The generated file points the client to one local database and starts the server over standard input and output. `--tools ""` disables Claude Code's built-in tools for this session while leaving the MCP tools available. [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference)

1. Ask the chat to inspect `demo-subject` and prepare its deletion. Two primary records, two local projections, and two managed recovery rows should be present. Record the returned `plan_id`.
2. Run the command below in your own terminal. Check the displayed subject and scope, then type `DELETE demo-subject` when prompted.
3. Ask the chat to execute that plan and verify the result. The expected response is `COMPLETE_WITHIN_ENVELOPE`, with zero registered copies and an active replay block for that subject.
4. Run `replay` in the terminal, then ask the chat to verify again. Use `inspect_subject` for `demo-retained` to check that its records are still present.

```bash
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 approve <plan_id>
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 replay
```

For a terminal-only run, `prepare`, `execute`, and `verify` offer the same API workflow. Use `init` for an empty database, `put <subject_id> <record_id> --file <path>` to import UTF-8 records, and `snapshot` to populate the managed recovery table.

## Recover a complete SQLite backup

Make a full backup before deletion. EraSeMap copies a consistent snapshot with SQLite's online backup API, marks it as a backup, and rebuilds the private copy with `VACUUM INTO` before publishing it. This keeps previously deleted content in unused space from propagating into the new standalone file. Active rows still belong to the snapshot. [SQLite Backup API](https://www.sqlite.org/backup.html) · [SQLite VACUUM](https://www.sqlite.org/lang_vacuum.html)

```bash
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 \
  backup --output work-demo/before-deletion.sqlite3
```

After deleting a subject, use the current workspace as the source of its deletion journal. Restore into a fresh output file. The restore keeps the old backup and the current workspace intact. It reapplies completed deletions across the recovered tables, preserves their verification records, and discards pending plans and approvals. The staged database is rebuilt and checked for integrity, ledger agreement, and rows covered by tombstones before it is published.

```bash
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 restore \
  --backup work-demo/before-deletion.sqlite3 --output work-demo/recovered.sqlite3
.venv/bin/erasemap workspace --db work-demo/recovered.sqlite3 verify <plan_id>
```

Keep the current journal authoritative through operational cutover. The output represents that journal at recovery time, and new requests processed on the old live workspace require reconciliation before serving the output. The original backup can contain pre-deletion contents and needs its own retention controls. Recovery requires access to the current journal and cannot detect an authority and backup both rolled back to an older common state. Budget temporary storage for both the staged database and the rebuilt file, plus the input staging copy during recovery with a signed backup binding. A live restore holds its authority write lock through the rebuild and publication.

## Rehearse recovery without publishing a database

With the two-subject demo, make the full backup before executing the deletion of
`demo-subject`. After execution, run the following command against those same two files.

```bash
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 rehearse \
  --backup work-demo/before-deletion.sqlite3
```

The command stages the standalone backup and a stable copy of the live database and its
write-ahead log if present. SQLite reads the executed deletion ledger in one transaction
on that private copy, including committed WAL changes. A changing source or an existing
rollback journal prevents capture. Run again when the input is stable.
The unguarded comparison reads the original registered rows from that staged backup.
The guarded comparison runs the workspace's restore and managed snapshot replay on a
disposable database. Both comparison arms use the same staged bytes. The report contains
aggregate counts and a verdict. Paths, subject and record identifiers, plan identifiers,
payloads, and revisions stay out of the report. Temporary files are removed on normal
completion and on handled errors. Budget disk space for a live database copy and its WAL,
a backup copy, a recovered copy, and its SQLite rebuild.

For the demo, the unguarded backup exposes one deleted subject with two rows in each
of `records`, `projection`, and `managed_snapshot`. After guarded restore and replay
each store has zero target rows and one exact retained row. The JSON fields have the
following meanings.

| Field | What is counted |
|---|---|
| `tombstoned_subjects` | Subjects in the captured, validated live ledger. |
| `unguarded_exposed_subjects` | Distinct subjects in that ledger with rows in any registered backup store. |
| `ledger_mismatches` | Subjects whose executed plan differs between the captured ledger and the replayed workspace, counting missing and extra entries. |
| `unguarded_target_rows`, `guarded_target_rows` | Rows for ledger subjects in each backup store and in the corresponding guarded store after replay. |
| `retained_expected`, `retained_exact` | Expected retained rows and observed rows with identical subject key, record key, payload and revision. |
| `retained_unexpected` | Observed retained keys outside the expected set for that store. |

The expected rows come from independent SQL over the staged backup. Replay fills missing
primary rows from the managed snapshot and refreshes projections for snapshot keys with
the surviving primary value. Other primary and projection rows retain their backup values.
Snapshot rows keep their own values, including revisions older than the corresponding
primary row.

A `PASS` returns exit code 0 and requires at least one exposed target subject and one
expected retained row, complete ledger agreement, zero guarded target rows, and exact
retained contents in each store. A measured discrepancy produces `FAIL`. Without both
positive controls an otherwise clean run produces `INCONCLUSIVE`. Both return exit code
1. Unreadable, aliased, inconsistent or unrelated inputs produce an error and exit code 2.
The two subject counts show how many ledger subjects this backup actually exposed. This
exercise covers the selected trusted backup, captured ledger, three registered stores and
one managed replay. Later requests, external copies, backup provenance and physical media
retention require separate evidence.

### Check a declared inventory of backups

To check multiple candidate backups against one point-in-time live ledger, create a UTF-8
JSON manifest. Each path is relative to the manifest file. The digest is the lowercase
SHA-256 of the exact standalone SQLite file bytes:

```json
{
  "backups": [
    {"id": "primary", "path": "first.sqlite3", "sha256": "<64 lowercase hex characters>"},
    {"id": "replica", "path": "copies/second.sqlite3", "sha256": "<64 lowercase hex characters>"}
  ]
}
```

Run the inventory mode instead of `--backup`:

```bash
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 rehearse \
  --inventory work-demo/backups.json
```

The command captures and validates the live ledger once, then privately stages each
listed backup and performs one restore plus managed replay per distinct file. The digest
is checked against the bytes copied into that private staging file, which is the copy
used for the rehearsal. A repeated ID, repeated path, hard-link alias, live-workspace
alias, unreadable file, sidecar, invalid digest, or digest mismatch cannot count as
verified coverage. Backup database files are opened without following a final-component
symlink, using the same guarded file-copy primitive as single-backup rehearsal. Inputs
are not modified. IDs are opaque labels of up to 128 Unicode letters or digits, spaces,
periods, underscores, or hyphens; control characters and path separators are rejected.
Duplicate JSON object keys invalidate the manifest, and the manifest must be a regular
file no larger than 4 MiB.
The report sorts entries by ID and contains only IDs supplied by the operator, fixed
reason codes, verdicts and aggregate counts; it does not include paths, record values,
subject identifiers from the database, or SQL payloads.

Inventory `PASS` means every listed backup completed the selected restore/replay
comparison and met its positive controls. `FAIL` means at least one completed comparison
observed a mismatch, even if another listed entry could not be checked. Otherwise any
missing, unreadable, stale, aliased or inconclusive entry makes the overall result
`UNVERIFIED`. Exit codes are 0 for `PASS`, 1 for `FAIL` or `UNVERIFIED`, and 2 when the
manifest itself cannot be parsed or the shared live ledger cannot be captured. This
checks only the explicitly listed files against the one captured workspace state; it
trusts the operator-supplied roster and digests. It does not prove that the inventory is
complete, that a backup is authentic, or that unlisted copies and later deletions are
covered. The single-file `--backup` command and its report remain available unchanged.

### Check the inventory in the browser

Start an existing workspace with the same manifest and open an executed deletion plan:

```bash
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 dashboard \
  --inventory work-demo/backups.json --open
```

“Реестр резервных копий” shows the coverage count, verdict and reason for each expected archive.
In the browser, a passing archive must exercise the selected plan. If its old version contains no
rows for that plan, the result is inconclusive for the plan even if other deletions were replayed.
The CLI's unscoped rehearsal continues to describe the whole captured deletion journal.
The manifest is selected at launch and read again on each check. The original archives stay in place.

## Recover after losing the live workspace

Create a dedicated signing key before relying on an offline recovery checkpoint. This example uses OpenSSL to write a private PEM and its public counterpart. Keep the private key local and separately protected.

```bash
(umask 077; set -C; openssl genpkey -algorithm ED25519 > work-demo/journal-signer.pem)
(set -C; openssl pkey -in work-demo/journal-signer.pem -pubout > work-demo/journal-public.pem)
```

After the deletions that must survive recovery have committed, export a fresh signed journal with the backup you intend to restore. The journal holds the workspace identity, the exact SHA-256 of that backup and completed deletion plans, including subject references and timestamps. Handle it as sensitive metadata. The output path must be new.

```bash
.venv/bin/erasemap workspace --db work-demo/erasure.sqlite3 journal-export \
  --private-key work-demo/journal-signer.pem --output work-demo/deletions-latest.json \
  --backup work-demo/before-deletion.sqlite3
```

Record the returned `journal_sha256` and the trusted public key through an independent channel. Keep that checkpoint current as new deletions commit. Recovery uses the saved checkpoint, the public key, the exported journal, and the older SQLite backup. There is no signing-key or live-database input.

```bash
.venv/bin/erasemap workspace restore \
  --backup work-demo/before-deletion.sqlite3 --output work-demo/recovered.sqlite3 \
  --journal work-demo/deletions-latest.json --public-key work-demo/journal-public.pem \
  --expected-journal-sha256 'sha256:<digest saved in the trusted checkpoint>' \
  --require-backup-binding
```

The exact digest rejects older signed exports when the saved checkpoint is newer. An export preserves the completed deletions captured when it was created. Recovery cannot detect deletions missing from the checkpoint and the older backup. A valid signature authenticates the journal and the supplied public key establishes which signer you trust. [Ed25519 specification](https://www.rfc-editor.org/rfc/rfc8032)

The signed backup digest authenticates the exact byte sequence copied into private staging before SQLite opens it. Restore rejects changed bytes even when the file still passes SQLite's integrity check. It then applies the signed deletions and rebuilds the new output. Exports made without `--backup` use the legacy journal format and require an independently trusted backup. `--require-backup-binding` refuses that format.

## What the result covers

- The workspace binds completion to its primary table, local projection, managed recovery rows, and replay journal. The registered deletion and the tombstone commit in one SQLite transaction. A fresh verification checks the actual state again.
- A plan belongs to one workspace and one subject state. Editing that subject after preparing a plan invalidates it. The execution window closes 15 minutes after preparation. Expiry requires a fresh plan.
- Preparation requires at least one registered copy. An unrecognized subject reference cannot create a deletion tombstone.
- The MCP server exposes inspection, preparation, status, execution and verification. The approval tool and record contents are outside that interface. A client with independent operating-system access to the same account has those account privileges. The approval boundary depends on keeping the owner's terminal and the tool client separate.
- `COMPLETE_WITHIN_ENVELOPE` covers the workspace being checked. Imported source files, the underlying contents of exported backups, unmanaged copies of the database, provider chat history, and physical disk pages are outside this result. The proof digest identifies the observed state and scope.
- Rebuilding newly written SQLite snapshots and recovery outputs concerns the bytes of those published files. The original database, older archives, SQLite sidecars, and storage-layer remnants require separate handling. Workspace verification still reports the registered rows and replay state.
