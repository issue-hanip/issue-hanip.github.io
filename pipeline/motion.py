"""HyperFrames(HTML+GSAP → 크롬 녹화 → mp4)로 숏츠를 만든다 (시범).

화면 구성 (1080×1920, 12-03 사용자 벤치마킹: SBS 뉴스 릴스 — 두 줄 제목·계속 바뀌는 화면·깔끔한 자막):
- 위 500px: 고정 두 줄 제목 (첫 줄 강조색 = 단서, 둘째 줄 흰색 = 상황). 장식 없이 크게
- 가운데 1100px: 장면별 그림 — 인물 사진 / 자료 사진(장면마다 2장 번갈아, Ken Burns) / 3D 이모지 / 큰 숫자 / 체크리스트
  + 아래쪽에 반투명 상자 자막(최대 두 줄, 문장 단위)
- 아래 320px: 채널 이름, 안내 문구, 진행 막대
렌더: npx hyperframes render (무료, Apache 2.0). Node 22 + 크롬 + FFmpeg 필요 (GitHub Actions 기본 제공).
"""
import html
import json
import re
import shutil
import subprocess
from pathlib import Path

from . import cards

HF_VERSION = "0.9.72"
ASSETS = Path(__file__).parent / "motion_assets"
W, H, MY0, MH = 1080, 1920, 500, 1100
LABEL = {"트렌드": "트렌드", "꿀팁": "꿀팁"}
# 렌더 서버(우분투)에 설치된 무료 글꼴을 프로젝트에 넣어 @font-face로 선언한다 (렌더러가 글꼴을 확실히 쓰게)
NANUM = "/usr/share/fonts/truetype/nanum/"
SYSTEM_FONTS = [("NanumGothic", next((NANUM + f for f in ("NanumGothicExtraBold.ttf", "NanumSquareEB.ttf", "NanumGothicBold.ttf",
                                                         "NanumBarunGothicBold.ttf") if Path(NANUM + f).exists()), "")),
                ("NotoEmoji", "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf")]


def _e(s) -> str:
    return html.escape(str(s or ""), quote=True)


def band_size(text: str, base: int = 100, room: int = 980) -> int:
    """제목 한 줄 글자 크기: 가로 room px 안에 한 줄로 (한글 1, 숫자·부호·공백 0.5칸으로 셈)."""
    units = sum(0.5 if (ch.isdigit() or ch in " .,·%!?\"'~") else 1.0 for ch in text.strip()) or 1
    return max(60, min(base, int(room / units)))


def _norm(s: str) -> str:
    return "".join(ch for ch in s if ch.isalnum())


def _align(words: list, toks: list[str], secs: float) -> list[tuple[float, str]]:
    """대본 단어마다 시작 시각을 붙인다. words=[(시작초, 길이초, 글자)]."""
    times: list[float | None] = [None] * len(toks)
    norm = [_norm(t) for t in toks]
    j = 0
    for t, _d, text in words:
        w = _norm(text)
        for k in range(j, min(j + 4, len(toks))):
            if w and norm[k] == w:
                times[k] = t
                j = k + 1
                break
    if times and times[0] is None:
        times[0] = 0.0 if words is None or not words else min(words[0][0], secs)
    i = 0
    while i < len(toks):
        if times[i] is not None:
            i += 1
            continue
        a = i - 1
        b = i
        while b < len(toks) and times[b] is None:
            b += 1
        end = times[b] if b < len(toks) else max(times[a], secs - 0.3)
        span = [len(toks[k]) + 1 for k in range(a, b)]
        tot = sum(span) or 1
        acc = 0
        for k in range(a + 1, b):
            acc += span[k - 1 - a]
            times[k] = times[a] + (end - times[a]) * acc / tot
        i = b
    return [(times[k], toks[k]) for k in range(len(toks))]


