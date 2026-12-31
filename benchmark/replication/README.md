# Internal replication on a separate runner

[GitHub Actions run 49654499887](https://github.com/nazkari86-lab/erasemap/actions/runs/49654499887), job fresh, revision 9d47270fd00c5bdab140baae0137ea23ae89a501. The generator took a new seed on the runner after the commit. GitHub uploaded the plans before the verification step. These are the original files from the internal-replication artifact. An external specialist did not supply the cases.

From the repository root with Python 3.11 or later, replay the saved draw offline.

```sh
export PYTHONPATH=src:.
python3 -S -m scripts.check_replication
```

The checker regenerates the cases from the saved seed. It checks the manifest and predictions against the original pinned digests, then compares the full saved report with exhaustive enumeration.

To check a different run, download both artifacts from its `fresh` job. Keep the two original ZIP files together. Run the following command with their paths.

```sh
python3 -S -m scripts.check_replication internal-replication.zip --plans frozen-plans.zip
```

The checker reads the files directly from both ZIPs. It rejects a change to any file between the two uploads. Matching results establish reproducibility for the supplied inputs. They do not authenticate the source of a downloaded archive or constitute an external review.

The reference trial contains 160 tasks across five synthetic families. Of 913 queries, 414 changed membership at the endpoints. Of the other 499, exactly 272 had a hazardous mixture and 227 did not. Direct enumeration examined 12,368 subsets. It found no disagreement in inclusion, possible hazards, safety at visible boundaries or minimum maximum group size. 43 tasks required at least one joint update. This trial tests an exact score model. It excludes service behaviour and generalisation to arbitrary queries.

## Replay the archived series

```sh
python3 -S -m scripts.check_replication --series
```

[draws.json](draws.json) covers all 52 complete artifact pairs in the archived set of 116 workflow runs. The reference trial above is included once. The other workflows in that set did not produce a trial pair. For each run, the index contains its original GitHub run ID, the decimal seed and SHA-256 digests of `manifest.json`, `predictions.json` and `report.json`. Run IDs are historical identifiers. Replay needs no network connection.

The checker regenerates each draw, reconstructs the manifest, computes the plan, enumerates the states and compares the full report digest. It stops on the first discrepancy and identifies the run. The 52 draws contained 8,320 cases with 49,052 queries. Enumeration checked 694,824 states. In 2,224 cases multiple vectors had to be published together.

All 52 `fresh` jobs succeeded. Three workflows failed in other jobs. Runs 49657316609 and 49662710356 failed in `recovery`, and 49678023275 failed in `core (3.14)`. The series measures consistency with this project's generator and exhaustive checker. It cannot establish performance on a third party's workloads.
