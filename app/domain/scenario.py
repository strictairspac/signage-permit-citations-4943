"""Narrative fixture catalog for the market protection district scenario.

The volume contains exactly the dimensions called out in the task:
三厘米 (3 cm), 三十厘米 (30 cm = 300 mm, two same-day signed sources),
三十一厘米 (31 cm) and 三米 (3 m).  The two 30 cm sources are:

* 工务卷 第四版 — approves the side elevation (侧视图) the applicant already drew;
* 测绘卷 第五版 — approves the site photograph (现场照), the newer printed edition.

``build_catalog`` appends anonymous filler materials so concurrency tests can
open orders against a 1000-material directory.
"""

from app.domain.contracts import POLICY

SCENARIO_POLICY = dict(POLICY, scenario_clearance=True)

_BASE_SCOPE = {"zone": "market", "overlay": "heritage", "kind": "wayfinding",
               "from_date": 20250101, "to_date": 20271231, "state": "approved",
               "roles": ["viewer", "editor", "publisher"]}


def _record(**overrides):
    record = dict(_BASE_SCOPE)
    record.update(overrides)
    return record


# 三厘米 = 30 mm -------------------------------------------------------------
CLR_3CM = _record(
    id="CLR-3CM",
    title="Market sign clearance — three centimetres clause",
    topics=["clearance", "净空", "clearance-3cm", "三厘米", "30mm"],
    packet="工务卷 GW-01",
    volume="工务卷",
    volume_no="GW-01",
    clause="3.1",
    revision=3,
    edition_label="第三版",
    signature="SIG-GW-01-V3",
    body=("工务卷第一分册第 3.1 条（签章原文）：导向标牌突出部分下方的实测净空不得小于"
          "三厘米（3 cm，即 30 mm）；申请人应在备件单所引条款下附齐对应核准材料。"),
    attachment={"kind": "side_elevation", "label": "侧视图"},
)

# 三十厘米 / 300 mm —— 工务卷第四版，认可侧视图（较旧版次，申请人已画好）---------
CLR_30CM_GW_V4 = _record(
    id="CLR-30CM-GW-V4",
    title="Public Works volume 4th edition — 30 cm side elevation",
    topics=["clearance", "净空", "clearance-30cm", "三十厘米", "300mm",
            "side-elevation", "侧视图", "侧视"],
    packet="工务卷 GW-03",
    volume="工务卷",
    volume_no="GW-03",
    clause="4.2",
    revision=4,
    edition_label="第四版",
    signature="SIG-GW-03-V4",
    body=("工务卷第 GW-03 卷第 4.2 条（第四版签章原文）：导向标牌突出路面的实测净空应为"
          "三十厘米（30 cm，即 300 mm）。申请人可提交按本条款绘制并经工务签章确认的"
          "侧视图，侧视图须标明标牌挑出长度与净空尺寸。"),
    attachment={"kind": "side_elevation", "label": "工务卷第四版认可的侧视图",
                 "instruction": "提交已画好的侧视图，标明 30 cm 净空与挑出长度"},
)

# 三十厘米 / 300 mm —— 测绘卷第五版，认可现场照（同日有效、版次较新，默认优选）-----
CLR_30CM_CH_V5 = _record(
    id="CLR-30CM-CH-V5",
    title="Surveying volume 5th edition — 30 cm site photograph",
    topics=["clearance", "净空", "clearance-300mm", "clearance-30cm",
            "三十厘米", "site-photo", "现场照", "照片"],
    packet="测绘卷 CH-05",
    volume="测绘卷",
    volume_no="CH-05",
    clause="5.1",
    revision=5,
    edition_label="第五版",
    signature="SIG-CH-05-V5",
    body=("测绘卷第 CH-05 卷第 5.1 条（第五版签章原文）：导向标牌下方实测净空达到"
          "三十厘米（30 cm，即 300 mm）时，须提交现场照片；照片应包含现场尺的刻度读数、"
          "标牌位置与地面净空，刻度可使用 mm、cm 或 m 任一标度但须能换算核对。"),
    attachment={"kind": "site_photo", "label": "测绘卷第五版认可的现场照",
                 "instruction": "回现场拍摄含标尺读数与标牌位置的现场照片"},
)

