"""숏츠 장면별 그림 자료: 이해를 돕는 자료 사진·3D 이모지 (모두 무료·재사용 허락분).

- 자료 사진: Wikimedia Commons 주제 검색 → Openverse(Flickr 등 CC 사진) 순. CC0·PD·CC BY·CC BY-SA만.
  실제 사건 사진이 아니므로 화면에 "자료 사진"으로 표시하고 출처를 적는다. Claude가 보고 거른다.
- 3D 이모지: Microsoft Fluent Emoji 3D (MIT 라이선스, 출처 표시 의무 없음).
- 인물 사진은 media.py (공인, 이름이 제목·분류에 있는 Commons 파일).
"""
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote

import requests

from . import media, places

UA = media.UA
OPENVERSE = "https://api.openverse.org/v1/images/"
FLUENT = "https://raw.githubusercontent.com/microsoft/fluentui-emoji/main/assets/{d}/3D/{f}_3d.png"
SKIP = ("logo", "map", "flag", "diagram", "chart", "screenshot", "signature", "poster", "nude", "accident")


def commons_topic(query: str, limit: int = 20) -> list[dict]:
    try:
        r = requests.get(media.API, headers=UA, timeout=30, params={
            "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
            "gsrsearch": f"{query} filetype:bitmap", "gsrlimit": limit,
            "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1400,
            "iiextmetadatafilter": "LicenseShortName|Artist"})
        pages = (r.json().get("query") or {}).get("pages") or {}
    except (requests.RequestException, ValueError):
        return []
    out = []
    for p in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        ii = (p.get("imageinfo") or [{}])[0]
        m = ii.get("extmetadata") or {}
        lic = (m.get("LicenseShortName") or {}).get("value", "")
        title = p.get("title", "")
        if media.license_rank(lic) is None or any(w in title.lower() for w in SKIP):
            continue
        if ii.get("width", 0) < 800 or ii.get("height", 0) < 600:
            continue
        out.append({"title": title, "license": lic, "artist": media._artist((m.get("Artist") or {}).get("value", "")),
                    "thumb": ii.get("thumburl") or ii.get("url"), "page": ii.get("descriptionurl", ""),
                    "source": "Wikimedia Commons"})
    return out


def openverse(query: str, limit: int = 20) -> list[dict]:
    time.sleep(2)                       # 익명 사용 한도가 낮다
    try:
        r = requests.get(OPENVERSE, headers=UA, timeout=30, params={
            "q": query, "license": "by,by-sa,cc0,pdm", "page_size": limit, "mature": "false"})
        res = r.json().get("results") or []
    except (requests.RequestException, ValueError):
        return []
    out = []
    for x in res:
        lic = f"CC {x.get('license', '').upper()} {x.get('license_version', '')}".strip()
        if x.get("license") in ("cc0", "pdm"):
            lic = "CC0" if x["license"] == "cc0" else "Public domain"
        if media.license_rank(lic) is None or (x.get("width") or 0) < 800:
            continue
        if any(w in (x.get("title") or "").lower() for w in SKIP):
            continue
        out.append({"title": x.get("title") or query, "license": lic, "artist": (x.get("creator") or "")[:60],
                    "thumb": x.get("url"), "page": x.get("foreign_landing_url") or x.get("url"),
                    "source": x.get("source") or "Openverse"})
    return out


def topic_candidates(query: str, n: int = 5) -> list[dict]:
    c = commons_topic(query)[:n]
    if len(c) < n:
        c += openverse(query)[: n - len(c)]
    return c


def emoji_png(ch: str, work: Path) -> Path | None:
    """Fluent 3D 이모지 PNG. 폴더 이름은 유니코드 이름의 첫 글자만 대문자 (예: BIRTHDAY CAKE → Birthday cake)."""
    base = "".join(c for c in ch if unicodedata.category(c) != "Mn" and ord(c) not in (0xFE0F, 0x200D))
    if not base:
        return None
    try:
        name = unicodedata.name(base[0])
    except ValueError:
        return None
    out = work / f"emoji_{ord(base[0]):x}.png"
    names = [name.capitalize()] + similar_folders(name, _fluent_folders())
    for d in dict.fromkeys(names):
        f = d.lower().replace(" ", "_").replace("-", "_")
        try:
            r = requests.get(FLUENT.format(d=quote(d), f=quote(f)), headers=UA, timeout=30)
            if r.status_code == 200 and len(r.content) > 2000:
                out.write_bytes(r.content)
                return out
        except requests.RequestException:
            pass
    return None


