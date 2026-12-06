"""清理自动化测试遗留脏数据，并幂等导入《大连房源数据.xlsx》真实房源与本地化封面图。

用法：
    python scripts/import_dalian_xlsx.py --cleanup-test-data --xlsx /path/to/大连房源数据.xlsx
"""

from __future__ import annotations

import argparse
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import storage
from app.core.db import SessionLocal
from app.models.ai import AiMessage, AiSession
from app.models.listing import Favorite, Listing, ListingImage
from app.models.notification import Notification
from app.models.order import Order, OrderStatusLog, Payment
from app.models.qualification import (
    MerchantQualification,
    QualificationFile,
    QualificationReview,
)
from app.models.user import User
from app.services import jobs

SEED_ACCOUNTS = {
    "tenant01",
    "tenant02",
    "merchant01",
    "merchant02",
    "admin01",
    "admin02",
}

TEST_TITLE_PREFIXES = (
    "闸门统计房源",
    "超期闸门房源",
    "文档校验房源",
    "冒烟测试房源",
    "字段核对房源",
)

REGION_MAP = {
    "中山区": "210202",
    "西岗区": "210203",
    "沙河口区": "210204",
    "甘井子区": "210211",
    "旅顺口区": "210212",
    "金州区": "210213",
    "普兰店区": "210214",
    "长海县": "210224",
    "瓦房店市": "210281",
    "庄河市": "210283",
    "高新园区": "210284",
    "开发区": "210285",
    "金普新区": "210285",
    "长兴岛": "210286",
}

METRO_BY_REGION = {
    "210204": "1",
    "210284": "1",
    "210202": "2",
    "210203": "2",
    "210211": "2",
    "210213": "3",
    "210285": "3",
    "210212": "12",
    "210214": "13",
}

ORIENTATION_MAP = {
    "南": "south",
    "北": "north",
    "东": "east",
    "西": "west",
    "东南": "southeast",
    "东 南": "southeast",
    "西南": "southwest",
    "东北": "northeast",
    "西北": "northwest",
    "南北": "north_south",
    "南 北": "north_south",
    "东西": "east_west",
    "东 西": "east_west",
}


