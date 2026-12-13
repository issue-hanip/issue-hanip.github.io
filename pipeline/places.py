"""실제 장소·건물·기관의 이름으로 '바로 그것'의 사진을 찾는다 (12-13 연구, config [shorts] place_photos).

일반 검색어('hailstones', 'ski resort')는 비슷한 다른 나라 사진을 가져온다(12-06 제주 우박 편에 우크라이나·하와이 사진).
1. 한국어 이름을 Wikidata에서 찾는다. 이름이 정확히 같은 항목만, 장소면 나라까지 맞는 것만 쓴다.
   같은 이름의 장소가 서로 멀리 떨어져 둘 이상이면(동명이지) 쓰지 않는다.
   나라를 알 수 없는 일반 개념('헌법재판소' 일반, '감귤')은 쓰지 않는다(시험에서 코소보·브라질 사진이 나옴).
2. 그 항목의 대표 사진 → 이름이 제목에 있는 Commons 파일(분류 안 → 검색) → 같은 분류의 나머지 순으로 모은다.
   좌표 근처에서 찍은 사진은 쓰지 않는다(시험: 나방·이웃 건물처럼 그 장소가 아닌 것이 섞임).
3. 재사용 허락분만(CC0·PD·CC BY·CC BY-SA·공공누리 제1유형). 마지막에 Claude가 보고 거른다(visuals.resolve).
구글 스트리트뷰는 약관이 영상 사용을 막고, 구글 어스는 자동 대량 저장을 막아 여기서 쓰지 않는다(docs/RESEARCH.md).
"""
import math

import requests

from . import media

WD = "https://www.wikidata.org/w/api.php"
KOREA = "Q884"
SKIP = ("logo", "map", "flag", "diagram", "chart", "screenshot", "signature", "poster", "nude", "accident",
        "locator", "emblem", "seal of", "fire", "protest", "demonstrat", "resign", "threat", "infographic", "destinations",
        "화재", "사고", "시위", "집회", "초등학교", "중학교", "고등학교", "촉구", "탄핵", "파면", "규탄", "로고", "지도", "휘장")


def license_ok(lic: str) -> bool:
    """공공누리 제1유형(출처 표시·상업 이용·변경 가능)은 장소 사진에만 더 받아 준다.
    인물 사진은 초상 문제를 확인하지 못해 media.license_rank 그대로 둔다."""
    return media.license_rank(lic) is not None or (lic or "").strip().lower() == "kogl type 1"


def _get(url: str, **params) -> dict:
    try:
        return requests.get(url, headers=media.UA, timeout=30, params={"format": "json", **params}).json()
    except (requests.RequestException, ValueError):
        return {}


def _key(s: str) -> str:
    return "".join(media._tokens(s))


def _values(ent: dict, prop: str) -> list:
    return [c["mainsnak"]["datavalue"]["value"] for c in (ent.get("claims") or {}).get(prop, [])
            if "datavalue" in c.get("mainsnak", {}) and c.get("rank") != "deprecated"]


def _km(a: tuple, b: tuple) -> float:
    dy, dx = (a[0] - b[0]) * 111.2, (a[1] - b[1]) * 111.2 * math.cos(math.radians((a[0] + b[0]) / 2))
    return math.hypot(dx, dy)


