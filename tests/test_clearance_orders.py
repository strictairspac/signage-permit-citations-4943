"""Acceptance tests for the market protection district spare-order scenario.

Covers the three narrative beats:

* mm/cm/m notation normalization routes 30 cm and 300 mm to the same 30 cm
  clause, never to the 3 m clause, and 31 cm / 3 cm stay exact;
* the two same-day approved 30 cm sources resolve by newer signed edition
  (测绘卷第五版 / site photo) by default, with an explicit 工务卷第四版 side
  view choice supported and the attachment linkage recorded;
* four counters x 12 concurrent orders over 1000 materials meet the p95 <=
  80 ms opening budget;
* an errata that keeps volume/clause/printed edition but replaces the signed
  body invalidates pre-errata orders on recheck, with the corrected text
  withheld, while untouched sources remain traceable.
"""

import http.client
import json
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Thread

from app.access import Actor
from app.domain.engine import evaluate
from app.domain import orders as order_domain
from app.domain.dimensions import (
    chinese_number,
    dimension_from_query,
    extract_lengths,
    parse_length,
    record_dimensions,
)
from app.domain.scenario import (
    SCENARIO_POLICY,
    SCENARIO_RECORDS,
    build_catalog,
    clearance_query,
    errata_record,
    CLR_30CM_CH_V5,
    CLR_30CM_GW_V4,
    CLR_31CM,
)
from app.errors import BusinessError
from app.http_api import create_server
from app.orders import count as order_count
from app.scenario_run import p95_seconds, seed_catalog
from app.service import CatalogService
from tests.support import CatalogCase, PUBLISHER, VIEWER

REPO_ROOT = Path(__file__).resolve().parents[1]
CTX = {"actor": "counter-test", "role": "viewer", "generation": 1, "revision": 1}

VIEW_TOKEN = "clearance-viewer-token-local-0001"
EDIT_TOKEN = "clearance-editor-token-local-00002"
PUBLISH_TOKEN = "clearance-publisher-token-local-003"


class DimensionNormalizationTests(unittest.TestCase):
    def test_unit_conversion_to_millimetres(self):
        self.assertEqual(parse_length("30 cm"), 300)
        self.assertEqual(parse_length("300 mm"), 300)
        self.assertEqual(parse_length("30厘米"), 300)
        self.assertEqual(parse_length("三十厘米"), 300)
        self.assertEqual(parse_length("31 cm"), 310)
        self.assertEqual(parse_length("三十一厘米"), 310)
        self.assertEqual(parse_length("3 cm"), 30)
        self.assertEqual(parse_length("三厘米"), 30)
        self.assertEqual(parse_length("3 m"), 3000)
        self.assertEqual(parse_length("三米"), 3000)
        # The exact confusion in the prompt: 300 mm is 30 cm, not 3 m.
        self.assertNotEqual(parse_length("300 mm"), parse_length("3 m"))

    def test_chinese_numerals(self):
        self.assertEqual(chinese_number("三"), 3)
        self.assertEqual(chinese_number("十"), 10)
        self.assertEqual(chinese_number("三十"), 30)
        self.assertEqual(chinese_number("三十一"), 31)
        self.assertEqual(chinese_number("三百"), 300)
        self.assertEqual(chinese_number("两千"), 2000)

    def test_extract_lengths_from_mixed_notation(self):
        self.assertEqual(extract_lengths("clearance 300 mm"), [300])
        self.assertEqual(extract_lengths("净空三十厘米"), [300])
        self.assertEqual(extract_lengths("31cm"), [310])
        self.assertEqual(extract_lengths("3m"), [3000])
        self.assertEqual(extract_lengths("no dimension here"), [])

    def test_structured_and_text_dimension_query(self):
        self.assertEqual(dimension_from_query(clearance_query("clearance 300 mm")), 300)
        self.assertEqual(dimension_from_query({"clearance": {"value": 30, "unit": "cm"},
                                               "zone": "market", "overlay": "heritage",
                                               "kind": "wayfinding", "as_of": 20261211}), 300)
        self.assertEqual(dimension_from_query({"clearance": 300, "clearance_unit": "mm"}), 300)
        self.assertIsNone(dimension_from_query({"text": "projection clearance"}))

    def test_record_topics_declare_exact_dimensions(self):
        by_id = {row["id"]: record_dimensions(row) for row in SCENARIO_RECORDS}
        self.assertEqual(by_id["CLR-30CM-GW-V4"], {300})
        self.assertEqual(by_id["CLR-30CM-CH-V5"], {300})
        self.assertEqual(by_id["CLR-31CM"], {310})
        self.assertEqual(by_id["CLR-3CM"], {30})
        self.assertEqual(by_id["CLR-3M"], {3000})


