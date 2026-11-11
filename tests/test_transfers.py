import json
import os
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from neo4j import Driver, GraphDatabase

from giu_chuc.collection import Collection, Revision, revision_url
from giu_chuc.graph import lookup, rebuild

QUERY_DIR = Path(__file__).resolve().parents[1] / "giu_chuc"
TRANSFER_1 = "Tháng 5 năm 1992, cán bộ A được điều động từ Cơ quan X sang Cơ quan Y."
TRANSFER_1_OTHER = "Cơ quan Y tiếp nhận cán bộ A từ Cơ quan X vào tháng 5 năm 1992."


def archive_revision(revision_id: int, page_id: int, title: str, content: str) -> Revision:
    return {
        "title": title, "person_id": f"viwiki:{page_id}", "page_id": page_id,
        "revision_id": revision_id, "timestamp": "2025-05-01T00:00:00Z",
        "url": revision_url(revision_id), "content": content,
    }


def archive_with_sources() -> Collection:
    return {
        "extractor": "infobox-officeholder-v1",
        "plan": {"cutoff": "2026-01-01T00:00:00Z", "pages": []},
        "revisions": [
            archive_revision(651, 65, "Cán bộ A", TRANSFER_1),
            archive_revision(652, 66, "Cơ quan Y", TRANSFER_1_OTHER),
        ],
        "terms": {},
    }


def rebuild_fixture(
    driver: Driver, collection: Collection, transfers: dict[str, Any],
    decisions: dict[str, Any] | None = None,
) -> str:
    with TemporaryDirectory() as directory:
        archive = Path(directory) / "collection.json"
        archive.write_text(json.dumps(collection), encoding="utf-8")
        review = Path(directory) / "review.json"
        review.write_text(json.dumps({
            "collection_sha256": sha256(archive.read_bytes()).hexdigest(),
            "decisions": decisions or {}, "transfers": transfers,
        }), encoding="utf-8")
        return rebuild(driver, "neo4j", archive, review)


def approved_transfer(date: str | None, *evidence: tuple[int, str]) -> dict[str, Any]:
    return {
        "status": "approved", "reason": "Đã đối chiếu lần chuyển và phạm vi thời gian",
        "person_id": "viwiki:65", "person": "Cán bộ A",
        "from_agency_id": "mau:x", "from_agency": "Cơ quan X",
        "to_agency_id": "mau:y", "to_agency": "Cơ quan Y", "date": date,
        "evidence": [{"revision_id": revision_id, "excerpt": excerpt} for revision_id, excerpt in evidence],
    }


def query_transfers(
    driver: Driver, snapshot: str, *, person_id: str | None = None,
    from_agency_id: str | None = None, to_agency_id: str | None = None,
) -> list[dict[str, Any]]:
    records, _, _ = driver.execute_query(
        (QUERY_DIR / "transfers.cypher").read_text(encoding="utf-8"), database_="neo4j", snapshot=snapshot,
        person_id=person_id, from_agency_id=from_agency_id, to_agency_id=to_agency_id,
    )
    return [record.data() for record in records]


def query_yearly_counts(
    driver: Driver, snapshot: str, *, from_agency_id: str | None = None, to_agency_id: str | None = None,
) -> list[dict[str, Any]]:
    records, _, _ = driver.execute_query(
        (QUERY_DIR / "transfer_yearly_counts.cypher").read_text(encoding="utf-8"),
        database_="neo4j", snapshot=snapshot, from_agency_id=from_agency_id, to_agency_id=to_agency_id,
    )
    return [record.data() for record in records]


