# Recovery comparisons

## A documented mailing-list failure

In case 11 of the Irish Data Protection Commissioner's [1997 annual report, p. 30](https://www.dataprotection.ie/sites/default/files/uploads/2018-12/annual_report_1997.pdf), an educational institution removed an inaccurate address from its mailing list. Restoring a previous list during maintenance reintroduced the address. The report concerns an inaccurate mailing address. The institution did not test EraSeMap.

In the local reconstruction, one synthetic subscription was removed and two subscriptions remained active. SQL queries inspected the same three managed tables before restore, after ordinary restore, after guarded restore and after a managed replay. The obsolete address returned after ordinary restore. It was absent after guarded restore and replay. The other two subscriptions matched throughout. The historical report supplies the sequence of events. The fixture, controls and observations are local.

From the repository root:

```bash
PYTHONPATH=src python3 experiments/run_public_mailing_case.py
```

[Recorded observations](../benchmark/results/public-mailing-case.json)

## Administrator SQL and EraSeMap on Chinook

Both procedures used the same SQLite backup and the same 11 customers to exclude. Each recovered the workspace, replayed one snapshot, and compared all remaining invoices with the same source on owner, invoice ID, date and amount. Each procedure retained 335 invoices per store and returned zero of the 77 targets in all 12 pairs. Each also rejected a missing journal and a modified backup before publishing an output.

The administrator used a checkpointed JSON journal and SQL for the known schema. EraSeMap used its signed journal. The archive hash, machine environment and exact source hashes are in the results. No participant worked through this experiment; installation, setup, human time and institutional adoption are unmeasured.

[Frozen protocol](../benchmark/administrator-chinook-protocol.md) · [Paired observations](../benchmark/results/administrator-chinook.json)

## Three backup generations

The next experiment asks whether a full set of recovery points may be approved if one file
has gone missing. The three real SQLite backups contained the first 137, 274 and 412 invoices
in the upstream Chinook shop. The operator registered their files and SHA-256 values before
the experiment and requested deletion for the same 11 customers. The available backups were
recovered and their snapshots replayed. For each generation, the independent row check reads
the expected owner, invoice number, date and amount from Chinook itself. After recovery the
three stores retained 112, 224 and 335 invoices respectively in both procedures, without a
target invoice in any store. These counts describe successive snapshots of the same shop.

Each archive then took one of three states. It was intact, missing or changed by appending
one byte to its working copy. All 27 configurations were run, of which 26 had incomplete
evidence. Each procedure used the same deletions and hash expectations.

| Verification procedure | Correct confirmations with all three intact | False confirmations across 26 incomplete configurations |
| --- | ---: | ---: |
| EraSeMap, expected archive list | 1/1 | 0/26 |
| SQL procedure, same archive list | 1/1 | 0/26 |
| Same SQL checker, enumerating present files | 1/1 | 6/26 |

The six false confirmations occurred when one or two archives were missing and every
remaining file checked out. Enumerating the directory hid the absences. A competent SQL
procedure with an expected list caught the same cases as EraSeMap. The measured contribution
is a reusable release decision for the declared list. The trial did not measure the time
required to configure either tool, real-world failure rates or the completeness of the list
provided by an organization.

With the pinned fixture and the Python dependencies installed, run from the source checkout:

```bash
PYTHONPATH=src python3 experiments/run_backup_inventory.py --database /path/to/Chinook_Sqlite.sqlite
```

[Locally frozen protocol](../benchmark/backup-inventory-v1.json) · [All 27 decisions and per-store evidence](../benchmark/results/backup-inventory-v1.json) · [Runner](../experiments/run_backup_inventory.py)
