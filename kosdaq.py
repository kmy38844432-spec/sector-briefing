"""코스닥 섹터 순환매 히트맵 (최근 5주, 주간·일간).

섹터 등락률 = 구성종목 등락률의 단순평균. 네이버 종목 일봉은 지난 날짜에도 시간외 가격이 섞여 있어서,
KRX 정규장 시세(FinanceData/marcap, 1~2거래일 늦게 올라옴)를 먼저 쓰고 아직 없는 최근 날짜만 네이버로 채운다.
매번 처음부터 다시 계산하므로 네이버로 채운 날도 KRX 시세가 올라오면 다음 실행 때 바뀐다.

    python kosdaq.py 20261229    # 그 날짜까지 수집해 reports/kosdaq.json 저장

섹터·종목을 바꾸려면 SECTORS만 고치면 된다. (거래소 공식 업종 분류가 아니라 직접 고른 목록)
"""
import html
import io
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "reports", "kosdaq.json")
WEEKS = 5
MARKET = "코스닥지수"

SECTORS = {
    "반도체 장비": {"036930": "주성엔지니어링", "240810": "원익IPS", "031980": "피에스케이홀딩스", "319660": "피에스케이", "403870": "HPSP", "039030": "이오테크닉스", "095610": "테스", "084370": "유진테크"},
    "반도체 소재·부품": {"058470": "리노공업", "095340": "ISC", "131290": "티에스이", "064760": "티씨케이", "357780": "솔브레인", "005290": "동진쎄미켐", "067310": "하나마이크론", "131970": "두산테스나"},
    "기판·팹리스": {"222800": "심텍", "356860": "티엘비", "323280": "태성", "080220": "제주반도체", "440110": "파두"},
    "2차전지": {"247540": "에코프로비엠", "086520": "에코프로", "078600": "대주전자재료", "121600": "나노신소재", "137400": "피엔티", "383310": "에코프로에이치엔"},
    "신약·바이오": {"196170": "알테오젠", "000250": "삼천당제약", "310210": "보로노이", "028300": "HLB", "298380": "에이비엘바이오", "226950": "올릭스", "141080": "리가켐바이오", "087010": "펩트론"},
    "미용·의료기기": {"145020": "휴젤", "214450": "파마리서치", "214150": "클래시스", "214370": "케어젠", "328130": "루닛", "290650": "엘앤씨바이오"},
    "로봇": {"277810": "레인보우로보틱스", "108490": "로보티즈", "437730": "삼현", "058610": "에스피지", "319400": "현대무벡스", "160190": "하이젠알앤엠", "090710": "휴림로봇", "466100": "클로봇"},
    "보안": {"053800": "안랩", "356680": "엑스게이트", "263860": "지니언스", "203650": "드림시큐리티", "053300": "한국정보인증", "042510": "라온시큐어"},
    "인터넷·SW": {"067160": "SOOP", "030520": "한컴", "079940": "가비아", "093320": "케이아이엔엑스", "060250": "NHN KCP", "042000": "카페24"},
    "엔터·미디어": {"041510": "에스엠", "035900": "JYP Ent.", "122870": "와이지엔터테인먼트", "253450": "스튜디오드래곤", "035760": "CJ ENM"},
    "게임": {"263750": "펄어비스", "293490": "카카오게임즈", "112040": "위메이드", "225570": "넥슨게임즈", "069080": "웹젠", "095660": "네오위즈"},
    "화장품": {"257720": "실리콘투", "241710": "코스메카코리아", "251970": "펌텍코리아", "018290": "브이티", "092730": "네오팜"},
    "통신·광장비": {"218410": "RFHIC", "010170": "대한광통신", "178320": "서진시스템", "050890": "쏠리드", "189300": "인텔리안테크", "138080": "오이솔루션"},
    "우주항공": {"347700": "스피어", "099320": "쎄트렉아이", "295310": "에이치브이엠", "067390": "아스트"},
    "원전·전력기기": {"083650": "비에이치아이", "032820": "우리기술", "033100": "제룡전기", "060370": "LS마린솔루션", "417200": "LS머트리얼즈", "119850": "지엔씨에너지"},
    "조선·플랜트 기자재": {"014620": "성광벤드", "023160": "태광", "013030": "하이록코리아", "033500": "동성화인텍", "044490": "태웅", "460930": "현대힘스"},
}


def bars(code):
    """[(YYYYMMDD, 종가, 거래량)] 최근 40거래일. 지수(KOSDAQ)는 소수점 가격."""
    from sector_flow import S
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count=40&requestType=0"
    r = S.get(url, timeout=10)
    r.raise_for_status()
    return [(d, float(c), float(v)) for d, c, v in
            re.findall(r'data="(\d{8})\|[^|]*\|[^|]*\|[^|]*\|([\d.]+)\|([\d.]+)"', r.text)]