def archive_with_directed_transfers() -> tuple[Collection, dict[str, Any]]:
    archive = archive_with_sources()
    second = "Năm 1995, cán bộ A lại được điều động từ Cơ quan X sang Cơ quan Y."
    reverse = "Ngày 3 tháng 9 năm 1992, cán bộ A được điều động từ Cơ quan Y sang Cơ quan X."
    other_person = "Năm 1992, cán bộ B được điều động từ Cơ quan Y sang Cơ quan X."
    archive["revisions"][0]["content"] += f"\n{second}\n{reverse}"
    archive["revisions"].append(archive_revision(654, 67, "Cán bộ B", other_person))
    reverse_pair = {
        "from_agency_id": "mau:y", "from_agency": "Cơ quan Y",
        "to_agency_id": "mau:x", "to_agency": "Cơ quan X",
    }
    return archive, {
        "a-1992": approved_transfer("1992-05", (651, TRANSFER_1), (652, TRANSFER_1_OTHER)),
        "a-1995": approved_transfer("1995", (651, second)),
        "a-quay-lai": {**approved_transfer("1992-09-03", (651, reverse)), **reverse_pair},
        "b-1992": {
            **approved_transfer("1992", (654, other_person)), **reverse_pair,
            "person_id": "viwiki:67", "person": "Cán bộ B",
        },
    }