class ClearanceRoutingTests(unittest.TestCase):
    def evaluate_text(self, text, records=SCENARIO_RECORDS, **extra):
        return evaluate(clearance_query(text, **extra), records, SCENARIO_POLICY, CTX)

    def test_30cm_and_300mm_and_chinese_all_reach_newer_v5(self):
        for text in ("clearance 30 cm", "clearance 300 mm", "clearance 300mm",
                     "净空 三十厘米", "三十厘米"):
            with self.subTest(text=text):
                result = self.evaluate_text(text)
                self.assertEqual(result["status"], "cited")
                self.assertEqual(result["items"][0]["id"], "CLR-30CM-CH-V5")
                self.assertEqual(result["items"][0]["revision"], 5)
                self.assertEqual(result["dimension_mm"], 300)
                self.assertIn(CLR_30CM_CH_V5["body"], result["answer"])

    def test_both_same_day_30cm_sources_are_returned_newer_first(self):
        result = self.evaluate_text("clearance 300 mm")
        ids = [item["id"] for item in result["items"]]
        self.assertEqual(ids[:2], ["CLR-30CM-CH-V5", "CLR-30CM-GW-V4"])
        self.assertEqual([item["revision"] for item in result["items"][:2]], [5, 4])

    def test_300mm_never_matches_the_three_metre_clause(self):
        result = self.evaluate_text("clearance 300 mm")
        self.assertNotIn("CLR-3M", [item["id"] for item in result["items"]])
        three_metre = self.evaluate_text("clearance 3 m")
        self.assertEqual(three_metre["items"][0]["id"], "CLR-3M")

    def test_measured_31cm_reaches_the_31cm_clause(self):
        for text in ("clearance 31 cm", "实测净空 三十一厘米"):
            with self.subTest(text=text):
                result = self.evaluate_text(text)
                self.assertEqual(result["items"][0]["id"], "CLR-31CM")
                self.assertEqual(result["items"][0]["quotation"], CLR_31CM["body"])

    def test_3cm_reaches_the_three_centimetre_clause(self):
        result = self.evaluate_text("clearance 3 cm")
        self.assertEqual(result["items"][0]["id"], "CLR-3CM")

    def test_dimension_query_without_match_has_no_support(self):
        result = self.evaluate_text("clearance 99 cm")
        self.assertEqual(result["status"], "no_approved_support")
        self.assertEqual(result["items"], [])


