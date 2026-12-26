#!/usr/bin/env python3
"""시세·거시 데이터 수집 + 지표 계산 + 백테스트 → data/market.json, data/backtest.json

GitHub Actions에서 실행한다 (표준 라이브러리만 사용).
데이터: Yahoo Finance chart API(15분 지연), Naver 차트(국내 ETF), FRED fredgraph.csv(키 불필요),
CNN 공포탐욕(비공식, 실패해도 무시).
"""
import bisect, csv, io, json, math, os, sys, time, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

# (심볼, 표시명, 그룹, 통화, 소스)
SYMBOLS = [
    ("QQQ", "나스닥100 (QQQ)", "지수", "USD", "y"),
    ("^IXIC", "나스닥 종합", "지수", "USD", "y"),
    ("^GSPC", "S&P 500", "지수", "USD", "y"),
    ("^VIX", "VIX", "지수", "USD", "y"),
    ("^KS11", "코스피", "지수", "KRW", "y"),
    ("^KQ11", "코스닥", "지수", "KRW", "y"),   # 11-20 Ben: 고점 대비 하락률 비교
    ("KRW=X", "원/달러", "지수", "KRW", "y"),
    ("JPYKRW=X", "원/엔", "지수", "KRW", "y"),
    ("CL=F", "WTI 유가", "지수", "USD", "y"),   # 11-21 Ben: 유가(배럴). 거시 점검 탭 판정 카드 + 시세 지수 표
    ("QQQM", "QQQM", "1배 지수", "USD", "y"),
    ("SPYM", "SPYM", "1배 지수", "USD", "y"),
    ("MGK", "MGK", "1배 지수", "USD", "y"),
    ("TOPT", "Top20", "1배 지수", "USD", "y"),   # 11-21 Ben: iShares Top 20 U.S. Stocks ETF. 시세 탭 표시용(적립·추천 규칙엔 넣지 않음)
    # 섹터: SPDR 11개 섹터 + 반도체 SOXX (11-08 Ben, 중복 SMH 제외)
    ("XLK", "기술", "섹터", "USD", "y"),
    ("SOXX", "반도체", "섹터", "USD", "y"),
    ("XLC", "커뮤니케이션", "섹터", "USD", "y"),
    ("XLY", "경기소비재", "섹터", "USD", "y"),
    ("XLP", "필수소비재", "섹터", "USD", "y"),
    ("XLV", "헬스케어", "섹터", "USD", "y"),
    ("XLF", "금융", "섹터", "USD", "y"),
    ("XLI", "산업재", "섹터", "USD", "y"),
    ("XLE", "에너지", "섹터", "USD", "y"),
    ("XLB", "소재", "섹터", "USD", "y"),
    ("XLU", "유틸리티", "섹터", "USD", "y"),
    ("XLRE", "부동산", "섹터", "USD", "y"),
    ("QLD", "QLD (2배)", "레버리지", "USD", "y"),
    ("TQQQ", "TQQQ (3배)", "레버리지", "USD", "y"),
    ("SOXL", "SOXL (3배)", "레버리지", "USD", "y"),
    ("SCHD", "SCHD", "배당", "USD", "y"),
    ("JEPI", "JEPI", "배당", "USD", "y"),
    ("JEPQ", "JEPQ", "배당", "USD", "y"),
    ("DIVO", "DIVO", "배당", "USD", "y"),
    ("FDVV", "FDVV", "배당", "USD", "y"),
    ("VIG", "VIG", "배당", "USD", "y"),
    ("DGRO", "DGRO", "배당", "USD", "y"),
    ("O", "리얼티인컴 O", "배당", "USD", "y"),
    ("MO", "알트리아 MO", "배당", "USD", "y"),
    ("SGOV", "SGOV", "현금·채권", "USD", "y"),
    # 금·비트코인 (11-13 Ben). IBIT은 국내 증권사 매수 불가, 비트코인 현물 가격 참고용
    ("GLD", "금 (GLD)", "금·비트코인", "USD", "y"),
    ("BITO", "비트코인 선물 1배", "금·비트코인", "USD", "y"),
    ("BITU", "비트코인 2배", "금·비트코인", "USD", "y"),
    ("IBIT", "비트코인 현물 (참고, 국내 매수 불가)", "금·비트코인", "USD", "y"),
    ("BTC-USD", "비트코인 현물 (BITO 상한 낙폭 기준)", "금·비트코인", "USD", "y"),   # 11-14 Ben: 고점 −70% 6%, −80% 9%
    ("TLT", "TLT", "현금·채권", "USD", "y"),
    ("1489.T", "도쿄 1489", "기타", "JPY", "y"),
    ("MAGS", "MAGS", "빅테크", "USD", "y"),
    ("NVDA", "엔비디아", "빅테크", "USD", "y"),
    ("AAPL", "애플", "빅테크", "USD", "y"),
    ("MSFT", "마이크로소프트", "빅테크", "USD", "y"),
    ("AMZN", "아마존", "빅테크", "USD", "y"),
    ("GOOGL", "알파벳", "빅테크", "USD", "y"),
    ("META", "메타", "빅테크", "USD", "y"),
    ("AVGO", "브로드컴", "빅테크", "USD", "y"),
    ("TSLA", "테슬라", "빅테크", "USD", "y"),
    ("BRK-B", "버크셔", "빅테크", "USD", "y"),
    ("TSM", "TSMC", "빅테크", "USD", "y"),
    ("SPCX", "스페이스X", "빅테크", "USD", "y"),   # 11-14 Ben. 2026-06-12 상장(나스닥), 이력 짧아 200일선 없음
    ("ANT", "앤트로픽", "빅테크", "USD", "y"),   # 11-20 Ben. 2026-11-19 상장(나스닥). 이력 1~2일이라 200일선·40주선·RSI·%B 없음
    # 관심 성장주 (11-14 Ben): 모니터링 위주. 스윙 신호는 1년 고점 −70% + RSI ≤ 30, 1회 12.5% (index.html SWING_TH.g)
    ("IONQ", "아이온큐", "성장주", "USD", "y"),
    ("RKLB", "로켓랩", "성장주", "USD", "y"),
    # 11-18 Ben 추가: 성장주 심리 지표
    ("IREN", "아이렌 (AI 데이터센터)", "성장주", "USD", "y"),
    ("PLTR", "팔란티어", "성장주", "USD", "y"),   # 개인 투자자 성장주 심리 대표
    ("CRSP", "크리스퍼 (바이오)", "성장주", "USD", "y"),   # ARKG 대표 보유, 고변동 바이오
    ("ARKK", "ARK 혁신 ETF", "성장주", "USD", "y"),
    ("ARKG", "ARK 유전체 ETF", "성장주", "USD", "y"),
    # 국내 상장 (연금·IRP)
    ("069500", "KODEX 200", "국내", "KRW", "n"),
    ("360750", "TIGER 미국S&P500", "국내", "KRW", "n"),
    ("426030", "TIME 미국나스닥100액티브", "국내", "KRW", "n"),
    ("133690", "TIGER 미국나스닥100", "국내", "KRW", "n"),
    ("0048J0", "KODEX 미국머니마켓액티브", "국내", "KRW", "n"),
    ("0046A0", "TIGER 미국초단기국채", "국내", "KRW", "n"),
    ("0137W0", "KIWOOM 미국S&P500&GOLD", "국내", "KRW", "n"),
    ("458730", "TIGER 미국배당다우존스", "국내", "KRW", "n"),
    # 11-22 Ben: 국내 상장 ETF 추가(커버드콜·금). 표시용이며 적립·추천 규칙은 그대로
    ("486290", "TIGER 미국나스닥100타겟데일리커버드콜", "국내", "KRW", "n"),
    ("441640", "KODEX 미국배당커버드콜액티브", "국내", "KRW", "n"),
    ("473640", "HANARO 글로벌금채굴기업", "국내", "KRW", "n"),
    ("411060", "ACE KRX금현물", "국내", "KRW", "n"),
    # 11-22 Ben: 국내 상장 미국 빅테크 집중 ETF(Yahoo 465580.KS). 표시용이며 적립·추천 규칙은 그대로
    ("465580", "ACE 미국빅테크TOP7 Plus", "국내", "KRW", "n"),
    # 11-22 Ben: 국내 상장 200 위클리 커버드콜 ETF. 표시용이며 적립·추천 규칙은 그대로
    ("498400", "KODEX 200타겟위클리커버드콜", "국내", "KRW", "n"),
]

FRED = {
    "hy": "BAMLH0A0HYM2", "t10y2y": "T10Y2Y", "dgs2": "DGS2", "dgs10": "DGS10", "fedu": "DFEDTARU",
    "sahm": "SAHMREALTIME", "unrate": "UNRATE", "icsa": "ICSA",
    "walcl": "WALCL", "tga": "WTREGEN", "rrp": "RRPONTSYD", "sofr": "SOFR", "iorb": "IORB",
    "vix": "VIXCLS",
    # 11-18 Ben: 경고용 (판정 미반영). CCC·BB는 FRED가 최근 3년만 제공
    "ccc": "BAMLH0A3HYC", "bb": "BAMLH0A1HYBB", "sloos": "DRTSCILM",
}


def http_get(url, tries=2, timeout=20, headers=None):
    last = None
    for i in range(tries):
        try:
            h = {"User-Agent": UA, "Accept": "*/*"}
            h.update(headers or {})
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa
            last = e
            time.sleep(2 * (i + 1))
    raise last


# ---------- 유사 폭락장 궤적 (11-23 Ben) ----------
# 거시 점검 탭 '유사 폭락장 · 현재 위치' 카드용. 최근 2년(약 504거래일) 최고 종가를 고점으로 잡고,
# 고점일부터 최신 거래일까지 거래일차(0..N)와 고점 대비 하락률(%)을 담는다. 화면은 dd ≤ -15%일 때만 그린다.
CRASH_LOOK = 504


def crash_track(rows, vix_rows=None, macro=None):
    c = [r[4] for r in rows]
    n = len(c)
    if n < 30:
        raise ValueError("too few bars")
    lo = max(0, n - CRASH_LOOK)
    pk = max(range(lo, n), key=lambda i: c[i])
    peak = c[pk]
    pts = [[i - pk, round((c[i] / peak - 1) * 100, 1)] for i in range(pk, n)]
    if len(pts) > 400:   # 아주 긴 하락이면 하루 걸러 담아 파일 크기를 묶는다 (마지막 날은 유지)
        pts = pts[::2] + ([pts[-1]] if (len(pts) - 1) % 2 else [])
    out = {"peak_date": rows[pk][0], "peak": round(peak, 2), "days": n - 1 - pk,
           "dd": round((c[-1] / peak - 1) * 100, 1), "points": pts, "live": {}}
    live = out["live"]
    mk = macro or {}
    # 10년물·장단기차·연준 기조는 이번 실행에서 이미 받아 둔 macro 값을 그대로 쓴다
    if mk.get("dgs10", {}).get("v") is not None:
        live["us10y"] = mk["dgs10"]["v"]
    if mk.get("t10y2y", {}).get("v") is not None:
        live["curve"] = mk["t10y2y"]["v"]
    f = mk.get("fedu") or {}
    ch = f.get("changes") or []
    if ch:
        try:
            ago = (datetime.strptime(rows[-1][0], "%Y-%m-%d") - datetime.strptime(ch[-1]["date"], "%Y-%m-%d")).days
        except Exception:  # noqa
            ago = 999
        live["fed"] = ("hike" if ch[-1]["delta"] > 0 else "cut") if ago <= 240 else "hold"
        live["fedchg"] = ch[-1]["delta"]
        live["fed_date"] = ch[-1]["date"]
    if vix_rows:   # 고점 이후 최고 VIX — 과거 하락장의 '구간 최고 VIX'와 같은 방식
        vs = [r[4] for r in vix_rows if r[0] >= out["peak_date"]]
        if vs:
            live["vix_max"] = round(max(vs), 1)
    # 신용 스프레드: FRED 무료 하이일드 이력이 2023-11부터라 과거 비교는 Baa−10년(1986~)으로 통일한다
    try:
        baa = [x for x in fred("BAA10Y", out["peak_date"]) if x[0] >= out["peak_date"]]
        if baa:
            live["cred"] = round(baa[-1][1], 2)
            live["cred0"] = round(baa[0][1], 2)
            live["cred_max"] = round(max(x[1] for x in baa), 2)
    except Exception as e:  # noqa
        print("crash cred fail", e, flush=True)
    return out


# ---------- 소스 ----------
def clean_jumps(sym, rows):
    """12-26: Yahoo 원자료의 하루짜리 튐(1489.T 2024-01-17~18 2,080→70엔)과 분할 미반영 계단을 정리.
    하루 종가가 직전의 3배 초과·1/3 미만이면: 3거래일 안에 직전 값 ±20%로 돌아오면 튐 → 직전 봉으로 대체,
    안 돌아오면 분할 → 그 전 기록을 비율만큼 맞춤(종가 기준 지표·고점이 끊기지 않게)."""
    rows = [list(r) for r in rows]
    i = 1
    while i < len(rows):
        p, c = rows[i - 1][4], rows[i][4]
        if p and c and (c / p > 3 or c / p < 1 / 3):
            back = next((j for j in range(i + 1, min(i + 4, len(rows))) if abs(rows[j][4] / p - 1) <= 0.2), None)
            if back is not None:
                for k in range(i, back):
                    rows[k] = [rows[k][0]] + rows[i - 1][1:]
                print(f"{sym}: 튐 {rows[i][0]} {c} → {p} ({back - i}일)", flush=True)
                i = back
                continue
            f = c / p
            for k in range(i):
                rows[k][1:5] = [x * f for x in rows[k][1:5]]
            print(f"{sym}: 계단 {rows[i][0]} ×{f:.4f} (분할 추정, 이전 기록 보정)", flush=True)
        i += 1
    return [tuple(r) for r in rows]