def similar_folders(name: str, folders: list[str], n: int = 3) -> list[str]:
    """유니코드 이름과 폴더 이름이 다른 경우 (SCALES → Balance scale): 단어(단수·복수 무시)가 겹치는 폴더.
    겹치는 단어가 없으면 빈 목록 (11-29: 예전 식은 연산자 우선순위 때문에 늘 참이 되어
    이름이 안 맞는 이모지가 전부 목록 맨 앞 '1st place medal'로 바뀌었다)."""
    stop = {"with", "face", "and", "the", "button", "sign", "symbol"}   # 12-02: 'face'만 겹쳐 😈 등이 붙던 문제
    def ws(x):
        return {w.rstrip("s") for w in x.lower().replace("-", " ").split() if len(w) > 2}
    words = ws(name) - stop
    neg = {"horn", "skull", "angry", "pouting", "vomiting", "imp", "clown", "pile", "cursing", "ogre", "goblin"}
    # 대체로 들어가면 뜻이 뒤집히는 부정적 이모지는, 원래 이름에 그 단어가 있을 때만
    ok = [f for f in folders if not ((ws(f) & neg) - ws(name))]
    scored = [(len(words & ws(f)), -len(ws(f) - words), i, f) for i, f in enumerate(ok)]
    scored = [x for x in scored if x[0] > 0]
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))   # 많이 겹치고, 군더더기 단어가 적은 폴더 먼저
    return [x[3] for x in scored[:n]]


_FOLDERS: list[str] | None = None


def _fluent_folders() -> list[str]:
    """Fluent 이모지 폴더 이름 전체. contents API는 1000개에서 잘려('Person fencing'까지) 그 뒤 이름
    (Sake·Wine glass 등)이 대체 후보에 없었다 → 🍶가 'Baby bottle'로 바뀜(12-03). git tree API로 전체를 받는다."""
    global _FOLDERS
    if _FOLDERS is None:
        _FOLDERS = []
        base = "https://api.github.com/repos/microsoft/fluentui-emoji"
        try:
            r = requests.get(f"{base}/git/trees/main", headers=UA, timeout=30)
            sha = next((x["sha"] for x in r.json().get("tree", []) if x.get("path") == "assets"), None) \
                if r.status_code == 200 else None
            if sha:
                t = requests.get(f"{base}/git/trees/{sha}", headers=UA, timeout=30)
                if t.status_code == 200:
                    _FOLDERS = [x["path"] for x in t.json().get("tree", []) if x.get("type") == "tree"]
            if not _FOLDERS:
                r = requests.get(f"{base}/contents/assets", headers=UA, timeout=30)
                _FOLDERS = [x["name"] for x in r.json()] if r.status_code == 200 else []
        except (requests.RequestException, ValueError, AttributeError):
            _FOLDERS = []
    return _FOLDERS


def match_person(who: str, people: list[dict]) -> dict | None:
    """장면의 who → people 항목. 비어 있으면 인물이 한 명일 때만 그 인물. 못 맞추면 None (사진 안 넣음)."""
    who = (who or "").replace(" ", "").lower()
    if not who:
        return people[0] if len(people) == 1 else None
    for pp in people:
        names = [pp.get("name_ko", ""), pp.get("name_en", "")] + list(pp.get("aliases") or [])
        if any(n and n.replace(" ", "").lower() == who for n in names):
            return pp
    return None


def open_with_person(plan: dict, sh: dict) -> bool:
    """첫 장면(hook) 대본이 인물을 직접 말하면 그 인물 사진으로 시작하게 바꾼다 (config [shorts] photo_first).
    대본에 나온 인물이 없으면 그대로 둔다. 사진을 못 구하면 resolve가 원래 계획(fallback)으로 되돌린다."""
    hook = next((s for s in plan["scenes"] if s.get("scene") == "hook"), None)
    if not hook or hook["kind"] == "person":
        return False
    text = sh["scenes"]["hook"]["narration"].replace(" ", "")
    hits = []
    for pp in sh.get("people") or []:
        name = (pp.get("name_ko") or "").replace(" ", "")
        if len(name) >= 2 and name in text:      # 한 글자 이름은 다른 낱말 속 글자와 헷갈린다
            hits.append((text.index(name), name, pp["name_ko"]))
    if not hits:
        return False
    hook["fallback"] = hook["kind"]
    hook["kind"], hook["who"] = "person", min(hits)[2]
    return True


PER_SCENE = 2   # 12-03 벤치마킹: 화면이 계속 바뀌게 사진 장면마다 사진 2장을 번갈아 (장면 5~8초 → 3~4초마다 바뀜)


def _shot(file, credit, label, title, page) -> dict:
    return {"file": file, "credit": credit, "label": label, "title": title, "page": page}


