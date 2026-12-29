"""수집 → 해설 → 렌더 → 사이트 생성을 한 번에 실행한다 (GitHub Actions용).

    python briefing.py day                  # 마감된 최근 거래일들 중 빠졌거나 장중에 끊긴 날을 채움
    python briefing.py day --asof 20261215  # 특정 거래일 다시 만들기
    python briefing.py week                 # 마감된 최근 거래일이 속한 주
    python briefing.py month                # 지난달 (매월 1일용)
    python briefing.py kosdaq               # 코스닥 히트맵만 다시 만들기 (다른 실행에서도 함께 갱신됨)

GitHub 예약 실행은 몇 시간씩 늦게 시작될 수 있어서, 실행 시각이 아니라 "이미 마감된 거래일"을 기준으로 삼는다.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import build_site
import commentary
import kosdaq
import sector_flow

BASE = os.path.dirname(os.path.abspath(__file__))
REPORTS = os.path.join(BASE, "reports")
KST = timezone(timedelta(hours=9))


def run(*args):
    out = subprocess.run([sys.executable, os.path.join(BASE, "sector_flow.py"), *args],
                         check=True, capture_output=True, text=True, encoding="utf-8",
                         env={**os.environ, "PYTHONIOENCODING": "utf-8"}).stdout
    print(out, end="")
    return dict(re.findall(r"^([A-Z_]+): (\S+)", out, re.M))


def set_output(name, value):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")


def closed_days():
    """분봉에 09:00부터 15:30 종가까지 다 있는(=마감된) 최근 거래일 목록, 오래된 순.
    네이버 분봉은 약 6~7거래일치만 남아 있어서 그 안에서만 다시 만들 수 있다."""
    first, last = {}, {}
    for d, t, _ in sector_flow.minutes(sector_flow.SECTORS[0][1]):
        first[d] = min(first.get(d, "9999"), t)
        last[d] = max(last.get(d, ""), t)
    return sorted(d for d in last if first[d] <= "0901" and last[d] >= "1530")


def day_complete(day):
    """저장된 일간 리포트가 장 마감까지 담고 있는지."""
    path = os.path.join(REPORTS, f"day_{day}.json")
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as f:
        pts = json.load(f)["cards"][0]["pts"]
    return bool(pts) and pts[-1][2] >= "15:20"


def make(period, asof, fresh_commentary=False):
    info = run("--period", period, "--asof", asof)
    stem = os.path.join(REPORTS, f"{period}_{info['KEY']}")
    cpath = stem + "_commentary.html"
    if os.path.exists(cpath) and not fresh_commentary and not os.environ.get("REGENERATE_COMMENTARY"):
        print("기존 해설 유지:", cpath)  # 같은 기간을 다시 돌려도 손으로 고친 해설을 덮어쓰지 않는다
    else:
        commentary.write(stem + ".json", stem + ".txt", cpath)
    run("--period", period, "--render", info["KEY"])
    return info["KEY"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("period", choices=["day", "week", "month", "kosdaq"])
    ap.add_argument("--asof", help="YYYYMMDD 또는 yesterday")
    a = ap.parse_args()

    today = datetime.now(KST)
    if a.asof == "yesterday":
        a.asof = (today - timedelta(days=1)).strftime("%Y%m%d")

    closed = closed_days()
    if not closed:
        print("마감된 거래일 데이터를 찾지 못함")
        set_output("skipped", "true")
        return

    made = []
    if a.period == "kosdaq":
        kosdaq.update(closed[-1])  # 직접 실행했을 때는 실패를 그대로 드러낸다
        build_site.build()
        set_output("skipped", "false")
        set_output("key", closed[-1])
        return
    if a.period == "day":
        if a.asof:
            made.append(make("day", a.asof, fresh_commentary=True))
        else:
            for d in closed:
                if day_complete(d):
                    continue
                # 빠졌거나 장중에 끊긴 리포트: 해설도 그 데이터로 다시 쓴다
                print(f"{d}: 일간 리포트 생성")
                made.append(make("day", d, fresh_commentary=True))
    elif a.period == "week":
        made.append(make("week", a.asof or closed[-1]))
    else:
        # 실행이 며칠 늦어져도 지난달을 만든다
        prev_month_end = today.replace(day=1) - timedelta(days=1)
        made.append(make("month", a.asof or prev_month_end.strftime("%Y%m%d")))

    if not made:
        print("새로 만들 리포트 없음 — 최근 거래일", closed[-1], "까지 모두 마감 데이터로 저장돼 있음")
        set_output("skipped", "true")
        return
    try:
        kosdaq.update(closed[-1])
    except Exception as e:  # 히트맵이 실패해도 섹터 리포트는 배포한다 (히트맵은 직전 데이터 유지)
        print("코스닥 히트맵 갱신 실패:", repr(e))
    build_site.build()
    set_output("skipped", "false")
    set_output("key", " ".join(made))


if __name__ == "__main__":
    main()
