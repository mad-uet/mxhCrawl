"""Stratified accuracy measurement for a frozen graph export."""

import json
import random
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from typing import Any, TypedDict


class ExportedEdge(TypedDict):
    snapshot: str
    kind: str
    edge_id: str
    source_id: str
    source_name: str
    target_id: str
    target_name: str
    details: dict[str, Any]


class Sample(TypedDict):
    snapshot: str
    graph_edges_sha256: str
    seed: int
    population: dict[str, int]
    edges: list[ExportedEdge]


SAMPLE_PER_KIND = 30
MAX_SAMPLE_SIZE = 300


def _sample_sizes(population: dict[str, int]) -> dict[str, int]:
    if any(type(count) is not int or count < 0 for count in population.values()):
        raise ValueError("Số đếm loại cạnh không hợp lệ")
    sizes = {kind: min(count, SAMPLE_PER_KIND) for kind, count in population.items()}
    if sum(sizes.values()) > MAX_SAMPLE_SIZE:
        raise ValueError("Cỡ mẫu vượt quá 300 cạnh")
    return sizes


def draw_sample(edges_path: Path, counts_path: Path, edges_sha256: str, seed: int) -> Sample:
    """Draw without replacement within each relationship type, including small types in full."""
    counts = json.loads(counts_path.read_bytes())
    snapshot: str = counts["snapshot"]
    population: dict[str, int] = {}
    for row in counts["relationships"]:
        kind, count = row["kind"], row["count"]
        if kind in population:
            raise ValueError(f"Số đếm bị trùng loại cạnh: {kind}")
        population[kind] = count
    sizes = _sample_sizes(population)
    if sum(population.values()) != counts["edge_count"]:
        raise ValueError("Tổng số cạnh không khớp số đếm theo loại")

    archive = edges_path.read_bytes()
    if sha256(archive).hexdigest() != edges_sha256:
        raise ValueError("SHA-256 của danh sách cạnh không khớp bản đã chốt")
    edges: list[ExportedEdge] = json.loads(archive)
    del archive
    by_kind: dict[str, dict[str, ExportedEdge]] = {kind: {} for kind in population}
    for edge in edges:
        kind, edge_id = edge["kind"], edge["edge_id"]
        if edge["snapshot"] != snapshot or kind not in by_kind or edge_id in by_kind[kind]:
            raise ValueError(f"Cạnh sai bản dựng, sai loại hoặc trùng mã: {kind}/{edge_id}")
        by_kind[kind][edge_id] = edge
    if any(len(group) != population[kind] for kind, group in by_kind.items()):
        raise ValueError("Danh sách cạnh không khớp số đếm theo loại")

    rng = random.Random(seed)
    selected: list[ExportedEdge] = []
    for kind in sorted(population):
        group = by_kind[kind]
        ids = sorted(group)
        if len(ids) > sizes[kind]:
            ids = sorted(rng.sample(ids, sizes[kind]))
        selected.extend(group[edge_id] for edge_id in ids)
    return {
        "snapshot": snapshot,
        "graph_edges_sha256": edges_sha256,
        "seed": seed,
        "population": dict(sorted(population.items())),
        "edges": selected,
    }


def accuracy_report(sample_path: Path, verdicts_path: Path) -> dict[str, Any]:
    """Require a verdict for every sampled edge, then weight rates by graph counts."""
    sample_bytes = sample_path.read_bytes()
    sample: Sample = json.loads(sample_bytes)
    sample_hash = sha256(sample_bytes).hexdigest()
    verdict_bytes = verdicts_path.read_bytes()
    verdicts = json.loads(verdict_bytes)
    if verdicts["sample_sha256"] != sample_hash:
        raise ValueError("Kết quả đối chiếu thuộc một danh sách mẫu khác")

    population = sample["population"]
    sizes = _sample_sizes(population)
    sampled: set[tuple[str, str]] = set()
    sampled_counts: Counter[str] = Counter()
    for edge in sample["edges"]:
        kind, edge_id = edge["kind"], edge["edge_id"]
        key = (kind, edge_id)
        if edge["snapshot"] != sample["snapshot"] or kind not in population or key in sampled:
            raise ValueError(f"Cạnh mẫu sai bản dựng, sai loại hoặc trùng mã: {kind}/{edge_id}")
        sampled.add(key)
        sampled_counts[kind] += 1
    if any(sampled_counts[kind] != size for kind, size in sizes.items()):
        raise ValueError("Cỡ mẫu không khớp số đếm theo loại")

    remaining = sampled.copy()
    correct_counts: Counter[str] = Counter()
    for verdict in verdicts["verdicts"]:
        kind, edge_id = verdict["kind"], verdict["edge_id"]
        key = (kind, edge_id)
        correct, reason = verdict["correct"], verdict.get("reason")
        if key not in remaining or type(correct) is not bool:
            raise ValueError(f"Kết quả đối chiếu không hợp lệ hoặc bị trùng: {kind}/{edge_id}")
        if not correct and (not isinstance(reason, str) or not reason.strip()):
            raise ValueError(f"Thiếu lý do cạnh sai: {kind}/{edge_id}")
        remaining.remove(key)
        correct_counts[kind] += int(correct)
    if remaining:
        raise ValueError(f"Thiếu kết quả đối chiếu cho {len(remaining)} cạnh mẫu")

    rows = []
    estimated_correct = Fraction(0)
    total = sum(population.values())
    for kind, count in sorted(population.items()):
        checked, correct = sampled_counts[kind], correct_counts[kind]
        rate = Fraction(correct, checked) if checked else None
        if rate is not None:
            estimated_correct += count * rate
        rows.append({"kind": kind, "N": count, "n": checked, "k": correct,
                     "rate": float(rate) if rate is not None else None})
    weighted = estimated_correct / total if total else None
    return {
        "snapshot": sample["snapshot"],
        "graph_edges_sha256": sample["graph_edges_sha256"],
        "sample_sha256": sample_hash,
        "verdicts_sha256": sha256(verdict_bytes).hexdigest(),
        "edge_count": total,
        "sample_count": len(sampled),
        "correct_count": sum(correct_counts.values()),
        "relationships": rows,
        "weighted_accuracy": float(weighted) if weighted is not None else None,
        "weighted_accuracy_fraction": str(weighted) if weighted is not None else None,
        "meets_accuracy_minimum": weighted is not None and weighted > Fraction(9, 10),
    }
