"""장기 거시 시계열: 기준금리 · M2 · CPI · 근원 CPI · 연준 순유동성(월평균) → data/macro_long.json
FRED 무료. 주 1회 갱신이면 충분 (월간 지표).

11-30 Ben: 한국은행 기준금리(kr_rate, ECOS 722Y001) 월별을 추가하고, FRED가 막혀도 파일을 비우지 않게
지난 값(macro_long.json)을 이어 쓰도록 바꿨다. 한국 기준금리는 FRED와 무관하게 ECOS로 따로 받는다.
11-30 Ben: 원/달러 환율(usdkrw, FRED EXKOUS 월평균)을 추가했다. 이번 달 월평균이 아직 공표 전이면
FRED 일별 DEXKOUS와 야후 KRW=X 최신 종가 중 더 최근 값으로 그 달을 채운다(한국 기준금리와 같은 방식).
"""
import json, os, sys
from collections import defaultdict
sys.path.insert(0, os.path.dirname(__file__))
from build_data import fred, http_get, ecos_series, yahoo  # noqa
import datetime

START = "1959-01-01"
SERIES = [("ff", "FEDFUNDS", START), ("m2", "M2SL", START), ("cpi", "CPIAUCSL", START),
          ("core", "CPILFESL", START), ("walcl", "WALCL", "2002-12-01"),
          ("tga", "WTREGEN", "2002-12-01"), ("rrp", "RRPONTSYD", "2002-12-01"),
          ("pce", "PCEPILFE", START), ("gs10", "GS10", START), ("unrate", "UNRATE", START)]


def monthly(rows):
    acc = defaultdict(list)
    for d, v in rows:
        acc[d[:7]].append(v)
    return {k: sum(v) / len(v) for k, v in sorted(acc.items())}


def usdkrw(prev):
    """원/달러 환율 (원). FRED EXKOUS(월평균) 1999-05~ · 이번 달은 더 최신인 일별 고시값으로 보충.
    FRED 일별 DEXKOUS와 야후 KRW=X 최신 종가 중 더 최근 날짜를 쓰고, FRED가 막히면 지난 파일 값을 이어 쓴다."""
    out = {}
    try:
        out = monthly(fred("EXKOUS", "1999-05-01"))
    except Exception as e:  # noqa
        print("usdkrw(EXKOUS) 실패", e, flush=True)
    best = None   # (날짜, 값, 출처) — 이번 달 몫
    try:
        today = datetime.date.today()
        daily = fred("DEXKOUS", (today - datetime.timedelta(days=45)).isoformat())
        if daily:
            best = (daily[-1][0], daily[-1][1], "DEXKOUS")
    except Exception as e:  # noqa
        print("usdkrw(DEXKOUS) 실패", e, flush=True)
    try:   # FRED H.10은 1주쯤 늦게 나온다 → 야후 원/달러 종가가 더 최근이면 그걸 쓴다
        rows = yahoo("KRW=X", "1y")
        if rows and (best is None or rows[-1][0] > best[0]):
            best = (rows[-1][0], rows[-1][4], "KRW=X")
    except Exception as e:  # noqa
        print("usdkrw(KRW=X) 실패", e, flush=True)
    if best:
        out[best[0][:7]] = best[1]
        print("usdkrw 이번 달", best, flush=True)
    if not out:
        out = prev_series(prev, "usdkrw")
    return dict(sorted(out.items()))


def ecos_m2(start="2000-01"):
    """한국 M2 (한국은행 ECOS 161Y005 BBHS00, 평잔·계절조정, 십억원).
    ECOS_API_KEY가 없으면 공개 sample 키(요청당 10건)로 10개월씩 나눠 받는다."""
    return dict(ecos_series("161Y005", "BBHS00", "M", start, datetime.date.today().strftime("%Y-%m")))


