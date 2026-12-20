#!/usr/bin/env python3
"""KB차차차에서 SM3/SM5 BOSE 스피커 차량 후보 찾기 (본인 PC에서 실행).

KB차차차는 클라우드 서버 IP를 차단해서, 브라우저 창을 띄워 사람이 직접 조건을 거는 방식입니다.
  1) 스크립트를 실행하면 크롬(Chromium) 창이 열립니다.
  2) 창에서 제조사 르노코리아(삼성) → 모델 SM3 또는 SM5, 연식 2009년~ 으로 검색하고
     결과 목록 페이지를 1페이지부터 끝까지 넘겨 주세요. (보이는 매물 링크를 자동으로 모읍니다)
     SM3, SM5 둘 다 하려면 이어서 다른 모델도 검색해 페이지를 넘기면 됩니다.
  3) 다 넘겼으면 터미널에서 Enter → 각 매물 상세 페이지의 글·사진을 검사합니다.
판정은 encar_bose.py 와 같습니다: 글에 '보스/BOSE' 문구, 사진에 BOSE 로고(템플릿 매칭).
결과: kb_bose_results.csv

준비: pip install -r requirements.txt playwright && playwright install chromium
실행: python kb_bose.py
"""
import argparse, csv, re, sys, threading
from pathlib import Path

from playwright.sync_api import sync_playwright

import encar_bose as eb  # text 정규식, logo_score 재사용

HERE = Path(__file__).parent
START = "https://www.kbchachacha.com/public/search/main.kbc"
# 상세 페이지 링크에 들어 있는 차량 번호 (예: .../car/detail.kbc?carSeq=12345678)
SEQ_RE = re.compile(r"carSeq=(\d+)")
DETAIL = "https://www.kbchachacha.com/public/car/detail.kbc?carSeq={seq}"


def collect(page, seqs):
    try:
        html = page.content()
    except Exception:
        return
    new = set(SEQ_RE.findall(html)) - seqs
    if new:
        seqs |= new
        print(f"  매물 {len(seqs)}대 수집 (+{len(new)})", flush=True)


def check(page, seq, min_logo):
    url = DETAIL.format(seq=seq)
    try:
        page.goto(url, wait_until="networkidle", timeout=60000)
    except Exception:
        return None
    text = page.inner_text("body")
    hits = sorted({m.group(0) for m in eb.TEXT_RE.finditer(text)})
    title = (page.title() or "").strip()
    # 매물 사진 (아이콘·배너 제외: 실제 표시 크기가 큰 이미지만)
    srcs = page.eval_on_selector_all(
        "img", "els => els.filter(e => e.naturalWidth >= 300).map(e => e.currentSrc || e.src)")
    best, best_src = 0.0, ""
    for src in dict.fromkeys(srcs):
        r = eb.get(src)
        if not r:
            continue
        sc = eb.logo_score(r.content)
        if sc > best:
            best, best_src = sc, src
    if not hits and best < min_logo:
        return None
    return {"seq": seq, "title": title, "text_hits": "/".join(hits),
            "logo_score": round(best, 3), "best_photo": best_src, "url": url}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-logo", type=float, default=0.55)
    ap.add_argument("--out", default=str(HERE / "kb_bose_results.csv"))
    a = ap.parse_args()
    if eb.cv2 is None:
        sys.exit("opencv 가 필요합니다: pip install -r requirements.txt")

    seqs = set()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page(locale="ko-KR")
        page.goto(START)
        print("브라우저에서 조건을 걸고 목록 페이지를 끝까지 넘긴 뒤, 여기서 Enter 를 누르세요.")
        done = threading.Event()
        threading.Thread(target=lambda: (input(), done.set()), daemon=True).start()
        while not done.is_set():
            collect(page, seqs)
            page.wait_for_timeout(1500)
        collect(page, seqs)
        print(f"총 {len(seqs)}대 검사 시작", flush=True)

        results = []
        for i, seq in enumerate(sorted(seqs), 1):
            res = check(page, seq, a.min_logo)
            if res:
                results.append(res)
                print(f"  후보: {res['url']} text={res['text_hits']} logo={res['logo_score']}", flush=True)
            if i % 20 == 0:
                print(f"  진행 {i}/{len(seqs)}", flush=True)
        browser.close()

    results.sort(key=lambda x: (bool(x["text_hits"]), x["logo_score"]), reverse=True)
    if results:
        with open(a.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=results[0].keys())
            w.writeheader(); w.writerows(results)
    print(f"완료: 후보 {len(results)}대 -> {a.out}")


if __name__ == "__main__":
    main()