def krx(days):
    """{날짜: {코드: (정규장 종가, 등락률, 거래대금)}}. KRX 전 종목 시세 공개 데이터."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from sector_flow import S
    codes, out = {c for l in SECTORS.values() for c in l}, {}
    start = datetime.strptime(days[0], "%Y%m%d")
    for year in sorted({d[:4] for d in days}):
        r = S.get(f"https://raw.githubusercontent.com/FinanceData/marcap/master/data/marcap-{year}.parquet", timeout=120)
        if r.status_code == 404:  # 새해 첫 며칠은 파일이 아직 없을 수 있다
            continue
        r.raise_for_status()
        t = pq.read_table(io.BytesIO(r.content), columns=["Code", "Date", "Close", "ChangesRatio", "Amount"])
        t = t.filter(pc.greater_equal(t["Date"], start))
        for x in t.to_pylist():
            if x["Code"] in codes and x["ChangesRatio"] is not None:
                out.setdefault(x["Date"].strftime("%Y%m%d"), {})[x["Code"]] = (x["Close"], x["ChangesRatio"], x["Amount"] or 0)
    return out


def week_of(day):
    return tuple(datetime.strptime(day, "%Y%m%d").isocalendar()[:2])


def update(last_day):
    """last_day(마감된 거래일)까지의 데이터로 kosdaq.json을 새로 쓴다. 실패하면 예외를 내고 기존 파일은 그대로 둔다."""
    codes = [c for l in SECTORS.values() for c in l]
    with ThreadPoolExecutor(8) as ex:
        got = dict(zip(["KOSDAQ"] + codes, ex.map(bars, ["KOSDAQ"] + codes)))
    cal = [d for d, _, _ in got["KOSDAQ"] if d <= last_day]
    if not cal or cal[-1] != last_day:
        raise RuntimeError(f"코스닥 지수 일봉에 {last_day}이 없음")
    weeks = sorted({week_of(d) for d in cal})[-WEEKS:]
    days = [d for d in cal if week_of(d) in weeks]
    if days[0] == cal[0]:
        raise RuntimeError("기준가로 쓸 이전 거래일이 없음")

    try:
        official = krx(days)
    except Exception as e:
        print("KRX 시세를 받지 못해 네이버 일봉만 사용:", repr(e))
        official = {}

    def series(code):
        """(일별 등락률, 일별 거래대금[백만원]). 거래정지일은 직전 종가를 이어 쓴다."""
        by = {d: (c, v) for d, c, v in got[code]}
        prev = reg = None  # prev=네이버 직전 종가, reg=KRX 직전 정규장 종가(바로 전 거래일일 때만)
        chg, amt = [], []
        for d in cal:
            c, v = by.get(d, (prev, 0))
            o = official.get(d, {}).get(code)
            if d in days:
                if o:
                    chg.append(round(o[1], 4))
                    amt.append(round(o[2] / 1e6))
                else:
                    if not c or not prev:
                        return None
                    own = (c / prev - 1) * 100
                    vs = (c / reg - 1) * 100 if reg else own
                    # 액면분할 등으로 네이버 수정주가와 KRX 종가의 기준이 다르면 네이버끼리 비교한다
                    chg.append(round(vs if abs(vs - own) < 15 else own, 4))
                    amt.append(round(c * v / 1e6))
            prev, reg = c or prev, o[0] if o else None
        return chg, amt

    market = series("KOSDAQ")
    if market is None:
        raise RuntimeError("코스닥 지수 일봉 오류")
    stocks, missing = {}, []
    for c in codes:
        s = series(c)
        if s is None:
            missing.append(c)
        else:
            stocks[c] = {"chg": s[0], "amt": s[1]}
    if len(missing) > len(codes) * 0.1:
        raise RuntimeError(f"종목 데이터 누락이 많음: {missing}")
    if missing:
        print("히트맵에서 제외된 종목(데이터 없음):", missing)
    confirmed = [d for d in days if len(official.get(d, {})) >= len(codes) * 0.9]
    save({"days": days, "source": "KRX 일별 시세(FinanceData/marcap), 네이버증권", "provisional": [d for d in days if d not in confirmed], "market": market[0], "stocks": stocks})
    print("KOSDAQ_HEATMAP:", days[0], "~", days[-1], len(stocks), "종목, KRX 확정:", confirmed[-1:] or "없음")


def save(d):
    tmp = DATA + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, DATA)


# ---------------------------------------------------------------- 계산

def comp(vals):
    p = 1.0
    for v in vals:
        p *= 1 + v / 100
    return (p - 1) * 100


def mean(vals):
    return sum(vals) / len(vals)


def md(day):
    return f"{int(day[4:6])}/{int(day[6:])}"


def tables(d):
    days = d["days"]
    groups = []  # [(라벨, 인덱스들)]
    for w in sorted({week_of(x) for x in days}):
        ix = [i for i, x in enumerate(days) if week_of(x) == w]
        a, b = days[ix[0]], days[ix[-1]]
        groups.append((md(a) if a == b else f"{md(a)}~{int(b[6:]) if a[:6] == b[:6] else md(b)}", ix))
    rows = {}
    total = [sum(sum(s["amt"][i] for i in ix) for s in d["stocks"].values()) or 1 for _, ix in groups]
    for name, members in SECTORS.items():
        st = [(n, d["stocks"][c]) for c, n in members.items() if c in d["stocks"]]
        if not st:
            continue
        rows[name] = {
            "day": [mean([s["chg"][i] for _, s in st]) for i in range(len(days))],
            "week": [mean([comp(s["chg"][i] for i in ix) for _, s in st]) for _, ix in groups],
            "cum": mean([comp(s["chg"]) for _, s in st]),
            "share": [sum(s["amt"][i] for _, s in st for i in ix) / t * 100 for (_, ix), t in zip(groups, total)],
            "stocks": [(n, [comp(s["chg"][i] for i in ix) for _, ix in groups], s["chg"][-1], comp(s["chg"])) for n, s in st],
        }
    m = d["market"]
    market = {"day": m, "week": [comp(m[i] for i in ix) for _, ix in groups], "cum": comp(m)}
    return [g for g, _ in groups], [md(x) for x in days], rows, market


# ---------------------------------------------------------------- 렌더링

CSS_HM = """
.wrap>*{min-width:0}
.hm-seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden;width:max-content}
.hm-seg button{border:0;background:none;color:var(--muted);padding:9px 14px;font:inherit;font-size:13px;cursor:pointer}
.hm-seg button[aria-pressed=true]{background:var(--fg);color:var(--bg)}
.hm-box{border:1px solid var(--line);border-radius:8px;padding:14px 10px}
.hm-s{overflow-x:auto}
.hm{border-collapse:separate;border-spacing:2px;width:100%;font-size:12px;font-variant-numeric:tabular-nums}
.hm th{font-weight:500;color:var(--muted);font-size:11px;padding:2px;text-align:center;line-height:1.25;word-break:keep-all}
.hm td{text-align:center;padding:7px 1px;border-radius:4px;white-space:nowrap;min-width:35px}
.hm th:first-child,.hm td:first-child{position:sticky;left:0;z-index:1;background:var(--bg);text-align:left;min-width:80px;width:80px;max-width:120px;white-space:normal;word-break:keep-all;border-radius:0}
.hm .mk td{font-weight:700;border-top:1px solid var(--muted);border-bottom:1px solid var(--muted)}
.hm .w{color:#fff}
.hm-lead{display:grid;grid-template-columns:78px minmax(0,1fr);gap:8px;font-size:13px;line-height:1.6;border-top:1px solid var(--line);padding:8px 0}
.hm-lead>span{color:var(--muted)}
.hm-box details{border-top:1px solid var(--line);padding:9px 0}
.hm-box summary{cursor:pointer;font-size:14px}
[hidden]{display:none!important}
"""


def f1(v):
    s = f"{v:+.1f}"
    return "0.0" if s in ("+0.0", "-0.0") else s


def cell(v, lim):
    p = min(abs(v) / lim, 1)
    c = "#d13438" if v >= 0 else "#2563c9"
    return (f'<td{" class=w" if p > .55 else ""} style="background:color-mix(in oklab,{c} {round(8 + p * 88)}%,var(--bg))">'
            f'{f1(v)}</td>')


def grid(cols, body, first="섹터"):
    head = "".join(f"<th>{html.escape(c).replace('~', '~<wbr>')}</th>" for c in [first, *cols])
    return f'<div class="hm-s"><table class="hm"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def heat(cols, rows, market, key, lim, rel):
    order = sorted(rows.items(), key=lambda kv: -kv[1]["cum"])
    if not rel:
        order = sorted(order + [(MARKET, market)], key=lambda kv: -kv[1]["cum"])
    body = ""
    for name, r in order:
        vals, cum = r[key], r["cum"]
        if rel:
            vals, cum = [v - b for v, b in zip(vals, market[key])], cum - market["cum"]
        body += (f'<tr{" class=mk" if name == MARKET else ""}><td>{html.escape(name)}</td>'
                 + "".join(cell(v, lim) for v in vals) + cell(cum, lim * 2.5) + "</tr>")
    return grid([*cols, f"{WEEKS}주 누적"], body)


def page_body(d):
    wl, dl, rows, market = tables(d)
    top = max(rows, key=lambda n: rows[n]["cum"])
    day1 = max(rows, key=lambda n: rows[n]["day"][-1])
    both = lambda *a: (f'<div data-p="abs">{heat(*a, False)}</div><div data-p="rel" hidden>{heat(*a, True)}</div>')
    lead = ""
    for i, w in enumerate(wl):
        s = sorted(rows, key=lambda n: -rows[n]["week"][i])
        line = lambda names: ", ".join(f'{html.escape(n)} {f1(rows[n]["week"][i])}' for n in names)
        lead += (f'<div class="hm-lead"><span>{w}</span><div><div class="up">▲ {line(s[:3])}</div>'
                 f'<div class="dn">▼ {line(s[-3:][::-1])}</div></div></div>')
    share = ""
    for n, r in rows.items():
        avg = mean(r["share"]) or 1
        share += f"<tr><td>{html.escape(n)}</td>" + "".join(
            f'<td style="background:color-mix(in oklab,#b7791f {round(max(0, min((v / avg - .7) / .8, 1)) * 85)}%,var(--bg))">{v:.1f}</td>'
            for v in r["share"]) + "</tr>"
    detail = ""
    for n, r in rows.items():
        body = "".join(f"<tr><td>{html.escape(s)}</td>" + "".join(cell(v, 15) for v in w) + cell(last, 15) + cell(c, 37.5) + "</tr>"
                       for s, w, last, c in sorted(r["stocks"], key=lambda x: -x[3]))
        detail += f'<details><summary>{html.escape(n)}</summary>{grid([*wl, dl[-1] + " 하루", "누적"], body, "종목")}</details>'
    y = d["days"]
    pv = d.get("provisional") or []
    note = f" · {', '.join(md(x) for x in pv)}은 시간외 가격이 섞일 수 있는 잠정치로, KRX 시세가 올라오면 바뀝니다" if pv else ""
    return f'''<div class="wrap">
<header><h1>코스닥 섹터 순환매 히트맵</h1>
<div class="sub">{fmt(y[0])} ~ {fmt(y[-1])} · 단위 % · 빨강 상승, 파랑 하락 · 섹터 등락률은 구성종목 단순평균</div></header>
<div>{WEEKS}주 누적 1위 <b>{html.escape(top)} {f1(rows[top]["cum"])}%</b>, {dl[-1]} 하루 1위 <b>{html.escape(day1)} {f1(rows[day1]["day"][-1])}%</b></div>
<div class="hm-seg" role="group" aria-label="표시 기준"><button type="button" data-m="abs" aria-pressed="true">등락률</button><button type="button" data-m="rel" aria-pressed="false">코스닥 대비</button></div>
<section class="hm-box"><h2>주간</h2>{both(wl, rows, market, "week", 12)}</section>
<section class="hm-box"><h2>주차별 강세·약세 섹터</h2>{lead}</section>
<section class="hm-box" id="daily"><h2>일간 (오른쪽이 최근)</h2>{both(dl, rows, market, "day", 8)}</section>
<section class="hm-box"><h2>거래대금 비중</h2><div class="sub" style="margin:0 0 8px">아래 섹터 전체의 거래대금(종가×거래량 근사) 중 비중. 진할수록 그 섹터의 평소보다 거래가 몰린 주</div>{grid(wl, share)}</section>
<section class="hm-box"><h2>구성종목</h2>{detail}</section>
<div class="foot">데이터: {html.escape(d["source"])}{note} · 섹터와 종목은 직접 고른 목록이라 거래소 업종 분류와 다르고, 최근 많이 오른 종목이 포함돼 누적 수익률이 좋게 보일 수 있습니다 · 투자 권유가 아닌 참고용</div>
</div>
<script>
const ends=()=>document.querySelectorAll('#daily .hm-s').forEach(e=>e.scrollLeft=e.scrollWidth);ends();
document.querySelectorAll('.hm-seg button').forEach(b=>b.onclick=()=>{{
document.querySelectorAll('.hm-seg button').forEach(x=>x.setAttribute('aria-pressed',x===b));
document.querySelectorAll('[data-p]').forEach(p=>p.hidden=p.dataset.p!==b.dataset.m);ends();}});
</script>'''


def fmt(d):
    return f"{d[:4]}-{d[4:6]}-{d[6:]}"


def load_body():
    """사이트에 넣을 (추가 CSS, 본문). 데이터가 없으면 None."""
    if not os.path.exists(DATA):
        return None
    with open(DATA, encoding="utf-8") as f:
        return CSS_HM, page_body(json.load(f))


if __name__ == "__main__":
    update(sys.argv[1])
