#!/usr/bin/env python3
"""KB차차차 페이지 구조 진단 (본인 PC에서 실행). 결과를 kb_probe_output.txt 로 저장합니다.

실행: python kb_probe.py
  1) 브라우저가 열리면 SM3 를 검색하고 결과 목록이 보이면 터미널에서 Enter
  2) 이어서 상세 페이지 하나를 자동으로 열어 구조를 기록
끝나면 kb_probe_output.txt 의 내용을 채팅에 붙여 주세요.
"""
import re, sys
from playwright.sync_api import sync_playwright

START = "https://www.kbchachacha.com/public/search/main.kbc"
DETAIL = "https://www.kbchachacha.com/public/car/detail.kbc?carSeq={}"
SEQ = re.compile(r"carSeq=(\d+)")
out = []


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    out.append(s)


JS_LINKS = """
() => {
  const res = [];
  for (const a of document.querySelectorAll('a[href*="carSeq="]')) {
    const chain = [];
    let el = a;
    for (let i = 0; i < 6 && el; i++, el = el.parentElement) {
      chain.push(el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') +
                 (el.className && typeof el.className === 'string' ? '.' + el.className.trim().split(/\\s+/).join('.') : ''));
    }
    res.push({href: a.getAttribute('href'), chain: chain.join(' < ')});
  }
  return res;
}
"""

JS_IMGS = """
() => [...document.querySelectorAll('img')].map(i => ({
  src: i.currentSrc || i.src, w: i.naturalWidth, h: i.naturalHeight,
  cls: (i.className || '') + ' | parent: ' + (i.parentElement ? i.parentElement.tagName + '.' + i.parentElement.className : ''),
  alt: i.alt
})).filter(i => i.src)
"""


def main():
    with sync_playwright() as p:
        br = p.chromium.launch(headless=False)
        page = br.new_page(locale="ko-KR")
        reqs = []
        def on_response(r):
            try:
                if r.request.resource_type not in ("xhr", "fetch"):
                    return
                try:
                    body = r.request.post_data  # 바이너리 본문이면 디코딩 오류가 나서 건너뜀
                except Exception:
                    body = "(binary)"
                reqs.append((r.request.method, r.url, r.headers.get("content-type", ""), body))
            except Exception:
                pass

        page.on("response", on_response)
        page.goto(START)
        input("\n[1단계] 브라우저에서 SM3 를 검색해 결과 목록이 보이면 여기서 Enter ... ")
        page.wait_for_timeout(1500)

        log("=== 검색 결과 페이지 ===")
        log("URL:", page.url)
        links = page.evaluate(JS_LINKS)
        log("carSeq 링크 수:", len(links))
        groups = {}
        for l in links:
            groups.setdefault(l["chain"], []).append(SEQ.search(l["href"]).group(1) if SEQ.search(l["href"]) else l["href"])
        for chain, seqs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
            log(f"  [{len(seqs):3d}개] {chain}\n          예: {', '.join(seqs[:4])}")
        log("XHR/fetch 요청:")
        for m, u, ct, body in reqs[-25:]:
            if "kbchachacha" in u and not re.search(r"\.(png|jpg|gif|css|js|svg|woff)", u):
                log(" ", m, u, "|", ct, "|", (body or "")[:200])

        seq = input("\n[2단계] 상세 페이지를 열 매물 번호(carSeq)를 입력하고 Enter. 비워 두면 자동 선택: ").strip()
        if not seq.isdigit():
            seqs = sorted({SEQ.search(l["href"]).group(1) for l in links if SEQ.search(l["href"])}, key=int, reverse=True)
            seq = seqs[0] if seqs else "27959587"
            log("(번호 입력 없음 -> 자동 선택:", seq, ")")
        reqs.clear()
        page.goto(DETAIL.format(seq), wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(2500)
        log("\n=== 상세 페이지", seq, "===")
        log("URL:", page.url)
        log("title:", page.title())
        text = page.inner_text("body")
        log("본문 글자 수:", len(text), "| BOSE/보스 포함:", bool(re.search(r"보스|bose", text, re.I)))
        i = text.find("옵션")
        log("본문 '옵션' 주변:", text[max(0, i - 40): i + 300].replace("\n", " ") if i >= 0 else "(없음)")
        imgs = page.evaluate(JS_IMGS)
        log("img 수:", len(imgs))
        for im in imgs[:60]:
            log(f"  {im['w']}x{im['h']} {im['src'][:130]}  [{im['cls'][:90]}]")
        log("XHR/fetch 요청:")
        for m, u, ct, body in reqs:
            if "kbchachacha" in u and not re.search(r"\.(png|jpg|gif|css|js|svg|woff)", u):
                log(" ", m, u, "|", ct, "|", (body or "")[:200])
        open("kb_probe_detail.html", "w", encoding="utf-8").write(page.content())
        br.close()
    open("kb_probe_output.txt", "w", encoding="utf-8").write("\n".join(out))
    print("\n완료: kb_probe_output.txt 의 내용을 채팅에 붙여 주세요.")


if __name__ == "__main__":
    main()