class OrderDomainTests(unittest.TestCase):
    def issue(self, text="clearance 300 mm", choice=None, records=SCENARIO_RECORDS):
        payload = {"query": clearance_query(text)}
        if choice is not None:
            payload["source"] = choice
        return order_domain.issue_order(payload, records, SCENARIO_POLICY, CTX)

    def test_default_order_cites_newer_edition_and_site_photo(self):
        order = self.issue()
        self.assertEqual(order["order_type"], "wayfinding_spare_parts_order")
        self.assertEqual(order["source"]["id"], "CLR-30CM-CH-V5")
        self.assertEqual(order["source"]["packet"], "测绘卷 CH-05")
        self.assertEqual(order["source"]["clause"], "5.1")
        self.assertEqual(order["source"]["printed_revision"], 5)
        self.assertEqual(order["quotation"], CLR_30CM_CH_V5["body"])
        self.assertEqual(order["quotation_digest"], order_domain.text_digest(CLR_30CM_CH_V5["body"]))
        self.assertEqual(order["attachment"]["kind"], "site_photo")
        self.assertIn("现场照", order["required_material"])
        # One order carries exactly one cited passage.
        self.assertEqual(order["citation"], order["quotation"])
        self.assertEqual(len([k for k in order if k == "quotation"]), 1)

    def test_explicit_side_view_source_links_side_attachment(self):
        order = self.issue("clearance 30 cm", {"id": "CLR-30CM-GW-V4"})
        self.assertEqual(order["source"]["id"], "CLR-30CM-GW-V4")
        self.assertEqual(order["source"]["revision"], 4)
        self.assertEqual(order["attachment"]["kind"], "side_elevation")
        self.assertIn("侧视图", order["required_material"])
        self.assertEqual(order["quotation"], CLR_30CM_GW_V4["body"])

    def test_explicit_coordinate_choice_also_works(self):
        order = self.issue(choice={"packet": "工务卷 GW-03", "clause": "4.2", "revision": 4})
        self.assertEqual(order["source"]["id"], "CLR-30CM-GW-V4")

    def test_choice_outside_dimension_matches_is_rejected(self):
        with self.assertRaises(ValueError):
            self.issue(choice={"id": "CLR-3M"})
        with self.assertRaises(ValueError):
            self.issue(choice={"id": "CLR-DOES-NOT-EXIST"})

    def test_order_requires_measured_dimension(self):
        with self.assertRaises(ValueError):
            order_domain.issue_order({"query": {"text": "projection clearance",
                                                "zone": "market", "overlay": "heritage",
                                                "kind": "wayfinding", "as_of": 20261211}},
                                     SCENARIO_RECORDS, SCENARIO_POLICY, CTX)

    def test_errata_same_coordinates_invalidates_frozen_order(self):
        old_order = self.issue()
        corrected_catalog = [errata_record() if row["id"] == "CLR-30CM-CH-V5" else row
                             for row in SCENARIO_RECORDS]
        verdict = order_domain.recheck_order(old_order, corrected_catalog, SCENARIO_POLICY, CTX)
        self.assertEqual(verdict["status"], "citation_invalidated")
        self.assertFalse(verdict["valid"])
        self.assertEqual(verdict["reason"], "signed_text_errata")
        self.assertIn("原引文已失效", verdict["message"])
        # The corrected words must not be offered as proof of the old order.
        self.assertNotIn("quotation", verdict)
        self.assertNotIn("citation", verdict)
        self.assertNotIn(errata_record()["body"], json.dumps(verdict, ensure_ascii=False))
        # Coordinates are still reported (errata kept them).
        self.assertEqual(verdict["source"]["revision"], 5)
        self.assertEqual(verdict["source"]["clause"], "5.1")

    def test_unchanged_materials_orders_still_traceable_during_errata(self):
        side_order = self.issue("clearance 30 cm", {"id": "CLR-30CM-GW-V4"})
        order_31 = self.issue("clearance 31 cm")
        corrected_catalog = [errata_record() if row["id"] == "CLR-30CM-CH-V5" else row
                             for row in SCENARIO_RECORDS]
        side_verdict = order_domain.recheck_order(side_order, corrected_catalog,
                                                   SCENARIO_POLICY, CTX)
        self.assertEqual(side_verdict["status"], "cited")
        self.assertTrue(side_verdict["valid"])
        self.assertEqual(side_verdict["quotation"], CLR_30CM_GW_V4["body"])
        t31_verdict = order_domain.recheck_order(order_31, corrected_catalog,
                                                 SCENARIO_POLICY, CTX)
        self.assertEqual(t31_verdict["status"], "cited")
        self.assertEqual(t31_verdict["quotation"], CLR_31CM["body"])

    def test_post_errata_order_freezes_corrected_words(self):
        corrected_catalog = [errata_record() if row["id"] == "CLR-30CM-CH-V5" else row
                             for row in SCENARIO_RECORDS]
        order_after = self.issue(records=corrected_catalog)
        self.assertEqual(order_after["quotation"], errata_record()["body"])
        verdict = order_domain.recheck_order(order_after, corrected_catalog,
                                             SCENARIO_POLICY, CTX)
        self.assertEqual(verdict["status"], "cited")
        self.assertEqual(verdict["quotation"], errata_record()["body"])

    def test_anchor_followup_detects_same_revision_errata(self):
        result = evaluate(clearance_query("clearance 300 mm"), SCENARIO_RECORDS,
                          SCENARIO_POLICY, CTX)
        anchor = result["anchor"]
        self.assertIn("text_digest", anchor)
        corrected_catalog = [errata_record() if row["id"] == "CLR-30CM-CH-V5" else row
                             for row in SCENARIO_RECORDS]
        follow = evaluate({**clearance_query("clearance 300 mm"), "text": "more detail",
                           "previous": anchor}, corrected_catalog, SCENARIO_POLICY, CTX)
        self.assertEqual(follow["status"], "citation_invalidated")
        self.assertEqual(follow["items"], [])
        self.assertIn("原引文已失效", follow["notice"])
        self.assertNotIn(errata_record()["body"], json.dumps(follow, ensure_ascii=False))


class SpareOrderServiceTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.generation = seed_catalog(self.catalog, SCENARIO_RECORDS, prefix="narrative")
        self.consultant = Actor("market-consultant", "viewer")

    def test_service_creates_persists_and_lists_order(self):
        order = self.catalog.create_order(
            self.consultant, {"query": clearance_query("clearance 300 mm"),
                              "counter": "counter-1"})
        self.assertTrue(order["order_id"].startswith("SPO-"))
        self.assertEqual(order["source"]["id"], "CLR-30CM-CH-V5")
        fetched = self.catalog.get_order(self.consultant, order["order_id"])
        self.assertEqual(fetched["order_id"], order["order_id"])
        listed = self.catalog.list_orders(self.consultant)["orders"]
        self.assertEqual([item["order_id"] for item in listed], [order["order_id"]])
        with self.catalog.store.transaction() as db:
            self.assertEqual(order_count(db), 1)

    def test_service_rejects_query_without_dimension(self):
        with self.assertRaises(BusinessError):
            self.catalog.create_order(self.consultant, {"query": {
                "text": "projection clearance", "zone": "market", "overlay": "heritage",
                "kind": "wayfinding", "as_of": 20261211}})

    def test_errata_lifecycle_through_service(self):
        old_order = self.catalog.create_order(
            self.consultant, {"query": clearance_query("clearance 300 mm")})
        side_order = self.catalog.create_order(
            self.consultant, {"query": clearance_query("clearance 30 cm"),
                              "source": {"id": "CLR-30CM-GW-V4"}})
        self.edit("ingest", {"events": [
            {"id": "CLR-30CM-CH-V5", "sequence": 2, "record": errata_record()}]},
            "errata-ingest", PUBLISHER)
        published = self.edit("publish", {"revision": 1,
                                           "expected_generation": self.generation},
                              "errata-publish", PUBLISHER)
        self.assertGreater(published["generation"], self.generation)
        after = self.catalog.create_order(
            self.consultant, {"query": clearance_query("clearance 300 mm")})
        self.assertEqual(after["quotation"], errata_record()["body"])
        old_verdict = self.catalog.recheck_order(self.consultant, old_order["order_id"])
        self.assertEqual(old_verdict["status"], "citation_invalidated")
        self.assertIn("原引文已失效", old_verdict["message"])
        self.assertNotIn("quotation", old_verdict)
        side_verdict = self.catalog.recheck_order(self.consultant, side_order["order_id"])
        self.assertEqual(side_verdict["status"], "cited")
        self.assertEqual(side_verdict["quotation"], CLR_30CM_GW_V4["body"])

    def test_viewer_token_role_can_open_order(self):
        order = self.catalog.create_order(VIEWER, {"query": clearance_query("300mm")})
        self.assertEqual(order["source"]["id"], "CLR-30CM-CH-V5")


