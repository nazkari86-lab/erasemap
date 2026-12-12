# EraSeMap: verifiable personal-data erasure from distributed systems and machine-learning models

**Author:** Nurlanuly Dulat, Grade 9B
**Institution:** Specialized Bilim-Innovation Lyceum-Boarding School of the Almaty City Education Department
**Supervisor:** Smagul Yerzat Aidynuly, Computer Science Teacher

## Abstract

Deleting a primary record does not prove that personal data can no longer be used. Copies may
remain in caches, indexes, replicas, exports, or backups; derivatives may remain as biometric
templates and vectors; learned influence may remain in a trained model. A deleted object may also
reappear after restoration, synchronization, rebuilding, or model redeployment.

I developed and tested EraSeMap as one algorithm with three stages. **FIND** locates known and
bounded, non-obvious paths. **ERASE** selects a minimum sufficient set of allowed actions and checks
model-channel evidence when required. **PROVE** repeats future operations and permits
a certificate only after every required check passes. The algorithm returns
`COMPLETE_WITHIN_ENVELOPE`, `INCOMPLETE`, or `UNVERIFIED`; missing evidence is never treated as success.

In a preregistered 60-case transfer, false `COMPLETE` decisions on 30 confirmed incomplete cases were
0/30 for EraSeMap, 5/30 for a full node audit, and 30/30 for native service status. EraSeMap returned
`UNVERIFIED` in all 15 cases with insufficient evidence. Across seven frozen cases, active discovery
used 7 probes, tying greedy and improving on random (13) and exhaustive (49) strategies. In 20 paired
trials the geometric-mean speedup over a full rebuild was 17.64× (95% paired bootstrap interval
16.39–18.98×), with 94.62% fewer application and filesystem bytes written. Temporal verification
detected 30/30 latent risks, with 0/30 recurrences after intervention. In local recovery tests, the
journal prevented all 32 target recurrences in a held-out window of Twitter's public request trace.
Two trials adapting a published GDPRbench workload verified 182 and 193 deletion plans with zero
target recurrences. In a separate exhaustive inventory test on one Chinook database, EraSeMap and
full-roster SQL each had 0/26 false approvals; directory enumeration had 6/26. These studies were
project-authored and run, and operator time was not measured. Independent hidden
evaluation and production deployment remain unverified.

**Keywords:** verifiable erasure, machine unlearning, data lineage, temporal replay, biometrics,
fail-closed, deletion certificate.

## 1. Introduction

Erasure rights and organizational policies require removing one person's data. In practice, one
event creates a chain of artifacts: a source record, normalized profile, biometric template, search
vector, cache, log, export, backup, and model parameters. Each component may issue a correct local
receipt while the overall system continues to use the person.

Existing research addresses parts of the problem. Data lineage represents provenance [9]. Machine
unlearning reduces training-example influence [1, 2], while verification-of-unlearning studies the
strength of resulting evidence [3–8]. Deletion-policy systems and patents address lineage, backup,
and receipts [10–12]. A local proof for one component, however, does not automatically cover
physical derivatives, a model, and future regeneration together.

The research question is:

> How can one issue a verifiable subject-level erasure verdict that jointly covers physical copies,
> derivatives, learned influence, and registered future recovery paths?

This work contributes:

1. one three-stage fail-closed FIND–ERASE–PROVE algorithm;
2. a typed model of physical, derivative, and model-channel evidence;
3. exact minimum-cost action selection with a counterexample when erasure is infeasible;
4. temporal replay that blocks certification when regeneration is possible;
5. an explicit model-influence channel with scoped validation and fail-closed outcomes;
6. reproducible evaluation on bounded graphs, stock services, public data, local recovery
   experiments driven by published inputs, and declared backup-inventory completeness.

## 2. Related work and novelty boundary

EraSeMap does not claim to invent lineage graphs, set cover, active testing, temporal model checking,
machine unlearning, or digital signatures. Its narrower contribution is their composition into one
subject-level decision rule in which no local receipt can independently create a positive verdict.

Unlike a conventional lineage audit, the relevant object is a usable path rather than only a typed
node. Unlike model-only unlearning, reducing learned influence does not close a backup, cache, or
vector index. Unlike snapshot testing, present absence does not establish that restore cannot bring
the object back. Unlike an unbounded promise, `COMPLETE_WITHIN_ENVELOPE` explicitly scopes its
guarantee to the registered system.

