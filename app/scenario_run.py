"""End-to-end narrative verification for the clearance spare-order scenario.

Runs the full story against a temporary SQLite database through the same
CatalogService API used by the CLI and HTTP surface:

1. unit-notation routing (30 cm / 300 mm / 31 cm / 3 cm / 3 m);
2. the two same-day 30 cm sources and the newer-edition default plus the
   explicit side-view choice and its attachment linkage;
3. the 4-counter x 12-order opening wave with the p95 <= 80 ms budget over a
   1000-material catalog;
4. an errata that keeps coordinates/printed edition but replaces the signed
   body, invalidating the old order while untouched sources stay traceable.
"""

import math
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from app.access import Actor
from app.domain.scenario import (
    SCENARIO_POLICY,
    build_catalog,
    clearance_query,
    errata_record,
    CLR_30CM_CH_V5,
    CLR_30CM_GW_V4,
    CLR_31CM,
    ERRATA_CH_V5_BODY,
)
from app.service import CatalogService

GW_V4_BODY = CLR_30CM_GW_V4["body"]
CLR_31_BODY = CLR_31CM["body"]
CH_V5_BODY = CLR_30CM_CH_V5["body"]

PUBLISHER = Actor("scenario-publisher", "publisher")


def p95_seconds(latencies):
    """95th percentile with the nearest-rank rule used by the scenario budget."""
    if not latencies:
        return 0.0
    ordered = sorted(latencies)
    rank = math.ceil(0.95 * len(ordered))
    return ordered[min(rank, len(ordered)) - 1]


def p95_linear_seconds(latencies):
    """Numpy-style linear-interpolation percentile (cross-check)."""
    if not latencies:
        return 0.0
    ordered = sorted(latencies)
    if len(ordered) == 1:
        return ordered[0]
    position = 0.95 * (len(ordered) - 1)
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    fraction = position - low
    return ordered[low] * (1 - fraction) + ordered[high] * fraction


def seed_catalog(service, records, policy=None, prefix="scenario"):
    """Ingest + stage + publish ``records`` as generation 1."""
    policy = policy or SCENARIO_POLICY
    events = [{"id": record["id"], "sequence": 1, "record": record} for record in records]
    service.edit(PUBLISHER, "ingest", {"events": events}, f"{prefix}-ingest")
    staged = service.edit(PUBLISHER, "stage", {"policy": policy}, f"{prefix}-stage")
    published = service.edit(PUBLISHER, "publish",
                              {"revision": staged["revision"], "expected_generation": 0},
                              f"{prefix}-publish")
    return published["generation"]


def open_wave(service, total_materials=1000, counters=4, per_counter=12):
    """Open the concurrency wave and return latencies plus orders."""
    records = build_catalog(total_materials)
    seed_catalog(service, records, prefix=f"wave-{total_materials}")
    gate = Barrier(counters)
    latencies = []
    orders = []

    def open_for(counter_index):
        actor = Actor(f"counter-{counter_index + 1}", "viewer")
        mine = []
        gate.wait(timeout=10)
        for _ in range(per_counter):
            query = clearance_query("clearance 300 mm")
            started = time.perf_counter()
            order = service.create_order(actor, {"query": query,
                                                 "counter": f"counter-{counter_index + 1}"})
            mine.append((time.perf_counter() - started, order))
        return mine

    with ThreadPoolExecutor(max_workers=counters) as pool:
        for worker_latencies in pool.map(open_for, range(counters)):
            for latency, order in worker_latencies:
                latencies.append(latency)
                orders.append(order)
    return latencies, orders


