#!/usr/bin/env python3
"""Publish the continuous-map reanalysis with combined optic radiations."""

from __future__ import annotations

import argparse
import base64
import csv
import json
import shutil
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import pdist

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = REPO_ROOT.parent
DEFAULT_ANALYSIS_ROOT = (
    WORKSPACE_ROOT
    / "Kims-Revisions"
    / "data"
    / "continuous_endpoint_maps_combined_optic_radiation"
)
DEFAULT_SMOOTH_DATA_ROOT = WORKSPACE_ROOT / "smooth_data"

THRESHOLDS = {
    "0.05": ("thr-05", "threshold-0-05"),
    "0.10": ("thr-10", "threshold-0-10"),
    "0.15": ("thr-15", "threshold-0-15"),
    "0.20": ("thr-20", "threshold-0-20"),
}
FIXED_43 = ("thr-15_5clusters", "threshold-0-15_43tracts_no-cerebellar")
REPLACED_TRACTS = {
    "leftSuperiorOpticRadiation",
    "leftInferiorOpticRadiation",
    "rightSuperiorOpticRadiation",
    "rightInferiorOpticRadiation",
}
COMBINED_TRACTS = {"leftOpticRadiation", "rightOpticRadiation"}
EXPECTED_FULL_TRACTS = 59
EXPECTED_FIXED_TRACTS = 43
HEMISPHERE_VERTEX_COUNT = 163842
NETWORK_FIELDS = (
    "entity_type",
    "entity_id",
    "group",
    "name",
    "dice",
    "p_value",
    "max_possible_dice",
)
SUMMARY_FIELDS = (
    "threshold",
    "cohort",
    "mode",
    "n_available_tracts",
    "n_complete_tracts",
    "n_incomplete_tracts",
    "selected_k",
    "selected_silhouette",
    "selected_dunn",
    "cluster_cut",
    "cophenetic_correlation",
)


def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError(f"{path} has no CSV header.")
        return list(reader.fieldnames), list(reader)


def write_csv(path: Path, fields: tuple[str, ...] | list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(
            stream,
            fieldnames=fields,
            extrasaction="ignore",
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)


def is_complete(row: dict[str, str], first_field: str) -> bool:
    return all(
        value.strip().lower() not in ("", "nan", "na")
        for key, value in row.items()
        if key != first_field
    )


def required_maps(tract: str) -> tuple[tuple[str, str], ...]:
    if tract.startswith("left"):
        return (("lh", "LPI"), ("lh", "RAS"))
    if tract.startswith("right"):
        return (("rh", "LPI"), ("rh", "RAS"))
    return (("lh", "LPI"), ("rh", "RAS"))


def source_map(
    threshold: str,
    tract: str,
    hemi: str,
    orientation: str,
    smooth_data_root: Path,
    combined_maps_root: Path,
) -> Path:
    if tract in COMBINED_TRACTS:
        threshold_dir = combined_maps_root / f"threshold-{threshold}"
        side = "left" if hemi == "lh" else "right"
        return threshold_dir / (
            f"{hemi}.{side}OpticRadiation_box_1mm_{orientation}_"
            "FiberEndpoint.smooth_3.func.gii"
        )
    threshold_dir = (
        smooth_data_root
        / (
            "1062_cortexmap_binarize_smooth-surf-1_"
            f"threshold-{threshold}_dilate-0"
        )
        / "cortexmap"
        / "func"
    )
    return threshold_dir / (
        f"{hemi}.{tract}_box_1mm_{orientation}_FiberEndpoint.smooth_3.func.gii"
    )


def validate_gifti(path: Path) -> None:
    root = ET.parse(path).getroot()
    arrays = root.findall(".//{*}DataArray")
    if len(arrays) != 1:
        raise ValueError(f"{path} contains {len(arrays)} data arrays; expected one.")
    array = arrays[0]
    data = array.find("{*}Data")
    if data is None or not data.text:
        raise ValueError(f"{path} has no encoded data.")
    encoded = data.text.encode("ascii")
    decoded = base64.b64decode(encoded)
    if array.attrib.get("Encoding") == "GZipBase64Binary":
        decoded = zlib.decompress(decoded)
    elif array.attrib.get("Encoding") != "Base64Binary":
        raise ValueError(f"{path} uses unsupported GIFTI encoding.")
    if (
        array.attrib.get("DataType") != "NIFTI_TYPE_FLOAT32"
        or int(array.attrib.get("Dim0", "0")) != HEMISPHERE_VERTEX_COUNT
        or len(decoded) != HEMISPHERE_VERTEX_COUNT * 4
    ):
        raise ValueError(f"{path} is not a float32 fsaverage surface map.")


def publish_maps(
    threshold: str,
    target_folder: str,
    tracts: list[str],
    smooth_data_root: Path,
    combined_maps_root: Path,
) -> int:
    func_dir = REPO_ROOT / "data" / "thresholds" / target_folder / "func"
    func_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, list[str]]] = {}
    expected_names = set()
    copied = 0

    for tract in tracts:
        manifest[tract] = {}
        for hemi, orientation in required_maps(tract):
            source = source_map(
                threshold, tract, hemi, orientation, smooth_data_root, combined_maps_root
            )
            if not source.is_file():
                raise FileNotFoundError(f"Missing endpoint map: {source}")
            validate_gifti(source)
            name = f"{hemi}.{tract}.{orientation}.func.gii"
            expected_names.add(name)
            shutil.copyfile(source, func_dir / name)
            manifest[tract].setdefault(hemi, []).append(orientation)
            copied += 1

    for existing in func_dir.glob("*.func.gii"):
        if existing.name not in expected_names:
            existing.unlink()

    manifest_path = func_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return copied