Practical alternatives address different parts of the problem. The table summarizes documented
purposes; the external systems were not included in a head-to-head run.

| Approach | Primary utility | Boundary relative to this work |
|---|---|---|
| Local SQL with a journal and exact file roster | Known schemas can be checked with explicit queries after restore. In our project-authored test it matched the oracle in all 27 configurations. | Requires an operator to declare the full archive roster, digests, schema, and SQL checks; in this bounded test it was as accurate as EraSeMap. |
| AWS Backup restore testing | After a restore test completes, EventBridge can trigger a custom validation workflow using Lambda or another supported target. | Validates a particular restore test; the user-defined handler specifies application-level checks and what success means [18]. |
| Meta DELF | Data ownership and deletion behavior are annotated; DELF executes deletion, hides data until completion, and validates annotations [19]. | An application deletion framework, not evaluated here against restored archive inventories. |
| K9db | Schema annotations let a MySQL-compatible database infer storage organization, generate deletion procedures, and report compliance errors [20]. | A storage and deletion layer for explicit ownership semantics, rather than a separate check of unknown copies and repeated recovery. |
| EraSeMap | FIND–ERASE–PROVE connects checks for registered copies, derivatives, model evidence, and future transitions; inventory mode verifies each declared backup by digest. | Results are bounded by the declared map, verifiers, and operations. This table is not a head-to-head evaluation against AWS Backup, DELF, or K9db. |

## 3. System model

### 3.1 Typed graph

Let the system be represented by

```text
G = (V, E, τ, s),
```

where `V` contains artifacts and services, `E` contains provenance or recovery operations, `τ`
assigns node and edge types, and `s` binds evidence to a subject. For subject `u`, `Rᵤ(G)` is the set
of usable residual paths. A path is active if its terminal artifact can store, return, recognize, or
regenerate information about `u`.

Mandatory channels `Cᵤ` include:

- `physical`: source and backup artifacts;
- `derivative`: templates, embeddings, indexes, and exports;
- `model`: learned influence;
- `privacy`: preregistered privacy-proxy checks;
- `utility`: retained-subject or retained-task quality;
- `temporal`: no return after future operations;
- `coverage`: sufficient registered instrumentation.

Each local verifier returns `PASS`, `FAIL`, or `UNKNOWN`.

### 3.2 Three verdicts

```text
COMPLETE_WITHIN_ENVELOPE:
    Rᵤ(G) is empty, every mandatory channel passes,
    discovery evidence is valid, and temporal replay is safe.

INCOMPLETE:
    a concrete active or regenerating path exists.

UNVERIFIED:
    available evidence proves neither a residual nor complete erasure.
```

Three-valued logic prevents absent evidence from being converted into false success.

## 4. The unified EraSeMap algorithm

### 4.1 FIND

FIND first replay-audits the registered graph. When the map may be incomplete, an adapter performs
safe synthetic probes: it enables selected recovery operations and observes where and when a test
subject reappears. After every probe, only graphs consistent with the trace survive. The stage
returns one graph, a complete observable path class, `OUT_OF_HYPOTHESIS`, or `UNVERIFIED`.

Let `H` be a finite version space and `Obs(q,h)` be the trace of query `q` under hypothesis `h`.
After observing `o`:

```text
H' = {h in H : Obs(q,h) = o}.
```

Exact one-step minimax selects the permitted probe that minimizes the largest next class with a
deterministic tie-break. This is a local guarantee, not optimality of the full adaptive tree.

### 4.2 ERASE

Let `A` be a finite action catalog, `c(a) >= 0` its declared costs, and `Apply(G,B)` the post-action
system for subset `B`. A plan is feasible when every action is permitted and replay closes every
active path and mandatory channel. EraSeMap selects

```text
B* = arg min  sum c(a)
              a in B
     subject to Feasible(B) = true.
```

A stable lexicographic rule breaks equal-cost ties. If no complete permitted plan exists, the
algorithm returns `INCOMPLETE` or `UNVERIFIED`, never a partial receipt.

The model branch is inside ERASE. A registered model-influence path requires a permitted control and
its declared verifier channels. PROVE repeats the registered deployment transition. If a required
channel is missing or inconclusive, the result is `INCOMPLETE` or `UNVERIFIED`, not a certificate.