def cleanup_test_garbage(db: Session) -> dict[str, int]:
    """清理非种子自动化测试账号及闸门/冒烟测试遗留房源。"""
    bad_users = list(
        db.execute(select(User).where(User.account.notin_(SEED_ACCOUNTS))).scalars()
    )
    bad_user_ids = [u.id for u in bad_users]

    title_conds = [Listing.title.like(f"{prefix}%") for prefix in TEST_TITLE_PREFIXES]
    bad_listing_cond = or_(*title_conds)
    if bad_user_ids:
        bad_listing_cond = or_(bad_listing_cond, Listing.merchant_id.in_(bad_user_ids))

    bad_listing_ids = list(
        db.execute(select(Listing.id).where(bad_listing_cond)).scalars()
    )

    order_conds = []
    if bad_listing_ids:
        order_conds.append(Order.listing_id.in_(bad_listing_ids))
    if bad_user_ids:
        order_conds.append(Order.tenant_id.in_(bad_user_ids))
        order_conds.append(Order.merchant_id.in_(bad_user_ids))

    bad_order_ids: list[int] = []
    if order_conds:
        bad_order_ids = list(
            db.execute(select(Order.id).where(or_(*order_conds))).scalars()
        )

    if bad_order_ids:
        db.execute(delete(Payment).where(Payment.order_id.in_(bad_order_ids)))
        db.execute(
            delete(OrderStatusLog).where(OrderStatusLog.order_id.in_(bad_order_ids))
        )
        db.execute(delete(Order).where(Order.id.in_(bad_order_ids)))

    if bad_listing_ids:
        db.execute(delete(Favorite).where(Favorite.listing_id.in_(bad_listing_ids)))
        db.execute(
            delete(ListingImage).where(ListingImage.listing_id.in_(bad_listing_ids))
        )
        db.execute(delete(Listing).where(Listing.id.in_(bad_listing_ids)))

    if bad_user_ids:
        db.execute(delete(Favorite).where(Favorite.user_id.in_(bad_user_ids)))
        db.execute(delete(Notification).where(Notification.user_id.in_(bad_user_ids)))
        sess_ids = list(
            db.execute(
                select(AiSession.id).where(AiSession.user_id.in_(bad_user_ids))
            ).scalars()
        )
        if sess_ids:
            db.execute(delete(AiMessage).where(AiMessage.session_id.in_(sess_ids)))
            db.execute(delete(AiSession).where(AiSession.id.in_(sess_ids)))

        qual_ids = list(
            db.execute(
                select(MerchantQualification.id).where(
                    MerchantQualification.user_id.in_(bad_user_ids)
                )
            ).scalars()
        )
        if qual_ids:
            db.execute(
                delete(QualificationReview).where(
                    QualificationReview.qualification_id.in_(qual_ids)
                )
            )
        db.execute(
            delete(QualificationReview).where(
                QualificationReview.reviewer_id.in_(bad_user_ids)
            )
        )
        if qual_ids:
            db.execute(
                delete(QualificationFile).where(
                    QualificationFile.qualification_id.in_(qual_ids)
                )
            )
            db.execute(
                delete(MerchantQualification).where(
                    MerchantQualification.id.in_(qual_ids)
                )
            )
        db.execute(delete(User).where(User.id.in_(bad_user_ids)))

    db.commit()
    return {
        "deleted_users": len(bad_user_ids),
        "deleted_listings": len(bad_listing_ids),
        "deleted_orders": len(bad_order_ids),
    }


def _parse_layout(raw: str | None) -> tuple[int, int, int]:
    text = str(raw or "")
    r = re.search(r"(\d+)\s*室", text)
    h = re.search(r"(\d+)\s*厅", text)
    b = re.search(r"(\d+)\s*卫", text)
    rooms = max(1, int(r.group(1))) if r else 1
    halls = int(h.group(1)) if h else 1
    baths = int(b.group(1)) if b else 1
    return rooms, halls, baths


def _parse_floor(raw: str | None, idx: int) -> tuple[int, int]:
    text = str(raw or "")
    if "低" in text:
        return 3 + (idx % 3), 18
    if "高" in text:
        return 15 + (idx % 6), 24
    return 8 + (idx % 5), 18


def _download_cover(task: tuple[str, str | None, int]) -> tuple[str, str | None]:
    code, raw_url, owner_id = task
    key = f"listings/{owner_id}/dl-{code.lower()}.jpg"
    if storage.exists(key) and storage.open_path(key).stat().st_size > 2000:
        return code, key
    if not raw_url:
        return code, None

    candidates = []
    if raw_url.endswith(".250x182.jpg"):
        candidates.append(raw_url[: -len(".250x182.jpg")] + ".600x450.jpg")
    candidates.append(raw_url)

    for url in candidates:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = resp.read()
                if resp.status == 200 and len(data) > 1500:
                    storage.put(key, data)
                    return code, key
        except Exception:
            continue
    return code, None


def _col_index(cell_ref: str) -> int:
    letters = "".join(ch for ch in cell_ref if ch.isalpha())
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return max(0, idx - 1)


