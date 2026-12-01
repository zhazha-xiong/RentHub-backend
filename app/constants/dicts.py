"""字典常量：区域、地铁、房屋类型、朝向、装修、租金档、设施。

`GET /meta/filters` 与商家表单、检索筛选共用这一份，不各写各的。
取值口径见 02 第 3.3 节的「字典取值」。
"""

from __future__ import annotations

from typing import NamedTuple


class CodeName(NamedTuple):
    code: str
    name: str


#: 大连 13 个行政区，code 用行政区划码
REGIONS: tuple[CodeName, ...] = (
    CodeName("210202", "中山区"),
    CodeName("210203", "西岗区"),
    CodeName("210204", "沙河口区"),
    CodeName("210211", "甘井子区"),
    CodeName("210212", "旅顺口区"),
    CodeName("210213", "金州区"),
    CodeName("210214", "普兰店区"),
    CodeName("210224", "长海县"),
    CodeName("210281", "瓦房店市"),
    CodeName("210283", "庄河市"),
    CodeName("210284", "高新园区"),
    CodeName("210285", "金普新区"),
    CodeName("210286", "长兴岛"),
)

REGION_NAME_BY_CODE: dict[str, str] = {item.code: item.name for item in REGIONS}
REGION_CODE_BY_NAME: dict[str, str] = {item.name: item.code for item in REGIONS}

#: 大连已运营地铁线路
METRO_LINES: tuple[CodeName, ...] = (
    CodeName("1", "地铁1号线"),
    CodeName("2", "地铁2号线"),
    CodeName("3", "地铁3号线"),
    CodeName("5", "地铁5号线"),
    CodeName("12", "地铁12号线"),
    CodeName("13", "地铁13号线"),
)

HOUSE_TYPES: tuple[CodeName, ...] = (
    CodeName("apartment", "普通住宅"),
    CodeName("villa", "别墅"),
    CodeName("loft", "公寓"),
    CodeName("townhouse", "洋房"),
    CodeName("old", "老破小"),
    CodeName("new", "新小区"),
    CodeName("dorm", "合租公寓"),
    CodeName("student", "学生公寓"),
    CodeName("other", "其他"),
)

ORIENTATIONS: tuple[CodeName, ...] = (
    CodeName("south", "南"),
    CodeName("north", "北"),
    CodeName("east", "东"),
    CodeName("west", "西"),
    CodeName("southeast", "东南"),
    CodeName("southwest", "西南"),
    CodeName("northeast", "东北"),
    CodeName("northwest", "西北"),
    CodeName("north_south", "南北"),
    CodeName("east_west", "东西"),
)

DECORATIONS: tuple[CodeName, ...] = (
    CodeName("fine", "精装"),
    CodeName("simple", "简装"),
    CodeName("rough", "毛坯"),
    CodeName("luxury", "豪装"),
)

RENT_TYPES: tuple[CodeName, ...] = (
    CodeName("whole", "整租"),
    CodeName("shared", "合租"),
)

PAYMENT_METHODS: tuple[CodeName, ...] = (
    CodeName("monthly", "月付"),
    CodeName("quarterly", "季付"),
    CodeName("half_yearly", "半年付"),
    CodeName("yearly", "年付"),
)

VIEWING_METHODS: tuple[CodeName, ...] = (
    CodeName("onsite", "随时看房"),
    CodeName("appointment", "预约看房"),
    CodeName("virtual", "视频看房"),
)

#: 卧室设施 8 项
BED_FACILITIES: tuple[CodeName, ...] = (
    CodeName("bed", "床"),
    CodeName("wardrobe", "衣柜"),
    CodeName("desk", "书桌"),
    CodeName("air_conditioner", "空调"),
    CodeName("heater", "暖气"),
    CodeName("tv", "电视"),
    CodeName("balcony", "阳台"),
    CodeName("window", "独立窗"),
)

#: 公共设施 8 项
PUBLIC_FACILITIES: tuple[CodeName, ...] = (
    CodeName("wifi", "宽带"),
    CodeName("washer", "洗衣机"),
    CodeName("fridge", "冰箱"),
    CodeName("water_heater", "热水器"),
    CodeName("kitchen", "厨房"),
    CodeName("bathroom", "独立卫浴"),
    CodeName("sofa", "沙发"),
    CodeName("elevator", "电梯"),
)

FACILITY_CODE_TO_NAME: dict[str, str] = {
    item.code: item.name for item in (*BED_FACILITIES, *PUBLIC_FACILITIES)
}


class RentBucket(NamedTuple):
    min: int
    max: int | None
    label: str


#: 租金档，单位分；左开右闭，max=None 表示无上限
RENT_BUCKETS: tuple[RentBucket, ...] = (
    RentBucket(0, 150_000, "1500 元以下"),
    RentBucket(150_000, 250_000, "1500-2500 元"),
    RentBucket(250_000, 400_000, "2500-4000 元"),
    RentBucket(400_000, 600_000, "4000-6000 元"),
    RentBucket(600_000, None, "6000 元以上"),
)

#: 近地铁判定：步行不超过 15 分钟
NEAR_METRO_MAX_MINUTES = 15

#: 信息完整度的 12 个关键字段（02 第 3.2 节综合排序）
COMPLETENESS_FIELDS: tuple[str, ...] = (
    "community",
    "metro_line",
    "walk_minutes",
    "floor",
    "total_floor",
    "orientation",
    "decoration",
    "house_type",
    "payment_method",
    "viewing_method",
    "parking",
    "description",
)
COMPLETENESS_FIELD_COUNT = len(COMPLETENESS_FIELDS)

#: 房源四种可写状态，其余由订单流转驱动
LISTING_STATUSES = ("draft", "online", "locked", "rented", "offline")

__all__ = [
    "BED_FACILITIES",
    "COMPLETENESS_FIELDS",
    "COMPLETENESS_FIELD_COUNT",
    "DECORATIONS",
    "FACILITY_CODE_TO_NAME",
    "HOUSE_TYPES",
    "LISTING_STATUSES",
    "METRO_LINES",
    "NEAR_METRO_MAX_MINUTES",
    "ORIENTATIONS",
    "PAYMENT_METHODS",
    "PUBLIC_FACILITIES",
    "REGIONS",
    "REGION_CODE_BY_NAME",
    "REGION_NAME_BY_CODE",
    "RENT_BUCKETS",
    "RENT_TYPES",
    "VIEWING_METHODS",
    "CodeName",
    "RentBucket",
]