### 4.3 PROVE

Let `q0` be the post-ERASE state and `delta` the registered future transitions. Safety requires:

```text
Safe(u) iff for every q in Reach(q0, delta): Residual(u,q) = false.
```

If replay finds a recurrence witness, PROVE returns `INCOMPLETE` with a shortest counterexample. If
transition coverage is unknown, it returns `UNVERIFIED`. Only safe replay permits certificate-ready
status.

### 4.4 Unified rule

Let `P` denote closure of physical/model paths, `D` valid discovery evidence, and `T` temporal
safety:

```text
COMPLETE_WITHIN_ENVELOPE iff P and D and T.
```

## 5. Formal properties

Four results from the Lean model concern conditional properties checked without `sorryAx`:

1. replayed completion excludes represented residual paths under topology completeness and sound
   local verifiers;
2. the exact finite selector chooses a feasible plan no more costly than another listed feasible
   plan;
3. observed transition coverage lifts snapshot absence to all reachable registered states;
4. the exact temporal selector is safe and minimum-cost under an explicit feasibility-soundness
   obligation.

Checked counterexamples show that a hidden residual is possible without topology coverage and that
a passed channel is meaningless without verifier soundness. The Python implementation is separately
compared with exhaustive oracles; Lean does not prove Python semantics, adapters, or completeness of
an actual organization.

The separate backup recovery model `EraseMapFormal/Recovery.lean` proves that recovery preserves
exactly the archived records whose subjects have no supplied tombstone and that repeated modeled
replays do not bring records back for deleted subjects. This relies on exact observation of an
authenticated archive, correct subject mapping, and a current ledger. A counterexample shows a
record returning when its tombstone is omitted. File handling, cryptography, and the Python
implementation are checked separately.

## 6. Implementation

The public Python entry point `run_erasemap` returns three stage results and one verdict. Service
adapters are separated from the pure verifier, preventing unreviewed network or destructive calls.
Evidence bundles are bound by hashes and, where required, Ed25519 signatures. The CLI builds an
offline-verifiable showcase and reports.

The SQLite workspace implements a narrower operational workflow for a primary table, its local
projection, and a managed snapshot. Operators can prepare plans through the CLI or MCP, authorize
them in an interactive terminal, and recheck the three tables and replay guard after execution.
Each verification report includes a digest of the observed state. Offline backup recovery uses a
separate Ed25519-signed journal that binds the exact backup SHA-256 and committed deletions. Restore
verifies the journal against a trusted public key and a caller-supplied current checkpoint digest.
The workflow is documented in `docs/LOCAL_ERASURE_WORKSPACE.md`.

The internal names PCUG, GhostGraph, CDC, RSE, and MSC are retained only for evidence tracing and
formal namespaces. They do not represent five competing user-facing algorithms.

## 7. Experimental methodology

### 7.1 Primary metric

The critical risk is false-complete rate:

```text
FCR = false COMPLETE / actually incomplete cases.
```

The 60-case transfer distinguishes 30 confirmed incomplete cases, 15 cases with insufficient
evidence, and 15 confirmed complete cases. FCR uses the 30 confirmed incomplete cases. The other
two groups measure unsupported `COMPLETE` decisions and correct `COMPLETE` decisions, respectively.

Secondary metrics include probes, action cost, wall time, bytes written, retained loss, recurrence,
oracle mismatches, forgetting, utility, and privacy advantage.

### 7.2 Evidence layers

1. Mechanism stress distinguishes typed-node from channel-aware path semantics.
2. Stock-service transfer uses digest-pinned Keycloak, MLflow, and Qdrant in 60 frozen cases.
3. Seven frozen cases from a six-graph catalogue compare active minimax, greedy, random, and
   exhaustive FIND.
4. The measured multi-service experiment compares targeted ERASE with rebuild-all on real
   PostgreSQL, Redis, Qdrant, encrypted backup, and a ridge model.
5. The temporal lab tests delayed restore, synchronization, cache/index rebuild, and coverage gaps.
6. Face experiments evaluate bounded unlearning and retained-user privacy.
7. Two series of local recovery trials use published inputs. The project designed and executed the
   trials. PostgreSQL reads Twitter cache-request metadata [16]. SQLite uses the
   deletion-by-key component of the GDPRbench Customer workload [17]. A separate study exhausts
   27 availability and file-change configurations for three generations of one Chinook database.