class SpareOrderHttpTests(CatalogCase):
    def setUp(self):
        super().setUp()
        tokens = {VIEW_TOKEN: VIEWER, EDIT_TOKEN: Actor("http-editor", "editor"),
                  PUBLISH_TOKEN: PUBLISHER}
        self.server = create_server(("127.0.0.1", 0), self.catalog, tokens)
        self.thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02},
                             daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.generation = seed_catalog(self.catalog, SCENARIO_RECORDS, prefix="http-narrative")

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, verb, path, token=None, body=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            client.request(verb, path, json.dumps(body) if body is not None else None, headers)
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def test_http_order_create_recheck_and_auth(self):
        status, body = self.request("POST", "/v1/orders", None,
                                    {"query": clearance_query("clearance 300 mm")})
        self.assertEqual(status, 401)
        status, order = self.request("POST", "/v1/orders", VIEW_TOKEN,
                                      {"query": clearance_query("clearance 300 mm"),
                                       "counter": "counter-1"})
        self.assertEqual(status, 200, order)
        self.assertEqual(order["source"]["id"], "CLR-30CM-CH-V5")
        self.assertEqual(order["attachment"]["kind"], "site_photo")
        order_id = order["order_id"]
        status, fetched = self.request("GET", f"/v1/orders/{order_id}", VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(fetched["order_id"], order_id)
        status, verdict = self.request("GET", f"/v1/orders/{order_id}/recheck", VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(verdict["status"], "cited")
        # Bodyless POST recheck is accepted as an action endpoint too.
        status, verdict_post = self.request("POST", f"/v1/orders/{order_id}/recheck", VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(verdict_post["status"], "cited")
        status, listing = self.request("GET", "/v1/orders", VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(len(listing["orders"]), 1)
        # The spare-orders alias reaches the same surface.
        status, alias_order = self.request("POST", "/v1/spare-orders", EDIT_TOKEN,
                                           {"query": clearance_query("30 cm"),
                                            "source": {"id": "CLR-30CM-GW-V4"}})
        self.assertEqual(status, 200, alias_order)
        self.assertEqual(alias_order["attachment"]["kind"], "side_elevation")

    def test_http_errata_recheck_prompt(self):
        _, order = self.request("POST", "/v1/orders", VIEW_TOKEN,
                                {"query": clearance_query("clearance 300 mm")})
        self.edit("ingest", {"events": [
            {"id": "CLR-30CM-CH-V5", "sequence": 2, "record": errata_record()}]},
            "http-errata-ingest", PUBLISHER)
        self.edit("publish", {"revision": 1, "expected_generation": 1},
                  "http-errata-publish", PUBLISHER)
        status, verdict = self.request("POST",
                                       f"/v1/orders/{order['order_id']}/recheck", VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(verdict["status"], "citation_invalidated")
        self.assertIn("原引文已失效", verdict["message"])
        self.assertNotIn(errata_record()["body"], json.dumps(verdict, ensure_ascii=False))


class CounterWavePerformanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="counter-wave-")
        self.addCleanup(self.temporary.cleanup)
        self.database = Path(self.temporary.name) / "wave.sqlite3"
        self.catalog = CatalogService(self.database)
        seed_catalog(self.catalog, build_catalog(1000), prefix="perf-1000")

    def test_four_counters_twelve_orders_p95_under_80ms(self):
        counters, per_counter = 4, 12
        gate = Barrier(counters)
        latencies = []
        orders = []

        def open_for(counter_index):
            actor = Actor(f"counter-{counter_index + 1}", "viewer")
            gate.wait(timeout=10)
            mine = []
            for _ in range(per_counter):
                started = time.perf_counter()
                order = self.catalog.create_order(
                    actor, {"query": clearance_query("clearance 300 mm"),
                            "counter": f"counter-{counter_index + 1}"})
                mine.append((time.perf_counter() - started, order))
            return mine

        with ThreadPoolExecutor(max_workers=counters) as pool:
            for worker_result in pool.map(open_for, range(counters)):
                for latency, order in worker_result:
                    latencies.append(latency)
                    orders.append(order)
        self.assertEqual(len(orders), counters * per_counter)
        self.assertTrue(all(order["source"]["id"] == "CLR-30CM-CH-V5" for order in orders))
        with self.catalog.store.transaction() as db:
            self.assertEqual(order_count(db), counters * per_counter)
        p95 = p95_seconds(latencies)
        # The narrative budget is an upper bound of 80 ms for the aggregate
        # four-counter timing distribution.
        self.assertLessEqual(
            p95, 0.080,
            msg=f"p95={p95 * 1000:.2f}ms latencies={sorted(round(x * 1000, 2) for x in latencies)}")


class ScenarioCliTests(unittest.TestCase):
    def test_scenario_command_reports_all_checks_passing(self):
        result = subprocess.run([sys.executable, "-m", "app", "scenario"], cwd=REPO_ROOT,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["passed"], json.dumps(report["checks"], ensure_ascii=False))
        self.assertLessEqual(report["performance"]["p95_nearest_rank_ms"], 80)
        self.assertEqual(report["performance"]["orders"], 48)


if __name__ == "__main__":
    unittest.main()
