import json
import os
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from neo4j import GraphDatabase

from giu_chuc.collection import Plan, collect
from giu_chuc.graph import Decision, lookup, rebuild

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "giu-chuc"


@unittest.skipUnless(os.getenv("NEO4J_TEST_URI"), "Set NEO4J_TEST_URI for Neo4j integration tests")
class GraphTest(unittest.TestCase):
    def test_only_approved_terms_with_evidence_in_or_after_1986_are_published(self) -> None:
        plan: Plan = {"cutoff": "2026-01-01T00:00:00Z", "pages": [{
            "title": "Cán bộ mẫu",
            "offices": [
                {"office": "Chủ tịch [[Cơ quan A]]", "role": "Chủ tịch", "agency_id": "mau:a", "agency": "Cơ quan A"},
                {"office": "Chủ tịch [[Cơ quan B]]", "role": "Chủ tịch", "agency_id": "mau:b", "agency": "Cơ quan B"},
            ],
        }]}
        enough = "| office = Chủ tịch [[Cơ quan A]]\n| term_start = 1984\n| term_end = 1988"
        incomplete = "| office2 = Chủ tịch [[Cơ quan B]]\n| term_start2 = 1984"

        def mediawiki(url: str) -> dict[str, object]:
            return {"query": {"pages": [{
                "title": "Cán bộ mẫu", "pageid": 123,
                "revisions": [{
                    "revid": 456, "timestamp": "2025-05-01T00:00:00Z",
                    "slots": {"main": {
                        "contentmodel": "wikitext",
                        "content": f"{{{{Infobox officeholder 1\n{enough}\n{incomplete}\n}}}}",
                    }},
                }],
            }]}}

        archive = collect(plan, mediawiki)
        with TemporaryDirectory() as directory, GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            collection_path = Path(directory) / "collection.json"
            collection_path.write_text(json.dumps(archive), encoding="utf-8")
            review_path = Path(directory) / "review.json"
            decisions: dict[str, Decision] = {
                term_id: {"status": "approved", "reason": "Có bằng chứng trong infobox", "passage": ["1984", "1988"]}
                for term_id in archive["terms"]
            }
            review = {"collection_sha256": sha256(collection_path.read_bytes()).hexdigest(), "decisions": decisions}
            review_path.write_text(json.dumps(review), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "1986"):
                rebuild(driver, "neo4j", collection_path, review_path)
            for term_id, term in archive["terms"].items():
                if term["agency_id"] == "mau:b":
                    decisions[term_id] = {"status": "needs_evidence", "reason": "Chỉ biết năm bắt đầu 1984"}
            review_path.write_text(json.dumps(review), encoding="utf-8")
            snapshot = rebuild(driver, "neo4j", collection_path, review_path)
            self.assertEqual(lookup(driver, "neo4j", snapshot, "viwiki:123"), [{
                "person_id": "viwiki:123", "person": "Cán bộ mẫu", "agency_id": "mau:a", "agency": "Cơ quan A",
                "role": "Chủ tịch", "start": "1984", "end": "1988", "excerpt": enough,
                "url": "https://vi.wikipedia.org/w/index.php?oldid=456",
                "passage_url": "https://vi.wikipedia.org/w/index.php?oldid=456#mw-content-text:~:text=1984,1988",
                "page_id": 123, "revision_id": 456,
            }])

    def test_counts_include_each_incident_entity_once_and_all_ten_relationship_types(self) -> None:
        query = (EXAMPLE.parents[1] / "giu_chuc" / "graph_counts.cypher").read_text(encoding="utf-8")
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild(driver, "neo4j", EXAMPLE / "collection.json", EXAMPLE / "review.json")
            summary = driver.execute_query(query, snapshot=snapshot, database_="neo4j").records[0].data()
        self.assertEqual(summary, {
            "snapshot": snapshot,
            "person_count": 2,
            "agency_count": 1,
            "unclassified_agency_count": 0,
            "node_count": 3,
            "edge_count": 3,
            "relationships": [
                {"kind": "GIU_CHUC_TAI", "count": 2},
                {"kind": "KE_NHIEM", "count": 1},
                {"kind": "CUNG_BAN_LANH_DAO_NHIEM_KY", "count": 0},
                {"kind": "CHUYEN_CONG_TAC", "count": 0},
                {"kind": "TRUC_THUOC", "count": 0},
                {"kind": "KE_THUA_TO_CHUC", "count": 0},
                {"kind": "BO_NHIEM", "count": 0},
                {"kind": "BAU", "count": 0},
                {"kind": "PHE_CHUAN", "count": 0},
                {"kind": "MIEN_NHIEM", "count": 0},
            ],
            "meets_node_minimum": False,
            "meets_edge_minimum": False,
            "has_all_relationship_types": False,
        })

    def test_replaying_saved_wikipedia_and_review_returns_identical_cypher_rows(self) -> None:
        uri = os.environ["NEO4J_TEST_URI"]
        replay_uri = os.environ.get("NEO4J_REPLAY_URI", uri)
        collection = EXAMPLE / "collection.json"
        review = EXAMPLE / "review.json"
        expected = [{
            "person_id": "Q739795", "person": "Nguyễn Văn Linh",
            "agency_id": "Q5060621", "agency": "Ban Chấp hành Trung ương Đảng Cộng sản Việt Nam",
            "role": "Tổng Bí thư", "start": "1986-12-18", "end": "1991-06-27",
            "excerpt": ("| office = [[Tập tin:Communist_Party_of_Vietnam_flag_logo.svg|22px]]<br/>"
                        "[[Tổng Bí thư Đảng Cộng sản Việt Nam|Tổng Bí thư]] "
                        "[[Ban Chấp hành Trung ương Đảng Cộng sản Việt Nam]]\n"
                        "| term_start = 18 tháng 12 năm 1986\n| term_end = 27 tháng 6 năm 1991"),
            "url": "https://vi.wikipedia.org/w/index.php?oldid=75795307",
            "passage_url": ("https://vi.wikipedia.org/w/index.php?oldid=75795307#mw-content-text:~:text="
                            "18%20th%C3%A1ng%2012%20n%C4%83m%201986,27%20th%C3%A1ng%206%20n%C4%83m%201991"),
            "page_id": 6298, "revision_id": 75795307,
        }]
        with GraphDatabase.driver(uri) as driver, GraphDatabase.driver(replay_uri) as replay:
            snapshot = rebuild(driver, "neo4j", collection, review)
            before = lookup(driver, "neo4j", snapshot, "Q739795")
            self.assertEqual(before, expected)
            counts = (EXAMPLE.parents[1] / "giu_chuc" / "graph_counts.cypher").read_text(encoding="utf-8")
            inventory = (EXAMPLE.parents[1] / "giu_chuc" / "graph_edges.cypher").read_text(encoding="utf-8")
            original_counts = driver.execute_query(counts, snapshot=snapshot, database_="neo4j").records
            original_edges = driver.execute_query(inventory, snapshot=snapshot, database_="neo4j").records
            self.assertCountEqual(
                [(row["kind"], row["source_id"], row["target_id"], row["details"]["revision_id"])
                 for row in original_edges],
                [("GIU_CHUC_TAI", "Q739795", "Q5060621", 75795307),
                 ("GIU_CHUC_TAI", "Q545539", "Q5060621", 75670243),
                 ("KE_NHIEM", "Q739795", "Q545539", 75795307)],
            )
            self.assertEqual(len({row["edge_id"] for row in original_edges}), 3)

            for _ in range(2):
                self.assertEqual(rebuild(replay, "neo4j", collection, review), snapshot)
                self.assertEqual(lookup(replay, "neo4j", snapshot, "Q739795"), before)
                replay_counts = replay.execute_query(counts, snapshot=snapshot, database_="neo4j").records
                replay_edges = replay.execute_query(inventory, snapshot=snapshot, database_="neo4j").records
                self.assertEqual([row.data() for row in replay_counts], [row.data() for row in original_counts])
                self.assertEqual([row.data() for row in replay_edges], [row.data() for row in original_edges])
            self.assertEqual([row["role"] for row in lookup(replay, "neo4j", snapshot, "Q545539")], ["Tổng Bí thư"])
