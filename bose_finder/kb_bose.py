"""KB차차차 SM3/SM5 BOSE 후보 수집기 (사용자 PC에서 실행).

사용법:
    python kb_bose.py            # SM3, SM5 순서대로
    python kb_bose.py --max-cars 150

동작:
 1) 브라우저가 열리면 직접 '르노코리아 > SM3 > (세대 선택)'까지 검색해 목록을 띄우고,
    터미널에 모델명(SM3 등)을 입력 후 Enter. 세대/모델마다 반복, 끝나면 빈 Enter.
 2) 주소의 makerCode/classCode/carCode/modelCode 로 실제 목록 API(list.empty)를
    페이지별로 불러 매물 번호를 모읍니다. ('최근 본 차', 광고 링크가 섞이지 않음)
 3) LPG/디젤/전기/택시, 2009년 미만, PE 등급은 목록 단계에서 제외합니다.
 4) 매물 상세를 열어 본문에서 BOSE/보스 문구를 찾고 사진 주소를 모읍니다.
 5) kb_bose_results.csv 와 kb_review.html(사진 갤러리)을 만듭니다.
    kb_review.html 을 열어 문짝 스피커의 BOSE 은색 엠블럼을 눈으로 확인하세요.
"""
import argparse
import csv
import html
import json
import random
import time
import re
import sys
from urllib.parse import urlparse, parse_qsl

from playwright.sync_api import sync_playwright

BASE = "https://www.kbchachacha.com"
LIST_URL = BASE + "/public/search/list.empty"
DETAIL_URL = BASE + "/public/car/detail.kbc?carSeq={}"

EXCLUDE_RE = re.compile(r"LPG|LPi|엘피|디젤|전기|택시|EV", re.I)
GRADE_RE = re.compile(r"(?<![A-Za-z])(LE|RE)(?![A-Za-z])")
PE_RE = re.compile(r"(?<![A-Za-z])PE(?![A-Za-z])")
BOSE_RE = re.compile(r"보스|bose", re.I)
BAD_IMG = re.compile(r"banner|logo|icon|noimage|no_image|btn|/common/|sprite|blank|loading", re.I)


def params_from_url(url):
    frag = urlparse(url).fragment  # '!?page=1&makerCode=...'
    q = frag.split("?", 1)[1] if "?" in frag else urlparse(url).query
    return {k: v for k, v in parse_qsl(q) if k != "page"}


def year_ok(text):
    m = re.search(r"(?<!\d)(\d{2})\s*년", text)
    if m:
        yy = int(m.group(1))
        year = 2000 + yy if yy < 80 else 1900 + yy
        return year >= 2009
    m = re.search(r"(20\d{2})", text)
    if m:
        return int(m.group(1)) >= 2009
    return True


def fetch_list(lp, params, max_pages=80):
    found = {}
    for pg in range(1, max_pages + 1):
        q = "&".join([f"page={pg}"] + [f"{k}={v}" for k, v in params.items()])
        lp.goto(f"{LIST_URL}?{q}", wait_until="domcontentloaded")
        lp.wait_for_timeout(600)
        items = lp.evaluate(
            """() => {
              const out = {};
              document.querySelectorAll('a[href*="carSeq="]').forEach(a => {
                const m = a.href.match(/carSeq=(\\d+)/); if (!m) return;
                let el = a, txt = '';
                for (let i = 0; i < 6 && el; i++) {
                  el = el.parentElement;
                  if (el && el.innerText && el.innerText.length > 30) { txt = el.innerText; break; }
                }
                const prev = out[m[1]] || '';
                out[m[1]] = (txt.length > prev.length ? txt : prev).replace(/\\s+/g, ' ').slice(0, 400);
              });
              return out;
            }"""
        )
        new = {k: v for k, v in items.items() if k not in found}
        print(f"   page {pg}: 링크 {len(items)}개, 새 매물 {len(new)}개")
        if pg == 1 and not items:
            body = (lp.evaluate("document.body ? document.body.innerText : ''") or "")[:150]
            print(f"   !! 목록이 비어 있습니다. 응답 내용: {body!r}")
            print("   -> KB가 일시 차단했을 수 있습니다. 5~10분 쉰 뒤 다시 실행하세요.")
        if not new:
            break
        found.update(new)
    return found