def _read_xlsx_sheet(xlsx_path: Path, sheet_name: str = "房源明细") -> list[list[str]]:
    """使用标准库 zipfile + ElementTree 读取 xlsx 指定工作表，零外部依赖。"""
    ns_main = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    ns_rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    with zipfile.ZipFile(xlsx_path, "r") as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sst = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sst.findall(f"{ns_main}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{ns_main}t")))

        wb_xml = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_xml = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_map = {
            rel.attrib["Id"]: rel.attrib["Target"].lstrip("/")
            for rel in rels_xml
        }
        target_sheet = "xl/worksheets/sheet1.xml"
        for sh in wb_xml.iter(f"{ns_main}sheet"):
            if sh.attrib.get("name") == sheet_name:
                rid = sh.attrib.get(f"{ns_rel}id", "")
                tgt = rel_map.get(rid, "worksheets/sheet1.xml")
                target_sheet = tgt if tgt.startswith("xl/") else f"xl/{tgt}"
                break

        ws_xml = ET.fromstring(zf.read(target_sheet))
        rows_out: list[list[str]] = []
        for row_el in ws_xml.iter(f"{ns_main}row"):
            vals: list[str] = [""] * 20
            for c_el in row_el.findall(f"{ns_main}c"):
                col = _col_index(c_el.attrib.get("r", "A1"))
                if col >= len(vals):
                    vals.extend([""] * (col - len(vals) + 1))
                ctype = c_el.attrib.get("t", "")
                if ctype == "inlineStr":
                    text = "".join(t.text or "" for t in c_el.iter(f"{ns_main}t"))
                else:
                    v_el = c_el.find(f"{ns_main}v")
                    raw_v = v_el.text if v_el is not None and v_el.text is not None else ""
                    text = (
                        shared[int(raw_v)]
                        if ctype == "s" and raw_v.isdigit() and int(raw_v) < len(shared)
                        else raw_v
                    )
                vals[col] = text
            rows_out.append(vals)
        return rows_out


