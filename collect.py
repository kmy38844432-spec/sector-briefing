"""주가누르기 방지법 Watchlist(55종목) 구간별 상승률·수급 정렬표 생성.
네이버 증권 종목별 '외국인·기관 매매동향'(frgn.naver)만 사용한다.
실행: python collect.py  ->  results/*.csv, docs/index.html
"""
import csv, os, re, sys, time
from datetime import date
import requests

# (코드, 종목명, 시총 십억원, 11/30 기준 · 리포트 표 1·2)
STOCKS = [
("002380","KCC",3157.9),("004000","롯데정밀화학",829.5),("093050","LF",676.9),("000640","동아제약",636.9),
("006730","서부T&D",632.5),("029460","케이씨",567.6),("383800","LX홀딩스",532.4),("007700","F&F홀딩스",523.4),
("004690","삼천리",500.9),("012030","DB",495.9),("010780","아이에스동서",405.7),("452260","한화갤러리아",392.6),
("002030","아세아",388.1),("121440","골프존홀딩스",381.2),("072710","농심홀딩스",378.4),("005430","한국공항",346.7),
("027410","BGF",342.7),("005720","넥센",326.3),("033270","유나이티드제약",267.0),("043150","바텍",258.3),
("005680","삼영전자",227.0),("192440","슈피겐코리아",224.4),("025000","KPX케미칼",218.9),("004360","세방",215.1),
("000050","경방",214.9),("214180","헥토이노베이션",198.8),("136490","선진",186.4),("008490","서흥",181.3),
("001630","종근당홀딩스",174.6),("487570","HS효성",174.6),("078150","HB테크놀러지",173.5),("004980","성신양회",172.8),
("102260","동성케미컬",171.8),("104480","티케이케미칼",167.5),("019010","베뉴지",153.5),("023910","대한약품",148.5),
("141000","비아트론",148.4),("000970","한국주철관",144.1),("108380","대양전기공업",142.5),("005960","동부건설",139.1),
("003830","대한화섬",139.0),("023600","삼보판지",138.5),("101530","해태제과식품",132.0),
("004960","한신공영",126.8),("004150","한솔홀딩스",126.2),("003100","선광",125.7),("032940","원익",125.4),
("012610","경인양행",119.4),("009270","신원",115.6),("227840","현대코퍼레이션홀딩스",114.9),("001520","동양",107.0),
("248170","샘표식품",104.8),("021820","세원정공",103.0),("089470","HDC현대EP",102.2),("255440","야스",102.0),
("010100","한국무브넥스",100.2),
]

# 구간(시작일, 종료일) — 수정 가능. 수익률 기준가 = 시작일 직전 거래일 종가.
PERIODS = {
    "A_2월말":      (date(2026,2,26), date(2026,3,6)),
    "B_3월중하순":  (date(2026,3,19), date(2026,3,31)),
    "C_7월중하순":  (date(2026,7,15), date(2026,7,31)),
}

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
     "Accept-Language": "ko-KR,ko;q=0.9", "Referer": "https://finance.naver.com/"}
DEBUG = []
S = requests.Session(); S.headers.update(H)

def num(t):
    t = re.sub(r"[^\d\-\.]", "", t.replace("+", ""))
    return float(t) if t not in ("", "-", ".") else 0.0

import json
API = "https://m.stock.naver.com/api/stock/{code}/trend"

def pick(d, *keys):
    for k in keys:
        if k in d and d[k] not in (None, ""): return d[k]
    return None

def parse_items(items):
    rows = []
    for it in items:
        ds = str(pick(it, "bizdate", "localTradedAt", "date") or "")[:10].replace("-", "")
        if len(ds) != 8 or not ds.isdigit(): continue
        rows.append(dict(d=date(int(ds[:4]), int(ds[4:6]), int(ds[6:])),
                         close=num(str(pick(it, "closePrice", "close") or 0)),
                         inst=num(str(pick(it, "organPureBuyQuant", "institutionPureBuyQuant") or 0)),
                         frgn=num(str(pick(it, "foreignerPureBuyQuant", "foreignPureBuyQuant") or 0))))
    return rows