def scrape_detail(page, seq):
    page.goto(DETAIL_URL.format(seq), wait_until="domcontentloaded")
    try:
        page.wait_for_selector("img[src*='/IMG/carimg/']", timeout=4000)
    except Exception:  # noqa: BLE001
        page.wait_for_timeout(300)
    title = page.title()
    text = page.evaluate("document.body.innerText") or ""
    imgs = page.evaluate(
        """() => {
          const s = new Set();
          document.querySelectorAll('img').forEach(i => {
            for (const a of ['src','data-src','data-original','data-lazy']) {
              const v = i.getAttribute(a);
              if (v && /^(https?:)?\\/\\//.test(v)) s.add(v.startsWith('//') ? 'https:' + v : v);
            }
          });
          return [...s];
        }"""
    )
    imgs = [u for u in imgs if "/IMG/carimg/" in u and not BAD_IMG.search(u)]
    if not imgs:  # 보조: 페이지 소스에서 직접 찾기
        src = page.content()
        imgs = list(dict.fromkeys(re.findall(r"https?://img\.kbchachacha\.com/IMG/carimg/[^\"'\s)]+\.jpe?g", src)))
    return title, text, imgs


CACHE = "kb_cache.json"


def load_cache():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {"cars": {}, "done": {}}


def save_cache(c):
    with open(CACHE, "w", encoding="utf-8") as f:
        json.dump(c, f, ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-cars", type=int, default=400)
    ap.add_argument("--cdp", default="http://127.0.0.1:9222", help="내 Chrome 의 디버그 주소")
    ap.add_argument("--all-grades", action="store_true", help="LE/RE 외 등급도 포함")
    ap.add_argument("--refresh", action="store_true", help="저장된 목록을 무시하고 다시 수집")
    ap.add_argument("--keep-pe", action="store_true", help="PE 등급도 포함")
    args = ap.parse_args()

    with sync_playwright() as p:
        try:
            br = p.chromium.connect_over_cdp(args.cdp)
            ctx = br.contexts[0]
            print("내 Chrome(CDP)에 연결했습니다.")
        except Exception as e:  # noqa: BLE001
            print(f"CDP 연결 실패({e}) -> 별도 Chromium 을 엽니다.")
            br = p.chromium.launch(headless=False)
            ctx = br.new_context(locale="ko-KR", viewport={"width": 1280, "height": 720})
        def _block(route):
            r = route.request
            if r.resource_type in ("media", "font") or any(
                    d in r.url for d in ("google", "doubleclick", "facebook", "naver", "kakao")):
                return route.abort()
            return route.continue_()

        page = ctx.new_page()
        page.goto(BASE + "/public/search/main.kbc#!?page=1&makerCode=105", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        classes = page.evaluate(
            """() => {
              const out = {};
              document.querySelectorAll('a[href*="setClassCode"]').forEach(a => {
                const m = a.getAttribute('href').match(/setClassCode\\('(\\d+)'\\)/);
                const t = (a.innerText || '').trim().replace(/\\s+/g, ' ');
                if (m && /^SM[35](?!\\d)/.test(t)) out[m[1]] = t;
              });
              return out;
            }"""
        )
        print("찾은 모델 코드:", classes)
        if not classes:
            print("!! SM3/SM5 코드를 못 찾았습니다. 알려진 SM3(1209)만 사용합니다.")
            classes = {"1209": "SM3"}

        cache = load_cache()
        cars = {k: tuple(v) for k, v in cache.get("cars", {}).items()}
        use_cache = bool(cars) and not args.refresh
        if use_cache:
            print(f"저장된 목록 {len(cars)}대를 사용합니다 (새로 모으려면 --refresh).")
        for code, label in ([] if use_cache else classes.items()):
            params = {"makerCode": "105", "classCode": code}
            print(f"\n[{label}] 목록 수집 (classCode={code})")
            lp = ctx.new_page()
            got = fetch_list(lp, params)
            lp.close()
            kept = skipped = 0
            for seq, txt in got.items():
                if (EXCLUDE_RE.search(txt) or not year_ok(txt) or (not args.keep_pe and PE_RE.search(txt))
                        or (not args.all_grades and not GRADE_RE.search(txt) and not BOSE_RE.search(txt))):
                    skipped += 1
                    continue
                cars.setdefault(seq, (label, txt))
                kept += 1
            print(f"   -> 유지 {kept} / 제외(LPG·디젤·전기·택시·2009 미만·PE) {skipped}")

        if not use_cache:
            cache["cars"] = cars
            save_cache(cache)
        page.close()
        page = ctx.new_page()
        page.route("**/*", _block)  # 광고/폰트/미디어만 차단
        seqs = list(cars)[: args.max_cars]
        print(f"\n상세 확인 대상: {len(seqs)}대")
        rows = []
        fails = 0
        for n, seq in enumerate(seqs, 1):
            label, ltxt = cars[seq]
            if seq in cache["done"]:
                if cache["done"][seq]:
                    rows.append(cache["done"][seq])
                print(f"[{n}/{len(seqs)}] {seq} 이미 확인함 - 건너뜀")
                continue
            title = text = ""
            imgs = []
            ok = False
            for attempt in range(2):
                time.sleep(random.uniform(1.0, 2.0))
                try:
                    title, text, imgs = scrape_detail(page, seq)
                except Exception as e:  # noqa: BLE001
                    print(f"[{n}/{len(seqs)}] {seq} 예외: {e}")
                if len(text) >= 300 and "carSeq=" in page.url:
                    ok = True
                    break
            if not ok:
                fails += 1
                print(f"[{n}/{len(seqs)}] {seq} 열리지 않음 (글자 {len(text)}, 제목 '{title[:30]}', 주소 {page.url[-40:]})")
                if fails >= 3:
                    input("   연속으로 열리지 않습니다. KB가 차단했을 수 있어요. 다른 탭에서 KB 상세 페이지가 "
                          "열리는지 확인하고, 열리면(필요하면 잠시 기다린 뒤) 여기서 Enter: ")
                    fails = 0
                continue
            fails = 0
            if EXCLUDE_RE.search(title) or "가솔린" not in title:
                print(f"[{n}/{len(seqs)}] {seq} 연료 제외: {title[:40]}")
                cache["done"][seq] = None
                save_cache(cache)
                continue
            hit = BOSE_RE.search(text)
            snippet = ""
            if hit:
                s = max(0, hit.start() - 40)
                snippet = text[s: hit.end() + 40].replace("\n", " ")
            row = {
                "carSeq": seq, "모델": label, "제목": title, "목록정보": ltxt,
                "BOSE문구": "Y" if hit else "", "문구주변": snippet,
                "사진수": len(imgs), "링크": DETAIL_URL.format(seq), "imgs": imgs,
            }
            rows.append(row)
            cache["done"][seq] = row
            save_cache(cache)
            print(f"[{n}/{len(seqs)}] {seq} {label} 사진 {len(imgs)}장" + ("  <-- BOSE 문구!" if hit else ""))
            if n == 1:
                with open("kb_detail_sample.html", "w", encoding="utf-8") as f:
                    f.write(page.content())
        page.close()
        br.close()

    rows.sort(key=lambda r: (r["BOSE문구"] != "Y", r["carSeq"]))
    cols = ["carSeq", "모델", "제목", "BOSE문구", "문구주변", "사진수", "목록정보", "링크"]
    with open("kb_bose_results.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    with open("kb_photos.json", "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)
    with open("kb_review.html", "w", encoding="utf-8") as f:
        f.write("<meta charset=utf-8><style>body{font-family:sans-serif}img{height:150px;margin:2px}"
                "section{border-top:2px solid #333;margin:10px 0}.hit{background:#fff3b0}</style>")
        f.write(f"<h2>KB차차차 SM3/SM5 후보 {len(rows)}대 - 문짝 스피커의 BOSE 엠블럼을 확인하세요</h2>")
        for r in rows:
            cls = "hit" if r["BOSE문구"] else ""
            note = ("<b>[본문 BOSE: " + html.escape(r["문구주변"]) + "]</b>") if r["BOSE문구"] else ""
            f.write(f"<section class='{cls}'><b>{html.escape(r['모델'])}</b> "
                    f"<a href='{r['링크']}' target=_blank>{r['carSeq']}</a> "
                    f"{html.escape(r['목록정보'][:160])} {note}<br>")
            for u in r["imgs"][:60]:
                f.write(f"<a href='{html.escape(u)}' target=_blank><img loading=lazy src='{html.escape(u)}'></a>")
            f.write("</section>")
    print(f"\n완료: {len(rows)}대 -> kb_bose_results.csv, kb_review.html")


if __name__ == "__main__":
    sys.exit(main())