def choose(name: str, entities: list[dict], abroad: bool = False) -> dict | None:
    """이름이 같은 항목 하나. 장소(좌표 있음)는 나라가 맞아야 하고, 멀리 떨어진 동명이지가 있으면 None."""
    hits = []
    for e in entities:
        names = [v["value"] for v in (e.get("labels") or {}).values()]
        names += [a["value"] for v in (e.get("aliases") or {}).values() for a in v]
        if not {_key(name), _key("대한민국 " + name)} & {_key(n) for n in names}:
            continue
        pos = next(((v["latitude"], v["longitude"]) for v in _values(e, "P625")), None)
        countries = {v.get("id") for v in _values(e, "P17") + _values(e, "P495")}   # 나라 · 음식 등의 원산지
        if not countries or (KOREA in countries) == abroad:   # 국내 이슈엔 한국, 외국 이슈엔 외국 것만
            continue
        hits.append({"id": e.get("id", ""), "pos": pos, "image": _values(e, "P18")[:1],
                     "category": _values(e, "P373")[:1], "names": list(dict.fromkeys([name] + [v["value"] for v in (e.get("labels") or {}).values()]))})
    spots = [h for h in hits if h["pos"]]
    if any(_km(a["pos"], b["pos"]) > 5 for a in spots for b in spots):
        return None
    usable = [h for h in (spots or hits) if h["image"] or h["category"]]
    return usable[0] if usable else None


def lookup(name: str, abroad: bool = False) -> dict | None:
    ids = []
    for q in [name] if abroad else [name, f"대한민국 {name}"]:     # '기상청'만 찾으면 일본·미국 것이 먼저 나온다
        ids += [x["id"] for x in _get(WD, action="wbsearchentities", language="ko", uselang="ko", search=q,
                                      limit=8).get("search", [])]
    ids = list(dict.fromkeys(ids))
    if not ids:
        return None
    ents = _get(WD, action="wbgetentities", ids="|".join(ids), props="claims|labels|aliases",
                languages="ko|en").get("entities") or {}
    return choose(name, [ents[i] for i in ids if i in ents], abroad)


def _files(**query) -> list[dict]:
    pages = (_get(media.API, action="query", prop="imageinfo", iiprop="url|size|mime|extmetadata", iiurlwidth=1400,
                  iiextmetadatafilter="LicenseShortName|Artist|DateTimeOriginal", **query).get("query") or {}).get("pages") or {}
    out = []
    for p in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        ii, title = (p.get("imageinfo") or [{}])[0], p.get("title", "")
        m = ii.get("extmetadata") or {}
        lic = (m.get("LicenseShortName") or {}).get("value", "")
        if not license_ok(lic) or any(w in title.lower() for w in SKIP):
            continue
        if ii.get("mime") not in ("image/jpeg", "image/png") or ii.get("width", 0) < 800 or ii.get("height", 0) < 600:
            continue
        out.append({"title": title, "license": "공공누리 제1유형" if lic.lower().startswith("kogl") else lic,
                    "artist": media._clean((m.get("Artist") or {}).get("value", "")),
                    "date": media._date((m.get("DateTimeOriginal") or {}).get("value", "")),
                    "thumb": ii.get("thumburl") or ii.get("url"), "page": ii.get("descriptionurl", ""),
                    "source": "Wikimedia Commons"})
    return out


def candidates(name: str, abroad: bool = False, n: int = 5) -> list[dict]:
    """그 장소·사물의 사진 후보. 항목을 확실히 정하지 못하면 빈 목록(일반 자료 사진으로 넘어간다)."""
    ent = lookup(name, abroad)
    if not ent:
        return []
    found = _files(titles="File:" + ent["image"][0]) if ent["image"] else []
    rest = []
    if ent["category"]:                              # 최신 사진 먼저
        rest = sorted(_files(generator="categorymembers", gcmtitle="Category:" + ent["category"][0],
                             gcmtype="file", gcmlimit=50), key=lambda x: x["date"], reverse=True)
        found += [f for f in rest if media.name_in_title(f["title"], ent["names"])]
    if len(found) < n:
        for q in ent["names"]:
            if not ent["category"] and q.isascii() and len(media._tokens(q)) < 2:
                continue        # 남원읍(제주)의 영문 'Namwon'이 전북 남원 사진을 데려오던 문제
            found += [f for f in _files(generator="search", gsrnamespace=6, gsrlimit=20,
                                        gsrsearch=f'intitle:"{q}" filetype:bitmap')
                      if media.name_in_title(f["title"], [q])]
    return list({f["title"]: f for f in found + rest}.values())[:n]