def yahoo(sym, rng="10y"):
    """[(date, open, high, low, close, adjclose)]"""
    q = urllib.request.quote(sym)
    for host in ("query1", "query2"):
        try:
            # range=max는 일봉 대신 월봉을 돌려주므로 period1/period2로 요청
            p2 = int(time.time()) + 86400
            p1 = 0 if rng == "max" else p2 - int(365.25 * 86400 * int(rng.rstrip("y")))
            txt = http_get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}?period1={p1}&period2={p2}&interval=1d&includeAdjustedClose=true")
            j = json.loads(txt)["chart"]["result"][0]
            ts = j["timestamp"]; qu = j["indicators"]["quote"][0]
            adj = j["indicators"].get("adjclose", [{}])[0].get("adjclose", qu["close"])
            off = j["meta"].get("gmtoffset", 0)
            out = []
            for i, t in enumerate(ts):
                c = qu["close"][i]
                if c is None:
                    continue
                d = datetime.fromtimestamp(t + off, tz=timezone.utc).strftime("%Y-%m-%d")
                o, h, l = qu["open"][i] or c, qu["high"][i] or c, qu["low"][i] or c
                out.append((d, o, h, l, c, adj[i] if adj[i] is not None else c))
            # 같은 날짜 중복 제거 (장중 마지막 봉)
            ded = {}
            for r in out:
                ded[r[0]] = r
            rows = [ded[k] for k in sorted(ded)]
            # 11-20: 장 마감 직후 Yahoo 일봉 목록에서 당일 봉이 잠깐 빠지는 경우가 있음(11-20 02:19Z 실행이 11-18 종가로 되돌아감).
            # meta의 정규장 가격·시각이 마지막 봉보다 새로우면 그 값으로 당일 봉을 채운다.
            m = j["meta"]; mt, mp = m.get("regularMarketTime"), m.get("regularMarketPrice")
            if mt and mp and rows:
                md = datetime.fromtimestamp(mt + off, tz=timezone.utc).strftime("%Y-%m-%d")
                if md > rows[-1][0]:
                    rows.append((md, mp, m.get("regularMarketDayHigh") or mp, m.get("regularMarketDayLow") or mp, mp, mp))
            rows = clean_jumps(sym, rows)
            if len(rows) > 300:
                gaps = [(datetime.strptime(rows[i][0], "%Y-%m-%d") - datetime.strptime(rows[i-1][0], "%Y-%m-%d")).days for i in range(len(rows)-250, len(rows))]
                if max(gaps) > 10:
                    raise ValueError(f"{sym}: 일봉이 아님 (간격 {max(gaps)}일)")
            return rows
        except Exception as e:  # noqa
            err = e
    raise err