def resolve(plan: dict, people: list[dict], work: Path, vet_people=None, vet_topic=None,
            max_people_photos: int = 4, use_places: bool = False) -> list[dict]:
    """장면 계획 → 실제 자료. 장면마다 {kind, file, shots, credit, label, emoji_file, big, sub, items}.
    shots: 그 장면에 번갈아 보여 줄 사진들(최대 PER_SCENE장, 첫 장 = file).
    사진을 못 구한 장면은 emoji로 바꾼다. emoji 그림도 없으면 글자(이모지 문자)로 보여 준다."""
    work.mkdir(parents=True, exist_ok=True)
    scenes = [dict(s) for s in plan["scenes"]]
    print("  장면 계획: " + ", ".join(f"{s.get('scene')}={s['kind']}" for s in scenes))
    # 인물 사진
    # 장면마다 그 장면 대본이 말하는 인물(who)의 사진만 넣는다. 다른 인물 사진으로 채우지 않는다.
    person_idx = [i for i, s in enumerate(scenes) if s["kind"] == "person"]
    wants = {i: match_person(scenes[i].get("who", ""), people) for i in person_idx}
    need = [pp for pp in people if any(w is pp for w in wants.values())]
    found = []
    if need:
        try:
            found = [m for m in media.gather(need, work / "people", max_people_photos, 0, vet=vet_people)
                     if m.kind == "photo"]
        except Exception as e:
            print(f"  인물 사진 실패: {e}")
    used = set()
    for i in person_idx:
        pp = wants[i]
        key = (pp or {}).get("name_ko") or (pp or {}).get("name_en", "")
        mine = [j for j, m in enumerate(found) if pp is not None and m.person == key]
        fresh = [j for j in mine if j not in used]
        if not fresh:
            print(f"  사진 대신 이모지 [{scenes[i].get('scene')}]: 인물 '{scenes[i].get('who')}' 남은 사진 없음 (찾은 {len(mine)}장)")
            scenes[i]["kind"] = scenes[i].get("fallback") or "emoji"
            continue
        pick = (fresh + [j for j in mine if j not in fresh])[:PER_SCENE]
        used.update(pick)
        shots = [_shot(found[j].path, found[j].credit(), "", found[j].title, found[j].page) for j in dict.fromkeys(pick)]
        scenes[i].update(shots[0], shots=shots)
    # 자료 사진: 장면마다 후보 3장 → 한 번에 검수 → 장면별 첫 통과분
    # use_places: 장면에 실제 이름(place)이 있으면 바로 그 장소·사물의 사진을 먼저 놓는다 (places.py)
    cands, owner, wants_txt = [], [], []
    for i, s in enumerate(scenes):
        if s["kind"] != "photo" or not s.get("query_en"):
            if s["kind"] == "photo":
                s["kind"] = "emoji"
            continue
        real = [dict(it, place=s["place"]) for it in places.candidates(s["place"], bool(plan.get("abroad")))] \
            if use_places and s.get("place") else []
        topic = [dict(it, want=s["query_en"]) for it in topic_candidates(s["query_en"])]
        # 첫 화면은 예비 검색어(hook_alt_en)로도 찾는다: 긴 검색어는 결과가 0장인 일이 잦다 (12-25 pilot)
        for q in (plan.get("hook_alt_en") or [])[:3] if s.get("scene") == "hook" else []:
            seen = {x["thumb"] for x in topic}
            topic += [dict(it, want=q) for it in topic_candidates(q) if it["thumb"] not in seen]
        for k, it in enumerate(real + topic[:12]):
            path = work / f"t{i}_{k}.jpg"
            if media._download(it["thumb"], path):
                cands.append((path, it))
                owner.append(i)
                wants_txt.append(f"실제 '{it['place']}'의 모습, 파일 제목: {it['title']}" if it.get("place")
                                 else it["want"])
    ok = set(range(len(cands)))
    if cands and vet_topic:
        try:
            ok = vet_topic([p for p, _ in cands], wants_txt)
        except Exception as e:
            print(f"  자료 사진 검수 실패 → 사진 없이: {e}")
            ok = set()
    for i, s in enumerate(scenes):
        if s["kind"] != "photo":
            continue
        picks = [(p, it) for j, ((p, it), o) in enumerate(zip(cands, owner)) if o == i and j in ok][:PER_SCENE]
        if picks:
            shots = [_shot(p, f"{it['artist']} · {it['license']} · {it['source']}".strip(" ·"), "자료 사진",
                           it["title"], it["page"]) for p, it in picks]
            for sh, (_, it) in zip(shots, picks):
                if it.get("place"):
                    sh["label"] = f"{it['place']} · 자료 사진"
            s.update(shots[0], shots=shots)
        else:
            print(f"  사진 대신 이모지 [{s.get('scene')}]: '{s.get('query_en')}' 후보 {owner.count(i)}장, 검수 통과 0장")
            s["kind"] = "emoji"
    # 이모지 그림 (모든 장면에 받아 둔다: 숫자·목록 장면에도 작게 쓴다)
    for s in scenes:
        if s.get("emoji"):
            s["emoji_file"] = emoji_png(s["emoji"], work)
    return scenes


def credits(scenes: list[dict]) -> str:
    lines = [f"- {x.get('title', '').removeprefix('File:')} — {x['credit']} — {x.get('page', '')}"
             for s in scenes if s["kind"] in ("photo", "person")
             for x in (s.get("shots") or [s]) if x.get("credit")]
    if not lines:
        return ""
    return "사진 출처 (재사용 허락된 자료, 자료 사진은 실제 사건 사진이 아님):\n" + "\n".join(dict.fromkeys(lines))