Protocols, seeds, gates, and source hashes were frozen before the corresponding confirmation runs.
Failed results are retained rather than rewritten.

## 8. Results

| Test | EraSeMap | Baseline | Interpretation |
|---|---:|---:|---|
| False `COMPLETE` on known failures | 0/30 | typed audit 5/30, native status 30/30 | all 30 failures detected |
| Unsupported `COMPLETE` | 0/15 | typed audit 0/15, native status 15/15 | EraSeMap returned `UNVERIFIED` in all 15 cases |
| Correct `COMPLETE` | 15/15 | typed audit 15/15, native status 15/15 | all 15 complete cases recognized |
| Probes across seven cases | 7 | greedy 7, random 13, exhaustive 49 | active FIND tied greedy |
| Exact action conformance | 3,072/3,072 | exhaustive oracle | 0 mismatches in bounded domain |
| Wall-clock remediation time | 5.67% | full rebuild 100% | 17.64× geometric-mean speedup |
| Application and filesystem bytes written | 5.38% | full rebuild 100% | 94.62% reduction |
| Temporal risk detection | 30/30 | snapshot 0/30 | PROVE tests a stronger future claim |
| Post-control recurrence | 0/30 | no control 30/30 | registered controls close frozen risks |
| Exact temporal conformance | 16,384/16,384 | exhaustive oracle | 0 mismatches in bounded domain |
| False approval with an incomplete SQLite inventory | 0/26 EraSeMap, 0/26 full-roster SQL | SQL over files found in directory 6/26 | one complete and 26 incomplete configurations of the same three files |

All 20 paired real-process trials preserved completion and retained data. Timing started after the
PostgreSQL source deletion. The 95% paired bootstrap interval for speedup was 16.39–18.98×. The byte
metric combines application payload and newly written or replaced files. The stock-service transfer
also recorded zero retained loss and zero post-control recurrence.

### 8.1 PostgreSQL recovery with published request traces

The PostgreSQL 15.18 experiment used Twitter's anonymized cache-request metadata with synthetic
payloads. In the held-out `cluster017` window, 15,000 requests built the snapshot and 15,000 drove
replay. Native restore returned 32/32 targeted keys. A sweep removed them at restore, but replay
reintroduced 32/32. Applying the deletion journal at restore and replay produced 0/32 recurrences.
The retained fingerprints matched the reference for 10,788 records. The earlier `cluster031`
candidate prompted a revision to the target-selection rule. The revised rule and `cluster017` window
were fixed before that window was executed. [16]

### 8.2 SQLite recovery with the GDPRbench deletion workload

Each local trial loaded 10,000 synthetic records and sampled 1,000 operations using published
Customer workload weights. Only deletion by key was executed, once per distinct key. At seeds 42 and
20261126, EraSeMap verified 182/182 and 193/193 recovered plans after replay. Direct SQL checks found
zero target rows and confirmed the contents of 9,818 and 9,807 retained rows per table, respectively.
Both trials rejected a modified backup that still passed SQLite's integrity check and a correctly
signed older journal whose digest differed from the trusted checkpoint. [17]

### 8.3 SQLite backup-inventory completeness

Using a pinned Chinook source, the study created three generations of one database with 137, 274,
and 412 invoices. It selected 11 customers and 25, 50, and 77 target invoices. The expected retained
sets contained 112, 224, and 335 invoices. All 27 combinations of `intact`, `missing`, and `changed`
states across the three files were enumerated; only the all-intact combination was complete. Each
comparison checked `CustomerId`, `InvoiceId`, `InvoiceDate`, and `Total` in `records`, `projection`,
and `managed_snapshot` against the upstream source. [21]

EraSeMap and a schema-specific SQL procedure using the same roster and hashes matched the oracle in
27/27 configurations, with 0 false `PASS` decisions among the 26 incomplete configurations. A control
that enumerated only files present in the directory produced 6 false `PASS` decisions among those
26; it illustrates incomplete roster evidence and is not a limit on a competent administrator. All
three methods returned `PASS` for the sole complete configuration. The 27 conditions are exhaustive
states for the same three files in one fixture, not independent users or 27 databases. The protocol,
SQL, and oracle were authored in this project; there was no external operator or evaluator run. Setup,
operator time, and elapsed time were not measured. Protocol and result: `benchmark/backup-inventory-v1.json`
and `benchmark/results/backup-inventory-v1.json`.

