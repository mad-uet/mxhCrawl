import json
import os
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from neo4j import Driver, GraphDatabase

from giu_chuc.collection import Collection, Plan, collect
from giu_chuc.graph import lookup, rebuild

CUTOFF = "2026-01-01T00:00:00Z"
QUERIES = Path(__file__).resolve().parents[1] / "giu_chuc"


def collect_sources(plan: Plan, pages: dict[str, tuple[int, str | None, str]]) -> Collection:
    def mediawiki(url: str) -> dict[str, object]:
        title = parse_qs(urlsplit(url).query)["titles"][0]
        page_id, wikidata, content = pages[title]
        return {"query": {"pages": [{
            "title": title,
            "pageid": page_id,
            "pageprops": {"wikibase_item": wikidata} if wikidata else {},
            "revisions": [{
                "revid": page_id + 100, "timestamp": CUTOFF,
                "slots": {"main": {"contentmodel": "wikitext", "content": content}},
            }],
        }]}}

    return collect(plan, mediawiki)


@contextmanager
def review_files(
    archive: Collection, **review_fields: object,
) -> Iterator[tuple[Path, Path]]:
    with TemporaryDirectory() as directory:
        collection = Path(directory) / "collection.json"
        review = Path(directory) / "review.json"
        collection.write_text(json.dumps(archive, ensure_ascii=False), encoding="utf-8")
        review.write_text(json.dumps({
            "collection_sha256": sha256(collection.read_bytes()).hexdigest(),
            "decisions": {
                term_id: {"status": "approved", "reason": "Đã đối chiếu", "passage": [term["excerpt"].splitlines()[0]]}
                for term_id, term in archive["terms"].items()
            },
            **review_fields,
        }, ensure_ascii=False), encoding="utf-8")
        yield collection, review


def cypher(driver: Driver, query: str, snapshot: str, **params: object) -> list[dict[str, object]]:
    result = driver.execute_query(
        (QUERIES / f"{query}.cypher").read_text(encoding="utf-8"),
        {"snapshot": snapshot, **params}, database_="neo4j",
    )
    return [record.data() for record in result.records]


