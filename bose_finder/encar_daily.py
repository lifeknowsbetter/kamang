#!/usr/bin/env python3
"""엔카 SM3/SM5 신규 매물 중 BOSE 후보를 매일 찾기 위한 스크립트.

조건: 2009년식 이후, 가솔린, 등급 LE/RE(또는 '보스'가 붙은 등급), PE·택시·LPG·전기·디젤 제외.
이미 본 매물(encar_seen.json)은 건너뜀.

  python encar_daily.py                 # 신규 매물을 찾아 encar_daily_new.json 에 쓰고 사진을 내려받음
  python encar_daily.py --mark-seen     # 방금 조회한 매물 전부를 encar_seen.json 에 기록
  python encar_daily.py --init          # 처음 한 번: 지금 있는 매물을 모두 본 것으로 기록

BOSE 여부는 사진(문 스피커의 BOSE 엠블럼, 오디오의 SOUND BY BOSE 로고)을 눈으로 보고 판정합니다.
"""
import argparse, json, re, sys
from pathlib import Path
import encar_bose as e

HERE = Path(__file__).parent
SEEN = HERE / "encar_seen.json"
CURRENT = HERE / "encar_daily_current.json"
NEW = HERE / "encar_daily_new.json"
GRADE_RE = re.compile(r"(^|[^A-Z])(LE|RE)([^A-Z]|$)|보스|BOSE", re.I)
EXCLUDE_RE = re.compile(r"PE|택시|LPG|LPe|전기|EV|Z\.E|디젤|dCi", re.I)


def wanted(x):
    text = f"{x.get('Model','')} {x.get('Badge','')} {x.get('BadgeDetail','')}"
    return ((x.get("Year") or 0) >= 200901
            and x.get("FuelType") == "가솔린"
            and GRADE_RE.search(text) and not EXCLUDE_RE.search(text))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mark-seen", action="store_true")
    ap.add_argument("--init", action="store_true", help="지금 매물 전부를 본 것으로 기록(처음 한 번)")
    ap.add_argument("--photos", default=str(HERE / "daily_photos"), help="신규 매물 사진 저장 폴더")
    a = ap.parse_args()
    seen = set(json.loads(SEEN.read_text())) if SEEN.exists() else set()

    if a.mark_seen:
        cur = json.loads(CURRENT.read_text())
        SEEN.write_text(json.dumps(sorted(seen | set(cur)), indent=0))
        print(f"seen {len(seen)} -> {len(seen | set(cur))}")
        return

    rows = []
    for m in ("SM3", "SM5"):
        found = e.search(m, 2009, max_cars=5000)
        print(f"[{m}] 검색 {len(found)}대", file=sys.stderr)
        rows += found
    if not rows:
        sys.exit("엔카 검색 결과가 0대입니다 (접속 차단 또는 API 변경).")
    rows = [x for x in rows if wanted(x)]
    CURRENT.write_text(json.dumps(sorted({x["Id"] for x in rows})))
    if a.init:
        SEEN.write_text(json.dumps(sorted(seen | {x["Id"] for x in rows}), indent=0))
        print(f"초기화: {len(rows)}대를 본 것으로 기록")
        return
    new = [x for x in rows if x["Id"] not in seen]
    print(f"조건 맞는 매물 {len(rows)}대, 신규 {len(new)}대", file=sys.stderr)

    out, pdir = [], Path(a.photos)
    pdir.mkdir(exist_ok=True)
    for x in new:
        cid = x["Id"]
        d = e.get_detail(cid) or {}
        photos = [p for p in d.get("photos", []) if p.get("path")]
        # 034 = 문(도어 트림) 사진. 실내 사진(INNER)도 함께 받음.
        photos.sort(key=lambda p: (p.get("code") != "034", p.get("type") != "INNER", p.get("code", "")))
        files = []
        for p in photos:
            if p.get("type") not in ("INNER", "OPTION") and p.get("code") != "034":
                continue
            r = e.get(e.PHOTO_BASE + p["path"])
            if r:
                f = pdir / f"{cid}_{p.get('code','x')}.jpg"
                f.write_bytes(r.content)
                files.append(str(f))
        out.append({
            "id": cid, "model": x.get("Model"), "badge": x.get("Badge"),
            "badge_detail": x.get("BadgeDetail"), "year": x.get("Year"),
            "km": x.get("Mileage"), "price_manwon": x.get("Price"),
            "region": x.get("OfficeCityState"), "text_hits": e.text_hits(d),
            "has_door_photo": any(p.get("code") == "034" for p in photos),
            "photo_files": files,
            "url": f"https://fem.encar.com/cars/detail/{cid}",
        })
    NEW.write_text(json.dumps(out, ensure_ascii=False, indent=1))
    print(f"신규 {len(out)}대 -> {NEW}")


if __name__ == "__main__":
    main()