### 8.4 Chinook recovery comparison and historical example

In a separate paired comparison, both procedures used the same byte-identical pre-deletion backup.
The administrator procedure used SQLite's Backup API, a JSON journal listing the same 11 customers
and a checkpoint digest, and explicit SQL for the known schema. Both performed one restore and one
snapshot replay. In all 12 order-alternating pairs, both returned 0/77 target invoices and retained
335/335 exact invoices by `CustomerId`, `InvoiceId`, `InvoiceDate`, and `Total` in all three stores.
Both rejected a missing journal and a backup changed after its digest was fixed. Median software
procedure time was 15.407 ms for EraSeMap and 10.852 ms for SQL; preparation and operator time were
not measured. SQL was faster on this narrow metric; these results do not establish universal
superiority by either method. [21]

A separate local reconstruction followed case 11 in the Irish Data Protection Commissioner's
annual report: after an inaccurate mailing address was deleted, restoring an earlier mailing list
reintroduced it. In a three-subscription fictional fixture, ordinary restore returned one deleted
address in all three tables; guarded restore and replay did not, and the other two subscriptions
remained exact. This is a reconstruction on fictional data, not a test of the institution, its
mailing system, or the historical incident itself. [22]

### 8.5 K9db upstream expected-answer fixtures

The study used the K9db OSDI '23 authors' ecommerce and medical-chat schemas, input rows, GET
queries, and expected outputs at a pinned source revision. Each fixture contained 9 logical rows:
3 owned by the deleted subject and 6 retained. After FORGET, all 4 observed upstream GET answers
matched: three ecommerce queries and one chat query. Four pre-FORGET control answers also matched.
The chat answer observes 2 of its 6 retained rows; a separate owner-schema mapping checked all 6
rows in each of the three EraSeMap stores. The mapping and comparator were project-authored. K9db
software was not run, and no independent operator participated. This is a bounded check of
upstream-authored fixtures, not a head-to-head system benchmark or a test of all applications [20].
Result: `benchmark/results/k9db-recovery.json`; inputs: `experiments/k9db_recovery/` [20].

### 8.6 Model channel

Bounded face experiments provided positive project-authored evidence, including preregistered
sequential retained-user privacy gates. This is not certified privacy.

## 9. Discussion

The main result is not universal superiority of one numerical method. EraSeMap connects different
evidence types so that a weak local metric cannot close the entire erasure request. A low membership
score does not delete a backup, and an empty snapshot does not rule out future restore.

Active FIND reduces diagnostic probes, although the strong greedy baseline tied on the frozen
catalog. Targeted ERASE shows substantial systems savings over rebuild-all, but on one local
machine. PROVE extends the claim over time, but only under transition coverage. Every strong result
therefore has an explicit boundary.

In the inventory study, full-roster SQL and EraSeMap returned the same verdicts. EraSeMap's utility
in this narrow task is a built-in check of every declared backup digest and a single fail-closed
report when any listed file is missing or changed. This result does not show that EraSeMap replaces
schema-specific SQL or managed restore-testing services.

## 10. Limitations and threats to validity

- The project designed and executed the scenarios. The Twitter metadata and GDPRbench workload come
  from external publishers. An independently designed and executed hidden evaluation remains
  `NOT_COLLECTED`.
- The 27 inventory conditions are states of one fixed three-generation fixture, not 27 independent
  databases or participants. Human setup, operator time, cost, and decision time were not measured
  in the inventory or paired SQL study.
- Stock services are real, but subjects are synthetic or public rather than customer records.
- The PostgreSQL model preserves the request order and selected metadata. Original cache payloads,
  hit outcomes, and TTL expiry are outside the experiment. The SQLite run covers only deletion by
  key and excludes human approval time. Record counts within each recovery run are correlated.
- Recovery checks the restored database and replay. An old backup can still contain target bytes.
- A bounded catalog does not cover arbitrary secret infrastructure.
- A local verifier can be wrong; a signature protects integrity, not measurement truth.
- Performance was measured on one local configuration.
- The face privacy experiment is not certified privacy.
- No production FaceID, eGov, KYC, bank, or government deployment was conducted.