def yahoo_meta(sym):
    """11-21 Ben: chart API meta (최신 호가 regularMarketPrice·직전 종가 chartPreviousClose)"""
    q = urllib.request.quote(sym)
    for host in ("query1", "query2"):
        try:
            j = json.loads(http_get(f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}?range=1d&interval=15m"))["chart"]["result"][0]
            return j.get("meta") or {}
        except Exception as e:  # noqa
            err = e
    raise err


# ---------- 시가총액 1~12위 (11-21 Ben) ----------
# 시세 탭 '빅테크': MAGS(대표 바스켓) 아래에 실제 미국·글로벌 시가총액 1~12위를 시총 순으로 세운다.
# Yahoo quote API(getcrumb + v7/finance/quote)로 실시간 marketCap을 받고, 실패하면 지난 저장값 순서로 폴백.
BT_N = 12
BT_UNIVERSE = [   # 시총 상위 후보군 (2026-11-21 확인: 12위 LLY 1.20T, 13위 ANT 1.19T, 14위 WMT 1.02T)
    "NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "BRK-B", "TSM", "SPCX", "ANT",
    "LLY", "WMT", "JPM", "V", "ORCL", "XOM", "MA", "UNH", "COST", "NFLX",
    "AMD", "JNJ", "ABBV", "ASML", "KO", "PG",   # 12위 근처까지 확인용 (0.4T 이상)
]
BT_NAMES = {"LLY": "일라이릴리", "WMT": "월마트", "JPM": "JP모건", "V": "비자", "ORCL": "오라클",
            "XOM": "엑슨모빌", "MA": "마스터카드", "UNH": "유나이티드헬스", "COST": "코스트코",
            "NFLX": "넷플릭스", "AMD": "AMD", "JNJ": "존슨앤존슨", "ABBV": "애브비", "ASML": "ASML",
            "KO": "코카콜라", "PG": "P&G"}
BT_BARS = {}   # 연초 종가만 필요한 종목의 1년 일봉 캐시


def yahoo_quotes(syms, chunk=12):
    """v7/finance/quote → {sym: {mcap, price, chg}}. crumb은 쿠키(A3)를 심은 뒤 받아야 한다."""
    import http.cookiejar
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def g(u, tries=3):
        last = None
        for i in range(tries):   # crumb은 이 세션(A3 쿠키)에 묶인다 → 같은 opener로 받아야 함
            try:
                req = urllib.request.Request(u, headers={"User-Agent": UA, "Accept": "*/*"})
                with op.open(req, timeout=20) as r:
                    return r.read().decode("utf-8", "replace")
            except Exception as e:  # noqa
                last = e
                time.sleep(1.5 * (i + 1))
        raise last
    crumb = ""
    try:
        try:
            g("https://fc.yahoo.com")   # 404지만 쿠키가 심긴다 (없으면 crumb 401)
        except Exception:  # noqa
            pass
        crumb = g("https://query2.finance.yahoo.com/v1/test/getcrumb").strip()
    except Exception as e:  # noqa
        print("crumb fail", e, flush=True)
    out = {}
    for i in range(0, len(syms), chunk):
        u = "https://query2.finance.yahoo.com/v7/finance/quote?symbols=" + urllib.request.quote(",".join(syms[i:i + chunk]))
        if crumb:
            u += "&crumb=" + urllib.request.quote(crumb)
        j = json.loads(g(u))
        for q in j.get("quoteResponse", {}).get("result", []):
            mc, p = q.get("marketCap"), q.get("regularMarketPrice")
            if not mc or not p:
                continue
            out[q["symbol"]] = {"mcap": float(mc), "price": float(p), "chg": q.get("regularMarketChangePercent")}
        time.sleep(0.3)
    return out


def bt_bars(sym, hist):
    if sym in hist:
        return hist[sym]
    if sym not in BT_BARS:
        try:
            BT_BARS[sym] = yahoo(sym, "1y")
        except Exception as e:  # noqa
            print("bt bars fail", sym, e, flush=True)
            BT_BARS[sym] = []
    return BT_BARS[sym]


def jan_adj(sym, hist, ref):
    """올해 첫 거래일 수정주가와 최신 수정주가. 연초 상장 전이면 (None, None)."""
    rows = bt_bars(sym, hist)
    if not rows or not ref:
        return None, None
    hit = next((r for r in rows if r[0] >= ref), None)
    if not hit:
        return None, None
    if abs((datetime.strptime(hit[0], "%Y-%m-%d") - datetime.strptime(ref, "%Y-%m-%d")).days) > 4:
        return None, None   # SPCX(2026-06-12)·ANT(2026-11-19)처럼 연초에 없던 종목
    return hit[5], rows[-1][5]


def bigtech_rank(quotes, hist, symbols, prev_block, now):
    """시총 1~12위 + 직전 대비·연초 대비 순위 변동 + 연초 Top12 진입·이탈."""
    year = now.year
    names = {s: v.get("name") for s, v in symbols.items()}

    def nm(s):
        n = names.get(s)
        return n if n and n != s else BT_NAMES.get(s, s)
    ref = None   # 올해 첫 거래일 (QQQ 등 확실한 종목의 일봉에서)
    for s in ("QQQ", "AAPL", "^GSPC", "MSFT"):
        ref = next((r[0] for r in hist.get(s, []) if r[0] >= f"{year}-01-01"), None)
        if ref:
            break
    cur = sorted(((s, q["mcap"]) for s, q in quotes.items()), key=lambda x: -x[1])
    cm = dict(cur)
    top = cur[:BT_N]
    idx = {s: i + 1 for i, (s, _) in enumerate(cur)}
    # 연초 스냅샷: 파일에 있으면 그대로, 없으면 현재 시총 × (연초 종가 / 현재가)로 역산해 저장
    path = os.path.join(DATA, "bigtech_baseline.json")
    try:
        allb = json.load(open(path, encoding="utf-8"))
    except Exception:  # noqa
        allb = {}
    snap = allb.get(str(year))
    # 파일이 없거나 지워지면 지난 market.json에 같이 저장한 스냅샷을 이어쓴다
    # (update-data가 market.json만 커밋해도 기준 스냅샷이 해를 넘겨 유지되게)
    if not (snap and snap.get("rows")):
        pb = (prev_block or {}).get("baseline")
        if pb and pb.get("rows") and str(pb.get("date", ""))[:4] == str(year):
            snap = pb
            allb[str(year)] = snap
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(allb, f, ensure_ascii=False, separators=(",", ":"))
            except Exception:  # noqa
                pass
    derived = False
    if not (snap and snap.get("rows")) and ref:
        rows_b = []
        for s, m in cur:
            a0, a1 = jan_adj(s, hist, ref)
            if not a0 or not a1:
                continue
            rows_b.append((m * a0 / a1, s))
        rows_b.sort(key=lambda x: -x[0])
        snap = {"date": ref, "src": "derived", "rows": [{"sym": s, "rank": i + 1, "mcap_t": round(m / 1e12, 2)}
                                                           for i, (m, s) in enumerate(rows_b)]}
        allb[str(year)] = snap
        derived = True
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(allb, f, ensure_ascii=False, separators=(",", ":"))
        except Exception as e:  # noqa
            print("baseline save fail", e, flush=True)
    base = (snap or {}).get("rows") or []
    base_idx = {r["sym"]: r["rank"] for r in base}
    prev_idx = {r["sym"]: r["rank"] for r in (prev_block or {}).get("rows", [])}
    rows = []
    for i, (s, m) in enumerate(top):
        rank, pr, yr = i + 1, prev_idx.get(s), base_idx.get(s)
        rows.append({"rank": rank, "sym": s, "name": nm(s), "mcap_t": round(m / 1e12, 2),
                     "prev_rank": pr, "rank_diff": (pr - rank) if pr else None,
                     "ytd_rank": yr, "ytd_diff": (yr - rank) if yr else None,
                     "is_new": pr is None, "is_ytd_new": (yr is None or yr > BT_N)})
    below = [{"rank": i + 1, "sym": s, "name": nm(s), "mcap_t": round(m / 1e12, 2)}
             for i, (s, m) in enumerate(cur[BT_N:BT_N + 3], start=BT_N)]
    in_top = {s for s, _ in top}
    exited_ytd = [{"sym": r["sym"], "name": nm(r["sym"]), "ytd_rank": r["rank"], "now_rank": idx.get(r["sym"]),
                   "mcap_t": round(cm.get(r["sym"], 0) / 1e12, 2)} for r in base
                  if r["rank"] <= BT_N and r["sym"] not in in_top]
    exited_prev = [{"sym": r["sym"], "name": nm(r["sym"]), "prev_rank": r["rank"], "now_rank": idx.get(r["sym"]),
                    "mcap_t": round(cm.get(r["sym"], 0) / 1e12, 2)} for r in (prev_block or {}).get("rows", [])
                   if r["sym"] not in in_top]
    return {"asof": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "n": BT_N,
            "ytd_date": (snap or {}).get("date"), "ytd_src": "derived" if derived else ((snap or {}).get("src") or "snapshot"),
            "rows": rows, "below": below, "exited_ytd": exited_ytd, "exited_prev": exited_prev,
            "baseline": snap}   # 올해 스냅샷을 market.json에 같이 남겨 해가 바뀜도 유지


def naver(code, count=800):
    txt = http_get(f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={count}&requestType=0")
    out = []
    for part in txt.split('data="')[1:]:
        f = part.split('"')[0].split("|")
        d = f"{f[0][:4]}-{f[0][4:6]}-{f[0][6:8]}"
        o, h, l, c = (float(x) for x in f[1:5])
        out.append((d, o, h, l, c, c))
    return out


# ---------- 한국은행 ECOS (11-30 Ben) ----------
# 통계표 722Y001 '한국은행 기준금리 및 여수신금리' 항목 0101000(한국은행 기준금리, 연%).
# ECOS_API_KEY가 없으면 공개 sample 키로 요청당 최대 10건씩 나눠 받는다(레포의 macro_long.ecos_m2와 같은 방식).
def ecos_series(stat, item, freq, start, end, timeout=25):
    """ECOS 통계 조회 → [(YYYY-MM-DD 또는 YYYY-MM, 값)] 오름차순.
    freq: "M"(월, start/end=YYYY-MM) 또는 "D"(일, YYYY-MM-DD)"""
    key = os.environ.get("ECOS_API_KEY") or "sample"
    step = 10 if key == "sample" else 400
    out = []
    if freq == "M":
        sy, sm = int(start[:4]), int(start[5:7])
        ey, em = int(end[:4]), int(end[5:7])
        i, i1 = sy * 12 + sm - 1, ey * 12 + em - 1
        while i <= i1:
            j = min(i + step - 1, i1)
            a, b = f"{i // 12}{i % 12 + 1:02d}", f"{j // 12}{j % 12 + 1:02d}"
            url = f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/{step}/{stat}/M/{a}/{b}/{item}"
            try:
                for r in (json.loads(http_get(url, timeout=timeout)).get("StatisticSearch") or {}).get("row", []):
                    out.append((r["TIME"][:4] + "-" + r["TIME"][4:6], float(r["DATA_VALUE"])))
            except Exception as e:  # noqa
                print("ecos err", stat, a, b, e, flush=True)
            i = j + 1
    else:
        d0 = datetime.strptime(start, "%Y-%m-%d").date()
        d1 = datetime.strptime(end, "%Y-%m-%d").date()
        while d0 <= d1:
            d2 = min(d0 + timedelta(days=step - 1), d1)
            url = (f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/{step}/{stat}/D/"
                   f"{d0:%Y%m%d}/{d2:%Y%m%d}/{item}")
            try:
                for r in (json.loads(http_get(url, timeout=timeout)).get("StatisticSearch") or {}).get("row", []):
                    t = r["TIME"]
                    out.append((t[:4] + "-" + t[4:6] + "-" + t[6:8], float(r["DATA_VALUE"])))
            except Exception as e:  # noqa
                print("ecos err", stat, d0, d2, e, flush=True)
            d0 = d2 + timedelta(days=1)
    return sorted(out)


def kr_base_rate(now=None):
    """한국은행 기준금리 현재값·최근 변경 이력 (ECOS 722Y001 0101000, 일별).
    FRED와 무관하게 한국 값만으로 만들고, 미국 금리가 없어도 화면은 이 값만 표시한다.
    15분마다 도는 빌드에서 ECOS를 과하게 부르지 않게 최근 200일만 받고, 호출 쪽에서 하루 1회 캐시한다."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    rows = ecos_series("722Y001", "0101000", "D", (today - timedelta(days=200)).isoformat(), today.isoformat())
    if not rows:
        raise ValueError("ecos rows empty")
    d, v = rows[-1]
    i = len(rows) - 1
    while i > 0 and abs(rows[i - 1][1] - v) < 1e-9:   # 현재 금리가 시작된 날까지 거슬러 올라간다
        i -= 1
    prev_v, prev_d = (rows[i - 1][1], rows[i - 1][0]) if i > 0 else (None, None)
    changes = [{"date": rows[k][0], "delta": round(rows[k][1] - rows[k - 1][1], 3), "v": rows[k][1]}
               for k in range(1, len(rows)) if abs(rows[k][1] - rows[k - 1][1]) > 1e-9]
    sp = rows[-120:]
    return {"v": v, "date": d, "eff": rows[i][0], "prev_v": prev_v, "prev_date": prev_d,
            "delta_bp": round((v - prev_v) * 100) if prev_v is not None else None,
            "changes": changes[-8:], "spark": [x[1] for x in sp],
            "spark_dates": [sp[0][0], sp[-1][0]],
            "updated": now.strftime("%Y-%m-%dT%H:%M:%SZ")}


# ---------- 한국 국고채 10년물 (2026-12-14 Ben) ----------
# 박종훈: 한국 10년물 국고채가 4.0%를 넘으면 6~9개월 시차를 두고 가계 원리금 부담 → 소비 위축 → 경기·증시 압박이 온다.
# ECOS 817Y002(시장금리 일별) 항목 010210000(국고채 10년)을 쓴다. kr_base_rate와 같이 호출 쪽에서 하루 1회만 캐시한다.
KR10Y_LINE = 4.0


def rate_velocity(rows, v, d):
    """금리 상승 '속도' (12-14 Ben, Muse 제안): 6개월·1년 전 값 대비 변동폭(bp)과 등급.
    수준(4.0% 돌파)만 보면 이미 지나간 뒤에 알게 되므로, 같은 폭이라도 빨리 오르는지를 같이 본다.
    6개월 +50bp 이상 또는 1년 +100bp 이상 = '급등(긴축 충격 가속)'."""
    if not rows or v is None:
        return None

    def at(days):
        cut = (datetime.strptime(d, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
        past = [x for x in rows if x[0] <= cut]
        return past[-1] if past else None

    a6, a1 = at(182), at(365)
    d6 = round((v - a6[1]) * 100) if a6 else None
    d1 = round((v - a1[1]) * 100) if a1 else None
    if (d6 is not None and d6 >= 50) or (d1 is not None and d1 >= 100):
        state, c = "급등", "r"
    elif (d6 is not None and d6 >= 25) or (d1 is not None and d1 >= 50):
        state, c = "상승", "y"
    elif (d6 is not None and d6 <= -25) or (d1 is not None and d1 <= -50):
        state, c = "하락", "g"
    else:
        state, c = "횡보", "n"
    return {"d6m_bp": d6, "d1y_bp": d1, "v6m": a6[1] if a6 else None, "v1y": a1[1] if a1 else None,
            "date6m": a6[0] if a6 else None, "date1y": a1[0] if a1 else None, "state": state, "c": c}


def kr_10y(now=None):
    """한국 국고채 10년물 현재값·6개월 최고·4% 돌파 이력 (ECOS 817Y002 010210000, 일별).
    sample 키는 요청당 10건이라 400일(약 40회)로 끊는다. 화면은 현재값·임계 상태·최근 돌파 시점에 쓴다."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    rows = ecos_series("817Y002", "010210000", "D", (today - timedelta(days=400)).isoformat(), today.isoformat())
    if not rows:
        raise ValueError("ecos rows empty")
    d, v = rows[-1]
    six = rows[-126:]                       # 최근 6개월(약 126영업일)
    pk_d, pk_v = max(six, key=lambda x: x[1])
    vel = rate_velocity(rows, v, d)
    over = [x for x in rows if x[1] >= KR10Y_LINE]
    run = []                                # 지금 4% 이상이면 그 연속 구간
    for r in reversed(rows):
        if r[1] >= KR10Y_LINE:
            run.append(r)
        else:
            break
    run.reverse()
    # 4% 이상 구간 목록(날짜만) — 화면에 최근 돌파 시점을 보여 주고, 연속 구간은 하나로 묶는다
    eps, cur = [], None
    for r in rows:
        if r[1] >= KR10Y_LINE:
            if cur is None:
                cur = {"start": r[0], "end": r[0], "days": 1, "peak": r[1]}
            else:
                cur["end"] = r[0]; cur["days"] += 1; cur["peak"] = max(cur["peak"], r[1])
        elif cur is not None:
            eps.append(cur); cur = None
    if cur is not None:
        eps.append(cur)
    # 6~9개월 전 구간에 4% 돌파가 있었는지 (시차 경보)
    base = datetime.strptime(d, "%Y-%m-%d").date()
    lo9, lo6 = (base - timedelta(days=270)).isoformat(), (base - timedelta(days=180)).isoformat()
    lag = [x for x in rows if lo9 <= x[0] <= lo6 and x[1] >= KR10Y_LINE]
    sp = rows[-160:]
    return {"v": v, "date": d, "line": KR10Y_LINE,
            "peak_6m": {"v": pk_v, "date": pk_d},
            "now_over": bool(run), "run_start": run[0][0] if run else None,
            "run_days": len(run), "run_peak": max(x[1] for x in run) if run else None,
            "over4_dates": [x[0] for x in over][-40:], "over4_days": len(over),
            "over4_last": over[-1][0] if over else None,
            "over4_last_v": over[-1][1] if over else None,
            "episodes": eps[-3:],
            "lag_win": [lo9, lo6], "lag_days": len(lag),
            "lag_peak": max((x[1] for x in lag), default=None),
            "spark": [x[1] for x in sp], "spark_dates": [sp[0][0], sp[-1][0]],
            "velocity": vel,
            "updated": now.strftime("%Y-%m-%dT%H:%M:%SZ")}


def fred(series, start):
    key = os.environ.get("FRED_API_KEY")
    if key:  # 공식 API (무료 키) — 러너 IP 차단 회피
        j = json.loads(http_get(f"https://api.stlouisfed.org/fred/series/observations?series_id={series}&observation_start={start}&api_key={key}&file_type=json", headers={"User-Agent": "invest-dashboard/1.0"}))
        return [(o["date"], float(o["value"])) for o in j["observations"] if o["value"] not in (".", "")]
    txt = http_get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}&cosd={start}", headers={"User-Agent": "invest-dashboard/1.0 (python-urllib)"})
    rows = []
    for r in csv.reader(io.StringIO(txt)):
        if not r or r[0].lower().startswith(("date", "observation")):
            continue
        try:
            rows.append((r[0], float(r[1])))
        except ValueError:
            pass
    return rows


def cnn_fng():
    try:
        j = json.loads(http_get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata", tries=2, headers={"Referer": "https://edition.cnn.com/", "Origin": "https://edition.cnn.com"}))
        fg = j["fear_and_greed"]
        return {"score": round(fg["score"], 1), "rating": fg["rating"], "date": fg["timestamp"][:10],
                "prev_week": round(fg.get("previous_1_week", 0) or 0, 1)}
    except Exception as e:
        print("CNN fail", e, flush=True)
        return None


# ---------- 지표 ----------
def sma(c, n, i=None):
    i = len(c) - 1 if i is None else i
    if i + 1 < n:
        return None
    return sum(c[i - n + 1:i + 1]) / n


def rsi_series(c, n=14):
    out = [None] * len(c)
    if len(c) <= n:
        return out
    g = l = 0.0
    for i in range(1, n + 1):
        d = c[i] - c[i - 1]; g += max(d, 0); l += max(-d, 0)
    g /= n; l /= n
    out[n] = 100 - 100 / (1 + g / l) if l else 100
    for i in range(n + 1, len(c)):
        d = c[i] - c[i - 1]
        g = (g * (n - 1) + max(d, 0)) / n
        l = (l * (n - 1) + max(-d, 0)) / n
        out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def weekly(rows):
    """일봉 → 주봉 종가 (ISO 주 기준)"""
    wk = {}
    for r in rows:
        y, w, _ = datetime.strptime(r[0], "%Y-%m-%d").isocalendar()
        wk[(y, w)] = r[4]
    return [wk[k] for k in sorted(wk)]


def week40(rows):
    """주봉 종가 vs 40주 이동평균 (11-14 Ben: 경보 표시용, 매매 규칙 아님). 마감한 주 기준 + 이번 주 진행 중 값"""
    wk = {}
    for r in rows:
        k = datetime.strptime(r[0], "%Y-%m-%d").isocalendar()[:2]
        wk[k] = (r[0], r[4])
    items = [wk[k] for k in sorted(wk)]
    done = items if datetime.strptime(rows[-1][0], "%Y-%m-%d").weekday() == 4 else items[:-1]
    if len(done) < 41:
        return None
    c = [x[1] for x in done]
    up = [None] * len(c)
    for k in range(39, len(c)):
        up[k] = c[k] > sum(c[k - 39:k + 1]) / 40
    ma = sum(c[-40:]) / 40
    kx = next((k for k in range(len(c) - 1, 39, -1) if up[k] != up[k - 1]), None)
    live = items[-1][1]; lma = sum([x[1] for x in (done[-40:-1] if items[-1] is done[-1] else done[-39:])] + [live]) / 40
    return {"week_end": done[-1][0], "close": r2(c[-1], 2), "ma": r2(ma, 2), "up": up[-1], "gap": r2((c[-1] / ma - 1) * 100),
            "cross": None if kx is None else ("golden" if up[kx] else "dead"), "cross_date": None if kx is None else done[kx][0],
            "weeks": None if kx is None else len(c) - 1 - kx, "live_up": live > lma, "live_gap": r2((live / lma - 1) * 100)}


def week200(rows):
    """주봉 종가 vs 200주 이동평균 (12-05 Ben: '주봉 200일선'=200주선, 경보 표시용, 매매 규칙 아님).
    week40과 같은 방식: 마감한 주 기준 값 + 이번 주 진행 중 값(live_ma·live_price·live_gap), 이번 주 저가가 200주선 1% 이내면 touch."""
    wk = {}
    for r in rows:
        k = datetime.strptime(r[0], "%Y-%m-%d").isocalendar()[:2]
        lo = min(r[3], wk[k][2]) if k in wk else r[3]
        wk[k] = (r[0], r[4], lo)   # 그 주 마지막 거래일 종가, 그 주 최저가
    items = [wk[k] for k in sorted(wk)]
    done = items if datetime.strptime(rows[-1][0], "%Y-%m-%d").weekday() == 4 else items[:-1]
    if len(done) < 200:
        return None
    c = [x[1] for x in done]
    ma = sum(c[-200:]) / 200
    live = items[-1][1]
    lma = sum([x[1] for x in (done[-200:-1] if items[-1] is done[-1] else done[-199:])] + [live]) / 200
    wk_low = items[-1][2]
    return {"week_end": done[-1][0], "close": r2(c[-1], 2), "ma": r2(ma, 2), "gap": r2((c[-1] / ma - 1) * 100),
            "up": c[-1] > ma, "weeks": len(c),
            "live_ma": r2(lma, 2), "live_price": r2(live, 2), "live_gap": r2((live / lma - 1) * 100), "live_up": live > lma,
            "touch": wk_low <= lma * 1.01, "week_low": r2(wk_low, 2)}


def r2(x, n=2):
    return None if x is None else round(x, n)


def summarize(sym, name, group, cur, rows):
    c = [r[4] for r in rows]
    last, prev = c[-1], c[-2] if len(c) > 1 else c[-1]
    ath = max(c)
    hi52 = max(c[-252:])
    k5 = len(c) - min(1260, len(c)); seg = c[k5:]; pk_i = k5 + seg.index(max(seg))
    cyc_min = (min(c[pk_i:]) / c[pk_i] - 1) * 100   # 5년 고점 이후 최저 낙폭 (반등 가속 판정용)
    hi5y = max(c[-1260:])  # 낙폭 기준: 최근 5년 고점 (초대형 폭락 뒤 수년간 '폭락' 고정 방지)
    rs = rsi_series(c)
    ma = {n: sma(c, n) for n in (5, 20, 50, 60, 120, 200)}
    w = weekly(rows)
    rw = rsi_series(w)
    ma50w = sma(w, 50)
    # 최근 3거래일 안에 이평선 터치(저가 ≤ 이평선 × 1.005)
    touch = {}
    for n in (20, 60, 120, 200):
        t = False
        for k in range(1, 4):
            if len(c) - k < n:
                break
            m = sma(c, n, len(c) - k)
            if rows[-k][3] <= m * 1.005:
                t = True
        touch[f"ma{n}"] = t
    # 볼린저 밴드(20, 2σ): 하단 이탈 = 분할매수 날짜 보조 신호 (data/indicator_study.json 검증)
    bb_lo = pctb = None
    if len(c) >= 20:
        wv = c[-20:]; mu = sum(wv) / 20; sd = (sum((x - mu) ** 2 for x in wv) / 20) ** 0.5
        bb_lo = mu - 2 * sd; pctb = (last - bb_lo) / (4 * sd) * 100 if sd else 50
    # 11-16 Ben: 일봉 50/200일선 골든·데드 크로스 (최근 400거래일 안 마지막 교차) — 바닥 골든크로스 2차 가속용
    x50 = None
    for k in range(len(c) - 1, max(200, len(c) - 400), -1):
        a, b = sma(c, 50, k), sma(c, 200, k); a0, b0 = sma(c, 50, k - 1), sma(c, 200, k - 1)
        if None in (a, b, a0, b0):
            break
        if (a > b) != (a0 > b0):
            x50 = {"cross": "golden" if a > b else "dead", "date": rows[k][0], "days": len(c) - 1 - k}
            break
    w40 = week40(rows)   # 11-14 Ben: 시세 목록에 종목별 40주선 골든/데드 표시
    # 11-18 Ben: 도망 경보용 월말 종가 10개월선 (마지막 달은 진행 중으로 보고 확정은 직전 월말)
    mc = {}
    for r in rows:
        mc[r[0][:7]] = r[4]
    mk = sorted(mc)
    m10 = None
    if len(mk) >= 11:
        done = mk[:-1]
        sma10 = sum(mc[k] for k in done[-10:]) / 10
        live10 = (sum(mc[k] for k in done[-9:]) + last) / 10
        m10 = {"month": done[-1], "close": r2(mc[done[-1]], 4), "sma10": r2(sma10, 4),
               "gap": r2((mc[done[-1]] / sma10 - 1) * 100), "below": mc[done[-1]] < sma10,
               "live_sma10": r2(live10, 4), "live_gap": r2((last / live10 - 1) * 100), "live_below": last < live10,
               # 최근 6개 마감 월의 10개월선 아래 여부 (도망 경보 몇 개월째인지 계산용, 오래된 것 → 최근)
               "hist": [{"month": done[j], "below": mc[done[j]] < sum(mc[k] for k in done[j - 9:j + 1]) / 10}
                        for j in range(max(9, len(done) - 6), len(done))]}
    return {
        "name": name, "group": group, "cur": cur, "date": rows[-1][0], "w40": w40, "w200": week200(rows), "x50": x50, "m10": m10,
        "bb_lo": r2(bb_lo, 4), "bb_pctb": r2(pctb, 0), "bb_break": bool(bb_lo is not None and last < bb_lo),
        "price": r2(last, 4), "prev": r2(prev, 4), "chg": r2((last / prev - 1) * 100),
        "ath": r2(ath, 4), "dd_ath": r2((last / ath - 1) * 100),
        "high52": r2(hi52, 4), "dd52": r2((last / hi52 - 1) * 100),
        "high5y": r2(hi5y, 4), "dd5y": r2((last / hi5y - 1) * 100), "cyc_min": r2(cyc_min),
        "ma": {str(k): r2(v, 4) for k, v in ma.items()},
        "vs200": r2((last / ma[200] - 1) * 100) if ma[200] else None,
        "vs50": r2((last / ma[50] - 1) * 100) if ma[50] else None,
        "rsi": r2(rs[-1], 1), "rsi_w": r2(rw[-1], 1),
        "gap50w": r2(last / ma50w * 100, 1) if ma50w else None,
        "touch": touch,
        "spark": [r2(x, 4) for x in c[-120:]],
        "spark_dates": [rows[-120:][0][0], rows[-1][0]],
        "avg3y": r2(sum(c[-756:]) / len(c[-756:]), 4), "min3y": r2(min(c[-756:]), 4), "max3y": r2(max(c[-756:]), 4),
        "pct3y": r2(sum(1 for x in c[-756:] if x <= last) / len(c[-756:]) * 100, 0),
    }


def qqq_state_series(rows, vix_by_date):
    """플레이북 5상태 일별 판정. 1 상승 / 2 조정 / 3 추세이탈 / 4 폭락 / 5 회복"""
    c = [r[4] for r in rows]
    states, peak = [], 0
    st = 2
    below = above = 0
    for i in range(len(c)):
        peak = max(c[max(0, i - 1259):i + 1])  # 최근 5년 고점
        m200, m50 = sma(c, 200, i), sma(c, 50, i)
        if m200 is None:
            states.append(None); continue
        dd = c[i] / peak - 1
        below = below + 1 if c[i] < m200 * 0.97 else 0
        above = above + 1 if c[i] > m200 * 1.03 else 0
        vix = vix_by_date.get(rows[i][0])
        crash = dd <= -0.25 and (vix is not None and vix >= 35)
        if below >= 2:
            st = 4 if crash else 3
        elif st in (3, 4):
            if above >= 2:
                st = 5
            elif st == 4 and not crash:
                st = 3 if c[i] < m200 else st
        elif st == 5:
            if c[i] > m50 > m200 and dd > -0.10:
                st = 1
        else:
            st = 1 if (c[i] > m50 > m200 and dd > -0.10) else 2
        states.append(st)
    return states


def macro_block(start):
    m = {}
    fails = 0
    for k, sid in FRED.items():
        if fails >= 3:  # FRED 차단·장애 시 전체 대기 방지
            m[k] = []; continue
        t0 = time.time()
        try:
            m[k] = fred(sid, start)
            print(f"FRED {sid} {len(m[k])} rows {time.time()-t0:.1f}s", flush=True)
        except Exception as e:  # noqa
            fails += 1
            print(f"FRED fail {sid} {e} {time.time()-t0:.1f}s", flush=True)
            m[k] = []
    out = {}

    def last(k):
        return m[k][-1] if m[k] else (None, None)

    for k in ("hy", "t10y2y", "dgs2", "dgs10", "fedu", "sahm", "unrate", "sofr", "iorb", "vix"):
        d, v = last(k)
        # 11-20 Ben: '추이 (2년)' 그래프 — 일간 지표는 2년(약 520영업일)으로. 월간(사암·실업률)은 데이터가 2년치만 있어 그대로
        out[k] = {"v": v, "date": d, "spark": [x[1] for x in m[k][-520:]]}
    # HY 4주 변화
    if len(m["hy"]) > 21:
        out["hy"]["chg4w"] = round(m["hy"][-1][1] - m["hy"][-21][1], 2)
    # CCC 3개월(63영업일) 변화, BB 대비 차이 · 은행 C&I 대출 기준 강화 비율(분기)
    if m.get("ccc"):
        c = m["ccc"]
        out["ccc"] = {"v": c[-1][1], "date": c[-1][0], "chg3m": round(c[-1][1] - c[-64][1], 2) if len(c) > 64 else None,
                      "bb": m["bb"][-1][1] if m.get("bb") else None, "spark": [x[1] for x in c[-260:]]}
    if m.get("sloos"):
        out["sloos"] = {"v": m["sloos"][-1][1], "date": m["sloos"][-1][0], "hist": [x[1] for x in m["sloos"][-8:]]}
    # 기준금리 변경 이력 (최근 12개월)
    ch = []
    f = m["fedu"]
    for i in range(1, len(f)):
        if abs(f[i][1] - f[i - 1][1]) > 1e-9:
            ch.append({"date": f[i][0], "delta": round(f[i][1] - f[i - 1][1], 3)})
    out["fedu"]["changes"] = ch[-8:]
    # 실업수당
    ic = m["icsa"]
    if ic:
        out["icsa"] = {"v": ic[-1][1], "date": ic[-1][0], "avg4": round(sum(x[1] for x in ic[-4:]) / min(4, len(ic))),
                       "spark": [x[1] for x in ic[-104:]]}
    # 순유동성 = WALCL - TGA - RRP (단위: 십억 달러). WALCL/TGA 백만, RRP 십억
    try:
        rrp = dict(m["rrp"]); tga = dict(m["tga"])
        rrp_dates = sorted(rrp)
        nl = []
        for d, w in m["walcl"]:
            if d not in tga:
                continue
            rd = [x for x in rrp_dates if x <= d]
            if not rd:
                continue
            nl.append((d, round(w / 1000 - tga[d] / 1000 - rrp[rd[-1]], 1)))
        down = 0
        for i in range(len(nl) - 1, 0, -1):
            if nl[i][1] < nl[i - 1][1]:
                down += 1
            else:
                break
        out["netliq"] = {"v": nl[-1][1], "date": nl[-1][0],
                         "chg4w": round(nl[-1][1] - nl[-5][1], 1) if len(nl) > 5 else None,
                         "chg13w": round(nl[-1][1] - nl[-14][1], 1) if len(nl) > 14 else None,
                         "weeks_down": down, "spark": [x[1] for x in nl[-104:]],
                         "walcl": m["walcl"][-1][1] / 1000, "tga": tga[nl[-1][0]] / 1000, "rrp": rrp[rrp_dates[-1]]}
    except Exception as e:  # noqa
        print("netliq fail", e, file=sys.stderr)
    try:
        out["sofr_iorb"] = sofr_iorb(m["sofr"], m["iorb"])
    except Exception as e:  # noqa
        print("sofr_iorb fail", e, file=sys.stderr)
    return out, m


def sofr_iorb(sofr, iorb):
    """11-20 Ben: SOFR−IORB 스프레드(bp). SOFR은 영업일, IORB는 달력일이라 SOFR 날짜마다 그날(없으면 직전) IORB를 맞춤.
    판정(index.html): 5영업일 평균 +5bp 이상이면 노랑 '단기 압력'. 빨강에는 쓰지 않음(2018~ 백테스트상 하락 예고력 없음)."""
    if not sofr or not iorb:
        return None
    io = sorted(iorb)
    io_d = [d for d, _ in io]
    rows = []
    for d, v in sofr:
        i = bisect.bisect_right(io_d, d) - 1
        if i >= 0:
            rows.append((d, round((v - io[i][1]) * 100)))
    if not rows:
        return None
    bp = [x[1] for x in rows]

    def run(th):
        n = 0
        for x in reversed(bp):
            if x < th:
                break
            n += 1
        return n
    return {"spread_bp": bp[-1], "date": rows[-1][0], "avg5": round(sum(bp[-5:]) / min(5, len(bp)), 1),
            "days_over": run(1), "days_over5": run(5), "max20": max(bp[-20:]),
            "hist": [[d, x] for d, x in rows[-260:]]}


# ---------- 백테스트 ----------
def stats(curve, dates):
    yrs = (datetime.strptime(dates[-1], "%Y-%m-%d") - datetime.strptime(dates[0], "%Y-%m-%d")).days / 365.25
    cagr = (curve[-1] / curve[0]) ** (1 / yrs) - 1 if yrs > 0 else 0
    pk, mdd = curve[0], 0
    for v in curve:
        pk = max(pk, v); mdd = min(mdd, v / pk - 1)
    return {"cagr": round(cagr * 100, 2), "mdd": round(mdd * 100, 1), "mult": round(curve[-1] / curve[0], 2)}


def bt_minus3(idx_rows, trade_rows, vix_by_date, label, lev=1.0, cash_rate=0.0):
    """조던 -3% 룰: 신호 지수 일간 -3% 이하 마감 → 종가 전량 매도, 23거래일 후 재매수.
    23거래일 안에 -3%가 4회면 '공황' → 42거래일 대기. 예외: 8거래일 연속 상승 또는 VIX ≤ 15면 조기 재진입.
    trade_rows: 실제 보유 자산 (adjclose 사용). lev>1이면 일간 수익률 × lev (일일 리밸런싱 레버리지 근사, 비용 연 1% 차감)."""
    sig = {r[0]: r[4] for r in idx_rows}
    sig_dates = [r[0] for r in idx_rows]
    sig_prev = {sig_dates[i]: sig[sig_dates[i - 1]] for i in range(1, len(sig_dates))}
    rows = [r for r in trade_rows if r[0] in sig_prev]
    dates = [r[0] for r in rows]
    px = [r[5] for r in rows]
    hold = bh = 1.0
    curve, bh_curve = [1.0], [1.0]
    inmkt, wait, trades, days_in = True, 0, 0, 0
    minus3_hist = []
    up_streak = 0
    daily_cost = 0.01 / 252 if lev > 1 else 0
    for i in range(1, len(rows)):
        r = (px[i] / px[i - 1] - 1) * lev - daily_cost
        bh *= max(1 + r, 0.0001)
        if inmkt:
            hold *= max(1 + r, 0.0001); days_in += 1
        else:
            hold *= 1 + cash_rate / 252
        d = dates[i]
        s_chg = sig[d] / sig_prev[d] - 1
        up_streak = up_streak + 1 if s_chg > 0 else 0
        minus3_hist = [k for k in minus3_hist if i - k < 23]
        if s_chg <= -0.03:
            minus3_hist.append(i)
            if inmkt:
                inmkt = False; trades += 1
            wait = 42 if len(minus3_hist) >= 4 else max(wait, 23)
        elif not inmkt:
            wait -= 1
            v = vix_by_date.get(d)
            if wait <= 0 or up_streak >= 8 or (v is not None and v <= 15):
                inmkt = True; wait = 0
        curve.append(hold); bh_curve.append(bh)
    return {
        "label": label, "start": dates[0], "end": dates[-1],
        "rule": stats(curve, dates), "hold": stats(bh_curve, dates),
        "sells": trades, "time_in_market": round(days_in / (len(rows) - 1) * 100, 1),
        "curve": downsample(dates, curve, bh_curve),
    }


def downsample(dates, a, b, n=160):
    step = max(1, len(dates) // n)
    idx = list(range(0, len(dates), step))
    if idx[-1] != len(dates) - 1:
        idx.append(len(dates) - 1)
    return [[dates[i], round(a[i], 4), round(b[i], 4)] for i in idx]


# ---------- 과매도 분할매수 수익 확률 (11-21 Ben) ----------
# "VIX ≥ 30 + RSI ≤ 30이면 분할매수" 했을 때 N거래일 뒤 플러스 확률·평균 수익률.
# CNN 공포탐욕은 최근 1년만 제공돼 백테스트 조건에 넣지 않고, 현재 3중 조건 표시에만 쓴다.
OVER_H = (("1주", 5), ("2주", 10), ("4주", 20), ("8주", 40), ("12주", 60))
OVER_SYMS = ("SOXL", "TQQQ", "QQQ", "QLD")
# 11-21 Ben: 공포가 깊어질수록 한 단계씩 더 사는 추매 사다리. weight = 그 단계에 넣는 분할 비중(%)
OVER_LADDER = (
    {"key": "s1", "label": "진입", "vix_min": 30.0, "rsi_max": 30.0, "weight": 20},
    {"key": "s2", "label": "심화", "vix_min": 35.0, "rsi_max": 28.0, "weight": 30},
    {"key": "s3", "label": "1차 추매", "vix_min": 40.0, "rsi_max": 25.0, "weight": 30},
    # 4단계는 RSI를 30으로 열어 둔다: 2008·2020처럼 VIX만 45를 넘고 RSI가 25 밑으로 안 내려간 바닥을 잡기 위해
    {"key": "s4", "label": "극단 패닉", "vix_min": 45.0, "rsi_max": 30.0, "weight": 20},
)


def over_tier(rows, vix_by_date, vix_min, rsi_max):
    """조건 충족일(VIX ≥ vix_min & RSI(14) ≤ rsi_max)마다 종가 매수 → h거래일 뒤 종가 수익률."""
    c = [r[4] for r in rows]
    dates = [r[0] for r in rows]
    rs = rsi_series(c)
    idx = [i for i in range(14, len(rows))
           if dates[i] in vix_by_date and vix_by_date[dates[i]] >= vix_min and rs[i] is not None and rs[i] <= rsi_max]
    win, avg, n = {}, {}, {}
    for lab, h in OVER_H:
        rets = [c[i + h] / c[i] - 1 for i in idx if i + h < len(c)]
        n[str(h)] = len(rets)
        win[str(h)] = round(sum(1 for x in rets if x > 0) / len(rets) * 100) if rets else None
        avg[str(h)] = round(sum(rets) / len(rets) * 100, 1) if rets else None
    sig, last = 0, -999   # 5거래일 쿨다운: 연속된 같은 사건을 한 번으로 센다
    for i in idx:
        if i - last >= 5:
            sig += 1
            last = i
    return {"vix_min": vix_min, "rsi_max": rsi_max, "days": len(idx), "signals": sig,
            "last": dates[idx[-1]] if idx else None, "win": win, "avg": avg, "n": n,
            "hist_years": round((len(rows) - 1) / 252)}


def over_ok(t, cur_vix, cur_rsi):
    """지금 이 단계 조건을 실제로 충족하는가."""
    return (cur_vix is not None and cur_rsi is not None
            and cur_vix >= t["vix_min"] and cur_rsi <= t["rsi_max"])


def over_thin(t):
    """표본이 얇은가 — 신호 3회 미만이거나 4주 표본 3일 미만."""
    return t["signals"] < 3 or (t["n"].get("20") or 0) < 3


def over_current_criteria(cur_vix, cur_rsi):
    """① 현 상황 맞춤 기준 — 지금 과매도 국면이면 지금 강도에 맞춘 컷, 평시면 30/30 대기 컷."""
    q = cur_rsi.get("QQQ")
    if cur_vix is not None and cur_vix >= 30 and q is not None and q <= 30:
        mx = max([v for v in cur_rsi.values() if v is not None] or [30.0])
        return {"mode": "now", "vix_min": max(30.0, float(math.floor(cur_vix))),
                "rsi_max": min(30.0, float(math.ceil(mx)))}
    return {"mode": "wait", "vix_min": 30.0, "rsi_max": 30.0}


def over_cands(vix_min, rsi_max):
    """현재 기준에서 표본이 모자랄 때 차례로 넓혀 가는 후보 (마지막은 기본 30/30)."""
    cands = []
    for v, r in ((vix_min, rsi_max), (vix_min, min(30.0, rsi_max + 2)), (vix_min, 30.0),
                 (max(30.0, vix_min - 5), 30.0), (30.0, 30.0)):
        if (v, r) not in cands:
            cands.append((v, r))
    return cands


def oversold_odds(hist, fng):
    """현 상황 맞춤 수익 확률(current) + 상황 악화별 추매 사다리(ladder)."""
    vix = hist.get("^VIX") or []
    vix_by_date = {r[0]: r[4] for r in vix}
    cur_vix = vix[-1][4] if vix else None
    rows_by, cur_rsi = {}, {}
    for sym in OVER_SYMS:
        rows = hist.get(sym)
        if not rows or len(rows) < 40:
            continue
        rows_by[sym] = rows
        cur_rsi[sym] = rsi_series([r[4] for r in rows])[-1]
    crit = over_current_criteria(cur_vix, cur_rsi)
    out = {
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "cur": {"vix": r2(cur_vix, 1), "vix_date": vix[-1][0] if vix else None,
                "fng": (fng or {}).get("score"), "fng_rating": (fng or {}).get("rating"), "fng_date": (fng or {}).get("date"),
                "symbols": {}},
        "horizons": [[lab, h] for lab, h in OVER_H],
        "current": {**crit, "symbols": []},
        "ladder": {"steps": []},
    }
    rows_out = []
    for sym, rows in rows_by.items():
        c = [r[4] for r in rows]
        out["cur"]["symbols"][sym] = {"rsi": r2(cur_rsi[sym], 1), "price": r2(c[-1], 4), "date": rows[-1][0]}
        # 종목별로 표본 3회 이상이 되는 가장 엄격한 컷을 쓴다(모자라면 30/30까지 넓힘)
        t = None
        for v, r in over_cands(crit["vix_min"], crit["rsi_max"]):
            t = over_tier(rows, vix_by_date, v, r)
            t["loosened"] = (v, r) != (crit["vix_min"], crit["rsi_max"])
            if not over_thin(t):
                break
        t.update({"sym": sym, "rsi": r2(cur_rsi[sym], 1), "price": r2(c[-1], 4), "since": rows[0][0],
                  "fills": bool(over_ok(t, cur_vix, cur_rsi[sym]))})
        rows_out.append(t)
    # 4주(20거래일) 승률 높은 순, 같으면 12주 승률 순
    rows_out.sort(key=lambda x: (-(x["win"].get("20") if x["win"].get("20") is not None else -1),
                                 -(x["win"].get("60") if x["win"].get("60") is not None else -1)))
    out["current"]["symbols"] = rows_out
    cum = 0
    for st in OVER_LADDER:
        cum += st["weight"]
        syms = {}
        for sym, rows in rows_by.items():
            t = over_tier(rows, vix_by_date, st["vix_min"], st["rsi_max"])
            t["active"] = bool(over_ok(st, cur_vix, cur_rsi.get(sym)))
            syms[sym] = t
        out["ladder"]["steps"].append({**st, "cum": cum,
                                        "vix_on": cur_vix is not None and cur_vix >= st["vix_min"],
                                        "symbols": syms})
    return out


def bt_dca(qqq_rows, qld_rows, label):
    """월 적립 비교 (QLD 1층 규칙 단순화):
    A 무지성: 매월 첫 거래일 QLD 1단위 매수
    B -2% 규칙: 월초 1단위 적립 → 당월 QLD 전일 대비 -2% 이하 날에 매수(RSI≤50이면 2배 분량), 월말 미집행분 절반 매수·절반 이월(최대 3단위)
    C 1배 QQQ 무지성 (기준선)"""
    q = {r[0]: r[5] for r in qqq_rows}
    rows = [r for r in qld_rows if r[0] in q]
    dates = [r[0] for r in rows]; px = [r[5] for r in rows]; cl = [r[4] for r in rows]
    rs = rsi_series([q[d] for d in dates])
    shA = shB = shC = 0.0
    cashB = 0.0; inv = 0.0
    month = None
    out = []
    for i in range(1, len(rows)):
        mo = dates[i][:7]
        new_month = mo != month
        if new_month:
            if month is not None:  # 전월 마감: 미집행분 절반 매수, 이월은 3단위 한도
                spend = cashB / 2
                if cashB - spend > 3:
                    spend = cashB - 3
                shB += spend / px[i - 1]; cashB -= spend
            month = mo
            inv += 1
            shA += 1 / px[i]; shC += 1 / q[dates[i]]
            cashB += 1
        chg = cl[i] / cl[i - 1] - 1
        if chg <= -0.02 and cashB > 0:
            unit = 2 if (rs[i] is not None and rs[i] <= 50) else 1
            spend = min(cashB, unit * 0.25)
            shB += spend / px[i]; cashB -= spend
        out.append((dates[i], shA * px[i], shB * px[i] + cashB, shC * q[dates[i]], inv))
    last = out[-1]
    def mdd(k):
        pk, m = 0, 0
        for r in out:
            v = r[k] / r[4]
            pk = max(pk, v); m = min(m, v / pk - 1)
        return round(m * 100, 1)
    return {
        "label": label, "start": out[0][0], "end": last[0], "months": int(last[4]),
        "invested": last[4],
        "A_qld_monthly": {"value": round(last[1], 2), "mult": round(last[1] / last[4], 2), "mdd": mdd(1)},
        "B_qld_dip2": {"value": round(last[2], 2), "mult": round(last[2] / last[4], 2), "mdd": mdd(2)},
        "C_qqq_monthly": {"value": round(last[3], 2), "mult": round(last[3] / last[4], 2), "mdd": mdd(3)},
    }


# ---------- 중앙은행 금 매입 (11-22 Ben) ----------
# thegoldbarometer 공시 집계(주요 27개국 월별 금 보유량, IMF·각국 공시 기반, 1~2개월 시차, 한국 미포함).
# 월별 순증감은 국가별 교집합(pairwise)으로 낸다. 단순 월 합계의 차이는 최신월 보고 국가가 줄어드는 구간에서
# 수천 톤 마이너스로 왜곡된다(예: 2026-09 24개국 → 2026-10 8개국).
CB_GOLD_URL = "https://thegoldbarometer.com/data/gold-reserves-by-country.csv"
CB_GOLD_MIN_PAIRS = 15   # 두 달 연속 보고한 국가가 이만큼은 되는 달만 '확정 월'로 쓴다
CB_GOLD_MONTHS = 36      # 월별 시계열 길이(3년)
CB_GOLD_YEARS = 6        # 연도별 증감 표시 연수(최신 연도 포함)
CB_GOLD_KO = {
    "USA": "미국", "DEU": "독일", "ITA": "이탈리아", "FRA": "프랑스", "RUS": "러시아", "CHN": "중국",
    "CHE": "스위스", "JPN": "일본", "NLD": "네덜란드", "IND": "인도", "TUR": "튀르키예", "SAU": "사우디",
    "GBR": "영국", "PRT": "포르투갈", "KAZ": "카자흐스탄", "ESP": "스페인", "AUT": "오스트리아",
    "BEL": "벨기에", "POL": "폴란드", "THA": "태국", "SGP": "싱가포르", "SWE": "스웨덴",
    "ZAF": "남아프리카공화국", "MEX": "멕시코", "PHL": "필리핀", "AUS": "호주", "IDN": "인도네시아",
}


def _prev_month(m):
    y, mm = int(m[:4]), int(m[5:7])
    mm -= 1
    if mm == 0:
        y, mm = y - 1, 12
    return "%04d-%02d" % (y, mm)


def cb_gold():
    """macro.cb_gold — 월별 순증감·누적·연도별 증감. 실패하면 예외를 올리고 호출부가 지난 값을 유지한다."""
    txt = http_get(CB_GOLD_URL, timeout=30, headers={"Accept": "text/csv,*/*"})
    by = {}
    for r in csv.DictReader(io.StringIO(txt)):
        iso = (r.get("iso3") or "").strip()
        m = (r.get("month") or "").strip()
        if not iso or len(m) != 7:
            continue
        try:
            by.setdefault(iso, {})[m] = float(r.get("tonnes"))
        except (TypeError, ValueError):
            continue
    if not by:
        raise ValueError("no rows")
    months = sorted({m for d in by.values() for m in d})
    net, npairs = {}, {}
    for m in months:
        p = _prev_month(m)
        common = [c for c in by if m in by[c] and p in by[c]]
        if not common:
            continue
        net[m] = sum(by[c][m] - by[c][p] for c in common)
        npairs[m] = len(common)
    conf = [m for m in sorted(net) if npairs[m] >= CB_GOLD_MIN_PAIRS]
    if not conf:
        raise ValueError("no confirmed month")
    latest = conf[-1]
    window = conf[-CB_GOLD_MONTHS:]
    cum, series = 0.0, []
    for m in window:
        cum += net[m]
        series.append({"m": m, "net": round(net[m], 1), "cum": round(cum, 1)})

    # 최신 확정월 기준 국가별 변동폭(순매입 상위 / 순매도 상위)
    p = _prev_month(latest)
    deltas = [(c, by[c][latest] - by[c][p]) for c in by if latest in by[c] and p in by[c]]
    buyers = [{"iso": c, "name": CB_GOLD_KO.get(c, c), "t": round(d, 1)}
              for c, d in sorted([x for x in deltas if x[1] >= 0.05], key=lambda x: -x[1])[:3]]
    sellers = [{"iso": c, "name": CB_GOLD_KO.get(c, c), "t": round(d, 1)}
               for c, d in sorted([x for x in deltas if x[1] <= -0.05], key=lambda x: x[1])[:2]]

    # 연도별 순증감(확정 월의 pairwise 순증감 합). 최신 연도는 확정 월까지만 = YTD
    annual = []
    for y in range(int(latest[:4]) - (CB_GOLD_YEARS - 1), int(latest[:4]) + 1):
        ms = [m for m in conf if m.startswith("%04d-" % y)]
        if not ms:
            continue
        item = {"y": str(y), "net": round(sum(net[m] for m in ms), 1), "n": len(ms)}
        if y == int(latest[:4]) and latest[5:7] != "12":
            item["ytd"] = True
        annual.append(item)

    # 최신월 다음의 선보고(확정 기준 미달) 월 — 메인 시계열에 섞지 않는다
    pre = None
    tail = [m for m in sorted(net) if m > latest]
    if tail:
        pre = {"m": tail[-1], "n": npairs[tail[-1]], "net": round(net[tail[-1]], 1)}

    return {
        "latest_month": latest,
        "latest_net_t": round(net[latest], 1),
        "latest_n": npairs[latest],
        "prev_net_t": round(net[conf[-2]], 1) if len(conf) > 1 else None,
        "total_tonnes": round(sum(by[c][latest] for c in by if latest in by[c]), 1),
        "total_n": sum(1 for c in by if latest in by[c]),
        "cum_3y_t": round(series[-1]["cum"], 1),
        "ytd_t": round(sum(net[m] for m in conf if m.startswith(latest[:4])), 1),
        "top_buyers_latest": buyers,
        "top_sellers_latest": sellers,
        "series": series,
        "annual": annual,
        "preliminary": pre,
        "countries": len(by),
        "source": CB_GOLD_URL,
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


# ---------- 밸류에이션 (11-23 Ben) ----------
# 거시 점검 탭 '바닥 밸류에이션 (참고)' — S&P 500 12개월 선행 PER.
# historyofmarket.com 공개 JSON(데이터 CC BY 4.0). 주간 'forward'(벤더 컨센서스)는 2026-08-05(20.12배) 이후 갱신이
# 멈춰 있어서, 매일 갱신되는 'forwardOwn'(FY1/FY2 컨센서스·ETF 보유내역 가중, 2026-07-28~)을 현재값으로 쓴다.
# 둘은 2026-08-05 기준 20.12 vs 19.99로 3% 이내다. 값이 없으면 주간 시리즈로 폴백한다.
VALUATION_URL = "https://historyofmarket.com/api/sp500/forward-pe.json"
SP500_FWD_TH = 15.0   # 참고 기준: 15배 이하 (index.html valuationHTML과 같은 값)


def sp500_forward_pe():
    """S&P 500 12개월 선행 PER. 실패하면 예외를 올리고 호출부가 지난 값을 유지한다."""
    j = json.loads(http_get(VALUATION_URL, timeout=30, headers={"Accept": "application/json"}))
    daily = [x for x in (j.get("forwardOwn") or []) if x.get("value") is not None]
    weekly = [x for x in (j.get("forward") or []) if x.get("value") is not None]
    series, basis = (daily, "daily") if daily else (weekly, "weekly")
    if not series:
        raise ValueError("no forward PE series")
    cur = series[-1]
    tr = (j.get("current") or {}).get("trailing")
    return {"v": round(float(cur["value"]), 2), "date": cur.get("date"), "basis": basis,
            "trailing": round(float(tr), 2) if tr is not None else None,
            "th": SP500_FWD_TH, "pts": len(series),
            "source": "historyofmarket.com (CC BY 4.0)", "url": VALUATION_URL,
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


def minus3_cycle(ix_rows, vix=None):
    """조던 -3% 룰 현재 대기 사이클 (12-11 Ben).

    최근 -3% 마감일(기준일)부터 대기를 재기산한다. 기준일과 그 앞 23거래일(양 끝 포함) 안에
    -3% 마감이 몇 번 있었는지를 회차로 세고, 회차가 4 이상이면 공황으로 보고 42거래일 대기로 늘린다.
    elapsed = 기준일 이후 지난 거래일수(기준일 당일 0, 익영업일부터 1). remaining = 대기일수 - elapsed (최소 0).
    원조 룰의 조기 복귀(8거래일 연속 상승 또는 VIX ≤ 15)도 함께 판정한다.

    이전 구현은 '오늘 기준 최근 23거래일'을 세어서, 새 -3% 없이 날짜만 흐르면 횟수가 줄고
    대기 중인데도 경보가 사라졌다. 기준일을 고정하면 대기 기간 내내 회차·남은 날짜가 유지된다.
    """
    c = [r[4] for r in ix_rows]
    if len(c) < 2:
        return {"minus3_23d": 0, "minus3_dates": []}
    chg = [None] + [(c[i] / c[i - 1] - 1) * 100 for i in range(1, len(c))]
    drops = [i for i in range(1, len(c)) if chg[i] <= -3.0]
    if not drops:
        return {"minus3_23d": 0, "minus3_dates": []}
    last = drops[-1]
    cyc = [i for i in drops if last - i < 23]
    total = 42 if len(cyc) >= 4 else 23
    elapsed = len(c) - 1 - last
    up = 0
    for i in range(len(c) - 1, last, -1):
        if chg[i] > 0:
            up += 1
        else:
            break
    early = elapsed >= 1 and (up >= 8 or (vix is not None and vix <= 15))
    active = elapsed < total and not early
    return {
        "minus3_23d": len(cyc),
        "minus3_dates": [ix_rows[i][0] for i in cyc],
        "minus3_latest": ix_rows[last][0],
        "minus3_latest_chg": round(chg[last], 2),
        "minus3_wait_total": total,
        "minus3_elapsed": elapsed,
        "minus3_remaining": max(0, total - elapsed) if active else 0,
        "minus3_active": active,
        "minus3_early": early,
        "minus3_up_streak": up,
    }


# ---------- 변동성 25% · QLD 위성 필터 (2026-12-22 Ben) ----------
# QQQ 20거래일 연율화 변동성(일별 로그수익률 표본표준편차 × √252)이 25% 이하면 평온 → 위성 자금 QLD 허용,
# 25%를 넘으면 거침 → SGOV 대기. 단, VIX가 40 이상을 돌파하면 VIX가 20 이하로 내려올 때까지
# 'VIX40 사이클'로 보고 QLD를 +5/+10/+15거래일 세 번에 나눠 담는다. 코어 70%(QQQM·SCHD 적립, 매매 0회) :
# 위성 30% 하이브리드 원칙의 위성 판단에만 쓰고, 기존 적립·과매도 사다리·조던 룰은 건드리지 않는다.
VOL_TH = 25.0
VOL_CONFIRM_DAYS = 3   # 12-22 Ben: 휩소 방지 — 25% 위/아래 3거래일 연속 확인해야 위성 상태 전환(대칭)
VIX40_ENTER = 40.0
VIX40_EXIT = 20.0
VIX40_TRANCHES = [(5, "1/3", 33), (10, "2/3", 67), (15, "3/3", 100)]


def vol_regime(qqq_rows, vix_rows, look=20, spark_n=120):
    """변동성 25% · QLD 위성 필터 → market.json 최상위 vol_regime (12-22 Ben).

    qqq_vol20_pct = 최근 20개 일별 로그수익률의 표본표준편차(ddof=1) × √252 × 100 (소수 2자리).
    qqq_abs20_pct = 최근 20거래일 절대 등락률 평균(%). qqq_vol20_spark = 최근 120거래일 [날짜, vol20].
    3거래일 연속 확인(휩소 방지, 대칭): 일별 vol20 전체 시계열에서 확정 상태를 유지하다가
      calm → rough는 vol20 > 25.0%가 3거래일 연속일 때만, rough → calm은 vol20 <= 25.0%가 3거래일 연속일 때만 바꾼다.
      세는 도중에 다시 교차하면 streak을 0으로 되돌리고 이전 confirmed_state를 유지한다. confirm_days = 3.
    confirmed_state: 3일 확인을 통과한 유효 변동성 상태(calm|rough) · pending_state: 전환을 세고 있는 목표 상태(없으면 null)
    streak: 전환 목표 상태가 연속 확인된 거래일 수(0~confirm_days-1) · last_flip_date: 마지막 확정 전환일.
    regime: VIX≥40 돌파 후 VIX≤20 복귀 전이면 panic_qld, 아니면 confirmed_state=rough면 rough_wait, 그 외 calm_qld.
    vix40.days_since = 돌파일 0부터 거래일마다 +1. tranches [5, 10, 15]거래일 달성 여부와 목표 비중(1/3·2/3·3/3).
    target_qld_pct: 사이클 중이면 15일↑ 100 / 10일↑ 67 / 5일↑ 33 / 그 전 0, 사이클 밖이면 calm_qld 100 · rough_wait 0.
    """
    q = [(r[0], float(r[4])) for r in (qqq_rows or []) if r[4] is not None]
    if len(q) < look + 1:
        return None
    rets = [None] + [math.log(q[i][1] / q[i - 1][1]) for i in range(1, len(q))]
    vols = []
    for i in range(look, len(q)):
        w = rets[i - look + 1:i + 1]
        m = sum(w) / look
        sd = math.sqrt(sum((x - m) ** 2 for x in w) / (look - 1))
        vols.append([q[i][0], round(sd * math.sqrt(252) * 100, 2)])
    vol_now = vols[-1][1]
    abs_now = round(sum(abs(x) for x in rets[-look:]) / look * 100, 2)

    # 12-22 Ben: 휩소 방지 — 25% 위/아래 3거래일 연속 확인 상태머신 (초기 상태는 첫날 vol20 기준)
    confirm_days = VOL_CONFIRM_DAYS
    confirmed_state = "calm" if vols[0][1] <= VOL_TH else "rough"
    pending_state, streak, last_flip_date = None, 0, None
    for d, v in vols[1:]:
        target = "rough" if confirmed_state == "calm" else "calm"
        hit = (v > VOL_TH) if target == "rough" else (v <= VOL_TH)
        if not hit:
            pending_state, streak = None, 0
            continue
        if pending_state != target:
            pending_state, streak = target, 0
        streak += 1
        if streak >= confirm_days:
            confirmed_state, last_flip_date = target, d
            pending_state, streak = None, 0

    vix = [(r[0], float(r[4])) for r in (vix_rows or []) if r[4] is not None]
    in_cycle, start_idx = False, None
    for i, (_d, v) in enumerate(vix):
        if not in_cycle:
            if v >= VIX40_ENTER:
                in_cycle, start_idx = True, i
        elif v <= VIX40_EXIT:
            in_cycle, start_idx = False, None
    days_since = (len(vix) - 1 - start_idx) if in_cycle and start_idx is not None else 0
    vix_now = round(vix[-1][1], 2) if vix else None
    if in_cycle:
        regime = "panic_qld"
    elif confirmed_state == "rough":
        regime = "rough_wait"
    else:
        regime = "calm_qld"
    tranches = [{"day": d, "done": bool(in_cycle and days_since >= d), "label": lab, "weight_pct": w}
                for d, lab, w in VIX40_TRANCHES]
    if in_cycle:
        tgt = 100 if days_since >= 15 else 67 if days_since >= 10 else 33 if days_since >= 5 else 0
    else:
        tgt = 100 if regime == "calm_qld" else 0
    return {
        "qqq_vol20_pct": vol_now,
        "qqq_abs20_pct": abs_now,
        "qqq_vol20_spark": vols[-spark_n:],
        "threshold_pct": VOL_TH,
        "confirm_days": confirm_days,
        "confirmed_state": confirmed_state,
        "pending_state": pending_state,
        "streak": int(streak),
        "last_flip_date": last_flip_date,
        "vix_now": vix_now,
        "regime": regime,
        "vix40": {
            "in_cycle": bool(in_cycle),
            "start_date": vix[start_idx][0] if in_cycle and start_idx is not None else None,
            "days_since": int(days_since),
            "tranches": tranches,
            "target_qld_pct": tgt,
            "exit_vix": VIX40_EXIT,
        },
    }


# ---------- 차세대 주도주 스크리너 (2026-12-14 Ben) ----------
# 박종훈 3대 조건: ① 고객·매출 성장(매출 YoY) ② 현금 유동성(FCF 흑자·현금 > 부채) ③ 해자·가격결정력(매출총이익률·영업이익률).
# 세일 폭(52주·2년 고점 대비, RSI, 200일선 이격)은 점수에 넣지 않고 '지금 살 만한 구간인가'를 보는 별도 열로만 보여 준다.
# 재무는 Yahoo quoteSummary(financialData), 가격은 이미 받은 일봉(hist)이나 없으면 chart API 2년치를 쓴다. 실패해도 전체 빌드는 계속된다.
MOAT_UNIVERSE = [
    ("PLTR", "팔란티어", "AI 소프트웨어"),
    ("CRWD", "크라우드스트라이크", "보안"),
    ("PANW", "팔로알토", "보안"),
    ("NET", "클라우드플레어", "엣지·보안"),
    ("DDOG", "데이터독", "클라우드 관제"),
    ("SNOW", "스노우플레이크", "데이터 플랫폼"),
    ("APP", "앱러빈", "모바일 광고"),
    ("DUOL", "듀오링고", "교육 구독"),
    ("SHOP", "쇼피파이", "커머스 플랫폼"),
    ("SPOT", "스포티파이", "음악 구독"),
    ("MELI", "메르카도리브레", "남미 커머스"),
    ("NFLX", "넷플릭스", "스트리밍"),
    ("AMZN", "아마존", "클라우드·커머스"),
    ("AAPL", "애플", "플랫폼"),
    ("MSFT", "마이크로소프트", "클라우드·소프트웨어"),
    ("NVDA", "엔비디아", "AI 반도체"),
    ("AVGO", "브로드컴", "반도체·인프라"),
    ("TSM", "TSMC", "파운드리"),
    ("ARM", "ARM", "IP·설계"),
    ("SOFI", "소파이", "핀테크"),
    ("HOOD", "로빈후드", "핀테크"),
    ("RKLB", "로켓랩", "우주"),
    ("AXON", "액손", "공공안전"),
    ("IONQ", "아이온큐", "양자컴퓨팅"),
]

# 3층 유니버스 (12-14 Ben, Muse 제안): 지수 어느 층에 있는 종목인지에 따라 탐지 목적이 다르다.
# 1층 지수 핵심 = 이미 S&P500·나스닥100에 든 대형(애플처럼 재성장하는지) / 2층 지수 도전 = 중형·편입 전 가속(아마존형)
# 3층 지수 밖 혁신 = 소형·신규상장·성장주(넷플릭스형 버팀). 2026-12 기준 분류로 고정해 둔다.
MOAT_TIER = {
    "AAPL": 1, "MSFT": 1, "NVDA": 1, "AMZN": 1, "TSM": 1, "AVGO": 1, "PLTR": 1, "PANW": 1,
    "NFLX": 1, "CRWD": 1, "SHOP": 1, "ARM": 1, "APP": 1, "MELI": 1, "DDOG": 1, "AXON": 1,
    "SPOT": 2, "NET": 2, "SNOW": 2, "HOOD": 2, "RKLB": 2, "SOFI": 2,
    "IONQ": 3, "DUOL": 3,
}
MOAT_TIER_NAME = {1: "1층 핵심", 2: "2층 도전", 3: "3층 혁신"}


def moat_template(rev_g, dd52):
    """기업 유형 템플레이트 — 숫자로 읽은 '지금 패턴'.
    넷플릭스형: 고점 −40%↓인데 매출은 20%↑ (바닥 성장) / 아마존형: 매출 25%↑ (가속) /
    애플형: 매출 15%↑ (대형 재성장). 그 외는 '성장 둔화'."""
    if rev_g is None:
        return "–"
    if dd52 is not None and dd52 <= -40 and rev_g >= 20:
        return "넷플릭스형"
    if rev_g >= 25:
        return "아마존형"
    if rev_g >= 15:
        return "애플형"
    return "성장 둔화"


def moat_risk(fcf, om, cash, debt):
    """현금 생존 하드 필터: 적자(FCF<0 또는 영업이익률<0)이면서 순현금이 부족하면 탈락,
    둘 중 하나만 걸리면 주의. 둘 다 통과면 ok."""
    loss = (fcf is not None and fcf < 0) or (om is not None and om < 0)
    thin = cash is not None and debt is not None and cash < debt
    if loss and thin:
        return "fail"
    if loss or thin:
        return "warn"
    if fcf is None or cash is None or debt is None:
        return "warn"     # 재무가 비어 판단이 안 되는 경우는 통과로 치지 않는다
    return "ok"


def moat_timing(dd52, rsi, vs200):
    """세일 구간 타이밍: 낙폭·RSI·200일선 이격을 종합해 2(세일 찬스) / 1(관찰) / 0(평상).
    점수(기업 체력)와 별도로 '지금 들어갈 자리인가'만 본다."""
    n = (1 if (dd52 is not None and dd52 <= -20) else 0) + (1 if (rsi is not None and rsi <= 40) else 0) \
        + (1 if (vs200 is not None and vs200 <= -10) else 0)
    deep = (dd52 is not None and dd52 <= -30) and ((rsi is not None and rsi <= 45) or (vs200 is not None and vs200 <= -15))
    if deep or n >= 3:
        return 2
    if n >= 2 or (dd52 is not None and dd52 <= -20):
        return 1
    return 0


def yahoo_fundamentals(syms, timeout=20):
    """quoteSummary financialData·defaultKeyStatistics·summaryDetail·incomeStatementHistoryQuarterly → {sym: 결과}.
    crumb은 v7/quote와 같은 쿠키 세션에 묶이므로 opener 하나로 쿠키를 심고 받는다(401이면 crumb 재발급 1회)."""
    import http.cookiejar
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def g(u, tries=2):
        last = None
        for i in range(tries):
            try:
                req = urllib.request.Request(u, headers={"User-Agent": UA, "Accept": "*/*"})
                with op.open(req, timeout=timeout) as r:
                    return r.read().decode("utf-8", "replace")
            except Exception as e:  # noqa
                last = e
                time.sleep(1.2 * (i + 1))
        raise last

    def crumb():
        try:
            g("https://fc.yahoo.com")   # 404지만 쿠키가 심긴다
        except Exception:  # noqa
            pass
        return g("https://query2.finance.yahoo.com/v1/test/getcrumb").strip()

    ck = crumb()
    out = {}
    for sym in syms:
        for attempt in (1, 2):
            u = ("https://query2.finance.yahoo.com/v10/finance/quoteSummary/" + urllib.request.quote(sym)
                 + "?modules=financialData,defaultKeyStatistics,summaryDetail,incomeStatementHistoryQuarterly")
            if ck:
                u += "&crumb=" + urllib.request.quote(ck)
            try:
                res = (json.loads(g(u)).get("quoteSummary") or {}).get("result") or []
                if res:
                    out[sym] = res[0]
                break
            except Exception as e:  # noqa
                if attempt == 1:
                    try:
                        ck = crumb(); time.sleep(1.0)
                    except Exception:  # noqa
                        pass
                else:
                    print("fund fail", sym, e, flush=True)
        time.sleep(0.3)
    return out


def moat_score(rev_g, fcf, cash, debt, gm, om):
    """조건별 0~2점 (합계 6점 만점). 값이 없으면 그 항목은 0점·unknown으로 두고 화면에 결측을 표시한다.
    ① 매출 성장: ≥30% 2점, ≥20% 1점  ② 현금: FCF>0 1점 + 현금>부채 1점  ③ 해자: GM≥70 & OM≥15 2점, GM≥50 & OM≥0 1점"""
    s1 = 2 if (rev_g is not None and rev_g >= 30) else 1 if (rev_g is not None and rev_g >= 20) else 0
    s2 = (1 if (fcf is not None and fcf > 0) else 0) + (1 if (fcf is not None and fcf > 0 and cash is not None and debt is not None and cash >= debt) else 0)
    if gm is None or om is None:
        s3 = 0
    else:
        s3 = 2 if (gm >= 70 and om >= 15) else 1 if (gm >= 50 and om >= 0) else 0
    unknown = rev_g is None or fcf is None or cash is None or debt is None or gm is None or om is None
    return s1, s2, s3, s1 + s2 + s3, unknown


def moat_screener(hist, now=None):
    """후보 24종목의 3대 조건 점수 + 세일 폭 지표. 하루 1회만 계산하게 호출 쪽에서 캐시한다."""
    now = now or datetime.now(timezone.utc)
    errs = []
    try:
        fund = yahoo_fundamentals([s for s, _n, _t in MOAT_UNIVERSE])
    except Exception as e:  # noqa
        fund = {}
        errs.append(f"fundamentals: {e}")

    def raw(d, k):
        v = ((d or {}).get(k) or {})
        return v.get("raw") if isinstance(v, dict) else None

    rows_out = []
    for sym, name, theme in MOAT_UNIVERSE:
        f = fund.get(sym) or {}
        fd, dk, sd = f.get("financialData") or {}, f.get("defaultKeyStatistics") or {}, f.get("summaryDetail") or {}
        rev_g = raw(fd, "revenueGrowth")
        rev_g = round(rev_g * 100, 1) if rev_g is not None else None
        om = raw(fd, "operatingMargins"); gm = raw(fd, "grossMargins")
        om = round(om * 100, 1) if om is not None else None
        gm = round(gm * 100, 1) if gm is not None else None
        b = lambda x: round(x / 1e9, 2) if x is not None else None
        fcf, cash, debt = b(raw(fd, "freeCashflow")), b(raw(fd, "totalCash")), b(raw(fd, "totalDebt"))
        mcap = b(raw(sd, "marketCap") or raw(dk, "enterpriseValue"))
        row = {"sym": sym, "name": name, "theme": theme,
               "rev_g": rev_g, "gm": gm, "om": om, "fcf_b": fcf, "cash_b": cash, "debt_b": debt,
               "netcash_b": round(cash - debt, 2) if (cash is not None and debt is not None) else None,
               "mcap_b": mcap,
               "price": None, "dd52": None, "dd2y": None, "rsi": None, "vs200": None}
        bars = hist.get(sym)
        if not bars:
            try:
                bars = yahoo(sym, "2y")
                time.sleep(0.3)
            except Exception as e:  # noqa
                errs.append(f"{sym}: {e}")
                bars = None
        if bars and len(bars) > 20:
            c = [x[4] for x in bars]
            row["price"] = r2(c[-1], 2)
            row["dd52"] = r2((c[-1] / max(c[-252:]) - 1) * 100, 1)
            row["dd2y"] = r2((c[-1] / max(c[-504:]) - 1) * 100, 1)
            m200 = sma(c, 200)
            row["vs200"] = r2((c[-1] / m200 - 1) * 100, 1) if m200 else None
            rs = rsi_series(c)
            row["rsi"] = r2(rs[-1], 1) if rs[-1] is not None else None
            row["date"] = bars[-1][0]
        # 분기 매출·순이익 추이 (12-14 Ben): 최근 4분기 매출, 연속 증가 분기수, QoQ 가속도, 순이익 흑자전환
        isqh = (f.get("incomeStatementHistoryQuarterly") or {}).get("incomeStatementHistory", []) or []
        q, nz = {}, {}
        for x in isqh:
            d0 = (x.get("endDate") or {}).get("fmt")
            if not d0:
                continue
            v0 = (x.get("totalRevenue") or {}).get("raw")
            n0 = (x.get("netIncome") or {}).get("raw")
            if v0 is not None:
                q[d0] = v0
            if n0 is not None:
                nz[d0] = n0
        qcur = (fd.get("financialCurrency") if isinstance(fd.get("financialCurrency"), str) else None) or "USD"
        qd = sorted(q)[-4:]
        qv = [round(q[d0] / 1e9, 2) for d0 in qd]
        row["revq"] = [{"d": d0, "v": v0} for d0, v0 in zip(qd, qv)]
        row["rev_cur"] = qcur
        streak = 0
        for i in range(len(qv) - 1, 0, -1):
            if qv[i] > qv[i - 1]:
                streak += 1
            else:
                break
        row["rev_streak"] = streak if len(qv) >= 2 else None
        row["rev_qoq"] = r2((qv[-1] / qv[-2] - 1) * 100, 1) if len(qv) >= 2 and qv[-2] else None
        qp = r2((qv[-2] / qv[-3] - 1) * 100, 1) if len(qv) >= 3 and qv[-3] else None
        row["rev_qoq_prev"] = qp
        row["rev_accel"] = None
        if row["rev_qoq"] is not None and qp is not None:
            row["rev_accel"] = "가속" if row["rev_qoq"] - qp >= 3 else "둔화" if qp - row["rev_qoq"] >= 3 else "유지"
        nv = [round(nz[d0] / 1e9, 2) for d0 in sorted(nz)][-4:]
        row["ni_last"] = nv[-1] if nv else None
        row["ni_turn"] = bool(len(nv) >= 2 and nv[-1] > 0 and min(nv[:-1]) < 0)
        s1, s2, s3, sc, unk = moat_score(row["rev_g"], row["fcf_b"], row["cash_b"], row["debt_b"], row["gm"], row["om"])
        # 12-14 Ben: 3대 조건을 100점으로 환산 — 매출 40 / 현금 30 / 해자 30 (조건 경험치 2점이 만점)
        sc100 = s1 * 20 + s2 * 15 + s3 * 15
        tier = MOAT_TIER.get(sym, 2)
        risk = moat_risk(row["fcf_b"], row["om"], row["cash_b"], row["debt_b"])
        row.update({"s1": s1, "s2": s2, "s3": s3, "score": sc, "score100": sc100,
                    "grade": "S" if sc100 >= 90 else "A" if sc100 >= 75 else "B" if sc100 >= 60 else "C",
                    "tier": tier, "tier_name": MOAT_TIER_NAME[tier],
                    "tmpl": moat_template(row["rev_g"], row["dd52"]),
                    "risk": risk, "timing": moat_timing(row["dd52"], row["rsi"], row["vs200"]),
                    "fcur": (fd.get("financialCurrency") if isinstance(fd.get("financialCurrency"), str) else None) or "USD",
                    "unknown": bool(unk), "stale": not bool(f)})
        rows_out.append(row)
    rows_out.sort(key=lambda r: (-r["score100"], -r["timing"], r["dd52"] if r["dd52"] is not None else 0))
    core = [r for r in rows_out if r["score"] >= 5]
    sale = [r for r in rows_out if r["dd52"] is not None and r["dd52"] <= -20]
    return {"updated": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "asof": now.strftime("%Y-%m-%d"),
            "n": len(rows_out), "rows": rows_out, "errors": errs[:8],
            "counts": {"all": len(rows_out), "core": len(core), "sale": len(sale),
                       "core_sale": len([r for r in core if r["dd52"] is not None and r["dd52"] <= -20]),
                       "fail": len([r for r in rows_out if r["risk"] == "fail"]),
                       "timing2": len([r for r in rows_out if r["timing"] >= 2]),
                       "tier1": len([r for r in rows_out if r["tier"] == 1]),
                       "tier2": len([r for r in rows_out if r["tier"] == 2]),
                       "tier3": len([r for r in rows_out if r["tier"] == 3]),
                       "streak3": len([r for r in rows_out if (r["rev_streak"] or 0) >= 3]),
                       "accel": len([r for r in rows_out if r["rev_accel"] == "가속" and (r["rev_streak"] or 0) >= 2]),
                       "turn": len([r for r in rows_out if r["ni_turn"]])},
            "tiers": {str(k): v for k, v in MOAT_TIER_NAME.items()}}


def main():
    os.makedirs(DATA, exist_ok=True)
    now = datetime.now(timezone.utc)
    # 11-21 Ben: 지난 저장값(market.json)을 덮어쓰기 전에 읽어 두고 직전 순위로 쓴다
    prev_market = {}
    try:
        with open(os.path.join(DATA, "market.json"), encoding="utf-8") as f:
            prev_market = json.load(f)
    except Exception:  # noqa
        prev_market = {}
    # 11-21 Ben: 시총 1~12위를 먼저 받아 두고, 시세 수집 목록에 없는 종목은 빅테크로 추가한다
    bt_quotes, bt_err = {}, None
    try:
        bt_quotes = yahoo_quotes(BT_UNIVERSE)
        print("quote", len(bt_quotes), "market caps", flush=True)
    except Exception as e:  # noqa
        bt_err = repr(e)[:200]
        print("quote fail", e, flush=True)
    roster = list(SYMBOLS)
    known = {s[0] for s in roster}
    for sym, _q in sorted(bt_quotes.items(), key=lambda kv: -kv[1]["mcap"])[:BT_N]:
        if sym not in known:
            roster.append((sym, BT_NAMES.get(sym, sym), "빅테크", "USD", "y"))
    hist, symbols, errors = {}, {}, []
    crash_cur = None
    for sym, name, group, cur, src in roster:
        try:
            rng = "max" if sym in ("QQQ", "^IXIC", "QLD", "^VIX", "TQQQ", "SOXL") else "10y"
            rows = yahoo(sym, rng) if src == "y" else naver(sym)
            hist[sym] = rows
            symbols[sym] = summarize(sym, name, group, cur, rows)
        except Exception as e:  # noqa
            errors.append(f"{sym}: {e}")
            print("price fail", sym, e, flush=True)
        time.sleep(0.4)

    vix_by_date = {r[0]: r[4] for r in hist.get("^VIX", [])}
    # 11-21 Ben: 원/달러(KRW=X) 일봉 종가는 서울 장 마감 고시라 뉴욕 마감 호가보다 하루 뒤처짐(11-21 1,334.79 vs 실제 1,346).
    # 일봉은 지표 계산용으로 두고, 화면에 쓰는 fx·시세 표의 원/달러 현재가만 meta 최신 호가로 덮는다.
    fx_live = {}
    try:
        m = yahoo_meta("KRW=X")
        p, pc = m.get("regularMarketPrice"), m.get("chartPreviousClose") or m.get("previousClose")
        if p:
            fx_live = {"usdkrw": round(p, 2), "prev": round(pc, 2) if pc else None,
                       "chg": round((p / pc - 1) * 100, 2) if pc else None,
                       "src": "yahoo", "at": m.get("regularMarketTime")}
            if "KRW=X" in symbols:
                symbols["KRW=X"]["price"] = fx_live["usdkrw"]
                symbols["KRW=X"]["live"] = True
                if pc:
                    symbols["KRW=X"]["prev"] = fx_live["prev"]
                    symbols["KRW=X"]["chg"] = fx_live["chg"]
            print("fx live", fx_live["usdkrw"], fx_live["chg"], flush=True)
    except Exception as e:  # noqa
        print("fx meta fail", e, flush=True)
    if "QQQ" in hist:
        st = qqq_state_series(hist["QQQ"], vix_by_date)
        q = symbols["QQQ"]
        q["state"] = st[-1]
        q["state_hist"] = [[hist["QQQ"][i][0], st[i]] for i in range(len(st) - 60, len(st))]
        c = [r[4] for r in hist["QQQ"]]
        q["below97_streak"] = 0
        for i in range(len(c) - 1, 0, -1):
            m = sma(c, 200, i)
            if m is not None and c[i] < m * 0.97:
                q["below97_streak"] += 1
            else:
                break
        q["above103_streak"] = 0
        for i in range(len(c) - 1, 0, -1):
            m = sma(c, 200, i)
            if m is not None and c[i] > m * 1.03:
                q["above103_streak"] += 1
            else:
                break
        # 사이클 고점일 (실탄 차수 리셋 판단용)
        pk = max(range(len(c)), key=lambda i: c[i])
        q["ath_date"] = hist["QQQ"][pk][0]
    if "^IXIC" in hist:
        # 12-11 Ben: 최근 -3% 마감일 기준으로 대기 리셋·회차·남은 거래일 계산
        ix_last_date = hist["^IXIC"][-1][0]
        ix_vix = symbols.get("^VIX", {}).get("price") or vix_by_date.get(ix_last_date)
        symbols["^IXIC"].update(minus3_cycle(hist["^IXIC"], ix_vix))
        symbols["^IXIC"]["minus3_vix"] = round(ix_vix, 2) if ix_vix else None

    print("prices done", len(symbols), flush=True)
    start = (now - timedelta(days=800)).strftime("%Y-%m-%d")
    macro, raw = macro_block(start)
    # 12-14 Ben: 미 10년물 금리 상승 '속도' — 6개월·1년 전 대비 변동폭(bp). 800일 창에 둘 다 들어 있다
    try:
        m10 = raw.get("dgs10") or []
        if m10:
            macro["dgs10"]["velocity"] = rate_velocity(m10, m10[-1][1], m10[-1][0])
            vv = macro["dgs10"]["velocity"] or {}
            print("us10y velocity", vv.get("d6m_bp"), vv.get("d1y_bp"), vv.get("state"), flush=True)
    except Exception as e:  # noqa
        print("us10y velocity fail", e, flush=True)
    # BDC(사모대출) ETF BIZD: 1년 고점 대비 (11-18 Ben, −15%↓은 과거 바닥 근처라 '바닥 참고' 배지)
    try:
        b = [r[5] for r in yahoo("BIZD", "2y")]
        macro["bizd"] = {"v": round(b[-1], 2), "dd1y": round((b[-1] / max(b[-252:]) - 1) * 100, 1)}
    except Exception as e:  # noqa
        print("bizd fail", e, flush=True)
    # 채권 변동성 MOVE (11-21 Ben, 참고용·판정 미반영). 3년 백분위 90%↑ + VIX 25 미만 = '채권만 불안' 배지 (검증: backtest/MOVE_SKEW_기간프리미엄_검증_20261121.md)
    try:
        mv = [(r[0], r[4]) for r in yahoo("^MOVE", "5y")]
        w = [x[1] for x in mv[-756:]]
        macro["move"] = {"v": round(mv[-1][1], 1), "date": mv[-1][0], "pct3y": round(sum(x <= w[-1] for x in w) / len(w) * 100),
                         "spark": [round(x[1], 1) for x in mv[-520:]]}
    except Exception as e:  # noqa
        print("move fail", e, flush=True)
    # WTI 유가 (11-21 Ben, 거시 점검 보조). 3년(756거래일) 백분위로 높음/보통/낮음 판정 + 배럴 가격·3년 평균·범위·2년 추이
    try:
        bars = hist.get("CL=F") or yahoo("CL=F", "5y")
        c = [r[4] for r in bars]
        w = c[-756:]
        v, d = c[-1], bars[-1][0]
        chg = (c[-1] / c[-2] - 1) * 100 if len(c) > 1 else None
        try:   # 일봉에 아직 없는 더 새로운 호가만 덮는다(스파크라인·백분위와 숫자를 맞추기 위해)
            mm = yahoo_meta("CL=F")
            mp, mpv = mm.get("regularMarketPrice"), mm.get("chartPreviousClose") or mm.get("previousClose")
            mt = mm.get("regularMarketTime")
            md = datetime.fromtimestamp(mt, tz=timezone.utc).strftime("%Y-%m-%d") if mt else None
            if mp and mpv and md and md > d:
                v, d, chg = float(mp), md, (mp / mpv - 1) * 100
        except Exception as e:  # noqa
            print("wti meta fail", e, flush=True)
        p3 = sum(1 for x in w if x <= v) / len(w) * 100
        macro["wti"] = {"v": round(v, 2), "date": d, "chg": round(chg, 2) if chg is not None else None,
                        "avg3y": round(sum(w) / len(w), 2), "min3y": round(min(w), 2), "max3y": round(max(w), 2),
                        "pct3y": round(p3), "status": "높음" if p3 >= 70 else "낮음" if p3 <= 30 else "보통",
                        "avg_vs": round((v / (sum(w) / len(w)) - 1) * 100, 1),
                        "spark": [round(x, 2) for x in c[-520:]]}
        print("wti", macro["wti"]["v"], macro["wti"]["status"], macro["wti"]["pct3y"], flush=True)
    except Exception as e:  # noqa
        print("wti fail", e, flush=True)
    # 10년 실질금리 TIPS (11-21 Ben, 거시 점검 보조). 명목 10년물 − 기대인플레. 3년(756거래일) 백분위로 높음/보통/낮음
    try:
        tp = fred("DFII10", "2003-01-01")
        if len(tp) > 1:
            v, d = tp[-1][1], tp[-1][0]
            pv = tp[-2][1]
            w = [x[1] for x in tp[-756:]]
            p3 = sum(1 for x in w if x <= v) / len(w) * 100
            sp = tp[-520:]
            macro["tips10"] = {"v": round(v, 2), "date": d, "prev": round(pv, 2),
                              "diff_bp": round((v - pv) * 100),
                              "avg3y": round(sum(w) / len(w), 2), "min3y": round(min(w), 2), "max3y": round(max(w), 2),
                              "pct3y": round(p3), "status": "높음" if p3 >= 70 else "낮음" if p3 <= 30 else "보통",
                              "spark": [round(x[1], 2) for x in sp], "spark_dates": [sp[0][0], sp[-1][0]]}
            print("tips10", macro["tips10"]["v"], macro["tips10"]["status"], macro["tips10"]["pct3y"], len(tp), flush=True)
        else:
            print("tips10 no rows", flush=True)
    except Exception as e:  # noqa
        print("tips10 fail", e, flush=True)
    # 중앙은행 금 매입 (11-22 Ben, 거시 점검 보조). 외부 사이트가 잠시 막혀도 전체 빌드는 계속되게 지난 값을 유지한다
    try:
        macro["cb_gold"] = cb_gold()
        print("cb_gold", macro["cb_gold"]["latest_month"], macro["cb_gold"]["latest_net_t"],
              macro["cb_gold"]["cum_3y_t"], flush=True)
    except Exception as e:  # noqa
        old = (prev_market.get("macro") or {}).get("cb_gold")
        if old:
            old["stale"] = True
            macro["cb_gold"] = old
            print("cb_gold fail(지난 값 유지)", e, flush=True)
        else:
            macro["cb_gold"] = None
            print("cb_gold fail", e, flush=True)
    # 11-23 Ben: '바닥 밸류에이션 (참고)' — S&P 500 선행 PER. 외부 사이트가 막혀도 전체 빌드는 계속(지난 값 유지 → 없으면 null)
    # 코스피 PBR: KRX 정보데이터시스템이 2025-12 개편 뒤 회원 로그인 필수라 무료·무인증 수집 경로가 없다.
    # 네이버·다음 지수 페이지에도 PBR 값이 없어, 소스를 확보하기 전까지는 null로 두고 화면에서도 그리지 않는다.
    try:
        old = (prev_market.get("macro") or {}).get("valuation") or {}
        oldpe = old.get("sp500_forward_pe") or {}
        # 15분마다 도는 워크플로가 외부 사이트를 과하게 호출하지 않게, 같은 UTC 날짜에 받은 값은 그날 동안 재사용한다(원본도 하루 1회 갱신)
        if oldpe.get("v") is not None and str(oldpe.get("updated") or "")[:10] == now.strftime("%Y-%m-%d"):
            macro["valuation"] = old
            print("valuation cached", oldpe["v"], oldpe.get("date"), flush=True)
        else:
            pe = sp500_forward_pe()
            macro["valuation"] = {"sp500_forward_pe": pe, "kospi_pbr": None}
            print("valuation sp500 fwd", pe["v"], pe["date"], pe["basis"], flush=True)
    except Exception as e:  # noqa
        old = (prev_market.get("macro") or {}).get("valuation")
        if old and (old.get("sp500_forward_pe") or {}).get("v") is not None:
            old["sp500_forward_pe"]["stale"] = True
            macro["valuation"] = old
            print("valuation fail(지난 값 유지)", e, flush=True)
        else:
            macro["valuation"] = None
            print("valuation fail", e, flush=True)
    # 한국은행 기준금리 (11-30 Ben, ECOS 722Y001). 미국 금리(FRED)가 비어 있어도 이 값은 따로 들어간다.
    # 15분마다 도는 워크플로가 ECOS를 과하게 부르지 않게 같은 UTC 날짜에 받은 값은 그날 동안 재사용한다.
    try:
        old = (prev_market.get("macro") or {}).get("kr_rate") or {}
        if old.get("v") is not None and str(old.get("updated") or "")[:10] == now.strftime("%Y-%m-%d"):
            macro["kr_rate"] = old
            print("kr_rate cached", old["v"], old.get("date"), flush=True)
        else:
            macro["kr_rate"] = kr_base_rate(now)
            kr = macro["kr_rate"]
            print("kr_rate", kr["v"], kr["date"], kr["eff"], kr["delta_bp"], len(kr["changes"]), flush=True)
    except Exception as e:  # noqa
        old = (prev_market.get("macro") or {}).get("kr_rate")
        if old and old.get("v") is not None:
            old["stale"] = True
            macro["kr_rate"] = old
            print("kr_rate fail(지난 값 유지)", e, flush=True)
        else:
            macro["kr_rate"] = None
            print("kr_rate fail", e, flush=True)
    print("macro done", flush=True)
    # 한국 국고채 10년물 (12-14 Ben, ECOS 817Y002 010210000). 박종훈 4% 임계·6~9개월 시차 경보용.
    # kr_rate와 같이 같은 UTC 날짜에 받은 값은 그날 동안 재사용한다(ECOS sample 키는 요청당 10건이라 40회 호출).
    try:
        old = (prev_market.get("macro") or {}).get("kr_10y") or {}
        if old.get("v") is not None and str(old.get("updated") or "")[:10] == now.strftime("%Y-%m-%d"):
            macro["kr_10y"] = old
            print("kr_10y cached", old["v"], old.get("date"), flush=True)
        else:
            macro["kr_10y"] = kr_10y(now)
            k10 = macro["kr_10y"]
            print("kr_10y", k10["v"], k10["date"], k10["peak_6m"], k10["over4_last"], k10["lag_days"], flush=True)
    except Exception as e:  # noqa
        old = (prev_market.get("macro") or {}).get("kr_10y")
        if old and old.get("v") is not None:
            old["stale"] = True
            macro["kr_10y"] = old
            print("kr_10y fail(지난 값 유지)", e, flush=True)
        else:
            macro["kr_10y"] = None
            print("kr_10y fail", e, flush=True)
    fng = cnn_fng()
    print("fng", fng, flush=True)
    try:
        over = oversold_odds(hist, fng)
        print("oversold", over["current"]["mode"], f"{over['current']['vix_min']:g}/{over['current']['rsi_max']:g}",
              [(x["sym"], x["win"].get("20"), x["signals"]) for x in over["current"]["symbols"]], flush=True)
    except Exception as e:  # noqa
        over = None
        print("oversold fail", e, flush=True)
    # 12-22 Ben: 변동성 25% · QLD 위성 필터 — hist의 QQQ·^VIX 일봉으로 계산(실패해도 전체 빌드는 계속)
    vol_reg = None
    try:
        vol_reg = vol_regime(hist.get("QQQ") or [], hist.get("^VIX") or [])
        if vol_reg:
            vr = vol_reg
            print("vol_regime", vr["qqq_vol20_pct"], vr["regime"], vr["vix_now"],
                  vr["vix40"]["in_cycle"], vr["vix40"]["target_qld_pct"],
                  vr["confirmed_state"], vr["pending_state"], vr["streak"], vr["last_flip_date"], flush=True)
        else:
            print("vol_regime no rows", flush=True)
    except Exception as e:  # noqa
        old = prev_market.get("vol_regime")
        if old:
            old["stale"] = True
            vol_reg = old
        print("vol_regime fail", e, flush=True)
    try:
        import sentiment as SENT
        sent = SENT.collect(DATA, fred, now)
    except Exception as e:  # noqa
        sent = {"errors": [f"sentiment: {e}"]}
    print("sentiment", {k: v for k, v in sent.items() if k in ("errors", "weeks_recorded")}, flush=True)

    # 시총 1~12위 (11-21 Ben). quote 실패 시 지난 시장 파일의 순위로 폴백하고 화면은 기존 목록으로 되돌아간다
    bt = None
    try:
        if bt_quotes:
            bt = bigtech_rank(bt_quotes, hist, symbols, prev_market.get("bigtech"), now)
            if bt_err:
                bt["err"] = bt_err
            print("bigtech", [f"{r['rank']}.{r['sym']}" for r in bt["rows"]], flush=True)
    except Exception as e:  # noqa
        print("bigtech fail", e, flush=True)
    # 11-23 Ben: 유사 폭락장 카드용 궤적 (최근 2년 고점 이후 QQQ 하락률). macro·VIX가 다 모인 뒤에 계산한다
    try:
        crash_cur = crash_track(hist["QQQ"], hist.get("^VIX"), macro) if "QQQ" in hist else None
        if crash_cur:
            print("crash_track", crash_cur["peak_date"], crash_cur["days"], crash_cur["dd"], crash_cur["live"], flush=True)
    except Exception as e:  # noqa
        crash_cur = None
        print("crash_track fail", e, flush=True)
    # 12-14 Ben: 차세대 주도주 스크리너 (3대 조건). 재무·시세를 24종목씩 받아 과부하가 크므로 하루 1회만 계산하고,
    # 실패해도 전체 빌드는 죽지 않게 지난 값을 그대로 둔다.
    moat = None
    try:
        old = prev_market.get("moat_screener") or {}
        if (old.get("rows") and str(old.get("updated") or "")[:10] == now.strftime("%Y-%m-%d")):
            moat = old
            print("moat cached", len(old["rows"]), old.get("counts"), flush=True)
        else:
            moat = moat_screener(hist, now)
            print("moat", moat["n"], moat["counts"], moat["errors"], flush=True)
    except Exception as e:  # noqa
        old = prev_market.get("moat_screener")
        if old and old.get("rows"):
            old["stale"] = True
            moat = old
            print("moat fail(지난 값 유지)", e, flush=True)
        else:
            moat = None
            print("moat fail", e, flush=True)
    market = {
        "generated": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "fx": fx_live or {"usdkrw": symbols.get("KRW=X", {}).get("price")},
        "symbols": symbols, "macro": macro, "fng": fng, "sentiment": sent, "errors": errors,
        "oversold": over, "bigtech": bt, "crash_track": crash_cur,
        "moat_screener": moat, "vol_regime": vol_reg,
        "snapshot": False,
    }
    with open(os.path.join(DATA, "market.json"), "w", encoding="utf-8") as f:
        json.dump(market, f, ensure_ascii=False, separators=(",", ":"))

    # 차트 팝업용 일봉 (최근 960거래일 종가(3년 + 200일선 계산분), 날짜는 일수 차이로 압축). 시세 탭에서 종목을 누를 때만 불러옴
    charts = {}
    for sym, rows in hist.items():
        rr = rows[-960:]
        if len(rr) < 2:
            continue
        d0 = datetime.strptime(rr[0][0], "%Y-%m-%d")
        dd = [(datetime.strptime(r[0], "%Y-%m-%d") - d0).days for r in rr]
        charts[sym] = {"d0": rr[0][0], "dd": [dd[0]] + [dd[i] - dd[i - 1] for i in range(1, len(dd))],
                       "c": [float(f"{r[4]:.5g}") if r[4] < 1000 else round(r[4], 1) for r in rr]}
        # 주봉(ISO 주 마지막 거래일 종가) 최근 320주: 5년 + 40주선 계산분 (11-14 Ben: 40주선 장기 차트)
        wk = {}
        for r in rows:
            wk[datetime.strptime(r[0], "%Y-%m-%d").isocalendar()[:2]] = (r[0], r[4])
        ws = [wk[k] for k in sorted(wk)][-320:]
        if len(ws) >= 2:
            w0 = datetime.strptime(ws[0][0], "%Y-%m-%d")
            wd = [(datetime.strptime(x[0], "%Y-%m-%d") - w0).days for x in ws]
            charts[sym]["w"] = {"d0": ws[0][0], "dd": [wd[0]] + [wd[i] - wd[i - 1] for i in range(1, len(wd))],
                                "c": [float(f"{x[1]:.5g}") if x[1] < 1000 else round(x[1], 1) for x in ws]}
    with open(os.path.join(DATA, "charts.json"), "w", encoding="utf-8") as f:
        json.dump({"generated": market["generated"], "s": charts}, f, ensure_ascii=False, separators=(",", ":"))

    # 백테스트는 하루 1회면 충분 (미국 장 마감 후 실행분 또는 파일 없을 때)
    bt_path = os.path.join(DATA, "backtest.json")
    need_bt = not os.path.exists(bt_path) or now.hour in (21, 22) or os.environ.get("FORCE_BT")
    if need_bt and all(k in hist for k in ("^IXIC", "QQQ", "QLD")):
        bt = {"generated": market["generated"], "minus3": [], "dca": []}
        ix, qq, ql = hist["^IXIC"], hist["QQQ"], hist["QLD"]
        bt["minus3"].append(bt_minus3(ix, qq, vix_by_date, "QQQ 1배 (1999~)"))
        bt["minus3"].append(bt_minus3(ix, ql, vix_by_date, "QLD 2배 (2006~)"))
        bt["minus3"].append(bt_minus3(ix, qq, vix_by_date, "QQQ×3 합성 (1999~, TQQQ 근사)", lev=3.0))
        recent = [r for r in qq if r[0] >= "2016-01-01"]
        bt["minus3"].append(bt_minus3(ix, recent, vix_by_date, "QQQ 1배 최근 10년 (2016~)"))
        bt["dca"].append(bt_dca(qq, ql, "QLD 월 적립 (2006~)"))
        bt["dca"].append(bt_dca(qq, [r for r in ql if r[0] >= "2016-01-01"], "QLD 월 적립 최근 10년 (2016~)"))
        with open(bt_path, "w", encoding="utf-8") as f:
            json.dump(bt, f, ensure_ascii=False, separators=(",", ":"))
    print("ok", len(symbols), "symbols,", len(errors), "errors")


if __name__ == "__main__":
    main()