def selected_cut(
    source_dir: Path,
    selected_k: int,
    expected_assignments: dict[str, int],
) -> float:
    matrix = pd.read_csv(source_dir / "tract_decoding_joint.csv", index_col=0).dropna()
    if not 2 <= selected_k < len(matrix):
        raise ValueError(f"Invalid selected k={selected_k} for {len(matrix)} complete tracts.")
    tree = linkage(pdist(matrix.to_numpy(), metric="correlation"), method="complete")
    heights = np.sort(tree[:, 2])
    cut = float((heights[-selected_k] + heights[-selected_k + 1]) / 2)
    labels = fcluster(tree, t=cut, criterion="distance")
    actual = dict(zip(matrix.index, (int(label) for label in labels)))
    if actual != expected_assignments:
        raise ValueError(
            f"Distance cut {cut:.12g} does not reproduce the selected-k assignments "
            f"in {source_dir}."
        )
    return cut


def copy_matrices_and_clusters(
    source_dir: Path,
    destination_dir: Path,
    selected_k: int,
    assignments_name: str,
    dendrogram_name: str,
) -> dict[str, int]:
    for mode in ("joint", "RAS", "LPI"):
        destination = "matrix.csv" if mode == "joint" else f"matrix_{mode}.csv"
        shutil.copyfile(source_dir / f"tract_decoding_{mode}.csv", destination_dir / destination)

    assignments_path = source_dir / assignments_name
    matrix_path = source_dir / f"cluster_decoding_joint_k{selected_k}.csv"
    shutil.copyfile(assignments_path, destination_dir / "cluster-assignments_joint.csv")
    shutil.copyfile(matrix_path, destination_dir / "cluster-matrix.csv")
    shutil.copyfile(
        source_dir / "cluster_quality_joint_k2-k8.csv",
        destination_dir / "cluster-quality.csv",
    )

    assignments = {
        row["tract"]: int(row["cluster"])
        for row in read_csv(assignments_path)[1]
    }
    image_dir = destination_dir / "images"
    image_dir.mkdir(exist_ok=True)
    dendrogram_source = source_dir / dendrogram_name
    shutil.copyfile(dendrogram_source, image_dir / "dendrogram_joint.png")
    shutil.copyfile(dendrogram_source, image_dir / "dendro.png")
    return assignments


def network_row(
    entity_type: str,
    entity_id: str,
    atlas: str,
    name: str,
    dice: str,
    p_value: str,
    max_possible_dice: str,
) -> dict[str, str]:
    return {
        "entity_type": entity_type,
        "entity_id": entity_id,
        "group": atlas,
        "name": name,
        "dice": dice,
        "p_value": p_value,
        "max_possible_dice": max_possible_dice,
    }


def add_nct_rows(source_rows: list[dict[str, str]]) -> list[dict[str, str]]:
    return [
        network_row(
            row["entity_type"],
            row["entity_id"],
            row["atlas"],
            row["network"],
            row["dice"],
            row["p_value_nct_spin"],
            row["max_possible_dice"],
        )
        for row in source_rows
    ]


