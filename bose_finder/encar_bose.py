#!/usr/bin/env python3
"""엔카(encar.com)에서 SM3/SM5(2009년식 이후) 중 BOSE 스피커 차량 후보 찾기.

판정 방법 (옵션에 'BOSE'가 안 적혀 있어도 잡기 위함)
  1) 차량 상세 데이터(한줄 소개, 설명글 등)에 '보스'/'BOSE' 문구가 있는지
  2) 실내(INNER)·옵션(OPTION) 사진에서 은색 BOSE 로고를 템플릿 매칭(정규화 상호상관, 멀티스케일)
결과
  - bose_results.csv : 모든 검사 차량, 점수 높은 순
  - crops/           : 상위 후보의 로고 추정 위치 확대 이미지 (눈으로 확인용)

참고: 엔카 상세 API(api.encar.com/v1/readside)는 클라우드 IP를 막아서,
      상세 페이지(fem.encar.com) HTML 속 __PRELOADED_STATE__ 를 읽습니다.

사용: pip install requests numpy pillow
      python encar_bose.py                 # SM3+SM5 전체
      python encar_bose.py --models SM5 --limit 50   # 빠른 테스트
"""
import argparse, csv, io, json, re, sys, time
import concurrent.futures as cf
from pathlib import Path

import numpy as np
import requests
from PIL import Image

HERE = Path(__file__).parent
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
LIST_URL = "https://api.encar.com/search/car/list/general"
DETAIL_URL = "https://fem.encar.com/cars/detail/{id}"
PHOTO_BASE = "https://ci.encar.com"
MAKER = "르노코리아(삼성)"
TEXT_RE = re.compile(r"보스|bose", re.I)
SCALES = (0.45, 0.6, 0.75, 0.9, 1.0, 1.15, 1.35, 1.7)


def get(url, **kw):
    for i in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=20, **kw)
            if r.status_code == 200:
                return r
            if r.status_code in (403, 404):
                return None
        except requests.RequestException:
            pass
        time.sleep(1 + i)
    return None


# ---------------------------------------------------------------- 검색
def search(model, year_from, page=50, limit=None):
    q = f"(And.Hidden.N._.CarType.Y._.(C.Manufacturer.{MAKER}._.ModelGroup.{model}.))"
    out, off, total = [], 0, None
    while total is None or off < total:
        r = get(LIST_URL, params={"count": "true", "q": q, "sr": f"|ModifiedDate|{off}|{page}"})
        if not r:
            break
        j = r.json()
        total = j.get("Count", 0)
        rows = j.get("SearchResults", [])
        if not rows:
            break
        out += [x for x in rows if (x.get("Year") or 0) >= year_from * 100]
        off += page
        if limit and len(out) >= limit:
            return out[:limit]
    return out


def detail(cid):
    r = get(DETAIL_URL.format(id=cid))
    if not r:
        return None
    t = r.text
    k = t.find("__PRELOADED_STATE__ = ")
    if k < 0:
        return None
    st, _ = json.JSONDecoder().raw_decode(t[k + len("__PRELOADED_STATE__ = "):])
    return st.get("cars", {}).get("base")


# ---------------------------------------------------------------- 로고 매칭
def _gray(img):
    return np.asarray(img.convert("L"), dtype=np.float32)


TEMPLATE = Image.open(HERE / "bose_logo_template.png")


def _templates():
    out = []
    w0, h0 = TEMPLATE.size
    for s in SCALES:
        w, h = max(10, round(w0 * s)), max(5, round(h0 * s))
        t = _gray(TEMPLATE.resize((w, h), Image.LANCZOS))
        t = t - t.mean()
        out.append((t, float(np.sqrt((t * t).sum())) + 1e-6))
    return out


TEMPLATES = _templates()