def import_xlsx(db: Session, xlsx_path: Path) -> dict[str, int]:
    merchant = db.execute(
        select(User).where(User.account == "merchant01")
    ).scalar_one()

    fallback_keys = [
        f"listings/{merchant.id}/{num}-{sub}.jpg"
        for num in range(30, 38)
        for sub in (0, 1)
        if storage.exists(f"listings/{merchant.id}/{num}-{sub}.jpg")
    ]

    all_rows = _read_xlsx_sheet(xlsx_path, "房源明细")
    raw_rows = [
        row
        for idx, row in enumerate(all_rows)
        if idx > 0 and row and row[0].strip()
    ]

    dl_tasks = [
        (r[0].strip(), r[17].strip() if len(r) > 17 and r[17].strip() else None, merchant.id)
        for r in raw_rows
    ]
    cover_by_code: dict[str, str | None] = {}
    with ThreadPoolExecutor(max_workers=16) as pool:
        for code, key in pool.map(_download_cover, dl_tasks):
            cover_by_code[code] = key

    existing_addresses = set(
        db.execute(
            select(Listing.address).where(
                Listing.merchant_id == merchant.id,
                Listing.deleted_at.is_(None),
            )
        ).scalars()
    )

    now = datetime.now(UTC)
    inserted = 0
    skipped = 0
    downloaded = sum(1 for v in cover_by_code.values() if v is not None)

    for idx, row in enumerate(raw_rows):
        code = str(row[0]).strip()
        district = str(row[3] or "沙河口区").strip()
        biz = str(row[4] or "").strip()
        community = str(row[5] or "").strip() or None
        layout_raw = str(row[6] or "2室1厅1卫").strip()
        area_val = Decimal(str(round(float(row[7] or 60.0), 1)))
        ori_raw = str(row[8] or "").strip()
        floor_raw = str(row[9] or "").strip()
        rent_yuan = max(100, int(round(float(row[10] or 1500))))
        rent_type_raw = str(row[12] or "整租").strip()
        tags_raw = str(row[13] or "").strip()
        desc_raw = str(row[16] or "").strip()

        address = f"{district}{biz}{community or ''}（编号{code}）"[:128]
        if address in existing_addresses:
            skipped += 1
            continue

        region_code = REGION_MAP.get(district, "210204")
        rooms, halls, baths = _parse_layout(layout_raw)
        floor_no, total_floor = _parse_floor(floor_raw, idx)
        orientation = ORIENTATION_MAP.get(ori_raw, "south")
        rent_type = "whole" if rent_type_raw == "整租" else "shared"
        tag_tokens = set(tags_raw.split())

        near_metro = "近地铁" in tag_tokens
        metro_line = METRO_BY_REGION.get(region_code, "1") if near_metro else None
        walk_minutes = (5 + (idx % 9)) if near_metro else None
        has_elevator = ("电梯" in tag_tokens) or total_floor >= 14
        decoration = "fine" if "精装" in tag_tokens else "simple"
        payment_method = "monthly" if "押一付一" in tag_tokens else "quarterly"
        viewing_method = "onsite" if "随时看房" in tag_tokens else "appointment"

        bed_fac = ["bed", "wardrobe", "air_conditioner"]
        if "集中供暖" in tag_tokens:
            bed_fac.append("heater")
        if "独立阳台" in tag_tokens:
            bed_fac.append("balcony")
        pub_fac = ["wifi", "washer", "water_heater", "fridge"]
        if "独立卫生间" in tag_tokens or rent_type == "whole":
            pub_fac.append("bathroom")
        if has_elevator:
            pub_fac.append("elevator")

        prefix = f"{biz}·" if biz and biz != community else ""
        title = f"{prefix}{community or district} {rooms}室{halls}厅 {rent_type_raw}"[:60]
        published_at = now - timedelta(days=idx % 15, hours=(idx * 3) % 24)
        rent_cents = rent_yuan * 100

        listing = Listing(
            merchant_id=merchant.id,
            title=title,
            description=desc_raw or f"{district}{community or ''}优质房源，诚心出租。",
            region_code=region_code,
            community=community,
            address=address,
            metro_line=metro_line,
            walk_minutes=walk_minutes,
            rooms=rooms,
            halls=halls,
            baths=baths,
            area=area_val,
            floor=floor_no,
            total_floor=total_floor,
            orientation=orientation,
            decoration=decoration,
            house_type="apartment" if rent_type == "whole" else "dorm",
            rent_type=rent_type,
            has_elevator=has_elevator,
            facilities={"bed": bed_fac, "public": pub_fac},
            rent=rent_cents,
            deposit=rent_cents,
            available_date=date.today(),
            min_lease_months=6 if rent_type == "shared" else 12,
            payment_method=payment_method,
            viewing_method=viewing_method,
            parking="小区车位可租" if rent_type == "whole" else None,
            status="online",
            published_at=published_at,
        )
        db.add(listing)
        db.flush()

        cover_key = cover_by_code.get(code)
        gallery: list[str] = []
        if cover_key:
            gallery.append(cover_key)
        if fallback_keys:
            extra1 = fallback_keys[idx % len(fallback_keys)]
            extra2 = fallback_keys[(idx + 3) % len(fallback_keys)]
            for k in (extra1, extra2):
                if k not in gallery:
                    gallery.append(k)

        for sort_idx, obj_key in enumerate(gallery):
            db.add(
                ListingImage(
                    listing_id=listing.id,
                    object_key=obj_key,
                    sort=sort_idx,
                    is_cover=(sort_idx == 0),
                )
            )

        inserted += 1

    db.commit()
    jobs.run_price_stats_only(db)
    return {
        "inserted": inserted,
        "skipped": skipped,
        "downloaded_covers": downloaded,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="清理测试脏数据并导入大连真实房源")
    parser.add_argument(
        "--cleanup-test-data", action="store_true", help="删除门禁与测试遗留脏数据"
    )
    parser.add_argument("--xlsx", type=Path, help="大连房源数据.xlsx 路径")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        if args.cleanup_test_data:
            cleaned = cleanup_test_garbage(db)
            print("Cleaned test data:", cleaned)
        if args.xlsx:
            imported = import_xlsx(db, args.xlsx)
            print("Imported xlsx data:", imported)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
