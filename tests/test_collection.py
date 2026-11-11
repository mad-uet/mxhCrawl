import unittest
from urllib.parse import parse_qs, urlsplit

from giu_chuc.collection import Plan, collect


class CollectionTest(unittest.TestCase):
    def test_pins_revision_and_keeps_the_original_wikitext(self) -> None:
        cutoff = "2026-11-25T00:00:00Z"
        source = "{{Infobox officeholder 1\n| name = Cán bộ mẫu\n}}\n"
        plan: Plan = {
            "cutoff": cutoff,
            "pages": [{"title": "Cán bộ mẫu", "offices": []}],
        }

        def mediawiki(url: str) -> dict[str, object]:
            request = urlsplit(url)
            self.assertEqual(request.netloc, "vi.wikipedia.org")
            params = parse_qs(request.query)
            self.assertEqual(params["rvstart"], [cutoff])
            self.assertEqual(params["rvdir"], ["older"])
            self.assertEqual(params["rvlimit"], ["1"])
            self.assertEqual(params["rvslots"], ["main"])
            return {"query": {"pages": [{
                "title": "Cán bộ mẫu",
                "pageid": 10,
                "pageprops": {"wikibase_item": "Q10"},
                "revisions": [{
                    "revid": 123,
                    "timestamp": cutoff,
                    "slots": {"main": {"contentmodel": "wikitext", "content": source}},
                }],
            }]}}

        revisions = collect(plan, mediawiki)["revisions"]
        self.assertEqual(revisions, [{
            "title": "Cán bộ mẫu",
            "person_id": "Q10",
            "page_id": 10,
            "revision_id": 123,
            "timestamp": cutoff,
            "url": "https://vi.wikipedia.org/w/index.php?oldid=123",
            "content": source,
        }])

    def test_batch_reuses_eligible_latest_revisions_and_pins_newer_pages(self) -> None:
        cutoff = "2026-11-25T00:00:00Z"
        plan: Plan = {"cutoff": cutoff, "pages": [
            {"title": "Cán bộ A", "page_id": 10, "offices": []},
            {"title": "Cán bộ B", "page_id": 20, "offices": []},
        ]}

        def mediawiki(url: str) -> dict[str, object]:
            query = parse_qs(urlsplit(url).query)
            if query["pageids"] == ["10|20"]:
                self.assertNotIn("rvstart", query)
                return {"query": {"pages": [
                    {"title": "Cán bộ B", "pageid": 20, "revisions": [{
                        "revid": 201, "timestamp": "2026-11-26T00:00:00Z",
                    }]},
                    {"title": "Cán bộ A", "pageid": 10, "revisions": [{
                        "revid": 100, "timestamp": cutoff,
                        "slots": {"main": {"contentmodel": "wikitext", "content": "Tiểu sử A"}},
                    }]},
                ]}}
            self.assertEqual(query["pageids"], ["20"])
            self.assertEqual(query["rvstart"], [cutoff])
            return {"query": {"pages": [{"title": "Cán bộ B", "pageid": 20, "revisions": [{
                "revid": 200, "timestamp": "2026-11-24T00:00:00Z",
                "slots": {"main": {"contentmodel": "wikitext", "content": "Tiểu sử B"}},
            }]}]}}

        revisions = collect(plan, mediawiki, batch_size=20)["revisions"]
        self.assertEqual([(row["revision_id"], row["content"]) for row in revisions], [
            (100, "Tiểu sử A"), (200, "Tiểu sử B"),
        ])

    def test_extracts_year_and_month_without_inventing_a_day(self) -> None:
        cutoff = "2026-11-25T00:00:00Z"
        excerpt = (
            "| office2 = Chủ tịch [[Cơ quan mẫu]]\n"
            "| term_start2 = 1984\n"
            "| predecessor2 = Người tiền nhiệm\n"
            "| term_end2 = tháng 6 năm 1988"
        )
        plan: Plan = {
            "cutoff": cutoff,
            "pages": [{"title": "Cán bộ mẫu", "offices": [{
                "office": "Chủ tịch [[Cơ quan mẫu]]",
                "role": "Chủ tịch",
                "agency_id": "mau:co-quan",
                "agency": "Cơ quan mẫu",
            }]}],
        }

        def mediawiki(url: str) -> dict[str, object]:
            return {"query": {"pages": [{
                "title": "Cán bộ mẫu",
                "pageid": 10,
                "revisions": [{
                    "revid": 123,
                    "timestamp": cutoff,
                    "slots": {"main": {
                        "contentmodel": "wikitext",
                        "content": f"{{{{Infobox officeholder 1\n{excerpt}\n}}}}",
                    }},
                }],
            }]}}

        self.assertEqual(list(collect(plan, mediawiki)["terms"].values()), [{
            "person_id": "viwiki:10",
            "person": "Cán bộ mẫu",
            "agency_id": "mau:co-quan",
            "agency": "Cơ quan mẫu",
            "role": "Chủ tịch",
            "start": "1984",
            "end": "1988-06",
            "revision_id": 123,
            "excerpt": excerpt,
        }])