@unittest.skipUnless(os.getenv("NEO4J_TEST_URI"), "Set NEO4J_TEST_URI for Neo4j integration tests")
class TransferTest(unittest.TestCase):
    def test_counts_transfers_and_distinct_people_by_directed_pair(self) -> None:
        archive, transfers = archive_with_directed_transfers()
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild_fixture(driver, archive, transfers)
            records, _, _ = driver.execute_query(
                (QUERY_DIR / "transfer_pair_counts.cypher").read_text(encoding="utf-8"),
                database_="neo4j", snapshot=snapshot,
            )
        self.assertEqual([record.data() for record in records], [
            {"from_agency_id": "mau:x", "from_agency": "Cơ quan X",
             "to_agency_id": "mau:y", "to_agency": "Cơ quan Y", "transfer_count": 2, "person_count": 1},
            {"from_agency_id": "mau:y", "from_agency": "Cơ quan Y",
             "to_agency_id": "mau:x", "to_agency": "Cơ quan X", "transfer_count": 2, "person_count": 2},
        ])

    def test_yearly_counts_use_confirmed_year_and_count_people_across_pairs(self) -> None:
        archive, transfers = archive_with_directed_transfers()
        unknown = "Sau năm 1999, cán bộ A lại được điều động từ Cơ quan X sang Cơ quan Y."
        archive["revisions"][0]["content"] += f"\n{unknown}"
        transfers["a-chua-ro-nam"] = {
            **approved_transfer(None, (651, unknown)),
            "scope_reason": "Đoạn trích xác nhận lượt xảy ra sau năm 1999.", "time_note": "Sau năm 1999",
        }
        transfers["chua-duyet"] = {"status": "needs_evidence", "reason": "Chưa xác nhận lượt chuyển"}
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild_fixture(driver, archive, transfers)
            rows = query_yearly_counts(driver, snapshot)
        self.assertEqual(rows, [{
            "transfer_count": 5, "person_count": 2, "known_year_count": 4, "unknown_year_count": 1,
            "year_coverage": 0.8,
            "by_year": [{"year": 1992, "transfer_count": 3}, {"year": 1995, "transfer_count": 1}],
        }])

    def test_yearly_counts_follow_the_selected_direction(self) -> None:
        archive, transfers = archive_with_directed_transfers()
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild_fixture(driver, archive, transfers)
            forward = query_yearly_counts(driver, snapshot, from_agency_id="mau:x", to_agency_id="mau:y")
            reverse = query_yearly_counts(driver, snapshot, from_agency_id="mau:y", to_agency_id="mau:x")
        self.assertEqual(forward, [{
            "transfer_count": 2, "person_count": 1, "known_year_count": 2, "unknown_year_count": 0,
            "year_coverage": 1.0,
            "by_year": [{"year": 1992, "transfer_count": 1}, {"year": 1995, "transfer_count": 1}],
        }])
        self.assertEqual(reverse, [{
            "transfer_count": 2, "person_count": 2, "known_year_count": 2, "unknown_year_count": 0,
            "year_coverage": 1.0, "by_year": [{"year": 1992, "transfer_count": 2}],
        }])

    def test_nonempty_selection_with_no_known_years_has_zero_coverage(self) -> None:
        archive = archive_with_sources()
        unknown = "Sau năm 1999, cán bộ A được điều động từ Cơ quan X sang Cơ quan Y."
        archive["revisions"][0]["content"] += f"\n{unknown}"
        transfers = {"a-chua-ro-nam": {
            **approved_transfer(None, (651, unknown)),
            "scope_reason": "Đoạn trích xác nhận lượt xảy ra sau năm 1999.",
        }}
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild_fixture(driver, archive, transfers)
            rows = query_yearly_counts(driver, snapshot)
        self.assertEqual(rows, [{
            "transfer_count": 1, "person_count": 1, "known_year_count": 0, "unknown_year_count": 1,
            "year_coverage": 0.0, "by_year": [],
        }])

    def test_empty_selection_has_no_applicable_year_coverage(self) -> None:
        archive = archive_with_sources()
        transfers = {"a-1992": approved_transfer("1992-05", (651, TRANSFER_1))}
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild_fixture(driver, archive, transfers)
            empty_snapshot = rebuild_fixture(driver, archive, {})
            reverse = query_yearly_counts(driver, snapshot, from_agency_id="mau:y", to_agency_id="mau:x")
            empty = query_yearly_counts(driver, empty_snapshot)
        expected: list[dict[str, Any]] = [{
            "transfer_count": 0, "person_count": 0, "known_year_count": 0, "unknown_year_count": 0,
            "year_coverage": None, "by_year": [],
        }]
        self.assertEqual(reverse, expected)
        self.assertEqual(empty, expected)

    def test_two_sources_for_one_transfer_by_person_and_directed_pair(self) -> None:
        archive = archive_with_sources()
        transfers = {"a-1992": approved_transfer("1992-05", (651, TRANSFER_1), (652, TRANSFER_1_OTHER))}
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild_fixture(driver, archive, transfers)
            expected = [{
                "transfer_id": "a-1992", "person_id": "viwiki:65", "person": "Cán bộ A",
                "from_agency_id": "mau:x", "from_agency": "Cơ quan X",
                "to_agency_id": "mau:y", "to_agency": "Cơ quan Y", "date": "1992-05", "time_note": None,
                "evidence": [
                    {"page_id": 65, "revision_id": 651, "excerpt": TRANSFER_1,
                     "url": "https://vi.wikipedia.org/w/index.php?oldid=651"},
                    {"page_id": 66, "revision_id": 652, "excerpt": TRANSFER_1_OTHER,
                     "url": "https://vi.wikipedia.org/w/index.php?oldid=652"},
                ],
            }]
            self.assertEqual(query_transfers(driver, snapshot, person_id="viwiki:65"), expected)
            self.assertEqual(query_transfers(driver, snapshot, from_agency_id="mau:x", to_agency_id="mau:y"), expected)
            self.assertEqual(query_transfers(driver, snapshot, from_agency_id="mau:y", to_agency_id="mau:x"), [])

    def test_distinct_transfer_with_unknown_year_requires_scope_and_survives_replay(self) -> None:
        archive = archive_with_sources()
        second_excerpt = "Sau năm 1999, cán bộ A lại được điều động từ Cơ quan X sang Cơ quan Y."
        archive["revisions"][0]["content"] += "\n" + second_excerpt
        second = approved_transfer(None, (651, second_excerpt))
        transfers = {
            "a-1992": approved_transfer("1992-05", (651, TRANSFER_1)),
            "a-lan-hai": second,
        }
        uri = os.environ["NEO4J_TEST_URI"]
        with GraphDatabase.driver(uri) as driver:
            with self.assertRaisesRegex(ValueError, "1986"):
                rebuild_fixture(driver, archive, transfers)
            second["scope_reason"] = "Đoạn trích xác nhận lần thứ hai xảy ra sau năm 1999."
            second["time_note"] = "Sau năm 1999"
            snapshot = rebuild_fixture(driver, archive, transfers)
            actual = query_transfers(driver, snapshot, from_agency_id="mau:x", to_agency_id="mau:y")
            self.assertEqual([(row["transfer_id"], row["date"]) for row in actual], [
                ("a-1992", "1992-05"), ("a-lan-hai", None),
            ])
            self.assertEqual(actual[1]["time_note"], "Sau năm 1999")
            self.assertEqual(actual[1]["evidence"][0]["excerpt"], second_excerpt)
            with GraphDatabase.driver(os.environ.get("NEO4J_REPLAY_URI", uri)) as replay:
                self.assertEqual(rebuild_fixture(replay, archive, transfers), snapshot)
                self.assertEqual(rebuild_fixture(replay, archive, transfers), snapshot)
                self.assertEqual(query_transfers(replay, snapshot, person_id="viwiki:65"), actual)

    def test_consecutive_offices_without_transfer_evidence_remain_office_terms(self) -> None:
        archive = archive_with_sources()
        first = "| office = Chủ tịch Cơ quan X\n| term_start = 1990\n| term_end = 1992"
        second = "| office2 = Chủ tịch Cơ quan Y\n| term_start2 = 1992"
        archive["revisions"] = [archive_revision(653, 65, "Cán bộ A", f"{first}\n{second}")]
        archive["terms"] = {
            "x": {"person_id": "viwiki:65", "person": "Cán bộ A", "role": "Chủ tịch",
                  "agency_id": "mau:x", "agency": "Cơ quan X", "start": "1990", "end": "1992",
                  "revision_id": 653, "excerpt": first},
            "y": {"person_id": "viwiki:65", "person": "Cán bộ A", "role": "Chủ tịch",
                  "agency_id": "mau:y", "agency": "Cơ quan Y", "start": "1992", "end": None,
                  "revision_id": 653, "excerpt": second},
        }
        decisions = {
            term_id: {"status": "approved", "reason": "Có chức vụ trong infobox", "passage": ["Chủ tịch"]}
            for term_id in archive["terms"]
        }
        transfers = {"a-chua-ro": {"status": "needs_evidence", "reason": "Chỉ có hai chức vụ liên tiếp"}}
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild_fixture(driver, archive, transfers, decisions)
            self.assertEqual([row["agency_id"] for row in lookup(driver, "neo4j", snapshot, "viwiki:65")],
                             ["mau:x", "mau:y"])
            self.assertEqual(query_transfers(driver, snapshot, person_id="viwiki:65"), [])

            alias_excerpt = TRANSFER_1.replace("cán bộ A", "A Tên Cũ")
            archive["revisions"][0]["content"] += "\n" + alias_excerpt
            transfer = approved_transfer("1992-05", (653, alias_excerpt))
            transfer["person"] = "A Tên Cũ"
            snapshot = rebuild_fixture(driver, archive, {"a-1992": transfer}, decisions)
            rows = query_transfers(driver, snapshot, person_id="viwiki:65")
            self.assertEqual([(row["person_id"], row["person"]) for row in rows], [("viwiki:65", "Cán bộ A")])

    def test_approved_transfer_rejects_unarchived_or_out_of_scope_evidence(self) -> None:
        archive = archive_with_sources()
        invalid = [
            ("archived source", approved_transfer("1992-05", (651, TRANSFER_1_OTHER))),
            ("archived evidence", approved_transfer("1992-05")),
            ("1986", approved_transfer("1985", (651, TRANSFER_1))),
        ]
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            for message, transfer in invalid:
                with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                    rebuild_fixture(driver, archive, {"invalid": transfer})