## 11. Ethics and responsible use

Public demonstrations use synthetic identities or open datasets. Active probes must be authorized,
isolated, and harmless to retained users. EraSeMap must not be used for false compliance: certificate
scope, unknown channels, and instrumentation gaps must remain visible.

## 12. Reproducibility

```bash
python -m venv .venv
.venv/bin/pip install -e '.[dev,real]'
./scripts/reproduce_release.sh core
.venv/bin/erasemap showcase --repo-root . --output outputs/jury-showcase-v1
```

The release gate includes Ruff, strict mypy, pytest with at least 90% coverage, package build, frozen
evidence verifiers, oracle comparisons, and Lean. The independent hidden challenge has a separate
blind handoff. Its current result is `NOT_COLLECTED`.

For PostgreSQL, `benchmark/results/external-cache-restore-v2/` contains the fixed trace digest,
`cluster017` offset 200000, runner digest, and raw result `cluster017.json`. Rerun instructions are
in `docs/EXTERNAL_CACHE_RESTORE_REPORT.md`. For SQLite, the source revision is in reference [17].
`docs/GDPRBENCH_WORKSPACE_REPORT.md` gives the command with `--bind-backup` and both seeds. The raw
results under `benchmark/results/` are `gdprbench-workspace-bound-v1.json` and
`gdprbench-workspace-bound-seed20261126.json`.
The inventory protocol, result, and runner are `benchmark/backup-inventory-v1.json`,
`benchmark/results/backup-inventory-v1.json`, and `experiments/run_backup_inventory.py`. The paired
SQL comparison used `benchmark/administrator-chinook-protocol.md` and
`benchmark/results/administrator-chinook.json`; the mailing-list reconstruction is described in
`docs/RECOVERY_COMPARISONS.md` and `benchmark/results/public-mailing-case.json`. K9db fixture
provenance and result are recorded in `experiments/k9db_recovery/` and
`benchmark/results/k9db-recovery.json`.

## 13. Conclusion

EraSeMap turns data erasure from a local command into a verifiable process. FIND locates registered
and bounded-hidden paths. ERASE chooses a minimum sufficient plan when a feasible plan exists and
requires model-channel evidence when applicable. PROVE tests future regeneration and permits a
scoped certificate. The recovery experiments on published inputs showed that the deletion journal
preserved the tested deletions in PostgreSQL and SQLite. The formal properties are conditional and
the inventory test found the same complete and incomplete configurations with full-roster SQL and
EraSeMap on one fixture, not with independent operators. The model experiments retain their negative
results. Production deployment and independent
validation remain to be tested.

## References

[1] Y. Cao and J. Yang. Towards Making Systems Forget with Machine Unlearning. IEEE S&P, 2015. DOI: 10.1109/SP.2015.35.

[2] L. Bourtoule et al. Machine Unlearning. IEEE S&P, 2021. arXiv:1912.03817.

[3] D. M. Sommer et al. Towards Probabilistic Verification of Machine Unlearning. arXiv:2003.04247, 2020.

[4] J. Weng et al. Proof of Unlearning: Definitions and Instantiation. arXiv:2210.11334, 2022.

[5] T. Eisenhofer et al. Verifiable and Provably Secure Machine Unlearning. SaTML, 2025.

[6] R. Chourasia and N. Shah. Forget Unlearning: Towards True Data-Deletion in Machine Learning. ICML, 2023.

[7] B. Zhang et al. Verification of Machine Unlearning is Fragile. ICML, 2024.

[8] A. Koloskova et al. Certified Unlearning for Neural Networks. ICML, 2025.

[9] T. Lebo, S. Sahoo, and D. McGuinness, eds. PROV-O: The PROV Ontology. W3C, 2013.

[10] US20220414070A1. Tracking Data Lineage and Applying Data Removal to Enforce Data Removal Policies, 2022.

[11] US11120156B2. Privacy Preserving Data Deletion, 2021.

[12] US12456052B2. Systems and Methods for Facilitating Verifiability of ML Model Unlearning, 2025.

[13] NIST SP 800-63A-4. Digital Identity Guidelines: Identity Proofing and Enrollment, 2025.

[14] EraSeMap. Public repository and evidence archive, v0.5.0, 2026: https://github.com/nazkari86-lab/erasemap.

