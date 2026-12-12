# Full-workspace recovery under the GDPRbench Customer delete profile

The experiment adapts the by-key deletion component of the published [GDPRbench Customer profile](https://github.com/GDPRbench/GDPRbench/blob/94d399c099de9819b493fd5e4b553b54376dcead/src/workloads/gdpr_customer). It reads and verifies the upstream workload and generator sources at commit `94d399c099de9819b493fd5e4b553b54376dcead`. This source defines the workload. EraSeMap's recovery scenario and SQLite adapter were authored for this experiment. [GDPRbench paper](https://www.vldb.org/pvldb/vol13/p1064-shastri.pdf)

The local run used Python 3.14, SQLite 3.50.4 and seed 42. It loaded 10,000 synthetic records and drew 1,000 operation types from the published weights. The draw included 212 by-key deletes with 182 distinct keys. The experiment executed one deletion per key and recorded the 30 duplicate requests and 788 non-delete operations that it omitted. Under the published default cardinalities each loaded key had one owner. This experiment maps a by-key request to that owner's one-record subject in EraSeMap, across the primary table, the local projection, and managed snapshot. Metadata is stored as text, and TTL expiration and metadata authorization are outside the experiment.

## Observations

| Comparison | Targets present per table after the operation | Exact retained payloads per table |
| --- | ---: | ---: |
| Native copy of a complete pre-deletion SQLite backup | 182 of 182 | 9,818 of 9,818 |
| Full EraSeMap restore with the current deletion journal | **0 of 182** | 9,818 of 9,818 |
| Replay after the protected restore | **0 of 182** | 9,818 of 9,818 |

The protected restore applied 182 committed tombstones. After replay, 182 of 182 recovered deletion plans returned `COMPLETE_WITHIN_ENVELOPE`. Direct SQL inspection of all three tables found no target rows, no unexpected rows, and exact equality of all retained payloads. The raw copy took 34.96 ms and the guarded restore took 89.38 ms in single local measurements, before replay and proof verification.

The managed replay comparison in the same run helps distinguish snapshot deletion from full-file recovery. Source-only SQL deletion left the recovery rows and replay recreated all 182 targets. SQL deletion across all three tables and EraSeMap both had zero recurrences in the managed replay. The per-request median was 0.70 ms for source-only SQL, 0.95 ms for three-table SQL, and 3.19 ms for EraSeMap's plan preparation, synthetic approval, and execution. The SQL baselines do not run the additional approval and proof workflow, and the experiment excludes human approval time. The full old file was still available to both restore methods.

The result measures one local workload run with correlated records. It provides evidence for this recovery workflow under an external workload specification. Independent evaluator execution and production validation remain open. The [full JSON result](../benchmark/results/gdprbench-workspace-v1.json) contains exact counts, timings, source commitments, and the executed key set.

## Offline recovery after loss of the live workspace

A second local run used the same source, seed, and 182 target keys. It exported a signed journal before the deletions and another after all deletions had committed. It moved the live database out of its active path and invoked offline recovery with the old backup, the later journal, a copy of the public key, and the previously recorded digest of the later journal.

The earlier journal had a valid signature from that same key and was rejected against the newer checkpoint. It left no output database. Recovery with the pinned later journal restored zero target rows in all three tables, preserved the contents of all 9,818 retained records per table, and verified all 182 plans after replay. Direct SQLite checks found zero completion verdicts with remaining target rows. The later journal was 88,716 bytes. A single offline restore took 105.05 ms, including journal verification and database publication. Replay and per-plan checks were measured outside that interval. [Offline result](../benchmark/results/gdprbench-workspace-offline-v1.json)

The offline result tests a caller-selected, up-to-date checkpoint. It does not establish a global log of exports or detect a deletion absent from both the supplied checkpoint and the backup. [Operator guide](LOCAL_ERASURE_WORKSPACE.md#recover-after-losing-the-live-workspace)

## Backup integrity during offline recovery

A further experiment ran the published profile with the original seed 42 and a second seed, 20261126, after the adapter was fixed. The signed checkpoint bound the exact backup file by SHA-256. In each run the experiment made a second copy in which it changed one non-target payload and confirmed that this modified file still passed SQLite's integrity check. EraSeMap rejected the modified file against the signed checkpoint and published no output. It also rejected the earlier signed journal against the current pinned journal checksum.

| Seed | Target plans verified after replay | Recreated targets per table | Exact retained payloads per table | Restore time |
| --- | ---: | ---: | ---: | ---: |
| [42](../benchmark/results/gdprbench-workspace-bound-v1.json) | 182 of 182 | 0 | 9,818 | 162.74 ms |
| [20261126](../benchmark/results/gdprbench-workspace-bound-seed20261126.json) | 193 of 193 | 0 | 9,807 | 110.35 ms |

Recovery with each intended archive included the verified SHA-256 in its output. The timings are single local measurements that include staging and checking the backup, applying the journal, and publishing the database. They exclude replay and the per-plan verification checks.

The [Lean recovery model](../formal/README.md) proves the retained subset and absence across modeled replays under assumptions about the observed backup and supplied deletion ledger. Backup authentication and the SQLite implementation are checked separately in the integration tests.

## Reproduce

```bash
curl --fail --location \
  https://codeload.github.com/GDPRbench/GDPRbench/tar.gz/94d399c099de9819b493fd5e4b553b54376dcead \
  --output /tmp/erasemap-gdprbench-source.tar.gz
PYTHONPATH=src:. python experiments/run_gdprbench_workspace.py \
  --archive /tmp/erasemap-gdprbench-source.tar.gz --seed 42 \
  > /tmp/erasemap-gdprbench-result.json
```

The adapter reads the selected source files and checks each SHA-256. The upstream Java is not executed. The runner creates its SQLite data in a temporary directory and reports observations from SQLite rather than relying only on the application verdict.

Add `--offline-recovery` to exercise the second workflow. The random signing key, workspace identifiers and plan identifiers change per run. The deletion key set and the expected row counts depend on the pinned source and seed.

Use `--bind-backup` to test exact backup authentication and rejection of the modified SQLite copy. Repeat with `--seed 20261126` to reproduce the second key set.
