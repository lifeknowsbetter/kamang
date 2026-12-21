#!/usr/bin/env python3
"""엔카: 주행 6만km 미만 + 500만원 이하 + 성능점검 검사일이 최근 N일 안인 차 목록 (사용자 PC에서 실행).

엔카는 클라우드 서버의 성능점검 조회를 막아서, 이 스크립트는 집 PC에서 돌려야 합니다.
결과 encar_recent.json 을 Claude에게 올리면 사진으로 보스·뱅앤올룹슨·사제 스피커 등을 확인합니다.

  pip install requests
  python encar_recent_inspect.py            # 기본: 최근 21일, 59,999km 이하, 500만원 이하
  python encar_recent_inspect.py --days 30
"""
import argparse, datetime as dt, json, re, sys, time
from pathlib import Path
import requests

HERE = Path(__file__).parent
H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
     "Referer": "https://fem.encar.com/"}
LIST = "https://api.encar.com/search/car/list/general"
DETAIL = "https://api.encar.com/v1/readside/vehicle/{}"
INSPECT = "https://api.encar.com/v1/readside/inspection/vehicle/{}"
PHOTO = "https://ci.encar.com"
SKIP_FUEL = ("전기", "LPG", "기타")
DATE_RE = re.compile(r"^(\d{4})[-.]?(\d{2})[-.]?(\d{2})")
S = requests.Session()


def get(url, **kw):
    for i in range(4):
        try:
            r = S.get(url, headers=H, timeout=20, **kw)
            if r.status_code == 200 and "blocked" not in r.text[:300]:
                return r.json()
            if r.status_code == 404:
                return None
        except (requests.RequestException, ValueError):
            pass
        time.sleep(2 + 2 * i)
    return None


def search(max_km, max_price):
    q = f"(And.Hidden.N._.Mileage.range(..{max_km})._.Price.range(1..{max_price}).)"
    seen = {}
    for sort in ("ModifiedDate", "PriceAsc", "MileageAsc"):
        off = 0
        while True:
            j = get(LIST, params={"count": "true", "q": q, "sr": f"|{sort}|{off}|50"})
            rows = (j or {}).get("SearchResults", [])
            if not rows:
                break
            for x in rows:
                seen.setdefault(x["Id"], x)
            off += 50
            time.sleep(0.3)
    return list(seen.values())


def date_fields(obj, path=""):
    """성능점검 JSON 안의 날짜처럼 생긴 값을 모두 (경로, 날짜) 로."""
    out = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += date_fields(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += date_fields(v, f"{path}[{i}]")
    elif isinstance(obj, str) and re.search(r"date|day|일자", path, re.I):
        m = DATE_RE.match(obj)
        if m:
            try:
                out.append((path, dt.date(*map(int, m.groups()))))
            except ValueError:
                pass
    return out


def inspect_date(j):
    fields = date_fields(j)
    for key in ("issueDate", "inspectionDate", "inspectDate", "checkDate", "inspDate"):
        for p, d in fields:
            if p.endswith("." + key):
                return p, d, fields
    return (None, None, fields)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=21)
    ap.add_argument("--max-km", type=int, default=59999)
    ap.add_argument("--max-price", type=int, default=500)
    a = ap.parse_args()
    since = dt.date.today() - dt.timedelta(days=a.days)

    rows = [x for x in search(a.max_km, a.max_price) if x.get("FuelType") not in SKIP_FUEL]
    print(f"검색 {len(rows)}대 (전기·LPG 제외). 성능점검 검사일 확인 중... (기준: {since} 이후)", flush=True)
    out, sample_saved, nodate = [], False, 0
    for i, x in enumerate(rows, 1):
        d = get(DETAIL.format(x["Id"])) or {}
        vid = d.get("vehicleId") or x["Id"]
        ins = get(INSPECT.format(vid))
        time.sleep(0.4)
        if ins and not sample_saved:
            (HERE / "encar_inspect_sample.json").write_text(json.dumps(ins, ensure_ascii=False, indent=1), encoding="utf-8")
            sample_saved = True
        key, idate, fields = inspect_date(ins) if ins else (None, None, [])
        if not idate:
            nodate += 1
        if i % 25 == 0:
            print(f"  {i}/{len(rows)}  (최근 검사 {len(out)}대, 검사일 못 읽음 {nodate}대)", flush=True)
        if not idate or idate < since:
            continue
        photos = [p for p in d.get("photos", []) if p.get("type") in ("INNER", "OPTION") or p.get("code") == "034"]
        out.append({
            "id": x["Id"], "maker": x.get("Manufacturer"), "model": x.get("Model"), "badge": x.get("Badge"),
            "year": x.get("Year"), "km": x.get("Mileage"), "price": x.get("Price"), "fuel": x.get("FuelType"),
            "region": x.get("OfficeCityState"), "inspect_date": str(idate), "inspect_key": key,
            "photos": [PHOTO + p["path"] for p in photos],
            "url": f"https://fem.encar.com/cars/detail/{x['Id']}",
        })
    (HERE / "encar_recent.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"완료: 검사일 {since} 이후 {len(out)}대 -> {HERE / 'encar_recent.json'}")
    print(f"검사일을 못 읽은 차 {nodate}대 (성능점검 없음 또는 형식 다름)")
    if not sample_saved:
        print("성능점검 응답을 하나도 못 받았습니다. 엔카가 막았을 수 있어요. 출력 내용을 Claude에게 보여 주세요.")


if __name__ == "__main__":
    main()