[15] V. Chakraborty et al. Meaningful Data Erasure in the Presence of Dependencies. PVLDB 18(10), 2025.

[16] Twitter. Anonymized Cache Request Traces from Twitter Production, 2020. Data repository and
pinned revision at https://github.com/twitter/cache-trace/tree/1c503676d6972d4394a360e09162149a6c00f516

[17] S. Shastri et al. Understanding and Benchmarking the Impact of GDPR on Database Systems.
PVLDB 13(7), 1064–1077, 2020. DOI 10.14778/3384345.3384354. Customer workload source at
https://github.com/GDPRbench/GDPRbench/blob/94d399c099de9819b493fd5e4b553b54376dcead/src/workloads/gdpr_customer

[18] AWS Backup. Restore testing validation. Event-driven custom validation after a restore test:
https://docs.aws.amazon.com/aws-backup/latest/devguide/restore-testing-validation.html

[19] Meta Engineering. DELF: Safeguarding deletion correctness in online social networks, 2020:
https://engineering.fb.com/2020/08/12/security/delf/

[20] K. D. Albab et al. K9db: Privacy-Compliant Storage for Web Applications by Construction.
OSDI '23, pp. 99–116: https://www.usenix.org/conference/osdi23/presentation/albab

[21] Chinook Database. Pinned SQLite source, revision 7f67772503d71ba90f19283c38e93923addb43fa:
https://github.com/lerocha/chinook-database/blob/7f67772503d71ba90f19283c38e93923addb43fa/ChinookDatabase/DataSources/Chinook_Sqlite.sqlite

[22] Data Protection Commissioner (Ireland). Ninth Annual Report 1997, case study 11, p. 30:
https://www.dataprotection.ie/sites/default/files/uploads/2018-12/annual_report_1997.pdf

[23] SQLite. VACUUM. Official documentation: https://www.sqlite.org/lang_vacuum.html

[24] European Data Protection Board. 2025 Coordinated Enforcement Action: Implementation
of the right to erasure by controllers. Adopted 10 February 2026, §4.2.6:
https://www.edpb.europa.eu/system/files/documents/2026-02/edpb_cef-report_2025_right-to-erasure_en.pdf

## Appendix A. Notation

| Symbol | Meaning |
|---|---|
| `G=(V,E,tau,s)` | registered typed erasure graph |
| `u` | subject of one erasure request |
| `Rᵤ(G)` | active subject residual paths |
| `Cᵤ` | mandatory verifier channels |
| `A` | finite candidate-action catalog |
| `B*` | minimum feasible action set |
| `H` | bounded recovery-graph version space |
| `delta` | registered future transitions |
| `FCR` | false-complete rate |

## Appendix B. Claim–evidence map

| Claim | Evidence | Boundary |
|---|---|---|
| Replayed completion is conditionally sound | Lean theorem and counterexamples | topology/verifier assumptions required |
| Exact ERASE is minimum-cost | Lean plus 3,072/3,072 oracle matches | finite registered catalog |
| PROVE is temporally safe | Lean plus 16,384/16,384 oracle matches | registered transition coverage |
| Transfer detects known failures | 0/30 false `COMPLETE`, 15/15 coverage faults left `UNVERIFIED` | 60 registered cases on stock services |
| FIND reduces probe budget | 7 active, 7 greedy, 13 random, 49 exhaustive | seven project-authored cases |
| Targeted ERASE reduces remediation cost | 17.64× geometric speedup, 94.62% fewer bytes | one local system, synthetic identities |
| Journal prevents replay recurrence in PostgreSQL | 0/32 after guarded restore and replay | held-out Twitter trace window, local scenario |
| SQLite backup binding preserves deletions | 182/182 and 193/193 plans verified, changed backups rejected | two seeds, adapted GDPRbench profile |
| Declared backup inventory distinguishes availability gaps | 0/26 false `PASS` for EraSeMap and full-roster SQL; 6/26 for directory control | 27 configurations of one three-file SQLite fixture; no operator-time measurement |
| K9db source cases' observable answers matched | 2/2 fixtures; 8/8 pre- and post-FORGET GET answers | upstream-authored fixtures; K9db not executed; one answer observes only 2 of 6 retained chat rows |
| External hidden generalization | protocol ready | `NOT_COLLECTED` |
| Production FaceID/eGov | pilot protocol only | not established |