def caption_chunks(words: list | None, narration: str, secs: float, size: int = 22) -> list[dict]:
    """자막 묶음 [{t0, t1, words:[(t, text)]}]. 단어 시각이 없으면 글자 수 비율로 추정."""
    if not words:
        toks = narration.split()
        tot = sum(len(t) + 1 for t in toks) or 1
        acc, words = 0.0, []
        for t in toks:
            words.append((acc / tot * (secs - 0.3), 0.2, t))
            acc += len(t) + 1
    # 화면 글자는 늘 대본 단어로 쓴다(문장부호 포함). edge-tts 단어는 시각만 빌린다:
    # 날짜·숫자 앞뒤에서 edge가 '1월 10일. 전', '일. 전도연의'처럼 겹치고 깨진 단어를 주는 일이 있어(12-08)
    # 대본 단어와 글자가 같은 것만 시각을 맞추고, 나머지는 앞뒤 맞춘 단어 사이를 글자 수 비율로 나눈다.
    toks = narration.split()
    out, cur, n = [], [], 0
    for t, disp in _align(words, toks, secs):
        # '5천7백여 / 곳을'처럼 숫자와 뒤따르는 단위·조사가 갈리지 않게, 숫자로 끝난 단어 뒤 짧은 단어는 붙인다(12-09)
        keep = (len(disp) <= 3 and re.search(r"\d[\d,.]*[천백만억조]?여?$", cur[-1][1]) is not None
                and n + len(disp) <= size + 6) if cur else False
        if cur and not keep and (n + len(disp) > size or re.search(r"[.?!…]$", cur[-1][1])):
            out.append(cur)
            cur, n = [], 0
        cur.append((t, disp))
        n += len(disp) + 1
    if cur:
        out.append(cur)
    chunks = []
    for i, c in enumerate(out):
        t1 = out[i + 1][0][0] if i + 1 < len(out) else secs
        chunks.append({"t0": max(0.0, c[0][0] - 0.05), "t1": t1, "words": c})
    return chunks


def _parse_number(big: str):
    """'2만원' → (2, '', '만원'), '25%' → (25, '', '%'), '8.7억' → (8.7, '', '억'). 숫자가 없으면 None."""
    m = re.match(r"^(\D*?)(\d[\d,]*(?:\.\d+)?)(.*)$", big.strip())
    if not m:
        return None
    pre, num, suf = m.groups()
    val = float(num.replace(",", ""))
    dec = len(num.split(".")[1]) if "." in num else 0
    return pre, val, suf, dec, "," in num


_NO_COUNT = re.compile(r"^\s*(년|월|일|시|분|초|위|회|차|등|호|번째|세|살|기|대)")


def _counts_up(suf: str, val: float) -> bool:
    """날짜·시각·순위·나이처럼 0부터 세면 엉뚱한 값('11일'이 '7일')이 잠깐 보이는 숫자는 세지 않는다(12-11)."""
    return not _NO_COUNT.match(suf or "") and not (1900 <= val <= 2100 and not suf.strip().startswith(("만", "억", "원", "명", "%")))


def _big_size(big: str, base: int = 230, room: int = 760) -> int:
    """큰 숫자 글자 크기. 한 줄(가로 room px, 오른쪽 위 이모지 자리 제외)에 들어가게 줄인다.
    '184억5천만원'처럼 긴 값이 화면 밖으로 넘치거나 두 줄로 꺾이고 이모지와 겹치던 문제(11-27)."""
    units = sum(0.62 if (ch.isdigit() or ch in ".,%") else 1.0 for ch in big.strip())
    if units * base <= room:
        return base
    return max(110, int(room / units))


