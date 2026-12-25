"""새 숏츠 방식(HyperFrames + 장면별 그림) 시범 렌더링. 업로드·DB 기록 없이 videos/pilot/ 에 mp4만 만든다.

python -m pipeline.pilot <slug> [<slug> ...] [--fake-writer]
"""
import argparse
import json
import subprocess
import time
from pathlib import Path

from . import cards, db, motion, tts, visuals
from .config import load_config
from .run import _writer
from .shorts import VIDEO_DIR, pick_theme
from .write import SCENES

OUT = VIDEO_DIR / "pilot"
BAND = ""


def sheet(mp4: Path, out: Path, n: int = 10) -> None:
    """장면 확인용 프레임 모음(5×2)."""
    dur = tts.duration(mp4)
    fps = n / max(1.0, dur)
    subprocess.run([tts.FFMPEG, "-y", "-loglevel", "error", "-i", str(mp4), "-vf",
                    f"fps={fps:.4f},scale=270:-1,tile=5x2", "-frames:v", "1", str(out)], check=False)


def make(conn, cfg, slug: str, writer, report: dict) -> None:
    story = dict(conn.execute("SELECT * FROM stories WHERE slug = ?", (slug,)).fetchone())
    sh = json.loads(story["shorts"])
    if BAND:                     # 시범용 두 줄 제목 덮어쓰기 ("첫 줄|둘째 줄")
        l1, _, l2 = BAND.partition("|")
        sh["band"] = {"text": l1, "line2": l2, "hot": ""}
    s = cfg["shorts"]
    work = OUT / f"_{slug}"
    work.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    parts = []
    for i, k in enumerate(SCENES):
        sc = sh["scenes"][k]
        audio = work / f"{i}.mp3"
        secs, words = tts.speak_words(sc["narration"], audio, s["tts_provider"], s["voice"])
        parts.append({"audio": audio, "secs": secs + 0.3, "words": words, "headline": sc["headline"],
                      "narration": sc["narration"]})
    people = sh.get("people") or []
    plan = writer.plan_visuals({"category": story["category"], "title": story["title"], "shorts": sh,
                                "body_md": story["body_md"][:2500]}, bool(people),
                               places=bool(s.get("place_photos")), photo_first=bool(s.get("photo_first")))
    by = {p["scene"]: p for p in plan["scenes"]}
    plan = {"scenes": [by.get(k) or {"scene": k, "kind": "emoji", "query_en": "", "emoji": "✨", "big": "",
                                     "sub": "", "items": []} for k in SCENES],
            "abroad": bool(plan.get("abroad")), "hook_alt_en": plan.get("hook_alt_en") or []}
    vet_people = getattr(writer, "vet_photos", None)
    if s.get("photo_first"):
        visuals.open_with_person(plan, sh)
    vt = getattr(writer, "vet_topic_photos", None)
    foreign = bool(plan.get("abroad"))   # 외국에서 일어난 이슈면 외국 풍경 자료 사진 허용
    scenes = visuals.resolve(plan, people, work / "vis", vet_people=vet_people,
                             vet_topic=(lambda p, w: vt(p, w, foreign_ok=foreign)) if vt else None,
                             use_places=bool(s.get("place_photos")))
    t1 = time.time()
    theme = cards.THEMES[pick_theme(slug)]
    proj = work / "project"
    total = motion.build(proj, story, sh, scenes, parts, theme, cfg["site"]["title"])
    out = OUT / f"{slug}.mp4"
    motion.render(proj, out)
    t2 = time.time()
    sheet(out, OUT / f"{slug}_sheet.jpg")
    report[slug] = {"category": story["category"], "seconds": round(total, 1),
                    "prepare_sec": round(t1 - t0), "render_sec": round(t2 - t1),
                    "words_timed": sum(1 for p in parts if p["words"]),
                    "plan": plan["scenes"],
                    "resolved": [{"kind": x["kind"], "credit": x.get("credit", ""), "label": x.get("label", ""),
                                  "emoji_png": bool(x.get("emoji_file"))} for x in scenes],
                    "credits": visuals.credits(scenes)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("slugs", nargs="+")
    ap.add_argument("--fake-writer", action="store_true")
    ap.add_argument("--band", default="", help="시범용 두 줄 제목: 첫 줄|둘째 줄 (모든 slug에 적용)")
    ap.add_argument("--photo-first", action="store_true", help="첫 화면 사진 실험을 켜고 만들기 (config photo_first)")
    a = ap.parse_args()
    global BAND
    BAND = a.band
    cfg = load_config()
    if a.photo_first:
        cfg["shorts"]["photo_first"] = True
    conn = db.connect()
    writer = _writer(cfg, a.fake_writer)
    OUT.mkdir(parents=True, exist_ok=True)
    report = {}
    for slug in a.slugs:
        try:
            make(conn, cfg, slug, writer, report)
        except Exception as e:  # noqa: BLE001
            report[slug] = {"error": str(e)[-3000:]}
        print(json.dumps(report[slug], ensure_ascii=False, indent=1, default=str)[:4000])
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