FOUND = {"key": None}
CHART = "https://api.stock.naver.com/chart/domestic/item/{code}/day"

def fetch_prices(code, start, end):
    for fmt in ("%Y%m%d", "%Y%m%d0000"):
        r = S.get(CHART.format(code=code), params={"startDateTime": start.strftime(fmt), "endDateTime": end.strftime(fmt)}, timeout=20)
        DEBUG.append(f"{code} chart fmt={fmt} status={r.status_code} len={len(r.text)}")
        if r.status_code != 200: continue
        js = r.json()
        items = js if isinstance(js, list) else (js.get("priceInfos") or js.get("data") or [])
        rows = []
        for it in items:
            ds = str(pick(it, "localDate", "bizdate", "localTradedAt") or "")[:10].replace("-", "")
            if len(ds) == 8 and ds.isdigit():
                rows.append(dict(d=date(int(ds[:4]), int(ds[4:6]), int(ds[6:])), close=num(str(pick(it, "closePrice", "close") or 0))))
        if rows:
            if not os.path.exists("results/debug_chart.json"):
                open("results/debug_chart.json", "w", encoding="utf-8").write(json.dumps(items[:2], ensure_ascii=False))
            return sorted(rows, key=lambda x: x["d"])
    return []

def get_rows(code, extra):
    r = S.get(API.format(code=code), params={"pageSize": 60, **extra}, timeout=20)
    DEBUG.append(f"{code} {extra} status={r.status_code} len={len(r.text)}")
    if r.status_code != 200: return []
    js = r.json()
    items = js if isinstance(js, list) else (js.get("trends") or js.get("data") or js.get("list") or [])
    if items and not os.path.exists("results/debug_sample.json"):
        os.makedirs("results", exist_ok=True)
        open("results/debug_sample.json", "w", encoding="utf-8").write(json.dumps(items[:2], ensure_ascii=False))
    return parse_items(items)

def fetch_flows(code, oldest):
    from datetime import timedelta
    target = oldest - timedelta(days=3)
    out = get_rows(code, {})
    for page in range(2, 15):
        if not out or min(x["d"] for x in out) <= target: break
        cur = min(x["d"] for x in out)
        cands = []
        if FOUND["key"]:
            k = FOUND["key"]
            cands = [{k: page} if k != "bizdate" and k != "endDate" else {k: (cur - timedelta(days=1)).strftime("%Y%m%d")}]
        else:
            prev = (cur - timedelta(days=1)).strftime("%Y%m%d")
            cands = [{"page": page}, {"pageNo": page}, {"startIdx": 60*(page-1)}, {"offset": 60*(page-1)}, {"bizdate": prev}, {"endDate": prev}, {"endDateTime": prev}]
        ok = False
        for extra in cands:
            rows = get_rows(code, extra)
            if rows and min(x["d"] for x in rows) < cur:
                FOUND["key"] = list(extra)[0]; out += rows; ok = True; break
        if not ok:
            DEBUG.append(f"{code} flow paging failed at page {page}"); break
        time.sleep(0.15)
    DEBUG.append(f"{code} flows rows={len(out)} oldest={min((x['d'] for x in out), default=None)} key={FOUND['key']}")
    return sorted({x["d"]: x for x in out}.values(), key=lambda x: x["d"])

def fetch(code, oldest):
    from datetime import timedelta
    pr = fetch_prices(code, oldest - timedelta(days=14), date.today())
    fl = fetch_flows(code, oldest)
    DEBUG.append(f"{code} prices={len(pr)} flows={len(fl)}")
    time.sleep(0.15)
    return dict(price=pr, flow=fl)