@unittest.skipUnless(os.getenv("NEO4J_TEST_URI"), "Set NEO4J_TEST_URI for Neo4j integration tests")
class EntityTest(unittest.TestCase):
    def test_wikidata_groups_pages_and_preserves_distinct_people_with_the_same_name(self) -> None:
        primary = "Nguyễn Văn An (A)"
        secondary = "Nguyễn Văn An (B)"
        alternate = "Bút danh An"
        archive = collect_sources({
            "cutoff": CUTOFF,
            "pages": [
                {"title": primary, "person_name": "Nguyễn Văn An", "offices": [{
                    "office": "Giám đốc Sở A", "role": "Giám đốc", "agency_id": "Q201", "agency": "Sở A",
                }]},
                {"title": alternate, "offices": [{
                    "office": "Chủ tịch Ủy ban A", "role": "Chủ tịch", "agency_id": "Q202", "agency": "Ủy ban A",
                }]},
                {"title": secondary, "person_name": "Nguyễn Văn An", "offices": [{
                    "office": "Giám đốc Sở B", "role": "Giám đốc", "agency_id": "Q203", "agency": "Sở B",
                }]},
                {"title": "Bút danh khác", "offices": [], "local_offices": [{
                    "agency_id": "mau:xa-a", "agency": "Xã A", "role": "Chủ tịch",
                    "start": "1985", "end": None, "excerpt": "Năm 1985, giữ chức Chủ tịch Xã A.",
                }]},
            ],
        }, {
            primary: (1, "Q101", "| office = Giám đốc Sở A\n| term_start = 1990"),
            alternate: (2, "Q101", "| office = Chủ tịch Ủy ban A\n| term_start = 2000"),
            secondary: (3, None, "| office = Giám đốc Sở B\n| term_start = 2010"),
            "Bút danh khác": (4, None, "Bút danh khác là bút danh của Nguyễn Văn An, Giám đốc Sở A.\n"
                                      "Năm 1985, giữ chức Chủ tịch Xã A."),
        })
        agencies = {
            agency_id: {"name": name, "level": level, "sector": "state"}
            for agency_id, name, level in [
                ("Q201", "Sở A", "provincial"), ("Q202", "Ủy ban A", "provincial"),
                ("Q203", "Sở B", "provincial"), ("mau:xa-a", "Xã A", "commune"),
            ]
        }
        identities = {"4": {"id": "Q101", "reason": "Bài xác nhận bút danh và chức vụ", "evidence": {
            "revision_id": 104, "excerpt": "Bút danh khác là bút danh của Nguyễn Văn An, Giám đốc Sở A.",
        }}}
        with review_files(archive, agencies=agencies, person_ids=identities) as files, \
                GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild(driver, "neo4j", *files)
            self.assertEqual(cypher(driver, "people", snapshot, name="Nguyễn Văn An"), [
                {"person_id": "Q101", "person": "Nguyễn Văn An", "aliases": ["Bút danh An", "Bút danh khác"]},
                {"person_id": "viwiki:3", "person": "Nguyễn Văn An", "aliases": []},
            ])
            self.assertEqual(cypher(driver, "people", snapshot, name=alternate)[0]["person_id"], "Q101")
            self.assertEqual([(r["agency_id"], r["revision_id"]) for r in lookup(driver, "neo4j", snapshot, "Q101")], [
                ("Q201", 101), ("Q202", 102),
            ])
            self.assertEqual([(r["agency_id"], r["revision_id"]) for r in lookup(driver, "neo4j", snapshot, "viwiki:3")], [
                ("Q203", 103),
            ])

    def test_old_and_new_agency_names_find_the_same_terms_and_local_work_does_not_add_a_node(self) -> None:
        rename = "Năm 2000, Sở A đổi tên thành Sở B."
        local = "Tháng 6 năm 1982, giữ chức Chủ tịch Ủy ban nhân dân xã C."
        archive = collect_sources({"cutoff": CUTOFF, "pages": [{
            "title": "Cán bộ mẫu",
            "offices": [
                {"office": "Giám đốc Sở A", "role": "Giám đốc", "agency_id": "Q201", "agency": "Sở A"},
                {"office": "Giám đốc Sở B", "role": "Giám đốc", "agency_id": "Q201", "agency": "Sở B"},
            ],
            "local_offices": [{
                "role": "Chủ tịch", "agency_id": "mau:xa-c", "agency": "Ủy ban nhân dân xã C",
                "start": "1982-06", "end": None, "excerpt": local,
            }],
        }]}, {"Cán bộ mẫu": (1, "Q101", (
            "| office = Giám đốc Sở A\n| term_start = 1990\n| term_end = 2000\n"
            "| office2 = Giám đốc Sở B\n| term_start2 = 2000\n| term_end2 = 2004\n"
            f"{rename}\n{local}"
        ))})
        agencies = {
            "Q201": {"name": "Sở B", "level": "provincial", "sector": "state", "aliases": {
                "Sở A": {"revision_id": 101, "excerpt": rename},
            }},
            "mau:xa-c": {"name": "Ủy ban nhân dân xã C", "level": "commune", "sector": "state"},
        }
        with review_files(archive, agencies=agencies) as files, GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild(driver, "neo4j", *files)
            old = cypher(driver, "agency_terms", snapshot, name="Sở A")
            self.assertEqual(old, cypher(driver, "agency_terms", snapshot, name="Sở B"))
            self.assertEqual([(r["agency_id"], r["agency"], r["start"]) for r in old], [
                ("Q201", "Sở B", "1990"), ("Q201", "Sở B", "2000"),
            ])
            self.assertIn("Giám đốc Sở A", str(old[0]["excerpt"]))
            self.assertEqual(cypher(driver, "agency_count", snapshot), [{"agency_count": 1}])
            self.assertEqual(cypher(driver, "agency_terms", snapshot, name="Ủy ban nhân dân xã C"), [])
            history = cypher(driver, "local_history", snapshot, person_id="Q101")
            entries = [json.loads(str(row["entry"])) for row in history]
            self.assertEqual([(r["level"], r["start"], r["excerpt"], r["revision_id"]) for r in entries], [
                ("commune", "1982-06", local, 101),
            ])

    def test_agency_relationships_keep_the_predecessor_terms_and_cite_the_reviewed_direction(self) -> None:
        subordinate = "Từ năm 1991, Sở A trực thuộc Ủy ban A."
        succession = "Năm 2000, Sở A chấm dứt hoạt động khi sáp nhập vào Sở B."
        scope = "Năm 1991, cán bộ C giữ chức Chủ tịch Ủy ban A cấp tỉnh."
        archive = collect_sources({"cutoff": CUTOFF, "pages": [
            {"title": "Cán bộ mẫu", "offices": [
                {"office": "Giám đốc Sở A", "role": "Giám đốc", "agency_id": "Q201", "agency": "Sở A"},
                {"office": "Giám đốc Sở B", "role": "Giám đốc", "agency_id": "noi-bo:so-b", "agency": "Sở B"},
            ]},
            {"title": "Lịch sử Sở B", "offices": []},
        ]}, {
            "Cán bộ mẫu": (1, "Q101", (
                "| office = Giám đốc Sở A\n| term_start = 1990\n| term_end = 2000\n"
                "| office2 = Giám đốc Sở B\n| term_start2 = 2000"
            )),
            "Lịch sử Sở B": (2, None, f"{subordinate}\n{succession}\n{scope}"),
        })
        agencies: dict[str, dict[str, object]] = {
            agency_id: {"name": name, "level": "provincial", "sector": "state"}
            for agency_id, name in [("Q201", "Sở A"), ("noi-bo:so-b", "Sở B"), ("Q203", "Ủy ban A")]
        }
        agencies["Q203"]["scope_evidence"] = {"revision_id": 102, "excerpt": scope}
        relations: dict[str, dict[str, object]] = {
            "merge": {
                "status": "approved", "reason": "Sở A chấm dứt hoạt động",
                "scope_reason": "Nguồn ghi sáp nhập năm 2000",
                "kind": "KE_THUA_TO_CHUC", "source_id": "noi-bo:so-b", "target_id": "Q201",
                "evidence": {"revision_id": 102, "excerpt": succession}, "passage": [succession],
            },
            "parent": {
                "status": "approved", "reason": "Nguồn xác nhận cấp trên trực tiếp",
                "scope_reason": "Quan hệ có hiệu lực từ năm 1991",
                "kind": "TRUC_THUOC", "source_id": "Q201", "target_id": "Q203",
                "evidence": {"revision_id": 102, "excerpt": subordinate}, "passage": [subordinate],
            },
            "reverse": {"status": "rejected", "reason": "Sai chiều"},
        }
        with review_files(archive, agencies=agencies, agency_relations=relations) as files, \
                GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            snapshot = rebuild(driver, "neo4j", *files)
            rows = cypher(driver, "agency_relations", snapshot)
            self.assertEqual([(r["kind"], r["source_id"], r["target_id"], r["excerpt"]) for r in rows], [
                ("KE_THUA_TO_CHUC", "noi-bo:so-b", "Q201", succession),
                ("TRUC_THUOC", "Q201", "Q203", subordinate),
            ])
            for row in rows:
                self.assertEqual(row["url"], "https://vi.wikipedia.org/w/index.php?oldid=102")
                self.assertIn(":~:text=", str(row["passage_url"]))
            self.assertEqual([(r["agency_id"], r["start"]) for r in lookup(driver, "neo4j", snapshot, "Q101")], [
                ("Q201", "1990"), ("noi-bo:so-b", "2000"),
            ])
            self.assertEqual(cypher(driver, "agency_count", snapshot), [{"agency_count": 3}])
            self.assertEqual(rebuild(driver, "neo4j", *files), snapshot)
            self.assertEqual(cypher(driver, "agency_relations", snapshot), rows)
            replay_uri = os.environ.get("NEO4J_REPLAY_URI", os.environ["NEO4J_TEST_URI"])
            with GraphDatabase.driver(replay_uri) as replay:
                self.assertEqual(rebuild(replay, "neo4j", *files), snapshot)
                self.assertEqual(cypher(replay, "agency_relations", snapshot), rows)

        invalid_relations = {
            "unknown endpoint": ({**relations["parent"], "target_id": "Q999"}, "endpoints"),
            "uncertain scope": ({**relations["parent"], "scope_reason": ""}, "1986"),
            "missing excerpt": ({**relations["parent"], "evidence": {
                "revision_id": 102, "excerpt": "Đoạn trích không có trong nguồn",
            }}, "archived revision"),
        }
        with GraphDatabase.driver(os.environ["NEO4J_TEST_URI"]) as driver:
            for name, (candidate, message) in invalid_relations.items():
                with self.subTest(name=name), review_files(archive, agencies=agencies, agency_relations={
                    name: candidate,
                }) as files:
                    with self.assertRaisesRegex(ValueError, message):
                        rebuild(driver, "neo4j", *files)
