# PostgreSQL restore and replay with an external cache trace

Three local PostgreSQL 15.18 experiments used published request records from the [Twitter cache trace](https://github.com/twitter/cache-trace/tree/1c503676d6972d4394a360e09162149a6c00f516). Each experiment used 15,000 requests to construct an old snapshot and 15,000 further requests to drive a separate replay. The original keys were replaced with integers. Payloads were synthetic and capped at 4,096 bytes. Request order, payload sizes up to the cap, and TTL metadata came from the trace. No real payloads or subjects were used.

## Observations

| Window | Source timestamp range | Returned by native restore | Returned after the restore-only sweep and replay | Returned with the journal on both restore and replay | Retained records verified after replay |
| --- | ---: | ---: | ---: | ---: | ---: |
| cluster003, calibration | 0–29 s | 32 of 32 | 32 of 32 | 0 of 32 | 8,777 |
| cluster031, used to revise target selection | 143–164 s | 32 of 32 | 11 of 32 | 0 of 32 | 27,983 |
| cluster017, held out from v2 design | 277–319 s | 32 of 32 | 32 of 32 | 0 of 32 | 10,788 |

Each cell with returned records counts the primary table. The derived table agreed in every case. An independent in-process implementation of the workload model computed the expected hashes of all retained records and derivatives. The SQL results matched both before and after replay. The EraSeMap transfer evaluator reported `INCOMPLETE` for native restore and for the restore-only sweep followed by replay, `COMPLETE` for guarded restore and replay, and `UNVERIFIED` when the replay observation was omitted.

The original selection rule required 32 replay-eligible target keys. The first candidate for holdout, cluster031, had 11 and the run stopped before database startup. The revised rule includes up to 32 replay-eligible keys and fills any remaining slots from snapshot keys by deterministic order. After the revision, the source, window and runner digest for cluster017 were fixed before execution. The [recorded protocol and raw results](../benchmark/results/external-cache-restore-v2/) identify all three runs.

## What the experiment measures

The benchmark exercises a project-authored recovery workflow under an external operation sequence. The source trace records request metadata. The workload model treats each non-delete request as materialization of a synthetic value and honors explicit deletes. TTL is carried as a field. Real cache hit and write outcomes, elapsed expiry, and original values fall outside the model. The sweep removes targets only after restoring the old `pg_dump`. The guarded variant also filters replay through a deletion journal supplied outside the dump. The run checks absence at the observed cutover and replay milestones, with the old dump still present during the experiment. Physical destruction of the old copy is a separate property.

The case selection deliberately includes replay-prone keys. The 96 targets share three recovery runs, so their counts describe these runs and do not estimate a population failure rate. The operation trace comes from outside EraSeMap. Independent authorship of scenarios, independent execution, and production validation remain open.

## Reproduce the held-out window

Use an environment with EraSeMap dependencies and PostgreSQL binaries (`initdb`, `pg_ctl`, `psql`, `createdb`, `pg_dump`, `pg_restore`). Obtain the [published cluster017 sample](https://raw.githubusercontent.com/twitter/cache-trace/1c503676d6972d4394a360e09162149a6c00f516/samples/2020Mar/cluster017) under its original CC BY 4.0 license. Run the script from the repository root in an environment that supports private Unix sockets.

```bash
PYTHONPATH=src:. python experiments/run_external_cache_restore.py \
  --cluster cluster017 --trace /path/to/cluster017 \
  --expect-sha256 a7f0377b9e35af8ed72fb74df79408cae85700138e289f277d63e9bacc771ae1 \
  --offset 200000 --output /path/to/cluster017-result.json
```

The other exact hashes and offsets are in [the committed reports](../benchmark/results/external-cache-restore-v2/). The script starts a new temporary cluster with TCP disabled, restores into separate databases, verifies results against the workload oracle, and stops the cluster. The recorded wall-clock times are diagnostics from these individual runs.
