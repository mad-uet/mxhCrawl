import json
import os
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from neo4j import GraphDatabase

from giu_chuc.graph import lookup, rebuild

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "giu-chuc"


@unittest.skipUnless(os.getenv("NEO4J_TEST_URI"), "Set NEO4J_TEST_URI for Neo4j integration tests")
class RelationshipTest(unittest.TestCase):
    def test_successor_lookup_returns_predecessor_and_pinned_office_evidence(self) -> None:
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild(driver, "neo4j", EXAMPLE / "collection.json", EXAMPLE / "review.json")
            query = (ROOT / "giu_chuc" / "successions.cypher").read_text(encoding="utf-8")
            rows = driver.execute_query(query, snapshot=snapshot, person_id="Q739795", database_="neo4j").records
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual((row["successor"], row["predecessor"]), ("Nguyễn Văn Linh", "Trường Chinh"))
            self.assertEqual((row["role"], row["agency_id"]), ("Tổng Bí thư", "Q5060621"))
            self.assertIn("[[Ban Chấp hành Trung ương Đảng Cộng sản Việt Nam]]", row["excerpt"])
            self.assertIn("| predecessor = [[Trường Chinh]]", row["excerpt"])
            self.assertEqual(row["url"], "https://vi.wikipedia.org/w/index.php?oldid=75795307")
            self.assertEqual(
                driver.execute_query(query, snapshot=snapshot, person_id=row["predecessor_id"], database_="neo4j").records,
                [],
            )

    def test_review_cannot_reverse_the_archived_succession(self) -> None:
        review = json.loads((EXAMPLE / "review.json").read_text(encoding="utf-8"))
        succession = review["successions"][0]
        succession["successor_term"], succession["predecessor_term"] = (
            succession["predecessor_term"], succession["successor_term"],
        )
        with TemporaryDirectory() as directory, GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            review_path = Path(directory) / "review.json"
            review_path.write_text(json.dumps(review), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "chronology"):
                rebuild(driver, "neo4j", EXAMPLE / "collection.json", review_path)

    def test_1986_succession_can_name_a_predecessor_whose_term_ended_in_1985(self) -> None:
        archive_terms = {}
        revisions = []
        decisions = {}
        for term_id, person, page, start, end, status, excerpt in (
            ("previous", "An", 401, "1984", "1985", "historical", "An giữ chức Chủ tịch Cơ quan A từ 1984 đến 1985."),
            ("current", "Bình", 402, "1986", "1989", "approved",
             "Năm 1986, Bình kế nhiệm An làm Chủ tịch Cơ quan A. Bình giữ chức đến 1989."),
        ):
            revision_id = page + 600
            revisions.append({
                "title": person, "person_id": f"viwiki:{page}", "page_id": page, "revision_id": revision_id,
                "timestamp": "2025-01-01T00:00:00Z", "content": excerpt,
                "url": f"https://vi.wikipedia.org/w/index.php?oldid={revision_id}",
            })
            archive_terms[term_id] = {
                "person_id": f"viwiki:{page}", "person": person, "agency_id": "mau:a", "agency": "Cơ quan A",
                "role": "Chủ tịch", "start": start, "end": end, "excerpt": excerpt, "revision_id": revision_id,
            }
            decisions[term_id] = {"status": status, "reason": "Nguồn xác nhận chức vụ", "passage": [start, end]}
        with TemporaryDirectory() as directory, GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            collection_path = Path(directory) / "collection.json"
            collection_path.write_text(json.dumps({
                "plan": {"cutoff": "2026-01-01T00:00:00Z", "pages": []},
                "revisions": revisions, "terms": archive_terms,
            }), encoding="utf-8")
            review_path = Path(directory) / "review.json"
            review_path.write_text(json.dumps({
                "collection_sha256": sha256(collection_path.read_bytes()).hexdigest(), "decisions": decisions,
                "successions": [{
                    "successor_term": "current", "predecessor_term": "previous", "reason": "Nguồn ghi rõ việc kế nhiệm",
                    "evidence": {"revision_id": 1002, "excerpt": "Năm 1986, Bình kế nhiệm An làm Chủ tịch Cơ quan A."},
                }],
            }), encoding="utf-8")
            snapshot = rebuild(driver, "neo4j", collection_path, review_path)
            query = (ROOT / "giu_chuc" / "successions.cypher").read_text(encoding="utf-8")
            rows = driver.execute_query(query, snapshot=snapshot, person_id="viwiki:402", database_="neo4j").records
            self.assertEqual([row["predecessor"] for row in rows], ["An"])
            self.assertEqual(lookup(driver, "neo4j", snapshot, "viwiki:401"), [])

    def leadership_lookup(
        self, second_term: str, second_start: str, second_end: str | None, *,
        level: str = "provincial", second_board: str = "Ban A", context_excerpt: str | None = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        first_excerpt = "An tham gia Ban A khóa I từ năm 2000 đến năm 2004."
        second_period = f"từ năm {second_start} đến năm {second_end}" if second_end else f"từ năm {second_start}"
        second_excerpt = f"Bình tham gia {second_board} {second_term} {second_period}."
        revisions = [
            {
                "title": person, "person_id": person_id, "page_id": page_id, "revision_id": revision_id,
                "timestamp": "2025-01-01T00:00:00Z", "content": excerpt,
                "url": f"https://vi.wikipedia.org/w/index.php?oldid={revision_id}",
            }
            for person, person_id, page_id, revision_id, excerpt in (
                ("An", "viwiki:301", 301, 901, first_excerpt),
                ("Bình", "viwiki:302", 302, 902, second_excerpt),
            )
        ]
        collection = {
            "extractor": "infobox-officeholder-v1", "plan": {"cutoff": "2026-01-01T00:00:00Z", "pages": []},
            "revisions": revisions, "terms": {},
        }
        memberships = [
            {
                "person_id": revision["person_id"], "person": revision["title"],
                "agency_id": "mau:co-quan", "board": board, "leadership_term": term,
                "start": start, "end": end, "reason": "Đoạn trích xác nhận tư cách tham gia và các mốc đã ghi.",
                "evidence": {"revision_id": revision["revision_id"], "excerpt": revision["content"]},
            }
            for revision, board, term, start, end in (
                (revisions[0], "Ban A", "khóa I", "2000", "2004"),
                (revisions[1], second_board, second_term, second_start, second_end),
            )
        ]
        if context_excerpt is not None:
            revisions[0]["content"] = f"{first_excerpt}\n\nBan A được bầu vào năm 2000."
            memberships[0]["context_excerpt"] = context_excerpt
        with TemporaryDirectory() as directory, GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            collection_path = Path(directory) / "collection.json"
            collection_path.write_text(json.dumps(collection), encoding="utf-8")
            review_path = Path(directory) / "review.json"
            review_path.write_text(json.dumps({
                "collection_sha256": sha256(collection_path.read_bytes()).hexdigest(),
                "decisions": {}, "leadership_memberships": memberships,
                "agencies": {"mau:co-quan": {"name": "Cơ quan mẫu", "level": level, "sector": "state"}},
            }), encoding="utf-8")
            snapshot = rebuild(driver, "neo4j", collection_path, review_path)
            query = (ROOT / "giu_chuc" / "leadership_peers.cypher").read_text(encoding="utf-8")

            def lookup(person_id: str) -> list[dict[str, Any]]:
                result = driver.execute_query(query, snapshot=snapshot, person_id=person_id, database_="neo4j")
                return [record.data() for record in result.records]

            before = lookup("viwiki:301"), lookup("viwiki:302")
            self.assertEqual(rebuild(driver, "neo4j", collection_path, review_path), snapshot)
            self.assertEqual((lookup("viwiki:301"), lookup("viwiki:302")), before)
            return before

    def test_both_leadership_members_see_each_other_and_the_same_archived_evidence(self) -> None:
        first, second = self.leadership_lookup("khóa I", "2001", "2005")
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertEqual((first[0]["peer"], second[0]["peer"]), ("Bình", "An"))
        self.assertEqual((first[0]["agency"], first[0]["board"], first[0]["leadership_term"]),
                         ("Cơ quan mẫu", "Ban A", "khóa I"))
        evidence = [
            {
                "person_id": "viwiki:301", "start": "2000", "end": "2004", "page_id": 301,
                "revision_id": 901, "url": "https://vi.wikipedia.org/w/index.php?oldid=901",
                "excerpt": "An tham gia Ban A khóa I từ năm 2000 đến năm 2004.",
            },
            {
                "person_id": "viwiki:302", "start": "2001", "end": "2005", "page_id": 302,
                "revision_id": 902, "url": "https://vi.wikipedia.org/w/index.php?oldid=902",
                "excerpt": "Bình tham gia Ban A khóa I từ năm 2001 đến năm 2005.",
            },
        ]
        self.assertEqual(first[0]["evidence"], evidence)
        self.assertEqual(second[0]["evidence"], evidence)

    def test_roster_context_is_checked_and_returned_with_the_member_row(self) -> None:
        excerpt = "Ban A được bầu vào năm 2000."
        first, second = self.leadership_lookup("khóa I", "2001", "2005", context_excerpt=excerpt)
        for rows in (first, second):
            self.assertEqual(rows[0]["evidence"][0]["context_excerpt"], excerpt)
            self.assertNotIn("context_excerpt", rows[0]["evidence"][1])
        with self.assertRaises(ValueError):
            self.leadership_lookup("khóa I", "2001", "2005", context_excerpt="Không có trong phiên bản")

    def test_different_boards_in_the_same_agency_return_no_peers(self) -> None:
        self.assertEqual(self.leadership_lookup("khóa I", "2001", "2005", second_board="Ban B"), ([], []))

    def test_leadership_membership_requires_an_in_scope_agency(self) -> None:
        with self.assertRaisesRegex(ValueError, "in-scope agency"):
            self.leadership_lookup("khóa I", "2001", "2005", level="district")

    def test_same_body_in_different_leadership_terms_returns_no_peers(self) -> None:
        self.assertEqual(self.leadership_lookup("khóa II", "2001", "2005"), ([], []))

    def test_same_leadership_term_without_proven_overlap_returns_no_peers(self) -> None:
        for start, end in (("2004", None), ("2004", "2005"), ("2006", "2007")):
            with self.subTest(start=start, end=end):
                self.assertEqual(self.leadership_lookup("khóa I", start, end), ([], []))

    def test_a_known_join_date_inside_the_other_membership_proves_overlap(self) -> None:
        first, second = self.leadership_lookup("khóa I", "2003", None)
        self.assertEqual([row["peer"] for row in first], ["Bình"])
        self.assertEqual([row["peer"] for row in second], ["An"])
        self.assertIsNone(first[0]["evidence"][1]["end"])
