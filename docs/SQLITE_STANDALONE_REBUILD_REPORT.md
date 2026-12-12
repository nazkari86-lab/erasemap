# SQLite file rebuild after backup and recovery

The workspace used `secure_delete=ON` for its managed writes before this change. A historical
writer can leave deleted bytes in a SQLite file. The online backup API copies that database's
pages. Prior EraSeMap backup and recovery paths could carry historical bytes into newly
published files even when a SQL query found no row.

## File comparison

A temporary workspace on SQLite 3.50.4 contained an unrelated retained row and a deletion
target. A separate connection inserted and deleted one synthetic historical row with
`secure_delete=OFF`. The legacy input had zero free pages and one occurrence of the historical
payload marker. Direct SQL confirmed that the row was absent. The table shows byte matches in each
published file after a managed deletion. The recovery paths used that legacy input.

| Output | 0.6.0.dev3 | 0.6.0.dev4 |
|---|---:|---:|
| New backup | 1 | 0 |
| Recovery using the live ledger | 1 | 0 |
| Offline recovery using a signed backup binding | 1 | 0 |

Both versions preserved the retained payload and verified the current target after replay. The
observed difference is propagation of older file bytes. The original inputs were byte-identical
before and after the operations. The regression tests also cover historical bytes on free pages,
exact retained rows and ledger metadata, and failure before publication. The four byte tests fail
against `01afd42` and pass on the rebuilt path.

## Recovery workload rerun

The installed 0.6.0.dev4 wheel repeated both [GDPRbench Customer by-key adaptations](GDPRBENCH_WORKSPACE_REPORT.md)
using the same pinned source archive. After offline recovery and replay, a direct SQL check found
zero target rows in every registered store. The 42 run verified 182 plans and retained 9,818 exact
payloads per store. The 20261126 run verified 193 plans and retained 9,807 exact payloads per store.
Both rejected a structurally valid altered backup and an older signed journal. These are local
reruns of the published-workload adaptation.

## Implementation and scope

`VACUUM INTO` creates a fresh output in private staging. The new file passes SQLite integrity,
schema and ledger checks before publication. The binding for offline recovery still authenticates
the exact input bytes. Scope is the newly published standalone file. A source file, old archives,
SQLite sidecars, and physical storage require their own retention controls. Recovery adds a full
database rebuild and temporarily needs room for both files. [SQLite VACUUM](https://www.sqlite.org/lang_vacuum.html)

```bash
PYTHONPATH=src:. python -m pytest -q tests/test_workspace_compaction.py tests/test_workspace_restore.py
```