def ncc(img, t, tnorm):
    """정규화 상호상관 맵 (FFT + 적분영상)."""
    H, W = img.shape
    h, w = t.shape
    if h >= H or w >= W:
        return None
    fs = (H + h, W + w)
    num = np.fft.irfft2(np.fft.rfft2(img, fs) * np.conj(np.fft.rfft2(t, fs)), fs)[:H - h + 1, :W - w + 1]
    ii = np.pad(img, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    ii2 = np.pad(img * img, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    s = ii[h:, w:] - ii[:-h, w:] - ii[h:, :-w] + ii[:-h, :-w]
    s2 = ii2[h:, w:] - ii2[:-h, w:] - ii2[h:, :-w] + ii2[:-h, :-w]
    var = np.maximum(s2 - s * s / (h * w), 0)
    std = np.sqrt(var)
    res = num / (std * tnorm + 1e-6)
    res[std < 8 * np.sqrt(h * w)] = 0  # 무늬 없는 평평한 영역 무시
    return res


def logo_score(img_bytes):
    """(점수 0~1, (x, y, w, h)) — 사진 속 BOSE 로고와 가장 비슷한 위치."""
    try:
        img = _gray(Image.open(io.BytesIO(img_bytes)))
    except Exception:
        return 0.0, None
    best, box = 0.0, None
    for t, tn in TEMPLATES:
        res = ncc(img, t, tn)
        if res is None:
            continue
        k = int(res.argmax())
        y, x = divmod(k, res.shape[1])
        if res.flat[k] > best:
            best, box = float(res.flat[k]), (x, y, t.shape[1], t.shape[0])
    return best, box


# ---------------------------------------------------------------- 차량 검사
def check_car(row):
    cid = row["Id"]
    base = detail(cid)
    res = {
        "id": cid, "model": row.get("Model"), "badge": row.get("Badge"),
        "badge_detail": row.get("BadgeDetail", ""), "year": int(row.get("Year", 0)),
        "km": int(row.get("Mileage", 0)), "price_manwon": row.get("Price"),
        "text_hits": "", "logo_score": 0.0, "best_photo": "", "box": "", "top3": "",
        "url": f"https://fem.encar.com/cars/detail/{cid}",
    }
    if not base:
        res["text_hits"] = "(상세조회 실패)"
        return res
    blob = json.dumps({k: base.get(k) for k in ("advertisement", "contents", "options", "spec", "category")},
                      ensure_ascii=False)
    res["text_hits"] = "/".join(sorted({m.group(0) for m in TEXT_RE.finditer(blob)}))
    hits = []
    for p in base.get("photos", []):
        if p.get("type") == "OUTER":
            continue
        r = get(PHOTO_BASE + p["path"])
        if not r:
            continue
        sc, box = logo_score(r.content)
        if box:
            hits.append((round(sc, 3), PHOTO_BASE + p["path"], box))
    hits.sort(reverse=True)
    if hits:
        res.update(logo_score=hits[0][0], best_photo=hits[0][1], box=hits[0][2])
    # 1위가 계기판 글씨 같은 오탐일 수 있어 상위 3장을 남김
    res["top3"] = json.dumps(hits[:3])
    return res


def save_crop(res, outdir):
    r = get(res["best_photo"])
    if not r or not res["box"]:
        return
    im = Image.open(io.BytesIO(r.content)).convert("RGB")
    x, y, w, h = res["box"]
    pad = max(w, h) * 2
    c = im.crop((max(0, x - pad), max(0, y - pad), x + w + pad, y + h + pad))
    c = c.resize((c.width * 3, c.height * 3), Image.LANCZOS)
    c.save(outdir / f"{res['logo_score']:.3f}_{res['id']}.jpg")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=["SM3", "SM5"])
    ap.add_argument("--year-from", type=int, default=2009)
    ap.add_argument("--limit", type=int, default=None, help="모델당 최대 검사 대수 (테스트용)")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--crops", type=int, default=60, help="확대 이미지를 저장할 상위 후보 수")
    ap.add_argument("--out", default=str(HERE / "bose_results.csv"))
    a = ap.parse_args()

    rows = []
    for m in a.models:
        found = search(m, a.year_from, limit=a.limit)
        print(f"[{m}] {a.year_from}년식 이후 {len(found)}대", file=sys.stderr, flush=True)
        rows += found

    results = []
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for i, res in enumerate(ex.map(check_car, rows), 1):
            results.append(res)
            if res["text_hits"] and "실패" not in res["text_hits"]:
                print(f"  문구 발견: {res['url']} {res['text_hits']}", file=sys.stderr, flush=True)
            if i % 25 == 0:
                print(f"  진행 {i}/{len(rows)}", file=sys.stderr, flush=True)

    results.sort(key=lambda x: (bool(x["text_hits"]) and "실패" not in x["text_hits"], x["logo_score"]),
                 reverse=True)
    with open(a.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=results[0].keys() if results else ["id"])
        w.writeheader()
        w.writerows(results)

    crops = HERE / "crops"
    crops.mkdir(exist_ok=True)
    for res in results[:a.crops]:
        save_crop(res, crops)
    print(f"완료: {len(results)}대 검사 -> {a.out}, 상위 {a.crops}대 확대 이미지 -> {crops}")


if __name__ == "__main__":
    main()
