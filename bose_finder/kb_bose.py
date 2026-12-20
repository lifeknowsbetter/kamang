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
import re
import sys
from urllib.parse import urlparse, parse_qsl

from playwright.sync_api import sync_playwright

BASE = "https://www.kbchachacha.com"
LIST_URL = BASE + "/public/search/list.empty"
DETAIL_URL = BASE + "/public/car/detail.kbc?carSeq={}"

EXCLUDE_RE = re.compile(r"LPG|LPi|엘피|디젤|전기|택시|EV", re.I)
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
        if not new:
            break
        found.update(new)
    return found


def scrape_detail(page, seq):
    page.goto(DETAIL_URL.format(seq), wait_until="domcontentloaded")
    page.wait_for_timeout(1200)
    h = page.evaluate("document.body.scrollHeight") or 0
    for y in range(0, min(h, 12000), 700):  # 지연 로딩 사진을 깨운다
        page.evaluate(f"window.scrollTo(0,{y})")
        page.wait_for_timeout(120)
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
    return title, text, imgs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-cars", type=int, default=400)
    ap.add_argument("--keep-pe", action="store_true", help="PE 등급도 포함")
    args = ap.parse_args()

    with sync_playwright() as p:
        br = p.chromium.launch(headless=False)
        ctx = br.new_context(locale="ko-KR", viewport={"width": 1280, "height": 720})
        page = ctx.new_page()
        page.goto(BASE + "/public/search/main.kbc", wait_until="domcontentloaded")

        cars = {}
        while True:
            label = input("\n[검색] 브라우저에서 모델/세대를 선택해 목록이 뜨면 모델명(SM3 또는 SM5)을 "
                          "입력하고 Enter (모두 끝났으면 그냥 Enter): ").strip()
            if not label:
                if cars:
                    break
                print("   아직 모은 매물이 없습니다. 모델을 검색한 뒤 'SM3'처럼 입력하세요.")
                continue
            params = {}
            urls = []
            for pg_ in ctx.pages:
                try:
                    u = pg_.evaluate("location.href")
                except Exception:  # noqa: BLE001
                    u = pg_.url
                urls.append(u)
                if "makerCode" in u:
                    params = params_from_url(u)
                    page = pg_
                    break
            print("   검색 조건:", params)
            if "makerCode" not in params:
                print("   !! 브라우저 주소에서 검색 조건(makerCode)을 못 찾았습니다. 현재 열린 주소:")
                for u in urls:
                    print("     ", u)
                print("   -> 브라우저에서 르노코리아 > SM3 > 세대를 클릭해 목록이 보이게 한 뒤 다시 입력하세요.")
                continue
            lp = ctx.new_page()
            got = fetch_list(lp, params)
            lp.close()
            kept = skipped = 0
            for seq, txt in got.items():
                if EXCLUDE_RE.search(txt) or not year_ok(txt) or (not args.keep_pe and PE_RE.search(txt)):
                    skipped += 1
                    continue
                cars.setdefault(seq, (label, txt))
                kept += 1
            print(f"   -> 유지 {kept} / 제외(LPG·디젤·전기·택시·2009 미만·PE) {skipped}")

        seqs = list(cars)[: args.max_cars]
        print(f"\n상세 확인 대상: {len(seqs)}대")
        rows = []
        for n, seq in enumerate(seqs, 1):
            label, ltxt = cars[seq]
            try:
                title, text, imgs = scrape_detail(page, seq)
            except Exception as e:  # noqa: BLE001
                print(f"[{n}/{len(seqs)}] {seq} 실패: {e}")
                continue
            if len(text) < 300 or "carSeq=" not in page.url:
                print(f"[{n}/{len(seqs)}] {seq} 열리지 않음 - 건너뜀")
                continue
            if EXCLUDE_RE.search(title) or "가솔린" not in title:
                print(f"[{n}/{len(seqs)}] {seq} 연료 제외: {title[:40]}")
                continue
            hit = BOSE_RE.search(text)
            snippet = ""
            if hit:
                s = max(0, hit.start() - 40)
                snippet = text[s: hit.end() + 40].replace("\n", " ")
            rows.append({
                "carSeq": seq, "모델": label, "제목": title, "목록정보": ltxt,
                "BOSE문구": "Y" if hit else "", "문구주변": snippet,
                "사진수": len(imgs), "링크": DETAIL_URL.format(seq), "imgs": imgs,
            })
            print(f"[{n}/{len(seqs)}] {seq} {label} 사진 {len(imgs)}장" + ("  <-- BOSE 문구!" if hit else ""))
            if n == 1:
                with open("kb_detail_sample.html", "w", encoding="utf-8") as f:
                    f.write(page.content())
        br.close()

    rows.sort(key=lambda r: (r["BOSE문구"] != "Y", r["carSeq"]))
    cols = ["carSeq", "모델", "제목", "BOSE문구", "문구주변", "사진수", "목록정보", "링크"]
    with open("kb_bose_results.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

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