def replace_networks(
    destination_dir: Path,
    assignments: dict[str, int],
    source_dir: Path,
    fixed_43: bool,
    full_threshold_015: Path,
) -> None:
    path = destination_dir / "network-correspondence.csv"
    fields, old_rows = read_csv(path)
    if tuple(fields) != NETWORK_FIELDS:
        raise ValueError(f"Unexpected network correspondence schema in {path}.")
    retained = [
        row
        for row in old_rows
        if row["entity_type"] == "tract"
        and row["entity_id"] not in REPLACED_TRACTS | COMBINED_TRACTS
    ]

    if fixed_43:
        _, cluster_rows = read_csv(source_dir / "nct_cluster_network_detailed.csv")
        new_rows = [
            network_row(
                "cluster",
                row["cluster"],
                row["atlas"],
                row["network"],
                row["dice"],
                row["p_value_nct_spin"],
                row["max_possible_dice"],
            )
            for row in cluster_rows
        ]
        _, full_rows = read_csv(full_threshold_015 / "nct_detailed.csv")
        new_rows.extend(
            add_nct_rows(
                [
                    row
                    for row in full_rows
                    if row["entity_type"] == "tract"
                    and row["entity_id"] in COMBINED_TRACTS
                ]
            )
        )
    else:
        _, source_rows = read_csv(source_dir / "nct_detailed.csv")
        new_rows = add_nct_rows(
            [
                row
                for row in source_rows
                if row["entity_type"] == "cluster"
                or (
                    row["entity_type"] == "tract"
                    and row["entity_id"] in COMBINED_TRACTS
                )
            ]
        )

    rows = retained + new_rows
    ids = [(r["entity_type"], r["entity_id"], r["group"], r["name"]) for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError(f"Duplicate entity/network rows while updating {path}.")
    actual_clusters = {r["entity_id"] for r in rows if r["entity_type"] == "cluster"}
    expected_clusters = {str(cluster) for cluster in set(assignments.values())}
    if actual_clusters != expected_clusters:
        raise ValueError(
            f"Cluster network rows in {path} do not match assignments: "
            f"{actual_clusters} != {expected_clusters}."
        )
    write_csv(path, NETWORK_FIELDS, rows)


def publish_threshold(
    analysis_root: Path,
    smooth_data_root: Path,
    threshold: str,
    target_folder: str,
    source_folder: str,
    cohort: str,
    expected_tracts: int,
    fixed_43: bool = False,
) -> tuple[int, int, float]:
    source_dir = analysis_root / source_folder
    destination_dir = REPO_ROOT / "data" / "thresholds" / target_folder
    destination_dir.mkdir(parents=True, exist_ok=True)
    matrix_fields, matrix_rows = read_csv(source_dir / "tract_decoding_joint.csv")
    tract_field = matrix_fields[0]
    tracts = [row[tract_field] for row in matrix_rows]
    if len(tracts) != expected_tracts or len(set(tracts)) != expected_tracts:
        raise ValueError(
            f"{source_folder} has {len(tracts)} unique tracts; expected {expected_tracts}."
        )
    if not COMBINED_TRACTS <= set(tracts) or REPLACED_TRACTS & set(tracts):
        raise ValueError(f"{source_folder} does not contain the expected combined optic tracts.")

    if fixed_43:
        selected_k = 5
        assignments_name = "cluster_assignments_joint_k5.csv"
        dendrogram_name = "dendrogram_joint_cut1-32.png"
        cut = 1.32
        summary_rows = read_csv(source_dir / "analysis_summary.csv")[1]
        cophenetic = summary_rows[0]["cophenetic_correlation"]
        quality_rows = read_csv(source_dir / "cluster_quality_joint_k2-k8.csv")[1]
        quality = next(
            row for row in quality_rows
            if int(float(row["actual_n_clusters"])) == selected_k
        )
        selected_silhouette = quality["silhouette_score"]
        selected_dunn = quality["dunn_index"]
    else:
        summary_rows = read_csv(analysis_root / "analysis_summary.csv")[1]
        summary = next(row for row in summary_rows if float(row["threshold"]) == float(threshold))
        selected_k = int(summary["selected_k"])
        assignments_name = f"cluster_assignments_joint_k{selected_k}.csv"
        dendrogram_name = f"dendrogram_joint_k{selected_k}.png"
        summary_dir = source_dir / "cluster_quality_joint_k2-k8.csv"
        quality_rows = read_csv(summary_dir)[1]
        quality = next(row for row in quality_rows if row["selected"].lower() == "true")
        selected_silhouette = summary["selected_silhouette"]
        selected_dunn = summary["selected_dunn"]
        cophenetic = summary["cophenetic_correlation"]

    assignments_path = source_dir / assignments_name
    expected_assignments = {
        row["tract"]: int(row["cluster"])
        for row in read_csv(assignments_path)[1]
    }
    assignments = copy_matrices_and_clusters(
        source_dir, destination_dir, selected_k, assignments_name, dendrogram_name
    )
    if assignments != expected_assignments:
        raise ValueError(f"Assignment copy changed unexpectedly for {source_folder}.")
    if not fixed_43:
        cut = selected_cut(source_dir, selected_k, assignments)
    if len(assignments) != sum(is_complete(row, tract_field) for row in matrix_rows):
        raise ValueError(f"Cluster assignments do not cover the complete tracts in {source_folder}.")

    if not fixed_43:
        copied_maps = publish_maps(
            threshold,
            target_folder,
            tracts,
            smooth_data_root,
            analysis_root.parent / "combined_optic_radiation",
        )
    else:
        copied_maps = 0
    replace_networks(
        destination_dir,
        assignments,
        source_dir,
        fixed_43,
        analysis_root / "threshold-0-15",
    )

    incomplete = len(tracts) - sum(is_complete(row, tract_field) for row in matrix_rows)
    summary = [{
        "threshold": threshold,
        "cohort": cohort,
        "mode": "joint",
        "n_available_tracts": len(tracts),
        "n_complete_tracts": len(assignments),
        "n_incomplete_tracts": incomplete,
        "selected_k": selected_k,
        "selected_silhouette": selected_silhouette,
        "selected_dunn": selected_dunn,
        "cluster_cut": cut,
        "cophenetic_correlation": cophenetic,
    }]
    write_csv(destination_dir / "analysis-summary.csv", SUMMARY_FIELDS, summary)
    return len(tracts), copied_maps, cut


def update_config(config_path: Path, cuts: dict[str, float]) -> None:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    labels = {
        "thr-05": "0.05 (53 in tree; k=8)",
        "thr-10": "0.10 (49 in tree; k=5)",
        "thr-15": "0.15 full (46 in tree; k=4)",
        "thr-20": "0.20 (44 in tree; k=7)",
        "thr-15_5clusters": "0.15 fixed 43 (43 in tree; k=5)",
    }
    for folder, threshold in config["thresholds"].items():
        if folder in cuts:
            threshold["cut"] = cuts[folder]
            threshold["label"] = labels[folder]
    config["thresholds"]["thr-15_5clusters"]["func"] = "thr-15"
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def update_lookups(path: Path) -> None:
    lookups = json.loads(path.read_text(encoding="utf-8"))
    lookups["tractNames"]["opticradiation"] = "Optic radiation"
    path.write_text(json.dumps(lookups, indent=2) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analysis-root", type=Path, default=DEFAULT_ANALYSIS_ROOT)
    parser.add_argument("--smooth-data-root", type=Path, default=DEFAULT_SMOOTH_DATA_ROOT)
    args = parser.parse_args()
    analysis_root = args.analysis_root.resolve()
    smooth_data_root = args.smooth_data_root.resolve()
    if not analysis_root.is_dir() or not smooth_data_root.is_dir():
        raise FileNotFoundError(
            "Expected combined optic-radiation outputs and sibling smooth_data/; "
            "pass --analysis-root and --smooth-data-root if they are elsewhere."
        )

    reports = []
    cuts: dict[str, float] = {}
    for threshold, (folder, source_folder) in THRESHOLDS.items():
        count, map_count, cut = publish_threshold(
            analysis_root,
            smooth_data_root,
            threshold,
            folder,
            source_folder,
            "full_available",
            EXPECTED_FULL_TRACTS,
        )
        cuts[folder] = cut
        reports.append((threshold, folder, count, map_count, cut))

    folder, source_folder = FIXED_43
    count, map_count, cut = publish_threshold(
        analysis_root,
        smooth_data_root,
        "0.15",
        folder,
        source_folder,
        "fixed_43_no_cerebellar",
        EXPECTED_FIXED_TRACTS,
        fixed_43=True,
    )
    cuts[folder] = cut
    reports.append(("0.15", folder, count, map_count, cut))

    update_config(REPO_ROOT / "data" / "config.json", cuts)
    update_lookups(REPO_ROOT / "data" / "lookups.json")
    for threshold, folder, count, map_count, cut in reports:
        print(
            f"{threshold} -> data/thresholds/{folder}: "
            f"{count} tracts, {map_count} maps copied, cut={cut:.12g}"
        )


if __name__ == "__main__":
    main()
