import json
import os
import unittest
from collections.abc import Sequence
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from neo4j import GraphDatabase

from giu_chuc.collection import Office, PersonnelActionSpec, Revision, collect
from giu_chuc.entities import Agency
from giu_chuc.graph import lookup, lookup_actions, rebuild

SOURCE_URL = "https://vi.wikipedia.org/w/index.php?oldid=204"


@unittest.skipUnless(os.getenv("NEO4J_TEST_URI"), "Set NEO4J_TEST_URI for Neo4j integration tests")
class PersonnelActionsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.driver = GraphDatabase.driver(os.environ["NEO4J_TEST_URI"])
        self.addCleanup(self.driver.close)

    def load_source(
        self,
        content: str,
        actions: Sequence[PersonnelActionSpec],
        *,
        offices: Sequence[Office] = (),
        rejected_passages: Sequence[str] = (),
        agencies: dict[str, Agency] | None = None,
        scope_reason: str | None = None,
        revision: Revision | None = None,
        passage: str = "2000",
    ) -> str:
        title = revision["title"] if revision else "Cán bộ mẫu"

        def mediawiki(url: str) -> dict[str, object]:
            return {"query": {"pages": [{
                "title": title, "pageid": revision["page_id"] if revision else 104,
                "pageprops": {"wikibase_item": revision["person_id"]} if revision else {},
                "revisions": [{
                    "revid": revision["revision_id"] if revision else 204,
                    "timestamp": revision["timestamp"] if revision else "2025-01-01T00:00:00Z",
                    "slots": {"main": {"contentmodel": "wikitext", "content": content}},
                }],
            }]}}

        collection = collect({
            "cutoff": "2026-11-25T00:00:00Z",
            "pages": [{
                "title": title,
                "offices": list(offices),
                "actions": list(actions),
            }],
        }, mediawiki)
        with TemporaryDirectory() as directory:
            collection_path = Path(directory) / "collection.json"
            collection_path.write_text(json.dumps(collection, ensure_ascii=False), encoding="utf-8")
            review_path = Path(directory) / "review.json"
            review = {
                "collection_sha256": sha256(collection_path.read_bytes()).hexdigest(),
                "decisions": {
                    term_id: {"status": "approved", "reason": "Đã đối chiếu", "passage": ["2000"]}
                    for term_id in collection["terms"]
                },
                "action_decisions": {
                    action_id: (
                        {"status": "needs_evidence", "reason": "Chưa đủ căn cứ"}
                        if action["excerpt"] in rejected_passages else
                        {
                            "status": "approved", "reason": "Đã đối chiếu", "passage": [passage],
                            **({"scope_reason": scope_reason} if scope_reason else {}),
                        }
                    )
                    for action_id, action in collection.get("actions", {}).items()
                },
                **({"agencies": agencies} if agencies is not None else {}),
            }
            review_path.write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
            snapshot = rebuild(self.driver, "neo4j", collection_path, review_path)
            self.assertEqual(rebuild(self.driver, "neo4j", collection_path, review_path), snapshot)
        return snapshot

    def test_election_and_confirmation_name_the_agency_that_performed_each_action(self) -> None:
        election = "Năm 2000, Hội đồng nhân dân tỉnh Mẫu bầu Cán bộ mẫu làm Chủ tịch Ủy ban nhân dân tỉnh Mẫu."
        confirmation = "Năm 2000, Thủ tướng Chính phủ phê chuẩn kết quả bầu Cán bộ mẫu làm Chủ tịch Ủy ban nhân dân tỉnh Mẫu."
        snapshot = self.load_source(f"{election}\n{confirmation}", [
            {"kind": "BAU", "agency_id": "mau:hdnd", "agency": "Hội đồng nhân dân tỉnh Mẫu",
             "role": "Chủ tịch Ủy ban nhân dân tỉnh Mẫu", "date": "2000", "excerpt": election},
            {"kind": "PHE_CHUAN", "agency_id": "mau:thu-tuong", "agency": "Thủ tướng Chính phủ",
             "role": "Chủ tịch Ủy ban nhân dân tỉnh Mẫu", "date": "2000", "excerpt": confirmation},
        ])
        common = {
            "person_id": "viwiki:104", "person": "Cán bộ mẫu", "role": "Chủ tịch Ủy ban nhân dân tỉnh Mẫu",
            "date": "2000", "url": SOURCE_URL, "passage_url": f"{SOURCE_URL}#mw-content-text:~:text=2000",
            "page_id": 104, "revision_id": 204,
        }
        elected = {
            **common, "kind": "BAU", "agency_id": "mau:hdnd", "agency": "Hội đồng nhân dân tỉnh Mẫu",
            "excerpt": election,
        }
        confirmed = {
            **common, "kind": "PHE_CHUAN", "agency_id": "mau:thu-tuong", "agency": "Thủ tướng Chính phủ",
            "excerpt": confirmation,
        }
        self.assertCountEqual(lookup_actions(self.driver, "neo4j", snapshot, person_id="viwiki:104"), [elected, confirmed])
        self.assertEqual(lookup_actions(self.driver, "neo4j", snapshot, agency_id="mau:hdnd", kind="BAU"), [elected])
        self.assertEqual(lookup_actions(self.driver, "neo4j", snapshot, agency_id="mau:hdnd", kind="PHE_CHUAN"), [])
        self.assertEqual(lookup_actions(self.driver, "neo4j", snapshot, agency_id="mau:thu-tuong"), [confirmed])

    def test_appointment_and_dismissal_return_only_reviewed_actions_with_source(self) -> None:
        appointment = "Tháng 1 năm 2000, Thủ tướng Chính phủ bổ nhiệm Cán bộ mẫu làm Thứ trưởng Bộ Mẫu."
        dismissal = "Tháng 8 năm 2000, Thủ tướng Chính phủ miễn nhiệm Cán bộ mẫu khỏi chức Thứ trưởng Bộ Mẫu."
        proposal = "Năm 2000, Bộ Mẫu đề nghị miễn nhiệm Cán bộ mẫu khỏi chức Thứ trưởng Bộ Mẫu."
        snapshot = self.load_source(f"{appointment}\n{dismissal}\n{proposal}", [
            {"kind": "BO_NHIEM", "agency_id": "mau:thu-tuong", "agency": "Thủ tướng Chính phủ",
             "role": "Thứ trưởng Bộ Mẫu", "date": "2000-01", "excerpt": appointment},
            {"kind": "MIEN_NHIEM", "agency_id": "mau:thu-tuong", "agency": "Thủ tướng Chính phủ",
             "role": "Thứ trưởng Bộ Mẫu", "date": "2000-08", "excerpt": dismissal},
            {"kind": "MIEN_NHIEM", "agency_id": "mau:bo", "agency": "Bộ Mẫu",
             "role": "Thứ trưởng Bộ Mẫu", "date": "2000", "excerpt": proposal},
        ], rejected_passages=[proposal])
        common = {
            "person_id": "viwiki:104", "person": "Cán bộ mẫu", "role": "Thứ trưởng Bộ Mẫu",
            "agency_id": "mau:thu-tuong", "agency": "Thủ tướng Chính phủ",
            "url": SOURCE_URL, "passage_url": f"{SOURCE_URL}#mw-content-text:~:text=2000",
            "page_id": 104, "revision_id": 204,
        }
        appointed = {**common, "kind": "BO_NHIEM", "date": "2000-01", "excerpt": appointment}
        dismissed = {**common, "kind": "MIEN_NHIEM", "date": "2000-08", "excerpt": dismissal}
        self.assertEqual(lookup_actions(self.driver, "neo4j", snapshot, person_id="viwiki:104"), [appointed, dismissed])
        self.assertEqual(lookup_actions(self.driver, "neo4j", snapshot, agency_id="mau:thu-tuong", kind="MIEN_NHIEM"), [dismissed])

    def test_office_term_end_alone_does_not_create_a_dismissal(self) -> None:
        snapshot = self.load_source(
            "{{Infobox officeholder 1\n| office = Thứ trưởng [[Bộ Mẫu]]\n| term_end = 2000\n}}",
            [], offices=[{"office": "Thứ trưởng [[Bộ Mẫu]]", "role": "Thứ trưởng", "agency_id": "mau:bo", "agency": "Bộ Mẫu"}],
        )
        self.assertEqual([row["end"] for row in lookup(self.driver, "neo4j", snapshot, "viwiki:104")], ["2000"])
        self.assertEqual(lookup_actions(self.driver, "neo4j", snapshot, person_id="viwiki:104", kind="MIEN_NHIEM"), [])
        self.assertEqual(lookup_actions(self.driver, "neo4j", snapshot, agency_id="mau:bo", kind="MIEN_NHIEM"), [])

    def test_term_end_cannot_be_approved_as_dismissal_evidence(self) -> None:
        term_end = "| term_end = 2000"
        with self.assertRaisesRegex(ValueError, "dismissal wording"):
            self.load_source(term_end, [{
                "kind": "MIEN_NHIEM", "agency_id": "mau:bo", "agency": "Bộ Mẫu",
                "role": "Thứ trưởng", "date": "2000", "excerpt": term_end,
            }])

    def test_unknown_action_date_requires_a_scope_reason_and_keeps_date_empty(self) -> None:
        excerpt = "Sau năm 2000, Bộ Mẫu bổ nhiệm Cán bộ mẫu làm Thứ trưởng."
        action: PersonnelActionSpec = {
            "kind": "BO_NHIEM", "agency_id": "mau:bo", "agency": "Bộ Mẫu",
            "role": "Thứ trưởng", "date": None, "excerpt": excerpt,
        }
        with self.assertRaisesRegex(ValueError, "1986"):
            self.load_source(excerpt, [action])
        snapshot = self.load_source(excerpt, [action], scope_reason="Nguồn ghi sau năm 2000")
        rows = lookup_actions(self.driver, "neo4j", snapshot, agency_id="mau:bo")
        self.assertEqual([(row["date"], row["excerpt"]) for row in rows], [(None, excerpt)])

    def test_approved_actions_resolve_a_reviewed_former_agency_name(self) -> None:
        rename = "Năm 2000, Cơ quan A đổi tên thành Cơ quan B."
        excerpt = "Đầu năm 2000, Cơ quan A bổ nhiệm Cán bộ mẫu làm Trưởng ban."
        snapshot = self.load_source(f"{rename}\n{excerpt}", [{
            "kind": "BO_NHIEM", "agency_id": "mau:a", "agency": "Cơ quan A",
            "role": "Trưởng ban", "date": "2000", "excerpt": excerpt,
        }], agencies={"mau:a": {
            "name": "Cơ quan B", "level": "provincial", "sector": "state",
            "aliases": {"Cơ quan A": {"revision_id": 204, "excerpt": rename}},
        }})
        rows = lookup_actions(self.driver, "neo4j", snapshot, agency_id="mau:a")
        self.assertEqual([(row["agency"], row["excerpt"]) for row in rows], [("Cơ quan B", excerpt)])

    def test_local_agency_cannot_publish_a_personnel_action(self) -> None:
        excerpt = "Năm 2000, Hội đồng nhân dân xã Mẫu bầu Cán bộ mẫu làm Chủ tịch Ủy ban nhân dân xã Mẫu."
        with self.assertRaisesRegex(ValueError, "central or provincial"):
            self.load_source(excerpt, [{
                "kind": "BAU", "agency_id": "mau:xa", "agency": "Hội đồng nhân dân xã Mẫu",
                "role": "Chủ tịch Ủy ban nhân dân xã Mẫu", "date": "2000", "excerpt": excerpt,
            }], agencies={"mau:xa": {
                "name": "Hội đồng nhân dân xã Mẫu", "level": "commune", "sector": "state",
            }})

    def test_lookup_cites_a_saved_wikipedia_election(self) -> None:
        example = Path(__file__).resolve().parents[1] / "examples" / "giu-chuc" / "collection.json"
        revision: Revision = next(
            source for source in json.loads(example.read_bytes())["revisions"] if source["revision_id"] == 75795307
        )
        excerpt = (
            "Tháng 12 năm 1986, tại [[Đại hội Đảng Cộng sản Việt Nam VI|Đại hội Đảng toàn quốc lần thứ VI]], "
            "Nguyễn Văn Linh được bầu vào Ban chấp hành Trung ương, được Trung ương bầu vào Bộ Chính trị"
        )
        snapshot = self.load_source(revision["content"], [{
            "kind": "BAU", "agency_id": "Q5060621", "agency": "Ban Chấp hành Trung ương Đảng Cộng sản Việt Nam",
            "role": "Ủy viên Bộ Chính trị", "date": "1986-12", "excerpt": excerpt,
        }], revision=revision, passage="được Trung ương bầu vào Bộ Chính trị")
        rows = lookup_actions(self.driver, "neo4j", snapshot, person_id="Q739795")
        self.assertEqual(
            [(row["agency_id"], row["kind"], row["role"], row["excerpt"], row["url"]) for row in rows],
            [("Q5060621", "BAU", "Ủy viên Bộ Chính trị", excerpt, "https://vi.wikipedia.org/w/index.php?oldid=75795307")],
        )
