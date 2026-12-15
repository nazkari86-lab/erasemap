# EraSeMap

**Verify whether a person's data is still usable or can return after deletion.**

A deletion request can remove the source record while leaving a usable copy in a cache, vector
index, backup, export, biometric template, or trained model. Restore, synchronization, and
redeployment can recreate data that was absent when the request finished.

EraSeMap audits a subject's registered data and recovery paths, selects permitted deletion and
recovery controls, and checks their effect under a declared scope.

**[Презентация, 14 слайдов](competition/defense/EraSeMap.pdf)** · [PowerPoint с заметками](competition/defense/EraSeMap.pptx) · [Текст защиты](competition/defense/README.md) · [Научная работа и файлы выпуска](https://github.com/nazkari86-lab/erasemap/releases/tag/v0.6.0-dev45)

## Try the dashboard

Python 3.11 or newer. Run these commands from the repository root on macOS or Linux.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/erasemap live dashboard --open
```

On Windows use `py -3.11 -m venv .venv`, then `.venv\Scripts\python -m pip install -e .`
and `.venv\Scripts\erasemap live dashboard --open`.

**Русский интерфейс.** Для своего сервера откройте [Qdrant или «Своя модель»](docs/LIVE_QDRANT_MODEL_RU.md).
Для опыта без серверов откройте **Машинное забывание → Рекомендации → Показать пример с возвратом одного вектора**.

## Can a partial restore change the top five?

Both complete versions returned the same five item IDs in a different order for
query 2458 after removing session 1. Restoring only vector 1192 put that item in fifth place.
The panel computes the exact ranking on a local copy. A [separate Docker check](scripts/verify_catalog_qdrant.py)
replayed three real Qdrant snapshots and checked all 4,096 vectors and scores at each stage.

![Comparison of four catalogue states in the Russian dashboard](docs/catalog-panel.png)

In 24 of 1,024 fixed owner/query pairs a mixed index could expose an item outside
both top fives. These are dependent tests on two UCI subsets, not an estimated
production incident rate. [Proof and reproduction](docs/CATALOG_RU.md) ·
[Data](benchmark/results/catalog-v1.json) · [Qdrant results](benchmark/results/catalog-qdrant-v1.json).

## Can we delete one history without starting over?

Open **Машинное забывание → Рекомендации**. For customer 317, 22 retained training
events need new updates, compared with 444 from the first deleted event and 1,533
from scratch. The dashboard runs both restoration and a clean reference on a copy.
Use **Когда сохранять строку** to see the cost of sparser checkpoints. Restoring a stale
Adam file under matching weights can change a choice on the next step. Read the
[algorithm, proof, two UCI datasets and controls](docs/ROW_REPLAY_RU.md).
The guarantee requires a fixed training schedule with independent per-row clocks.

## Can an old optimizer undo a refit?

On a restored PyTorch service, **Сверить веса и память модели** compares a signed reference with live fingerprints of weights, optimizer state and settings. A separate **Память Adam** experiment tests exact repair of partial rollbacks on two public datasets. Both the proposed decoder and four XOR stripes recovered 660 of 660 targeted faults. See the [protocol, secondary experiment and limitations](docs/ADAM_REPAIR_RU.md).

## Deletion, snapshot replay and future training

The **Восстановить обе копии** guide takes you through four setup steps.
For your own services, use **Qdrant** and **Своя модель** in the dashboard, save two
tests for one ID and select **Восстановить обе копии и проверить**. The panel sends a
snapshot to a new collection and asks a compatible model API to create an isolated
deployment. The copies remain on your servers. See [connections, limits and a local Docker
example](docs/LIVE_QDRANT_MODEL_RU.md). No hand-written JSON is required in the UI.

In **Машинное забывание → Восстановление модели**, compare a standardized ridge
model with a fresh fit, both immediately after rollback and after resuming training.
Exclude one to three of eight owners, simulate a missing archive file or import
a numeric CSV. [Reproduce the model and archive study](docs/PAIR_RECOVERY_RU.md)
including its failed worst-case hypothesis. Only the isolated reconstruction
stage counts rereads. The reference and archive construction use original inputs.
This experiment does not modify the table, Qdrant, or a deployed model.

**Selective training records (dev42).** After joint recovery, choose **Проверить историю
обучения**. An optional trainer pin enables a signed two/three-step check on disagreement.
A [trainer adapter, trust assumptions and reproduction guide](docs/STEP_BUDGET_RU.md)
are included. Run `python -m experiments.run_step_budget --check benchmark/results/step-budget-v1.json`
and `python -m scripts.verify_selective_budget --self-test`. The internal replay reproduced
all full-information decisions by requesting 2,009 of 10,560 event records. At a 5% budget
the sorted policy detected 243 more faults with four additional clean alarms relative to
no access. The primary criterion failed. These are dependent trials on familiar corpora.

**When a training record is missing (dev41).** Under **Машинное забывание →
Пробел в журнале**, compare an extra permitted update with restored Adam moments.
For two connected classifiers use **Проверить допустимые ответы копии**. Select one
or two groups of comparable clean runs. Each requires at least 19 separately run
class transcripts on the same preselected inputs. Departure from every group
is a statistical warning, never a certificate. [Assumptions, exact correction
for one candidate error and both failed primaries](docs/RANK_RU.md).
Run `python3 run.py --verify-rank` in the kit. From a development checkout use
`python -m experiments.run_rank --check benchmark/results/rank-v1.json` and
`python -m experiments.run_rank_modes --check benchmark/results/rank-modes-v1.json`.
CPU PyTorch 2.12.0 is only required for regeneration with
`python scripts/generate_rank.py --output fresh.gz` and again with `--modes`
and another fresh filename. Pass each generated file with `--bank` to the
matching experiment. The samples are for repeatability, not external replication.

**Check resumed training (dev40).** Open **Дообучение** in the model recovery
view. Compare the same update on a reference fit, a restored state and a repair.
Choose a built-in dataset, import a CSV, or check an aggregate .esm against
the source table using its trusted digest. Save the calculation and replay it
with `python3 -B -m scripts.verify_fork_report report.json` (see `--help` for custom inputs).
The five probe designs measure numerical recovery of sufficient statistics.
Rounded agreement alone cannot certify deletion. See [results, assumptions
and the unsuccessful transfer hypothesis](docs/FORK_RU.md).

**Default handoff (dev39).** Choose **Подготовить пакет → Только общая сумма**.
A trusted sender pools the retained normalized-ridge sufficient statistics.
Compare them with a fresh fit via **Сверить с переобучением** before issuing
the file. The recipient uses **Открыть пакет** with dev39 or newer. This
unencrypted aggregate carries participant identifiers and exclusions but
no original rows. It cannot authenticate which rows the sender included.
Even two exact totals can disclose an individual by subtraction. Use the
same complete history for both formats. See the [bound, limitations and
results](docs/TOTAL_RU.md). Run `python3 run.py --verify-total` in the kit
or `python -m experiments.run_total --check benchmark/results/total-v1.json`
from the development checkout.

**Component handoff.** Choose **Строки и пары** in the same tab. See the
[single-reader problem, proof and benchmark](docs/READER_RU.md). The sender
has access to the original training blocks. One unencrypted .esm may carry
raw rows. Deliver only to an authorized recipient with a trusted, separate
SHA-256 pin. The exact rational-span limit concerns individual statistics
from one release. It does not cover auxiliary knowledge or repeated releases.
The two-block advantage disappears under the strict protection setting.

**Repeat recipients (both formats).** Give each recipient one stable alias under
**Подготовить пакет**. Import previously shared packets, then click
**Рассчитать передачу**. A preview carries no packet. The server rechecks
the plan and commits the exposure ledger before download. Use
**Почему две передачи могут раскрыть больше данных** for three read-only cases.
See the [study and proof](docs/POOL_RU.md). Reproduce with
`python3 run.py --verify-pool` in either release or run
`python -m experiments.run_pool --check benchmark/results/pool-v1.json` and
`python -m experiments.pool_controls --check benchmark/results/pool-controls-v1.json`
from the development checkout.

The cumulative bound applies to an immutable training table and one honest
operator with a complete local ledger (default `~/.erasemap/releases-v1.sqlite3`,
CLI override `live dashboard --reader-ledger PATH`). Back up this private file and its .id companion
while the dashboard is closed. It contains aliases as hashes, fingerprints,
participant indexes and constraints. One CSV source per alias. Reordering
rows does not reset the training fingerprint. Changing devices, alias or
ledger can omit exposures. It is not rollback-resistant. Reimport ALL files
if history is missing. A download attempt counts even on network failure.
The old file and local preview commands alone cannot prove past consent.
History-aware component plans use the v2 envelope, with no prior packets
inside. Use dev38 or newer on the receiving side. v1 remains readable.
Only the file download is registered. Do not transfer other artifacts,
including locally rebuilt weights, under this guarantee.

In **Машинное забывание → Пары ответов**, compare a refit with a copy that recovered
old Adam moments, at up to eight responses. In the rounded UCI Hand Postures
follow-up, the common boundary method detected 3,914 of 4,096 injected faults
under any single answer change. The label-only bracketing control detected
3,076. Both use a closed list of sixteen permitted histories. Use **Показать
пропуск** for a counterexample. No network access is needed. See [protocol,
cost and limits](docs/CONSENSUS_RU.md) and run `python3 run.py --verify-consensus`
in the offline kit. The local replay uses stored predictions. For your own
services the panel finds disjoint pairs among supplied numeric queries without
access to weights. This does not generate probes or certify deletion.

**Проверить допустимые ответы копии** compares your restored integer classifier
against the working version and your own permitted output sequences. It abstains
by default if the sequence inventory may be incomplete. In **Машинное забывание →
Пробел в журнале** try the separate FSDD and OptDigits replays. At eight labels
the zero-gradient hypothesis failed on speech. In a follow-up, a joint before/after
policy on digit images detected 1,749/2,048 cases vs 1,741 for passive observation.
See [experiments, exact evidence and limitations](docs/GAP_RU.md). Use
`python3 run.py --verify-gap` in the offline kit to rescore both prediction banks.

**Проверить соседние точки** compares the two connected classifiers on nearby
inputs. It reports how many class changes remain even allowing one erroneous label
per service. It never uploads the speech corpus. For a separate experiment on
the included HAR and EMG examples, use the one-error setting under **Только ответы**
and open **Сверить ответы с журналом обучения**. In the [FSDD study](docs/PAIRED_RU.md)
with eight candidate labels, paired probing detected 654 of 768 faults. The
old policy using the larger input bank performed better (685). Run
`python3 run.py --verify-paired` in the offline kit to reproduce the scores.

**Машинное забывание → Только ответы → Сверить ответы с журналом обучения**
checks a signed response about a training step on the included datasets. On
Spoken Arabic Digit the preselected one-bit marker lost to the step count
(168 vs 179 of 1,024). A follow-up membership query matched the full ID
(504 of 1,024) with the same probes. The log still needs the ID. These are
conditional detections under one possible substitution, not proof of erasure.
Use `python3 run.py --verify-marker` in the offline kit. See [method, results
and receipt verification](docs/STEP_MARKER_RU.md).

For **Машинное забывание → Только ответы → Как первые ответы меняют проверку**,
compare a restored optimizer with a second legitimate update. Turn on the
single-error setting and change the first answer. This is a replay on HAR
or EMG. The external classifier comparison is separate. The kit command
`python3 run.py --verify-adaptive` reproduces the scores and the independent
path enumeration on stored predictions. See [the two-stage test, OptDigits
results and the failed primary hypothesis](docs/ADAPTIVE_RU.md).

For **Машинное забывание → Только ответы**, choose a participant and compare
a stale optimizer with legitimate updates using just the predicted classes.
Switch the candidate budget or inspect an individual sequence. For two connected
classifiers, open **Сравнить классы двух версий** and enter numeric pairs.
The panel sends intermediate inputs only on request. A difference does not identify
its cause. See [protocol, results and limitations](docs/LABELS_RU.md).
The kit command `python3 run.py --verify-labels` checks all five saved studies.

For **Машинное забывание → Память Adam**, choose a participant on HAR or EMG.
The panel compares checkpoint replay with a clean refit, tests another training step,
and illustrates a synthetic sensitivity limit for two signed probes. No external
model is modified. See [protocol, derivation and limitations](docs/ADAM_RU.md)
for the 132 internal cases and the scalar baseline. The offline kit runs this study
with `python3 run.py --verify-adam` using stored PyTorch references.

Run `erasemap live dashboard --open` and select **Машинное забывание**. A disposable
SQLite database holds training records and an update checkpoint. Compare live subtraction,
an old snapshot, and replayed deletion against full refits before and after new training.
The same operation retrains a four-part neural ensemble from eligible checkpoints, then
compares stale, reset and replayed SGD momentum to the same ensemble trained from scratch.
An optional Qdrant run in the portable kit feeds recovered points to both models in ID order.
[Neural replay and checkpoint placement](docs/NEURAL_REPLAY_RU.md) documents the experiment,
the one-file-loss optimization and results on held-out deletion sets.
See [the checks, assumptions and counterexamples](docs/CONTINUATION_RU.md). Both local experiments use fixed features. They cannot certify forgetting by an arbitrary model.

The wheel includes 18 rounded features from [UCI HAR](https://doi.org/10.24432/C54S4K)
by Jorge Reyes-Ortiz, Davide Anguita, Alessandro Ghio, Luca Oneto and Xavier Parra,
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Details in [HAR_NOTICE.md](src/erasemap/HAR_NOTICE.md).

For five successive requests, open **Машинное забывание → Серия из 5 удалений**.
The [stream experiment](docs/STREAM_RU.md) compares full training with authenticated
checkpoint reuse when more data arrive after deletion. It includes features from
[UCI EMG Data for Gestures](https://doi.org/10.24432/C5ZP5C) by N. Krilova et al.
under CC BY 4.0. See [EMG_NOTICE.md](src/erasemap/EMG_NOTICE.md) for transformations.
Run `python3 -m experiments.run_stream --check benchmark/results/stream-v1.json`
in the installed environment to reproduce 48 fixed sequences offline.

Select **Сравнить защиту копий** in the same form for a paired comparison at
a cap of twelve fixed-sized payloads, including parity. The [resilience study](docs/RESILIENCE_RU.md)
separates next-request optimization, single-file repair and the cost of forfeiting one
checkpoint. The original stream benchmark remains available unchanged.

In the same form, choose **Восстановить из старой копии** to test all 15 pairs of
earlier and required releases. A separate SQLite journal and an externally held
receipt digest gate the model and optimizer before prediction. Reconstruct only
the current release, compare with sequential replay and a full refit, and inspect
the failure when both trust sources roll back together. This is a bounded
experiment on the two built-in datasets. See [protocol, proof and
counterexample](docs/CATCHUP_RU.md).

Then select **Проверить чтение и время**. This runs four methods locally for
the selected pair. Checkpoints are filtered by the sequence of allowed blocks
before file access. In 720 paired recoveries the restricted reader required zero
withdrawn training rows. Replaying the old transitions under historical permissions
would require such rows in 273 pairs. Both direct readers used the same SGD work.
The [access study](docs/RESTRICTED_RU.md) documents the checks, individual timings,
conditions, counterexamples and offline commands. This study uses the bundled MLP.
The separate Qdrant and custom model tests observe external service responses.

If some permitted training files are also unavailable, choose **Машинное забывание →
Если часть данных потеряна**. Try two missing sessions or an unreachable target.
The [missing-input study](docs/MISSING_RU.md) checks 115,758 planning cases and
executes 480 selected recoveries and refusals. Pooling sources helped in 18 of
36,092 two-file patterns after excluding seed repetitions, all in one HAR schedule.
The offline kit can run the selected example in separate read-only Linux processes.
Use the console instructions in the study to repeat all 16 isolated targets.

## Run a local example

Run the example from the repository root with Python 3.11 or newer.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[real]'
.venv/bin/erasemap audit examples/five_branch_system.json --subject subject-1
.venv/bin/erasemap rse demo --seed 101
```

- The [snapshot example](examples/five_branch_system.json) returns `INCOMPLETE` and reports the
  remaining path from the source record to an active biometric template.
- The [recovery example](docs/REGENERATION_SAFE_ERASURE_V1_REPORT.md) shows a complete snapshot
  followed by successful data regeneration on backup restore. The replay blocks regeneration
  after applying a persistent subject tombstone.

For a browser walkthrough with synthetic customer records, run
`.venv/bin/erasemap bank-demo --output outputs/synthetic-bank-demo-v1` and open the generated
`outputs/synthetic-bank-demo-v1/index.html`.

## Connect existing stores

`erasemap live` inspects exact subject IDs in existing PostgreSQL and SQLite tables and named
Redis keys. Use the [storage configuration example](examples/live-stores.example.json) and the
[connection guide](docs/LIVE_STORAGE_RU.md). The dashboard shows results from each configured
store, including unavailable connections. A separate terminal workflow applies an explicitly
enabled plan and checks the observed result again.

The same dashboard can compare exact subject matches in two Qdrant collections and run
identical prediction tests against current and restored model deployments. Open
`erasemap live dashboard --open` to enter connection settings directly. A Qdrant snapshot
is restored into a new collection. A model restore uses the operator's HTTP API and a separate
slot. The dashboard highlights copy-only point IDs and newly matching test outputs.
For common Qdrant IDs you can also compare vectors and up to 12 selected top-level payload
fields. The report distinguishes copy-only IDs from changed values. It omits the field values,
vectors and their individual digests. To reproduce the four snapshot cases with synthetic
points, select **Опыт с Qdrant** in the full offline dashboard with Docker running.
Alternatively, choose **Файлы ONNX** to compare two self-contained numeric models in the browser.
The included offline runtime executes the working and archived files separately. Checks cover
repeated predictions, control inputs, changed values and copy-only matches. Select
**Запустить пример ONNX** for a reproducible comparison on public population data.
[ONNX guide and evidence](docs/ONNX_MODELS_RU.md) · [Connection and recovery audit guide](docs/LIVE_QDRANT_MODEL_RU.md)
For a configured SQLite table, upload a standalone backup to compare subject row keys against
the live table and see which rows the copy would bring back. Configured preview fields are also
checked for value changes on shared keys. [SQLite guide](docs/LIVE_STORAGE_RU.md)

## Work with a local workspace

The [browser dashboard](docs/LOCAL_ERASURE_WORKSPACE.md#use-the-browser-dashboard) inspects an
EraSeMap-managed SQLite workspace, confirms the displayed deletion plan, and shows before and after
counts. Its recovery verdict applies to the selected plan and the declared archive list. Export
the overview as PDF or JSON. The dashboard can also open a plan prepared through MCP.

To try a fresh synthetic workspace, run `.venv/bin/erasemap workspace dashboard-demo --open`.
For a computer without internet access, use the bundled wheels and the
[offline launch guide](handoff/НАЧНИТЕ_ЗДЕСЬ.md).

Claude Code and other local MCP clients can prepare a deletion in an EraSeMap-managed SQLite
workspace, execute the specific plan after terminal approval, and check the registered copies.
Start with the two-subject demo in the [workspace guide](docs/LOCAL_ERASURE_WORKSPACE.md).
Operators can [recover a full backup](docs/LOCAL_ERASURE_WORKSPACE.md#recover-a-complete-sqlite-backup)
into a new workspace using the current deletion journal. A
[signed offline checkpoint](docs/LOCAL_ERASURE_WORKSPACE.md#recover-after-losing-the-live-workspace)
also supports recovery after the live database becomes unavailable and can authenticate the exact
backup file before it is opened. [File rebuild verification](docs/SQLITE_STANDALONE_REBUILD_REPORT.md)
shows that new backups and recovered SQLite files omit historical bytes left in an older file.

### Rehearse a restore before cutover

Run `erasemap workspace --db live.sqlite rehearse --backup before-deletion.sqlite` on a
managed workspace. It restores privately, replays the registered snapshot and reports whether
erased records return and retained records match. The output contains counts, not row contents.

On [Chinook’s published sample shop](https://github.com/lerocha/chinook-database), an ordinary
restore brought back all 77 selected invoices. The journal-aware restore and replay brought back
none, with all 335 other invoices matching the source on owner, invoice ID, date and amount
in each of three managed stores. This was a local experiment with fictitious sales.
[Measured report](benchmark/results/chinook-recovery.json) · [Experiment](experiments/run_chinook_recovery.py)

A competent SQL procedure can also reapply prior deletions. In the paired Chinook comparison,
the administrator script and EraSeMap both passed the same four-field invoice checks in all 12
pairs. Timing covered the software procedure only. A separate local experiment reconstructed
the mailing-list failure documented by Ireland's Data Protection Commissioner using fictional
subscriptions. [Evidence and reproduction](docs/RECOVERY_COMPARISONS.md)

For several backup generations, pass the expected list to
`erasemap workspace --db live.sqlite rehearse --inventory roster.json`. The report shows which
archives passed and whether coverage is sufficient for the full set. In a local Chinook experiment,
EraSeMap and an inventory-aware SQL procedure withheld confirmation in all 26 incomplete
configurations of three archives. Checking only files present in the directory gave six false
confirmations. [Protocol and comparison](docs/RECOVERY_COMPARISONS.md#three-backup-generations)

## How deletion is checked

1. **FIND** maps copies, derivatives, and model influence for one subject. Bounded probes narrow
   plausible recovery paths. Missing or unreconciled evidence can leave coverage unverified.
2. **ERASE** evaluates the least-cost feasible action set in the registered catalogue. If a required
   model channel fails its verification gates, completion requires an eligible fallback such as
   exact retraining with fresh verification.
3. **PROVE** replays registered operations such as backup restore, sync, cache warming, index
   rebuild, or model redeployment. Completion requires the deletion plan, topology evidence, and
   recovery replay to pass.

| Verdict | Meaning |
|---|---|
| `COMPLETE_WITHIN_ENVELOPE` | The evidence supports completion for the registered topology, verifiers, model, policy, and observation window. |
| `INCOMPLETE` | The audit finds a remaining path or a recovery path that can recreate usable data. |
| `UNVERIFIED` | The evidence cannot establish completion. |

Relevant changes to the declared scope require a fresh run. A completion verdict marks certificate
readiness in the public Python API, [`run_erasemap`](src/erasemap/unified.py).

## Results

### Deletion verification on stock services

The project-authored test ran 60 frozen cases on digest-pinned Keycloak, MLflow, and Qdrant using
synthetic inputs and public Olivetti face vectors. Each cell below counts `COMPLETE` verdicts.

| Reference outcome | EraSeMap | Full typed audit | Native service status |
|---|---:|---:|---:|
| Confirmed `INCOMPLETE` (30) | **0/30** | 5/30 | 30/30 |
| Insufficient coverage (`UNVERIFIED`, 15) | **0/15** | 0/15 | 15/15 |
| Confirmed `COMPLETE` (15) | 15/15 | 15/15 | 15/15 |

EraSeMap identified all 30 confirmed failures and returned `UNVERIFIED` on all 15 coverage
faults. Native status reported completion in every coverage fault without the required evidence.
[Trial archive](outputs/open-transfer-v1/trials.jsonl) ·
[Protocol and results](docs/OPEN_TRANSFER_V1_REPORT.md)

In a separate [12-case recovery comparison](docs/RECOVERY_COMPARATORS_RU.md), a current-state
audit missed one return in each of SQLite, Redis, and Qdrant and confirmed three cases with a
missing copy. EraSeMap and the copy-inventory rule matched all 12 expected outcomes. The two rules
shared the same storage observations, and the cases were authored and run locally by the project.
The open-data dashboard can rerun the four SQLite cases in temporary databases and export
their observations as JSON. The offline kit also exposes the full 12-case run in the panel.
It uses bundled Redis and Qdrant images and exports the exact report and its verification receipt.

### Recovery replay and deletion cost

| Question | Observed result | Scope |
|---|---|---|
| Can deleted data return later? | 30/30 recovery risks detected and 0/30 recurrences after controls. A snapshot audit reported completion on all 30 risk cases. | Project-authored 50-case local lab with backup, export, retry queue, and old model checkpoint carriers. [Recovery report](docs/REGENERATION_SAFE_ERASURE_V2_REPORT.md) |
| How many probes identify recovery paths? | Active minimax used 7 probes, tying greedy at 7. Frozen random used 13 and exhaustive used 49. | Seven GhostGraph cases from a project-authored frozen graph catalogue. [Discovery report](docs/GHOSTGRAPH_V2_REPORT.md) |
| How much work can targeted deletion save? | 17.64× geometric mean wall-clock speedup (paired bootstrap 95% interval 16.39–18.98×) and 94.62% fewer recorded bytes written than rebuild-all. | 20 paired trials on one Apple M4 laptop with local PostgreSQL, Redis, Qdrant, and synthetic identities. Timing began after PostgreSQL source deletion. Byte counts cover application payloads and newly written or replaced files. [Efficiency report](docs/MEASURED_MULTISERVICE_V1_REPORT.md) |

The [scientific claim matrix](docs/SCIENTIFIC_CLAIM_MATRIX.md) documents evidence and assumptions for
each claim. [Lean and executable conformance](formal/README.md) cover represented paths and finite
action selection under explicit coverage and verifier-soundness assumptions.

On [256 generated stabilization cases](docs/WITNESS_CUT_STRESS_RU.md), reusing previously observed
recovery paths reduced reachability checks from 589 to 555, with the same selected plans and
outcomes. A cost-ordered exhaustive comparator used 3,209 checks. In a
[separate paired timing study](docs/WITNESS_CUT_TIMING_RU.md), median paired elapsed time fell
by 4.10% on the original inputs and by 5.35% after adding 128 inactive transitions per case.

An optional [adaptive discovery planner](docs/DISCOVERY_TREE_RU.md) uses declared experiment
costs and the possible traces of registered recovery graphs. Across 256 project-authored
catalogues, it lowered the sum of worst-case costs from 3,121 to 2,948 compared with
greedy separated pairs. At a budget of ten units per run, the policy optimized for that
budget resolved 2,496 of 4,224 in-catalogue graphs to their full observable class.
Exhaustive enumeration checked both objectives on 64 small catalogues.

The [budget-aware comparison](benchmark/results/discovery-budget-v2.json) gives every
method the remaining budget at each step. For a separate goal, deciding whether a return
path exists, the exact tree resolves 2,648 of 4,224 cases at budget 10. Greedy separation
of opposite-label pairs resolves 2,544. In 1,006 cases even complete observations cannot
decide reachability. These are simulations on a fixed catalogue. Run
`python3 -m experiments.run_discovery_budget --check benchmark/results/discovery-budget-v2.json`
after installation, or select «Выбор проверок» in the population dashboard.

On three PostgreSQL recovery runs driven by [the published Twitter cache trace](docs/EXTERNAL_CACHE_RESTORE_REPORT.md),
native restore returned all 32 requested records in each run. A one-time cleanup after restore still
allowed 32, 11, and 32 records to return during replay. Applying the deletion journal at both restore
and replay kept all 32 targets absent in each run and preserved the expected retained data.

The [GDPRbench Customer deletion adaptation](docs/GDPRBENCH_WORKSPACE_REPORT.md) tested full SQLite
recovery with 182 and 193 distinct target keys from two runs. Offline recovery with the signed
journal left zero target rows after replay and preserved 9,818 and 9,807 retained payloads per store,
respectively. Both runs also rejected a structurally valid but altered backup.

## Independent evaluation

The independently authored hidden challenge is **`NOT_COLLECTED`**. The kit is available. The project
has yet to receive a sealed suite, evidence of a blind run, and a signed
external result. The local experiments above used project-authored mappings and faults. Production
validation on Face ID, eGov, banking, or other organizational infrastructure remains unestablished.

- [Blind evaluator instructions](external_ghostgraph_challenge/README.md)
- [Blind temporal evaluation and score diagnostics](external_temporal_challenge/README.md)
- [External evaluation registry](external_results/README.md)
- [Independent SQLite check](handoff/Независимая_проверка.md) and
  [operator timing protocol](handoff/Замер_оператора.md) for the portable dashboard

## Reproduce the evidence

These checks recompute the headline results from committed records without starting services.

```bash
PYTHONPATH=src:. .venv/bin/python scripts/verify_open_transfer_v1.py \
  --core-revision b99c672ea9743599b18b45114447d8454097069f
PYTHONPATH=src:. .venv/bin/python scripts/verify_regeneration_safe_erasure_v2.py
PYTHONPATH=src:. .venv/bin/python scripts/verify_measured_multiservice_v1.py
PYTHONPATH=src:. .venv/bin/python scripts/verify_ghostgraph_v2.py
```

For the full release gate, use a checkout with full Git history, the Python 3.11 CI environment, and
the pinned Lean toolchain. Run `./scripts/reproduce_release.sh core` to check typing, tests, the
package build, evidence, bounded oracle comparisons, and Lean. The `transfer-live` and
`ghostgraph-live` profiles also run their respective stock-service experiments.
[CI setup](.github/workflows/ci.yml) · [Lean toolchain](lean-toolchain)

## Research archive

- [Unified algorithm specification](docs/ERASEMAP_UNIFIED_ALGORITHM.md)
- [Competition package and papers](competition/README.md)

## License

MIT.