def calc(dd, a, b):
    pr, fl = dd["price"], dd["flow"]
    base = [x for x in pr if x["d"] < a]
    win = [x for x in pr if a <= x["d"] <= b]
    if not base or not win: return None
    ret = (win[-1]["close"] / base[-1]["close"] - 1) * 100
    inst = frgn = None
    fwin = [x for x in fl if a <= x["d"] <= b]
    if fwin and min(x["d"] for x in fl) <= win[0]["d"]:
        cm = {x["d"]: x["close"] for x in pr}
        inst = sum(x["inst"] * cm.get(x["d"], x["close"]) for x in fwin) / 1e8
        frgn = sum(x["frgn"] * cm.get(x["d"], x["close"]) for x in fwin) / 1e8
    return ret, inst, frgn

def f(x, fmt="{:.0f}"):
    return "n/a" if x is None else fmt.format(x)

def main():
    oldest = min(a for a, _ in PERIODS.values())
    data = {}
    for code, name, cap in STOCKS:
        try: data[code] = fetch(code, oldest)
        except Exception as e:
            DEBUG.append(f"FAIL {code} {name} {e}"); data[code] = dict(price=[], flow=[])
    os.makedirs("results", exist_ok=True); os.makedirs("docs", exist_ok=True)
    summ = [l for l in DEBUG if " prices=" in l or l.startswith("FAIL") or "paging failed" in l]
    open("results/debug.txt", "w", encoding="utf-8").write("\n".join(DEBUG[:40]) + "\n=== summary ===\n" + "\n".join(summ) + f"\n total requests {len(DEBUG)}, flow key={FOUND['key']}\n")
    html = ["<meta charset='utf-8'><style>body{font:14px sans-serif;margin:16px}table{border-collapse:collapse;margin:8px 0 28px}td,th{border:1px solid #ccc;padding:3px 8px;text-align:right}td:nth-child(2){text-align:left}</style><h2>주가누르기 방지법 Watchlist 구간별 정렬</h2><p>순위 = 상승률 순위와 수급강도(기관+외국인 순매수금액/시총) 순위의 평균. 수급 데이터가 없는 구간은 n/a이고 상승률만으로 순위.</p>"]
    for pname, (a, b) in PERIODS.items():
        res = []
        for code, name, cap in STOCKS:
            c = calc(data[code], a, b)
            if not c: continue
            net = None if c[1] is None else c[1] + c[2]
            res.append(dict(code=code, name=name, ret=c[0], inst=c[1], frgn=c[2], net=net,
                            inten=None if net is None else net / (cap * 10) * 100))  # 시총 십억원→억원=*10
        for i, r in enumerate(sorted(res, key=lambda r: -r["ret"]), 1): r["rk_ret"] = i
        have = [r for r in res if r["inten"] is not None]
        for i, r in enumerate(sorted(have, key=lambda r: -r["inten"]), 1): r["rk_inten"] = i
        for r in res:
            r["rk_inten"] = r.get("rk_inten")
            r["score"] = r["rk_ret"] if r["rk_inten"] is None else (r["rk_ret"] + r["rk_inten"]) / 2
        res.sort(key=lambda r: (r["score"], r["rk_ret"]))
        rows = [[i, r["code"], r["name"], f(r["ret"], "{:.1f}"), f(r["inst"]), f(r["frgn"]), f(r["net"]), f(r["inten"], "{:.2f}"), r["rk_ret"], r["rk_inten"] or "n/a"] for i, r in enumerate(res, 1)]
        with open(f"results/{pname}.csv", "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh); w.writerow(["순위","코드","종목","상승률%","기관(억)","외국인(억)","합계(억)","수급강도%시총","상승률순위","수급순위"]); w.writerows(rows)
        html.append(f"<h3>{pname} ({a}~{b})</h3><table><tr><th>순위<th>코드<th>종목<th>상승률%<th>기관(억)<th>외국인(억)<th>합계(억)<th>수급강도%<th>상승순위<th>수급순위</tr>")
        for r in rows: html.append("<tr>" + "".join(f"<td>{x}" for x in r) + "</tr>")
        html.append("</table>")
    open("docs/index.html", "w", encoding="utf-8").write("\n".join(html))

if __name__ == "__main__": main()
