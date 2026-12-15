# Internal replication on a separate runner

[GitHub Actions run 49654499887](https://github.com/nazkari86-lab/erasemap/actions/runs/49654499887), job fresh, revision 9d47270fd00c5bdab140baae0137ea23ae89a501. The generator took a new seed on the runner after the commit. GitHub uploaded the plans before the verification step. These are the original files from the internal-replication artifact. An external specialist did not supply the cases.

```sh
export PYTHONPATH=src:.
d=benchmark/replication
python3 -S -m scripts.blind score "$d/cases.json" "$d/predictions.json" --commit 51dbd5676b5fead2e17d845e2a6a1d607f5eb4e3ce7b61254ea9c5398a3580ec --frozen 9a38b37a4f0c7c7bdb5c07e211709df79b4e82378e163b23fe94b8e1c3b09c5a
```

160 tasks across five synthetic families. Of 913 queries, 414 changed membership at the endpoints. Of the other 499, exactly 272 had a hazardous mixture and 227 did not. Direct enumeration examined 12,368 subsets. It found no disagreement in inclusion, possible hazards, safety at visible boundaries or minimum maximum group size. 43 tasks required at least one joint update. This trial tests an exact score model. It excludes service behaviour and generalisation to arbitrary queries.
