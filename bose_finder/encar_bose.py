#!/usr/bin/env python3
"""엔카(encar.com)에서 르노삼성 SM3/SM5(2009년식 이후) 중 BOSE 스피커 차량 찾기.

판정 3단계 (옵션에 'BOSE'가 안 적혀 있어도 잡기 위함)
  1) 옵션 목록 / 판매자 설명글에 보스·BOSE 문구
  2) 차량 사진에서 은색 BOSE 로고 템플릿 매칭 (bose_logo_template.png, 멀티스케일)
  3) 1·2 어느 쪽도 아니면 제외
결과: bose_results.csv  (score 높은 순). 마지막은 반드시 사진 눈으로 확인하세요.

주의(2026-12 검증): 2) 사진 템플릿 매칭은 쓸모가 없었습니다. BOSE 아닌 차도 0.7~0.9점이
나와(계기판 글씨, 안전벨트 버클 등) 실제 BOSE 사진과 구분되지 않습니다. 검색·상세 조회와
1) 문구 검색은 정상입니다. 확정 목록은 encar_bose_verified.csv 참고(문 사진 눈 확인).

사용: pip install -r requirements.txt && python encar_bose.py --max-cars 300
"""
import argparse, csv, json, re, sys, time, concurrent.futures as cf
from pathlib import Path
import requests
try:
    import cv2, numpy as np
except ImportError:  # 사진 판정은 못 하지만 검색·상세 조회는 가능
    cv2 = np = None

HERE = Path(__file__).parent
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.encar.com/"}
LIST_URL = "https://api.encar.com/search/car/list/general"
DETAIL_URL = "https://api.encar.com/v1/readside/vehicle/{id}"
PHOTO_BASE = "https://ci.encar.com"
TEXT_RE = re.compile(r"보스|bose", re.I)
TEMPLATE = cv2.imread(str(HERE / "bose_logo_template.png"), cv2.IMREAD_GRAYSCALE) if cv2 else None


def get(url, **kw):
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=20, **kw)
            if r.status_code == 200:
                return r
        except requests.RequestException:
            pass
        time.sleep(1 + i)
    return None


def search(model, year_from, limit_per_page=50, max_cars=500):
    # 엔카 제조사명은 현재 '르노코리아(삼성)'. 연식 범위 조건은 API가 400을 내서 받아온 뒤 거름.
    q = f"(And.Hidden.N._.CarType.Y._.(C.Manufacturer.르노코리아(삼성)._.ModelGroup.{model}.))"
    # 페이지를 넘기는 사이 매물 순서가 바뀌면 중복·누락이 생겨서, 정렬을 바꿔 가며 합침
    seen, total = {}, None
    for sort in ("ModifiedDate", "PriceAsc", "MileageAsc"):
        offset = 0
        while total is None or offset < total:
            r = get(LIST_URL, params={"count": "true", "q": q,
                                      "sr": f"|{sort}|{offset}|{limit_per_page}"})
            if not r:
                break
            j = r.json()
            total = j.get("Count", 0)
            rows = j.get("SearchResults", [])
            if not rows:
                break
            for x in rows:
                seen.setdefault(x["Id"], x)
            offset += limit_per_page
        if total is not None and len(seen) >= total:
            break
    out = [x for x in seen.values() if (x.get("Year") or 0) >= year_from * 100]
    return out[:max_cars]


def get_detail(cid):
    """상세 API가 막히면(클라우드 IP 등) 상세 페이지 HTML의 __PRELOADED_STATE__ 를 읽음."""
    r = get(DETAIL_URL.format(id=cid))
    if r:
        try:
            return r.json()
        except ValueError:
            pass
    r = get(f"https://fem.encar.com/cars/detail/{cid}")
    if not r:
        return None
    k = r.text.find("__PRELOADED_STATE__ = ")
    if k < 0:
        return None
    st, _ = json.JSONDecoder().raw_decode(r.text[k + len("__PRELOADED_STATE__ = "):])
    return st.get("cars", {}).get("base")


def text_hits(detail):
    blob = json.dumps(detail, ensure_ascii=False)
    return sorted({m.group(0) for m in TEXT_RE.finditer(blob)})


def logo_score(img_bytes):
    """0~1, 높을수록 BOSE 로고와 비슷. 멀티스케일 템플릿 매칭."""
    img = cv2.imdecode(np.frombuffer(img_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return 0.0
    best = 0.0
    h0, w0 = TEMPLATE.shape
    for s in np.linspace(0.4, 3.0, 14):  # 로고 크기는 사진마다 다름
        t = cv2.resize(TEMPLATE, (max(8, int(w0 * s)), max(4, int(h0 * s))))
        if t.shape[0] >= img.shape[0] or t.shape[1] >= img.shape[1]:
            continue
        res = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
        best = max(best, float(res.max()))
    return best


def check_car(row, min_logo):
    cid = row["Id"]
    d = get_detail(cid)
    if not d:
        return None
    hits = text_hits(d)
    photos = [p["path"] for p in d.get("photos", [])]
    best, best_photo = 0.0, ""
    for p in photos:  # 전체 사진 검사 (도어 트림/스피커 컷이 어디 있을지 몰라서)
        ir = get(PHOTO_BASE + p)
        if not ir:
            continue
        sc = logo_score(ir.content)
        if sc > best:
            best, best_photo = sc, p
    if not hits and best < min_logo:
        return None
    return {
        "id": cid, "model": row.get("Model"), "badge": row.get("Badge"),
        "year": row.get("FormYear") or row.get("Year"), "km": row.get("Mileage"),
        "price_manwon": row.get("Price"), "text_hits": "/".join(hits),
        "logo_score": round(best, 3),
        "best_photo": PHOTO_BASE + best_photo if best_photo else "",
        "url": f"https://fem.encar.com/cars/detail/{cid}",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=["SM3", "SM5"])
    ap.add_argument("--year-from", type=int, default=2009)
    ap.add_argument("--max-cars", type=int, default=500, help="모델당 최대 검사 대수")
    ap.add_argument("--min-logo", type=float, default=0.55, help="로고 매칭 임계값(낮추면 후보↑ 오탐↑)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default="bose_results.csv")
    a = ap.parse_args()

    rows = []
    for m in a.models:
        found = search(m, a.year_from, max_cars=a.max_cars)
        print(f"[{m}] 검색 결과 {len(found)}대", file=sys.stderr)
        rows += found
    results = []
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for i, res in enumerate(ex.map(lambda r: check_car(r, a.min_logo), rows), 1):
            if res:
                results.append(res)
                print(f"  후보: {res['url']} text={res['text_hits']} logo={res['logo_score']}", file=sys.stderr)
            if i % 20 == 0:
                print(f"  진행 {i}/{len(rows)}", file=sys.stderr)
    results.sort(key=lambda x: (bool(x["text_hits"]), x["logo_score"]), reverse=True)
    if results:
        with open(a.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=results[0].keys())
            w.writeheader(); w.writerows(results)
    print(f"완료: 후보 {len(results)}대 -> {a.out}")


if __name__ == "__main__":
    main()