def build(project: Path, story: dict, sh: dict, scenes: list[dict], parts: list[dict], theme: dict,
          site_title: str) -> float:
    """project 폴더에 index.html과 자료를 만든다. parts[i] = {audio, secs, words, headline, narration}."""
    if project.exists():
        shutil.rmtree(project)
    (project / "assets").mkdir(parents=True)
    for f in ASSETS.iterdir():
        shutil.copy(f, project / "assets" / f.name)
    faces = []
    for fam, path in SYSTEM_FONTS:
        if path and Path(path).exists():
            shutil.copy(path, project / "assets" / Path(path).name)
            faces.append(f'@font-face {{ font-family: "{fam}"; src: url("assets/{Path(path).name}"); }}')
    band = sh.get("band") or {"text": sh["title"][:16], "hot": ""}
    hot = band.get("hot", "")
    th = theme
    bg = "rgb({},{},{})".format(*th["bg"])
    stripe = "rgb({},{},{})".format(*th["stripe"])
    cat = story["category"]

    body, js, offset = [], [], 0.0
    for i, (sc, p) in enumerate(zip(scenes, parts)):
        secs = p["secs"]
        sid = f"s{i}"
        shutil.copy(p["audio"], project / "assets" / f"{i}.mp3")
        body.append(f'<audio id="a{i}" src="assets/{i}.mp3" data-start="{offset:.3f}" '
                    f'data-duration="{secs:.3f}" data-volume="1"></audio>')
        inner = []
        kind = sc["kind"]
        ef = sc.get("emoji_file")
        if ef:
            shutil.copy(ef, project / "assets" / Path(ef).name)
        emoji_tag = (f'<img class="emo" src="assets/{Path(ef).name}">' if ef
                     else f'<div class="emo txt">{_e(sc.get("emoji") or "✨")}</div>')
        if kind in ("photo", "person") and sc.get("file"):
            shots = sc.get("shots") or [sc]
            n = len(shots)
            seg = secs / n
            for k, sh_ in enumerate(shots):
                name = f"m{i}_{k}{Path(sh_['file']).suffix or '.jpg'}"
                shutil.copy(sh_["file"], project / "assets" / name)
                pid = f"{sid}p{k}"
                inner.append(f'<div class="shot" id="{pid}"><img class="photo" src="assets/{name}">'
                             + (f'<div class="tag">{_e(sh_["label"])}</div>' if sh_.get("label") else "")
                             + (f'<div class="credit">{_e(sh_["credit"])}</div>' if sh_.get("credit") else "")
                             + '</div>')
                t0 = offset + k * seg
                pan = 40 if (i + k) % 2 else -40
                js.append(f'tl.fromTo("#{pid} .photo",{{scale:1.05,x:{-pan}}},{{scale:1.18,x:{pan},duration:{seg + 0.4:.2f},ease:"none"}},{t0:.3f});')
                if k:   # 다음 사진이 겹쳐 나타남
                    js.append(f'tl.fromTo("#{pid}",{{opacity:0}},{{opacity:1,duration:0.35,immediateRender:true}},{t0:.3f});')
            inner.append('<div class="shade"></div>')
        elif kind == "number" and sc.get("big"):
            num = _parse_number(sc["big"])
            inner.append(f'<div class="orbs"><i></i><i></i><i></i></div>{emoji_tag.replace("emo", "emo side", 1)}')
            inner.append(f'<div class="big" id="{sid}n" style="font-size:{_big_size(sc["big"])}px">{_e(sc["big"])}</div>'
                         f'<div class="sub" id="{sid}s">{_e(sc.get("sub"))}</div>')
            js.append(f'tl.from("#{sid}n",{{scale:0.3,opacity:0,duration:0.5,ease:"back.out(2)"}},{offset + 0.15:.3f});')
            if num and _counts_up(num[2], num[1]):
                pre, val, suf, dec, comma = num
                fmt = ('s=Number(s).toLocaleString("en-US",{minimumFractionDigits:%d});' % dec) if comma else ""
                js.append(
                    f'(function(){{const o={{v:0}},el=document.querySelector("#{sid}n");'
                    f'tl.to(o,{{v:{val},duration:{min(1.6, secs * 0.5):.2f},ease:"power2.out",onUpdate:function(){{'
                    f'let s=o.v.toFixed({dec});{fmt}'
                    f'el.textContent={json.dumps(pre)}+s+{json.dumps(suf)};}}}},{offset + 0.15:.3f});}})();')
            js.append(f'tl.from("#{sid}s",{{y:60,opacity:0,duration:0.4}},{offset + 0.6:.3f});')
            js.append(f'tl.to("#{sid}n",{{scale:1.06,duration:0.6,yoyo:true,repeat:{max(1, int(secs / 0.6) - 2)},ease:"sine.inOut"}},{offset + 1.0:.3f});')
        elif kind == "list" and sc.get("items"):
            inner.append(f'<div class="orbs"><i></i><i></i><i></i></div>{emoji_tag.replace("emo", "emo top", 1)}')
            items = "".join(f'<li id="{sid}i{k}"><b>✓</b><span>{_e(t)}</span></li>' for k, t in enumerate(sc["items"]))
            inner.append(f'<ul class="list">{items}</ul>')
            step = max(0.5, (secs - 1.0) / max(1, len(sc["items"])))
            for k in range(len(sc["items"])):
                js.append(f'tl.from("#{sid}i{k}",{{x:700,opacity:0,duration:0.45,ease:"power3.out"}},{offset + 0.3 + k * step:.3f});')
                js.append(f'tl.from("#{sid}i{k} b",{{scale:0,rotation:-90,duration:0.35,ease:"back.out(3)"}},{offset + 0.6 + k * step:.3f});')
        else:  # emoji (사진을 못 구한 장면 포함)
            inner.append(f'<div class="orbs"><i></i><i></i><i></i></div><div class="ring"></div>{emoji_tag.replace("emo", "emo hero", 1)}')
            js.append(f'tl.from("#{sid} .hero",{{scale:0,rotation:-35,duration:0.7,ease:"back.out(1.8)"}},{offset + 0.05:.3f});')
            js.append(f'tl.to("#{sid} .hero",{{y:-40,rotationY:18,duration:1.1,yoyo:true,repeat:{max(1, int(secs / 1.1))},ease:"sine.inOut"}},{offset + 0.75:.3f});')
            js.append(f'tl.fromTo("#{sid} .ring",{{scale:0.6,opacity:0.9}},{{scale:1.5,opacity:0,duration:1.4,repeat:{max(1, int(secs / 1.4))},ease:"power1.out"}},{offset:.3f});')
        js.append(f'tl.fromTo("#{sid} .orbs i",{{y:0}},{{y:-120,x:(k)=>[60,-70,40][k%3],duration:{secs:.2f},stagger:0.2,ease:"sine.inOut"}},{offset:.3f});')
        # 자막
        caps = []
        for k, ch in enumerate(caption_chunks(p.get("words"), p["narration"], secs)):
            cid = f"{sid}c{k}"
            caps.append(f'<div class="cap" id="{cid}"><span>{_e(" ".join(t for _t, t in ch["words"]))}</span></div>')
            js.append(f'tl.set("#{cid}",{{autoAlpha:1}},{offset + ch["t0"]:.3f});')
            js.append(f'tl.set("#{cid}",{{autoAlpha:0}},{offset + ch["t1"]:.3f});')
        # 장면 전환: 짧은 겹침 (번쩍임·닦아내기 없이)
        if i:
            js.append(f'tl.from("#{sid}",{{opacity:0,duration:0.25,ease:"none"}},{offset:.3f});')
        body.append(f'<section class="clip scene" id="{sid}" data-start="{offset:.3f}" data-duration="{secs:.3f}" '
                    f'data-track-index="1">{"".join(inner)}<div class="caps">{"".join(caps)}</div></section>')
        offset += secs
    total = offset

    # 위 띠: 두 줄 (첫 줄 강조색, 둘째 줄 흰색). 둘째 줄이 없는 옛 원고는 한 줄 + 강조어
    l1, l2 = band.get("text", ""), band.get("line2", "")
    if l2:
        t = (f'<div class="l1" style="font-size:{band_size(l1)}px">{_e(l1)}</div>'
             f'<div class="l2" style="font-size:{band_size(l2)}px">{_e(l2)}</div>')
    else:
        t = _e(l1)
        if hot and _e(hot) in t:
            t = t.replace(_e(hot), f'<em>{_e(hot)}</em>', 1)
        t = f'<div class="l2" style="font-size:{band_size(l1)}px">{t}</div>'
    js.insert(0, 'tl.from("#bandt",{y:-40,opacity:0,duration:0.4,ease:"power3.out"},0);')
    js.append(f'tl.fromTo("#prog",{{scaleX:0}},{{scaleX:1,duration:{total:.2f},ease:"none"}},0);')

    css = f"""
@font-face {{ font-family: "BHS"; src: url("assets/BlackHanSans-Regular.ttf"); }}
{chr(10).join(faces)}
* {{ box-sizing: border-box; margin: 0; padding: 0 }}
body {{ background: #000; }}
#root {{ position: relative; width: {W}px; height: {H}px; overflow: hidden; background: {bg};
  font-family: "NanumGothic", sans-serif; color: {th['text']} }}
.clip {{ position: absolute }}
#top {{ position: absolute; left: 0; top: 0; width: {W}px; height: {MY0}px; background: #0d1626; z-index: 5;
  display: flex; flex-direction: column; align-items: center; justify-content: flex-end; padding: 60px 40px 44px }}
#bandt {{ font-family: "BHS"; line-height: 1.18; text-align: center; color: #fff; white-space: nowrap }}
#bandt .l1 {{ color: {th['accent']} }}
#bandt em {{ font-style: normal; color: {th['accent']} }}
.scene {{ left: 0; top: {MY0}px; width: {W}px; height: {MH}px; overflow: hidden; z-index: 1;
  background: radial-gradient(circle at 50% 40%, {stripe}, {bg} 70%) }}
.shot {{ position: absolute; inset: 0; overflow: hidden }}
.photo {{ position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; object-position: 50% 30% }}
.shade {{ position: absolute; inset: 0; background: linear-gradient(180deg, rgba(0,0,0,0) 70%, rgba(0,0,0,.45) 100%) }}
.tag {{ position: absolute; left: 30px; top: 28px; background: rgba(0,0,0,.65); color: #fff; font-size: 30px;
  padding: 6px 16px; border-radius: 8px; font-weight: 700 }}
.credit {{ position: absolute; right: 22px; top: 32px; max-width: 560px; color: rgba(255,255,255,.85); font-size: 22px;
  text-align: right; text-shadow: 0 0 6px #000 }}
.orbs i {{ position: absolute; display: block; border-radius: 50%; filter: blur(40px); opacity: .55 }}
.orbs i:nth-child(1) {{ width: 380px; height: 380px; left: -60px; top: 120px; background: {th['accent']} }}
.orbs i:nth-child(2) {{ width: 300px; height: 300px; right: -40px; top: 420px; background: {th['hot']} }}
.orbs i:nth-child(3) {{ width: 240px; height: 240px; left: 420px; top: 640px; background: {th['muted']} }}
.ring {{ position: absolute; left: 240px; top: 110px; width: 600px; height: 600px; border-radius: 50%;
  border: 10px solid {th['accent']} }}
.emo {{ position: absolute; filter: drop-shadow(0 30px 40px rgba(0,0,0,.45)) }}
.emo.txt {{ font-family: "NotoEmoji", sans-serif; text-align: center }}
.emo.hero {{ left: 260px; top: 110px; width: 560px; height: 560px; font-size: 460px; line-height: 560px }}
.emo.side {{ right: 60px; top: 60px; width: 240px; height: 240px; font-size: 200px; line-height: 240px; transform: rotate(12deg) }}
.emo.top {{ left: 50px; top: 40px; width: 200px; height: 200px; font-size: 170px; line-height: 200px; transform: rotate(-10deg) }}
.big {{ position: absolute; left: 0; right: 0; top: 230px; text-align: center; font-family: "BHS"; font-size: 230px; white-space: nowrap;
  color: {th['accent']}; text-shadow: 0 12px 0 rgba(0,0,0,.35) }}
.sub {{ position: absolute; left: 0; right: 0; top: 520px; text-align: center; font-size: 64px; font-weight: 800 }}
.list {{ position: absolute; left: 80px; right: 80px; top: 270px; list-style: none; display: grid; gap: 34px }}
.list li {{ display: flex; align-items: center; gap: 28px; background: rgba(255,255,255,.12); border-radius: 26px;
  padding: 26px 34px; font-size: 62px; font-weight: 800; border: 3px solid rgba(255,255,255,.18) }}
.list li b {{ display: inline-grid; place-items: center; width: 84px; height: 84px; border-radius: 50%;
  background: {th['accent']}; color: #111; font-size: 52px; flex: none }}
.caps {{ position: absolute; left: 90px; right: 90px; bottom: 70px; height: 240px; z-index: 3 }}
.cap {{ position: absolute; left: 0; right: 0; bottom: 0; text-align: center; visibility: hidden; opacity: 0 }}
.cap span {{ display: inline-block; max-width: 900px; background: rgba(10,14,24,.78); color: #fff; font-size: 60px;
  font-weight: 800; line-height: 1.32; padding: 14px 30px; border-radius: 10px; word-break: keep-all }}
#bottom {{ position: absolute; left: 0; right: 0; top: {MY0 + MH}px; bottom: 0; background: #0d1626; z-index: 4;
  display: flex; flex-direction: column; align-items: center; padding-top: 44px; gap: 12px }}
#bottom b {{ font-family: "BHS"; font-size: 54px; color: #fff; letter-spacing: 2px }}
#bottom b i {{ font-style: normal; color: {th['accent']} }}
#foot {{ font-size: 26px; color: rgba(255,255,255,.6) }}
#progbar {{ position: absolute; left: 0; bottom: 0; width: {W}px; height: 14px; background: rgba(255,255,255,.12); z-index: 4 }}
#prog {{ width: 100%; height: 100%; background: {th['hot']}; transform-origin: 0 50% }}
"""
    doc = f"""<!doctype html>
<html lang="ko"><head><meta charset="UTF-8"><meta name="viewport" content="width={W}, height={H}">
<script src="assets/gsap.min.js"></script><style>{css}</style></head>
<body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{total:.3f}" data-width="{W}" data-height="{H}" data-fps="30">
<div id="top"><div id="bandt">{t}</div></div>
{chr(10).join(body)}
<div id="bottom"><b>{_e(site_title)} <i>·</i> {_e(LABEL.get(cat, cat))}</b>
<div id="foot">보도된 내용을 정리했습니다 · 의혹은 확정된 사실이 아닙니다</div></div>
<div id="progbar"><div id="prog"></div></div>
</div>
<script>
window.__timelines = window.__timelines || {{}};
const tl = gsap.timeline({{ paused: true }});
{chr(10).join(js)}
window.__timelines.main = tl;
</script>
</body></html>"""
    (project / "index.html").write_text(doc, encoding="utf-8")
    return total


def render(project: Path, out: Path, timeout: int = 1500) -> None:
    npx = shutil.which("npx") or "npx"
    lint = subprocess.run([npx, "--yes", f"hyperframes@{HF_VERSION}", "lint", str(project)],
                          capture_output=True, text=True, timeout=300)
    print("  hyperframes lint:", (lint.stdout + lint.stderr)[:6000])
    proc = subprocess.run([npx, "--yes", f"hyperframes@{HF_VERSION}", "render", str(project), "--output", str(out),
                           "--fps", "30", "--quality", "standard"], capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0 or not out.exists():
        raise RuntimeError("hyperframes render 실패: " + (proc.stdout + proc.stderr)[-3000:])
    print("  hyperframes render:", (proc.stdout + proc.stderr)[-800:])