def ecos_rate(start="1999-05"):
    """한국은행 기준금리 (ECOS 722Y001 0101000, 연%) 월별. 1999-05부터.
    이번 달 월별 값이 아직 공표되지 않았으면(예: 2026-11-26 인상분) 최근 일별 값으로 이번 달을 채운다."""
    out = ecos_series("722Y001", "0101000", "M", start, datetime.date.today().strftime("%Y-%m"))
    out = dict(out)
    try:
        today = datetime.date.today()
        daily = ecos_series("722Y001", "0101000", "D", (today - datetime.timedelta(days=45)).isoformat(), today.isoformat())
        if daily:
            out[daily[-1][0][:7]] = daily[-1][1]
    except Exception as e:  # noqa
        print("ecos rate daily err", e, flush=True)
    return dict(sorted(out.items()))


def prev_series(prev, k):
    """지난 파일의 월별 시계열을 dict로 복원 (FRED·ECOS가 막힐 때 이어 쓰기)."""
    return {m: v for m, v in zip(prev.get("months") or [], prev.get(k) or []) if v is not None}


def main():
    prev = {}
    try:
        with open("data/macro_long.json", encoding="utf-8") as f:
            prev = json.load(f)
    except Exception as e:  # noqa
        print("prev macro_long 없음", e, flush=True)
    s = {}
    for k, sid, st in SERIES:
        try:
            s[k] = monthly(fred(sid, st))
            print(k, len(s[k]), list(s[k].items())[-1], flush=True)
        except Exception as e:  # noqa
            s[k] = prev_series(prev, k)
            print(f"{k} 실패(지난 값 {len(s[k])}개 유지)", e, flush=True)
    try:
        s["krm2"] = ecos_m2()
        print("krm2", len(s["krm2"]), list(s["krm2"].items())[-1] if s["krm2"] else None, flush=True)
    except Exception as e:  # noqa
        print("krm2 실패", e, flush=True); s["krm2"] = prev_series(prev, "krm2")
    try:
        s["kr_rate"] = ecos_rate()
        print("kr_rate", len(s["kr_rate"]), list(s["kr_rate"].items())[-1] if s["kr_rate"] else None, flush=True)
    except Exception as e:  # noqa
        print("kr_rate 실패", e, flush=True); s["kr_rate"] = prev_series(prev, "kr_rate")
    try:
        s["usdkrw"] = usdkrw(prev)
        print("usdkrw", len(s["usdkrw"]), list(s["usdkrw"].items())[-1] if s["usdkrw"] else None, flush=True)
    except Exception as e:  # noqa
        print("usdkrw 실패", e, flush=True); s["usdkrw"] = prev_series(prev, "usdkrw")
    months = sorted(set(s["m2"]) | set(s["cpi"]) | set(s["ff"]) | set(s["kr_rate"]) | set(s["usdkrw"]))
    if len(months) < 100:   # FRED·ECOS가 모두 막힌 경우 — 빈 파일로 덮어쓰지 않는다
        print("months too short, 기존 파일 유지", len(months), flush=True)
        return 1
    nl = {}
    for m in s["walcl"]:
        if m in s["tga"] and s["rrp"]:
            # WALCL·WTREGEN 백만$, RRP 십억$ → 십억$
            nl[m] = s["walcl"][m] / 1000 - s["tga"][m] / 1000 - s["rrp"].get(m, 0)
    out = {"months": months}
    for k in ["ff", "m2", "cpi", "core", "pce", "krm2", "gs10", "unrate", "kr_rate"]:
        out[k] = [round(s[k][m], 4) if m in s[k] else None for m in months]
    out["usdkrw"] = [round(s["usdkrw"][m], 1) if m in s["usdkrw"] else None for m in months]
    out["netliq"] = [round(nl[m], 1) if m in nl else None for m in months]
    if not nl:   # FRED 순유동성 원자료(WALCL·TGA·RRP)는 파일에 남기지 않으므로, 실패 시 지난 netliq를 그대로 쓴다
        pn = prev_series(prev, "netliq")
        out["netliq"] = [pn.get(m) for m in months]
    os.makedirs("data", exist_ok=True)
    json.dump(out, open("data/macro_long.json", "w"), separators=(",", ":"))
    print("ok", len(months), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