# 三十一厘米 = 310 mm —— 未参与勘误的见证材料 --------------------------------
CLR_31CM = _record(
    id="CLR-31CM",
    title="Market sign clearance — thirty-one centimetres clause",
    topics=["clearance", "净空", "clearance-31cm", "三十一厘米", "310mm"],
    packet="工务卷 GW-07",
    volume="工务卷",
    volume_no="GW-07",
    clause="7.3",
    revision=2,
    edition_label="第二版",
    signature="SIG-GW-07-V2",
    body=("工务卷第 GW-07 卷第 7.3 条（第二版签章原文）：现场实测净空为三十一厘米"
          "（31 cm，即 310 mm）的导向标牌，按本条款所列图则与材料清单办理备件单，"
          "实测值不得以相邻的三十厘米或三米条款替代。"),
    attachment={"kind": "side_elevation", "label": "三十一厘米条款认可的尺寸图"},
)

# 三米 = 3000 mm —— 最容易被错误 token 匹配误引的条款 --------------------------
CLR_3M = _record(
    id="CLR-3M",
    title="Market sign clearance — three metres clause",
    topics=["clearance", "净空", "clearance-3m", "三米", "3000mm"],
    packet="测绘卷 CH-12",
    volume="测绘卷",
    volume_no="CH-12",
    clause="12.1",
    revision=6,
    edition_label="第六版",
    signature="SIG-CH-12-V6",
    body=("测绘卷第 CH-12 卷第 12.1 条（第六版签章原文）：横跨通行带的大型导向标牌，"
          "其下方实测净空须达到三米（3 m，即 3000 mm）；本条款仅适用于三米量级，"
          "不得用于三十厘米量级的临街挑出标牌。"),
    attachment={"kind": "site_photo", "label": "三米条款认可的全景现场照"},
)

SCENARIO_RECORDS = [CLR_3CM, CLR_30CM_GW_V4, CLR_30CM_CH_V5, CLR_31CM, CLR_3M]

# Errata for the newer 30 cm source: coordinates and printed edition stay put;
# only the signed body is replaced.
ERRATA_CH_V5_BODY = (
    "测绘卷第 CH-05 卷第 5.1 条（第五版勘误后签章正文）：导向标牌下方实测净空达到"
    "三十厘米（30 cm，即 300 mm）时，须提交带 mm 或 cm 刻度标尺的现场照片；照片应包含"
    "现场尺的刻度读数、标牌位置与地面净空，刻度可使用 mm、cm 或 m 任一标度但须能换算核对。"
    "本次为签章正文勘误，卷号 CH-05、条款号 5.1 与纸印第五版均不变。"
)


def errata_record():
    """A new sequence for CLR-30CM-CH-V5 carrying the corrected signed body."""
    updated = dict(CLR_30CM_CH_V5)
    updated["body"] = ERRATA_CH_V5_BODY
    updated["signature"] = "SIG-CH-05-V5-ERRATA-1"
    return updated


def build_catalog(total=1000, include_scenario=True):
    """Build ``total`` records: narrative clauses first, then neutral fillers."""
    records = list(SCENARIO_RECORDS if include_scenario else [])
    filler_count = max(0, total - len(records))
    for index in range(1, filler_count + 1):
        kind = "artwork" if index % 3 == 0 else "wayfinding"
        overlay = "ordinary" if index % 5 == 0 else "heritage"
        zone = "river" if index % 7 == 0 else "market"
        records.append(_record(
            id=f"FILL-{index:04d}",
            title=f"Catalog filler material {index:04d}",
            topics=["maintenance", "inventory", f"filler-{index:04d}"],
            packet=f"ARC-{index // 100 + 1:02d}",
            clause=f"{(index % 40) + 1}.{(index % 9) + 1}",
            revision=(index % 7) + 1,
            body=f"Archived neutral catalog passage number {index:04d} for concurrency capacity.",
            zone=zone,
            overlay=overlay,
            kind=kind,
            attachment={"kind": "approved_material", "label": "归档材料"},
        ))
    return records


# Query shapes used by the counters (scope fixed to the protection district).
def clearance_query(text="clearance 30 cm", as_of=20261211, **extra):
    query = {"text": text, "zone": "market", "overlay": "heritage",
             "kind": "wayfinding", "as_of": as_of}
    query.update(extra)
    return query