def run_scenario():
    checks = {}
    report = {"checks": checks}

    with tempfile.TemporaryDirectory(prefix="scenario-orders-") as workdir:
        database = Path(workdir) / "scenario.sqlite3"
        service = CatalogService(database)
        seed_catalog(service, build_catalog(5), prefix="narrative")
        consultant = Actor("market-consultant", "viewer")

        # --- Beat 1: notation-normalized routing -----------------------
        def top_id(text):
            result = service.search(consultant, clearance_query(text))
            return result["items"][0]["id"] if result.get("items") else None, result

        cases = {
            "30 cm": ("clearance 30 cm", "CLR-30CM-CH-V5"),
            "300 mm": ("clearance 300 mm", "CLR-30CM-CH-V5"),
            "300mm no space": ("clearance 300mm", "CLR-30CM-CH-V5"),
            "Chinese 三十厘米": ("净空 三十厘米", "CLR-30CM-CH-V5"),
            "31 cm": ("clearance 31 cm", "CLR-31CM"),
            "Chinese 三十一厘米": ("实测净空 三十一厘米", "CLR-31CM"),
            "3 cm": ("clearance 3 cm", "CLR-3CM"),
            "Chinese 三厘米": ("三厘米 净空", "CLR-3CM"),
            "3 m": ("clearance 3 m", "CLR-3M"),
            "Chinese 三米": ("净空 三米", "CLR-3M"),
        }
        routing = {}
        routing_ok = True
        for label, (text, expected) in cases.items():
            actual, result = top_id(text)
            routing[label] = {"query": text, "expected": expected, "actual": actual,
                              "pass": actual == expected,
                              "candidates": [item["id"] for item in result.get("items", [])]}
            routing_ok = routing_ok and actual == expected
        checks["unit_normalization_routing"] = routing_ok
        report["routing"] = routing

        # 300 mm must never surface the 3 m clause among its candidates.
        _, q300 = top_id("clearance 300 mm")
        checks["three_metre_not_matched_by_300mm"] = "CLR-3M" not in [
            item["id"] for item in q300["items"]]
        checks["both_30cm_sources_returned"] = {
            "CLR-30CM-CH-V5", "CLR-30CM-GW-V4"} <= {item["id"] for item in q300["items"]}
        checks["newer_edition_ranks_first"] = q300["items"][0]["id"] == "CLR-30CM-CH-V5" and \
            q300["items"][0]["revision"] == 5

        # --- Beat 2: orders and attachment linkage ----------------------
        order_new = service.create_order(consultant, {
            "query": clearance_query("clearance 300 mm"), "counter": "counter-1"})
        old_order_id = order_new["order_id"]
        checks["default_order_cites_newer_v5"] = (
            order_new["source"]["id"] == "CLR-30CM-CH-V5"
            and order_new["source"]["revision"] == 5
            and order_new["source"]["packet"] == "测绘卷 CH-05"
            and order_new["source"]["clause"] == "5.1"
            and order_new["attachment"]["kind"] == "site_photo"
            and order_new["quotation"] == CH_V5_BODY
            and order_new["quotation_digest"] == order_new["citation_digest"])

        order_side = service.create_order(consultant, {
            "query": clearance_query("clearance 30 cm"),
            "source": {"id": "CLR-30CM-GW-V4"}, "counter": "counter-2"})
        checks["explicit_side_view_order"] = (
            order_side["source"]["id"] == "CLR-30CM-GW-V4"
            and order_side["source"]["revision"] == 4
            and order_side["attachment"]["kind"] == "side_elevation"
            and "侧视图" in order_side["required_material"]
            and order_side["quotation"] == GW_V4_BODY)

        order_31 = service.create_order(consultant, {
            "query": clearance_query("clearance 31 cm"), "counter": "counter-1"})
        checks["measured_31cm_order_cites_31cm_clause"] = (
            order_31["source"]["id"] == "CLR-31CM"
            and "三十一厘米" in order_31["quotation"])
        # Anchor-based follow-up before the errata (existing query interface).
        pre_errata = service.search(consultant, clearance_query("clearance 300 mm"))
        pre_anchor = pre_errata["anchor"]

        # --- Beat 3: errata ------------------------------------------------
        service.edit(PUBLISHER, "ingest", {"events": [
            {"id": "CLR-30CM-CH-V5", "sequence": 2, "record": errata_record()}]},
            "errata-ingest")
        errata_publish = service.edit(PUBLISHER, "publish",
                                       {"revision": 1, "expected_generation": 1},
                                       "errata-publish")
        checks["errata_published_generation_2"] = errata_publish["generation"] == 2

        order_after = service.create_order(consultant, {
            "query": clearance_query("clearance 300 mm"), "counter": "counter-3"})
        checks["new_order_cites_corrected_words"] = (
            order_after["quotation"] == ERRATA_CH_V5_BODY
            and order_after["quotation_digest"] != order_new["quotation_digest"]
            and order_after["source"]["packet"] == "测绘卷 CH-05"
            and order_after["source"]["clause"] == "5.1"
            and order_after["source"]["revision"] == 5)

        verdict_old = service.recheck_order(consultant, old_order_id)
        verdict_side = service.recheck_order(consultant, order_side["order_id"])
        verdict_31 = service.recheck_order(consultant, order_31["order_id"])
        verdict_after = service.recheck_order(consultant, order_after["order_id"])

        checks["old_order_invalidated_by_errata"] = (
            verdict_old["status"] == "citation_invalidated"
            and verdict_old["valid"] is False
            and verdict_old["reason"] == "signed_text_errata"
            and "原引文已失效" in verdict_old["message"]
            and ERRATA_CH_V5_BODY not in str(verdict_old))
        checks["corrected_text_never_proves_old_order"] = (
            "quotation" not in verdict_old and "citation" not in verdict_old)
        checks["unchanged_side_order_still_traceable"] = (
            verdict_side["status"] == "cited" and verdict_side["valid"] is True
            and verdict_side["quotation"] == GW_V4_BODY)
        checks["unchanged_31cm_order_still_traceable"] = (
            verdict_31["status"] == "cited" and verdict_31["quotation"]
            == CLR_31_BODY)
        checks["post_errata_order_traceable"] = (
            verdict_after["status"] == "cited"
            and verdict_after["quotation"] == ERRATA_CH_V5_BODY)

        followup = service.search(consultant, {
            **clearance_query("clearance 300 mm"), "text": "more detail",
            "previous": pre_anchor})
        checks["anchor_followup_reports_invalidation"] = (
            followup["status"] == "citation_invalidated" and followup["items"] == []
            and "原引文已失效" in followup.get("notice", ""))

        report["errata"] = {
            "old_verdict": verdict_old,
            "side_verdict_status": verdict_side["status"],
            "clue_31_verdict_status": verdict_31["status"],
            "followup_status": followup["status"],
        }

    # --- Beat 4: concurrency / p95 budget over 1000 materials -------------
    with tempfile.TemporaryDirectory(prefix="scenario-wave-") as workdir:
        wave_service = CatalogService(Path(workdir) / "wave.sqlite3")
        latencies, orders = open_wave(wave_service, total_materials=1000)
        p95_nearest = p95_seconds(latencies)
        p95_linear = p95_linear_seconds(latencies)
        report["performance"] = {
            "materials": 1000, "counters": 4, "orders_per_counter": 12,
            "orders": len(orders), "p95_nearest_rank_ms": round(p95_nearest * 1000, 3),
            "p95_linear_ms": round(p95_linear * 1000, 3),
            "max_ms": round(max(latencies) * 1000, 3),
            "budget_ms": 80,
        }
        checks["wave_opens_48_orders"] = len(orders) == 48
        checks["wave_all_cite_newer_30cm_source"] = all(
            order["source"]["id"] == "CLR-30CM-CH-V5" for order in orders)
        checks["p95_under_80ms"] = max(p95_nearest, p95_linear) <= 0.080

    report["passed"] = all(bool(value) for value in checks.values())
    return report
