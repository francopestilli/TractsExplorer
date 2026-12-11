# Data

The published results behind TractsExplorer: the full output of the tract endpoint decoding analysis, kept whole here so researchers can use the files directly. The website and the API read from this folder, but nothing in it depends on them.

```
data/
├── config.json                ← thresholds and data paths shared by the website and the API (paths are relative to data/)
├── lookups.json               ← tract display names and the explorer's view-link parameters
├── thresholds/
│   └── thr-15/                ← one folder per threshold; thr-15 = threshold 0.15, 59 available tracts
│       ├── matrix.csv         ← tracts × topics, joint (LPI + RAS) decoding (Pearson r)
│       ├── matrix_RAS.csv     ← RAS endpoint decoded on its own (same layout)
│       ├── matrix_LPI.csv     ← LPI endpoint decoded on its own (same layout)
│       ├── cluster-matrix.csv ← clusters × topics, each cluster's combined map decoded
│       ├── cluster-assignments_joint.csv
│       ├── cluster-quality.csv   ← joint LPI + RAS silhouette and Dunn scores for k=2…8
│       ├── analysis-summary.csv  ← joint LPI + RAS complete counts and cophenetic r
│       ├── network-correspondence.csv  ← tract/cluster × network-atlas Dice, p-value, size-based Dice ceiling
│       ├── images/            ← pre-rendered figures: dendrograms, per-cluster radar / surface / word cloud
│       └── func/
│           ├── {lh|rh}.{tract}.{LPI|RAS}.func.gii   ← per-tract endpoint maps (fsaverage)
│           └── manifest.json  ← which hemisphere/orientation files exist per tract
├── surf/mesh/                 ← fsaverage midthickness mesh, cortex mask, thickness
├── atlases/                   ← network atlases painted on the cortex
└── decoding/topic-terms.json  ← full LDA term list per topic
```

The superior and inferior optic radiation maps are summed per hemisphere before thresholding, and published as `leftOpticRadiation` and `rightOpticRadiation`. This replaces four separate tracts with two, giving 59 available tracts. `thr-15_5clusters` is threshold 0.15 on a fixed 43-tract non-cerebellar cohort; it reuses `thr-15/func` (`func` in `config.json`). The website draws its figures live, so it does not use `images/` (the per-cluster figures predate the smooth_3 reanalysis).

## Formats

- **matrix\*.csv**: first column `tract`, then one column per topic named `{id}_{term1}_{term2}_{term3}`. Values are Pearson r, `NaN` when missing. `{id}` is the 1-based row of the topic in the LDA features file and the key in `topic-terms.json`.
- **network-correspondence.csv**: columns `entity_type, entity_id, group, name, dice, p_value, max_possible_dice`. `max_possible_dice` is the size-based upper bound `2 × min(n_entity, n_network) / (n_entity + n_network)`, after the same fsaverage6 mapping and `0.0001` threshold as the Dice. It is a bound from set sizes, not an overlap the maps can necessarily reach.
- **topic-terms.json**: `{"topics": {"<id>": {"class": ..., "terms": [[term, weight, class], ...]}}}`; weights are LDA term frequencies normalised so each topic's top term is 1.0.

## How the clusters are made

`static/cluster.js` clusters tracts with complete topic scores using 1 − Pearson r between their joint topic profiles and complete linkage. The full cohorts select k=2…8 by highest silhouette score (ties use the Dunn index); `cut` in `config.json` is set per threshold to reproduce that selected-k partition. The fixed 43-tract cohort retains the 1.32 distance cut. Cluster numbers follow scipy's `fcluster`, so cluster *N* is row *N* of `cluster-matrix.csv`.

## Regenerating

The scripts in `scripts/` read from the sibling `Kims-Revisions` and `smooth_data` folders. Install their dependencies with `pip install -r scripts/requirements.txt`.

| Output | Command |
|---|---|
| combined-optic-radiation threshold tables, maps, and network results | `python3 scripts/publish_combined_optic_radiation_results.py` |
| `network-correspondence.csv` | `python3 scripts/compute_network_correspondence.py [thr-15] [--clusters-only] [--max-dice-only]` |
| `atlases/` | `python3 scripts/export_network_atlases.py` |
| `decoding/topic-terms.json` | `python3 scripts/export_topic_terms.py ../Kims-Revisions/data/decoding` |

The publisher reads analysis outputs from `Kims-Revisions/data/continuous_endpoint_maps_combined_optic_radiation`, combined optic radiation maps from `Kims-Revisions/data/combined_optic_radiation`, and the remaining continuous `*.smooth_3.func.gii` maps from sibling `smooth_data/`. It validates each copied map's encoding and fsaverage vertex count. The full cohorts contain 59 available tracts; 53, 49, 46 and 44 have complete topic scores at thresholds 0.05, 0.10, 0.15 and 0.20, respectively. The fixed 43-tract cohort is published from `threshold-0-15_43tracts_no-cerebellar`. Network correspondence for the unchanged tracts is retained, while combined optic radiation and cluster rows are updated from the new NCT results.

The combined-optic-radiation publisher uses the new NCT results already present in the analysis output and preserves the existing results for unchanged tract maps. For other analysis outputs or atlas changes, rerun network correspondence; `--clusters-only` is safe only when the tract cohort and maps are unchanged, and `--max-dice-only` adds the Dice bound without rerunning spin tests. The Network Correspondence Toolbox pins old numpy/matplotlib, so give it its own environment:

```bash
conda create -n cbig_nc python=3.11
conda run -n cbig_nc pip install -r scripts/requirements.txt
conda run -n cbig_nc python scripts/compute_network_correspondence.py
```

The script maps each tract's and cluster's endpoint map to fsaverage6 by taking the first 40,962 vertices of fsaverage (fsaverage6 is an exact vertex subset), then runs the toolbox against the atlases in its `ATLASES` list: `EG17`, `TY7`, `AS200Y17`, `MG360J12`, `XS268_8`, `EG286_12`. To add one of the toolbox's other atlases, add its code there and rerun; the website's atlas list comes from the CSV.

## Adding a threshold

1. Add a folder under `thresholds/` with the files above.
2. Add an entry to `thresholds` in `config.json`, keyed by the folder name. `label` is what the threshold selector shows and `value` is the numeric threshold; `cut` defaults to 1.0, `noClusters: true` hides the Cluster View, and `func` names another threshold whose `func/` maps this one reuses.

   ```json
   "thr-25": { "label": "0.25 (6 clusters)", "cut": 1.0, "value": 0.25 }
   ```
