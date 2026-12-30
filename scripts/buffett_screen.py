#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""버핏·콤스 3조건 S&P 500 스크린 (주 1회) → data/buffett_screen.json

GitHub Actions(.github/workflows/buffett-screen.yml)에서 주 1회 실행한다.
유니버스: Wikipedia "List of S&P 500 companies" (503 티커 — 다중 클래스 포함)
1차 데이터: Yahoo Finance (yfinance) — info, 연간 손익·현금흐름, 분기 현금흐름·손익

파일럿(2026-12-30)에서 검증한 규칙 그대로:
  1) 밸류에이션  0 < 선행 P/E ≤ 15.0 = Strict / 15 < 선행 P/E ≤ 20.0 = Expanded.
                 적자·P/E 결측 제외, REIT 제외(P/FFO 필요).
  2) 내구성      TTM EPS > 0 AND TTM FCF > 0 (은행·보험·증권·자산운용 등은 FCF 면제)
                 AND ROE > 0 (자기자본 음수로 ROE가 없는 기업은 탈락 대신 'ROE미상' 플래그).
                 · TTM FCF = 분기 현금흐름 최근 4분기 'Free Cash Flow' 합
                   (Yahoo info.freeCashflow는 부정확 — 예: MSFT 3.0B vs 4분기 합 60.0B — 라 쓰지 않음)
                 · TTM EPS가 info에 없으면 분기 희석 EPS 최근 4분기 합으로 보완 (예: FISV)
  3) 성장        내재 EPS 성장(forwardEps/trailingEps − 1) ≥ 7% OR 3년 희석 EPS CAGR ≥ 7%
  4) 플래그      경기민감 HIGH/MID(에너지·소재·자동차·항공·반도체·은행·보험·브로커 등),
                 고레버리지(비금융 D/E > 2.0x, D/E 결측 시 순부채/EBITDA > 2.5x),
                 이익기저왜곡(trailing P/E ≥ 2.5 × forward P/E 또는 내재 성장 > 300%)
  5) 점수(0~100) 밸류 25 + 수익성·현금 30 + 재무 15 + 성장 30
                 − 사이클 페널티(HIGH −20, MID −8) − 왜곡 −12 − 순부채/EBITDA>3.5 −10
  6) core        PASS & 사이클 HIGH 아님 & 고레버리지 아님 & 이익기저왜곡 아님

주간 diff: 직전 data/buffett_screen.json의 strict/expanded core 목록과 비교해
  diff = {prev_date, added_strict, removed_strict, added_expanded, removed_expanded}
종목 수집 실패: 직전 JSON의 core 레코드가 있으면 그대로 보존(이전 회차 값 유지)하고 계속 진행.
2차 소스 교차검증(forward_pe_src2, stockanalysis.com·S&P Global)은 2026-12-30 수동 점검 값을
  직전 JSON에서 승계만 한다(이 스크립트는 갱신하지 않음).

Usage:
  python3 scripts/buffett_screen.py              # 전체 실행 (약 4~6분, 네트워크 필요)
  python3 scripts/buffett_screen.py --self-test  # 네트워크 없이 규칙·diff·스키마 자체 점검
"""
import argparse
import io
import json
import math
import os
import random
import re
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "buffett_screen.json")
WIKI_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
KST = ZoneInfo("Asia/Seoul")

# ---- GICS 업종 분류 -------------------------------------------------------
# FCF가 무의미한 금융 업종(은행·보험·증권·자산운용 등) — 결제처리·거래소는 FCF 검사 유지
FCF_EXEMPT = {
    "Diversified Banks", "Regional Banks", "Consumer Finance",
    "Commercial & Residential Mortgage Finance", "Investment Banking & Brokerage",
    "Life & Health Insurance", "Property & Casualty Insurance",
    "Multi-line Insurance", "Reinsurance", "Multi-Sector Holdings",
    "Asset Management & Custody Banks",
}
# 경기민감 HIGH — 정점 이익 착시가 큰 업종
HIGH_MAP = {
    "Oil & Gas Exploration & Production": "에너지(유가)",
    "Oil & Gas Refining & Marketing": "정유(크랙마진)",
    "Oil & Gas Equipment & Services": "오일서비스",
    "Integrated Oil & Gas": "에너지(유가)",
    "Steel": "철강",
    "Copper": "구리·광산",
    "Gold": "금광(금값)",
    "Fertilizers & Agricultural Chemicals": "비료·농화학",
    "Commodity Chemicals": "기초화학",
    "Specialty Chemicals": "화학 사이클",
    "Construction Materials": "건설자재",
    "Automobile Manufacturers": "자동차",
    "Automotive Parts & Equipment": "자동차 부품",
    "Homebuilding": "주택건설",
    "Hotels, Resorts & Cruise Lines": "여행·크루즈",
    "Casinos & Gaming": "카지노(방문객 사이클)",
    "Passenger Airlines": "항공",
    "Construction Machinery & Heavy Transportation Equipment": "건설기계",
    "Agricultural & Farm Machinery": "농기계",
    "Building Products": "건축자재(주택 사이클)",
    "Semiconductors": "반도체 사이클",
    "Semiconductor Materials & Equipment": "반도체 장비 사이클",
    "Technology Hardware, Storage & Peripherals": "하드웨어·스토리지 사이클",
    "Electronic Manufacturing Services": "EMS(위탁생산)",
    "Regional Banks": "은행(신용 사이클)",
    "Diversified Banks": "은행(신용 사이클)",
    "Consumer Finance": "소비자금융(신용 사이클)",
    "Commercial & Residential Mortgage Finance": "모기지금융",
    "Investment Banking & Brokerage": "IB·브로커리지(증시 민감)",
    "Life & Health Insurance": "생명보험(금리·언더라이팅)",
    "Property & Casualty Insurance": "손해보험(언더라이팅 사이클)",
    "Multi-line Insurance": "복합보험(언더라이팅 사이클)",
    "Reinsurance": "재보험 사이클",
    "Independent Power Producers & Energy Traders": "발전(전력가격)",
    "Agricultural Products & Services": "농산물(곡물가)",
}
# 경기민감 MID — 경기 연동은 있으나 정점 착시가 상대적으로 작은 업종
MID_MAP = {
    "Oil & Gas Storage & Transportation": "미드스트림(에너지)",
    "Paper & Plastic Packaging Products & Materials": "포장재(경기연동)",
    "Metal, Glass & Plastic Containers": "용기(경기연동)",
    "Industrial Gases": "산업가스",
    "Apparel, Accessories & Luxury Goods": "의류·럭셔리(소비 사이클)",
    "Leisure Products": "레저용품",
    "Automotive Retail": "자동차 판매",
    "Home Improvement Retail": "주택관련 유통",
    "Distributors": "유통(경기연동)",
    "Construction & Engineering": "건설·엔지니어링",
    "Rail Transportation": "철도(물동량)",
    "Air Freight & Logistics": "항공화물",
    "Cargo Ground Transportation": "육상화물",
    "Trading Companies & Distributors": "산업유통",
    "Industrial Conglomerates": "산업복합(경기연동)",
    "Industrial Machinery & Supplies & Components": "산업기계",
    "Electrical Components & Equipment": "전기장비",
    "Heavy Electrical Equipment": "중전기",
    "Aerospace & Defense": "항공우주·방산",
    "Human Resource & Employment Services": "인력서비스(고용 사이클)",
    "Electronic Components": "전자부품",
    "Electronic Equipment & Instruments": "전자장비",
    "Communications Equipment": "통신장비",
    "Technology Distributors": "IT 유통",
    "Asset Management & Custody Banks": "자산운용(증시 민감)",
    "Multi-Sector Holdings": "지주회사",
    "Advertising": "광고(경기 사이클)",
    "Broadcasting": "방송(광고 사이클)",
    "Movies & Entertainment": "콘텐츠·미디어",
    "Publishing": "출판(광고 사이클)",
    "Real Estate Services": "부동산 서비스",
    "Consumer Staples Merchandise Retail": "대형마트(소비재)",
    "Footwear": "신발·소비재 브랜드",
}

# 수집할 재무제표 행
INC_ROWS = ["Total Revenue", "Net Income", "Diluted EPS", "Basic EPS", "Operating Income"]
CF_ROWS = ["Free Cash Flow"]
QCF_ROWS = ["Free Cash Flow", "Operating Cash Flow", "Capital Expenditure", "Total Revenue"]
QINC_ROWS = ["Total Revenue", "Net Income", "Diluted EPS"]
INFO_KEYS = [
    "regularMarketPrice", "marketCap", "forwardPE", "trailingPE", "forwardEps", "trailingEps",
    "returnOnEquity", "debtToEquity", "totalDebt", "totalCash", "ebitda", "totalRevenue",
    "operatingMargins", "freeCashflow", "dividendYield", "52WeekChange", "sector",
    "financialCurrency", "mostRecentQuarter", "regularMarketTime",
]

# 출력 레코드 필드(순서 고정)
REC_KEYS = [
    "symbol", "name", "gics_sector", "gics_sub_industry", "price_usd", "market_cap_bn",
    "forward_pe", "forward_pe_src2", "trailing_pe", "forward_eps", "trailing_eps",
    "implied_eps_growth", "eps_cagr_3y", "rev_cagr_3y", "roe", "debt_to_equity_pct",
    "net_debt_to_ebitda", "fcf_ttm_bn", "fcf_margin", "operating_margin", "dividend_yield_pct",
    "change_52w_pct", "cyclical_class", "cyclical_tag", "tier", "is_core_candidate",
    "flags", "buffett_score", "note", "data_note",
]


# ---- 유틸 -----------------------------------------------------------------
def _num(v):
    """숫자로 변환하되 NaN/inf/문자는 None."""
    try:
        if v is None:
            return None
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except Exception:
        return None


def _round(v, d):
    v = _num(v)
    return None if v is None else round(v, d)


def _clean_row(df, row):
    """pandas DataFrame(지수=행 이름, 열=날짜)에서 한 행 → {YYYY-MM-DD: float}."""
    if df is None or getattr(df, "empty", True) or row not in df.index:
        return {}
    s = df.loc[row]
    if getattr(s, "ndim", 1) > 1:          # 중복 행이면 첫 번째
        s = s.iloc[0]
    out = {}
    for col, val in s.items():
        f = _num(val)
        if f is not None:
            out[str(col)[:10]] = f
    return out


def _series(stmt, row):
    d = (stmt or {}).get(row) or {}
    return sorted((k, v) for k, v in d.items() if v is not None)


def _cagr_from_hist(hist):
    """[(date, value), ...] 오름차순 → 연수 기준 CAGR. 시작·끝이 양수일 때만."""
    if not hist or len(hist) < 2:
        return None
    try:
        y0, v0 = int(hist[0][0][:4]), float(hist[0][1])
        y1, v1 = int(hist[-1][0][:4]), float(hist[-1][1])
    except Exception:
        return None
    span = y1 - y0
    if span <= 0 or v0 <= 0 or v1 <= 0:
        return None
    return (v1 / v0) ** (1.0 / span) - 1.0


def _ttm_from_quarters(d, n=4):
    """{date: value}에서 최근 n분기 합. n분기가 없으면 None."""
    if not d:
        return None
    dates = sorted(d.keys(), reverse=True)[:n]
    if len(dates) < n:
        return None
    return float(sum(d[k] for k in dates))


def cyc_class(symbol, sub_industry):
    if symbol in ("BKNG", "EXPE"):
        return "MID", "여행 플랫폼(소비 사이클)"
    if sub_industry in HIGH_MAP:
        return "HIGH", HIGH_MAP[sub_industry]
    if sub_industry in MID_MAP:
        return "MID", MID_MAP[sub_industry]
    return "LOW", ""


# ---- 유니버스: Wikipedia S&P 500 -----------------------------------------
def fetch_universe():
    """Wikipedia 표 → [{symbol(Yahoo 형식 .→-), name, gics_sector, gics_sub_industry}]"""
    import pandas as pd
    req = urllib.request.Request(WIKI_URL, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        html = r.read().decode("utf-8", "replace")
    tables = pd.read_html(io.StringIO(html))
    df = None
    for t in tables:
        cols = set(map(str, t.columns))
        if {"Symbol", "GICS Sector", "GICS Sub-Industry"} <= cols:
            df = t
            break
    if df is None:
        raise RuntimeError("Wikipedia 표에서 S&P 500 구성종목 표를 찾지 못함")
    out = []
    for _, row in df.iterrows():
        sym = str(row["Symbol"]).strip().replace(".", "-")
        if not sym or sym.lower() == "nan":
            continue
        out.append({
            "symbol": sym,
            "name": str(row.get("Security", sym)).strip(),
            "gics_sector": str(row.get("GICS Sector", "")).strip(),
            "gics_sub_industry": str(row.get("GICS Sub-Industry", "")).strip(),
        })
    if not out:
        raise RuntimeError("Wikipedia 유니버스가 비어 있음")
    return out


# ---- 종목 1개 수집 (yfinance) ---------------------------------------------
def fetch_raw(symbol):
    """yfinance에서 info + 재무제표 원자료를 가져온다. 실패 시 예외."""
    import yfinance as yf
    tk = yf.Ticker(symbol)
    info_full = tk.info or {}
    if not info_full or (
        info_full.get("regularMarketPrice") is None
        and info_full.get("forwardPE") is None
        and info_full.get("marketCap") is None
    ):
        raise RuntimeError("empty info")
    info = {k: info_full.get(k) for k in INFO_KEYS}

    def grab(attr, rows):
        try:
            df = getattr(tk, attr)
            return {r: _clean_row(df, r) for r in rows}
        except Exception:
            return {}

    return {
        "info": info,
        "income": grab("income_stmt", INC_ROWS),
        "cashflow": grab("cashflow", CF_ROWS),
        "qcf": grab("quarterly_cashflow", QCF_ROWS),
        "qinc": grab("quarterly_income_stmt", QINC_ROWS),
    }


# ---- 기록 구성 + 판정 -----------------------------------------------------
def build_record(u, raw):
    """원자료 → 스크리닝 지표가 채워진 레코드(반올림 전)."""
    info = raw.get("info") or {}
    inc = raw.get("income") or {}
    cf = raw.get("cashflow") or {}
    qcf = raw.get("qcf") or {}
    qinc = raw.get("qinc") or {}
    notes = []

    price = _num(info.get("regularMarketPrice"))
    mcap = _num(info.get("marketCap"))
    fwd_pe = _num(info.get("forwardPE"))
    trl_pe = _num(info.get("trailingPE"))
    fwd_eps = _num(info.get("forwardEps"))
    trl_eps = _num(info.get("trailingEps"))

    # TTM EPS 보완: info.trailingEps 결측 시 분기 희석 EPS 4분기 합
    if trl_eps is None:
        q_eps = _ttm_from_quarters(qinc.get("Diluted EPS"))
        if q_eps is not None:
            trl_eps = q_eps
            notes.append("TTM EPS=분기 희석 EPS 4분기 합")
    # forwardEps / P/E 상호 보완
    if fwd_eps is None and fwd_pe and fwd_pe > 0 and price:
        fwd_eps = price / fwd_pe
    if fwd_pe is None and fwd_eps and fwd_eps > 0 and price:
        fwd_pe = price / fwd_eps
    if trl_pe is None and trl_eps and trl_eps > 0 and price:
        trl_pe = price / trl_eps

    implied = None
    if fwd_eps and trl_eps and fwd_eps > 0 and trl_eps > 0:
        implied = fwd_eps / trl_eps - 1.0

    # 3년 성장률 (연간 손익)
    eps_hist = _series(inc, "Diluted EPS") or _series(inc, "Basic EPS")
    rev_hist = _series(inc, "Total Revenue")
    eps_cagr = _cagr_from_hist(eps_hist)
    rev_cagr = _cagr_from_hist(rev_hist)

    # TTM FCF: 분기 현금흐름 최근 4분기 합 (info.freeCashflow는 부정확해 쓰지 않음)
    fcf = _ttm_from_quarters(qcf.get("Free Cash Flow"))
    if fcf is None:
        fcf = _num(info.get("freeCashflow"))
        if fcf is not None:
            notes.append("TTM FCF=info.freeCashflow 대체")
    if fcf is None:
        hist = _series(cf, "Free Cash Flow")
        if hist:
            fcf = hist[-1][1]
            notes.append("TTM FCF=최근 회계연도 FCF 대체")

    # TTM 매출: info.totalRevenue 우선, 결측이면 분기 4합
    rev = _num(info.get("totalRevenue"))
    if rev is None or rev <= 0:
        q_rev = _ttm_from_quarters(qinc.get("Total Revenue")) or _ttm_from_quarters(qcf.get("Total Revenue"))
        if q_rev is not None:
            rev = q_rev
            notes.append("TTM 매출=분기 4분기 합")

    roe = _num(info.get("returnOnEquity"))
    de = _num(info.get("debtToEquity"))          # Yahoo는 퍼센트 단위(53.8 = 0.538x)
    td, tc, ebitda = _num(info.get("totalDebt")), _num(info.get("totalCash")), _num(info.get("ebitda"))
    nd_ebitda = None
    if ebitda is not None and ebitda > 0 and td is not None and tc is not None:
        nd_ebitda = (td - tc) / ebitda

    fcf_margin = (fcf / rev) if (fcf is not None and rev is not None and rev > 0) else None
    ch52 = _num(info.get("52WeekChange"))

    cyc, tag = cyc_class(u["symbol"], u["gics_sub_industry"])
    return {
        "symbol": u["symbol"],
        "name": u["name"],
        "gics_sector": u["gics_sector"],
        "gics_sub_industry": u["gics_sub_industry"],
        "price_usd": price,
        "market_cap_bn": (mcap / 1e9) if mcap is not None else None,
        "forward_pe": fwd_pe,
        "forward_pe_src2": None,
        "trailing_pe": trl_pe,
        "forward_eps": fwd_eps,
        "trailing_eps": trl_eps,
        "implied_eps_growth": implied,
        "eps_cagr_3y": eps_cagr,
        "rev_cagr_3y": rev_cagr,
        "roe": roe,
        "debt_to_equity_pct": de,
        "net_debt_to_ebitda": nd_ebitda,
        "fcf_ttm_bn": (fcf / 1e9) if fcf is not None else None,
        "fcf_margin": fcf_margin,
        "operating_margin": _num(info.get("operatingMargins")),
        "dividend_yield_pct": _num(info.get("dividendYield")),
        "change_52w_pct": (ch52 * 100.0) if ch52 is not None else None,
        "cyclical_class": cyc,
        "cyclical_tag": tag or None,
        "tier": None,
        "is_core_candidate": False,
        "flags": "",
        "buffett_score": None,
        "note": "",
        "data_note": " / ".join(notes),
    }


def evaluate(r):
    """레코드에 tier·flags·is_core_candidate·buffett_score 를 채운다(제자리 수정 후 반환)."""
    sym = r["symbol"]
    sub = r.get("gics_sub_industry") or ""
    sector = r.get("gics_sector") or ""
    reit = "REIT" in sub
    fcf_exempt = sub in FCF_EXEMPT or reit
    leverage_exempt = (sector == "Financials") or reit

    pe = _num(r.get("forward_pe"))
    val_strict = pe is not None and 0 < pe <= 15.0
    val_expanded = pe is not None and 15.0 < pe <= 20.0
    eligible = (val_strict or val_expanded) and not reit

    te = _num(r.get("trailing_eps"))
    eps_pos = te is not None and te > 0
    fcf = _num(r.get("fcf_ttm_bn"))
    fcf_ok = fcf_exempt or (fcf is not None and fcf > 0)
    roe = _num(r.get("roe"))
    roe_missing = roe is None
    roe_ok = roe is not None and roe > 0
    durability_pass = eps_pos and fcf_ok and (roe_ok or roe_missing)

    implied = _num(r.get("implied_eps_growth"))
    eps_cagr = _num(r.get("eps_cagr_3y"))
    rev_cagr = _num(r.get("rev_cagr_3y"))
    growth_pass = (implied is not None and implied >= 0.07) or (eps_cagr is not None and eps_cagr >= 0.07)

    # 레버리지 플래그: 비금융 D/E > 2.0x (D/E 결측이면 순부채/EBITDA > 2.5x)
    de = _num(r.get("debt_to_equity_pct"))
    nd = _num(r.get("net_debt_to_ebitda"))
    leverage_flag = False
    if not leverage_exempt:
        if de is not None:
            leverage_flag = de > 200.0
        elif nd is not None and nd > 2.5:
            leverage_flag = True

    # 이익기저 왜곡: trailing P/E ≥ 2.5 × forward P/E 또는 내재 성장 > 300%
    trl_pe = _num(r.get("trailing_pe"))
    pe_ratio = (trl_pe / pe) if (pe and pe > 0 and trl_pe is not None) else None
    distortion = (pe_ratio is not None and pe_ratio >= 2.5) or (implied is not None and implied > 3.0)

    cyc = r.get("cyclical_class") or "LOW"

    if reit:
        tier = "REIT_EXCLUDED"
    elif not eligible:
        tier = "OUT_OF_RANGE"
    elif not durability_pass:
        tier = "FAIL_DURABILITY"
    elif not growth_pass:
        tier = "FAIL_GROWTH"
    elif val_strict:
        tier = "PASS_STRICT"
    else:
        tier = "PASS_EXPANDED"

    flags = ""
    if cyc == "HIGH":
        flags += "사이클|"
    if leverage_flag:
        flags += "고레버리지|"
    if distortion:
        flags += "이익기저왜곡|"
    if roe_missing and not leverage_exempt:
        flags += "ROE미상(음의자본)|"
    if fcf_exempt:
        flags += "FCF면제(금융)|"

    is_core = tier in ("PASS_STRICT", "PASS_EXPANDED") and cyc != "HIGH" and not leverage_flag and not distortion

    # 점수 0~100
    s = 0.0
    if pe is not None:
        if pe <= 8:
            s += 25
        elif pe <= 10:
            s += 20
        elif pe <= 12:
            s += 16
        elif pe <= 15:
            s += 12
        elif pe <= 20:
            s += 6
    if roe is None:
        s += 4
    elif roe >= 0.20:
        s += 12
    elif roe >= 0.15:
        s += 9
    elif roe >= 0.10:
        s += 6
    elif roe > 0:
        s += 3
    fm = _num(r.get("fcf_margin"))
    if fcf_exempt:
        s += 5
    elif fm is not None:
        if fm >= 0.20:
            s += 10
        elif fm >= 0.12:
            s += 7
        elif fm >= 0.06:
            s += 4
        elif fm > 0:
            s += 2
    om = _num(r.get("operating_margin"))
    if om is not None:
        if om >= 0.20:
            s += 8
        elif om >= 0.12:
            s += 5
        elif om >= 0.06:
            s += 2
    if leverage_exempt:
        s += 8
    elif de is not None:
        x = de / 100.0
        if x <= 0.5:
            s += 15
        elif x <= 1.0:
            s += 11
        elif x <= 1.5:
            s += 7
        elif x <= 2.0:
            s += 3
    else:
        if nd is None:
            s += 5
        elif nd <= 0.5:
            s += 15
        elif nd <= 1.0:
            s += 11
        elif nd <= 1.5:
            s += 7
        elif nd <= 2.0:
            s += 3
    if implied is not None and not distortion:
        if implied >= 0.20:
            s += 12
        elif implied >= 0.12:
            s += 9
        elif implied >= 0.07:
            s += 6
        elif implied >= 0.0:
            s += 2
    if eps_cagr is not None and not distortion:
        if eps_cagr >= 0.20:
            s += 10
        elif eps_cagr >= 0.12:
            s += 7
        elif eps_cagr >= 0.07:
            s += 4
        elif eps_cagr >= 0.0:
            s += 1
    elif eps_cagr is None:
        s += 2
    if rev_cagr is not None:
        if rev_cagr >= 0.10:
            s += 8
        elif rev_cagr >= 0.06:
            s += 5
        elif rev_cagr >= 0.02:
            s += 2
    else:
        s += 2
    if cyc == "HIGH":
        s -= 20
    elif cyc == "MID":
        s -= 8
    if (not leverage_exempt) and nd is not None and nd > 3.5:
        s -= 10
    if distortion:
        s -= 12
    s = max(0.0, min(100.0, s))

    r["tier"] = tier
    r["flags"] = flags
    r["is_core_candidate"] = bool(is_core)
    r["buffett_score"] = s
    return r


def auto_note(r):
    """수기 메모가 없을 때 지표·플래그에서 만드는 한 줄 메모."""
    parts = []
    if r.get("cyclical_class") == "HIGH":
        parts.append("경기민감 HIGH" + (f" — {r['cyclical_tag']}" if r.get("cyclical_tag") else ""))
    elif r.get("cyclical_class") == "MID" and r.get("cyclical_tag"):
        parts.append(f"경기민감 MID — {r['cyclical_tag']}")
    f = r.get("flags") or ""
    if "고레버리지" in f:
        de = r.get("debt_to_equity_pct")
        parts.append(f"고레버리지(부채비율 {de/100:.1f}x)" if de is not None else "고레버리지")
    if "이익기저왜곡" in f:
        parts.append("이익기저왜곡 — 후행 P/E가 선행의 2.5배↑")
    if "ROE미상" in f:
        parts.append("자기자본 음수로 ROE 미상")
    if "FCF면제" in f:
        parts.append("금융 — FCF 검사 면제")
    return " · ".join(parts)


def round_record(r):
    """출력용으로 반올림한 새 레코드(JSON 필드 순서 고정)."""
    out = {}
    for k in REC_KEYS:
        v = r.get(k)
        if k in ("symbol", "name", "gics_sector", "gics_sub_industry", "cyclical_class", "tier", "flags", "note", "data_note"):
            out[k] = v if v is not None else ""
        elif k == "cyclical_tag":
            out[k] = v or None
        elif k == "is_core_candidate":
            out[k] = bool(v)
        elif k == "price_usd":
            out[k] = _round(v, 2)
        elif k == "market_cap_bn":
            out[k] = _round(v, 1)
        elif k in ("forward_pe", "forward_pe_src2", "trailing_pe", "forward_eps", "trailing_eps", "net_debt_to_ebitda", "fcf_ttm_bn", "dividend_yield_pct"):
            out[k] = _round(v, 2)
        elif k == "debt_to_equity_pct":
            out[k] = _round(v, 1)
        elif k in ("implied_eps_growth", "eps_cagr_3y", "rev_cagr_3y", "roe", "fcf_margin", "operating_margin"):
            out[k] = _round(v, 3)
        elif k in ("change_52w_pct", "buffett_score"):
            out[k] = _round(v, 1)
        else:
            out[k] = v
    return out


# ---- 파생 목록 -------------------------------------------------------------
def flag_reason(r):
    parts = []
    if r.get("cyclical_class") == "HIGH":
        parts.append("경기민감 HIGH" + (f" — {r['cyclical_tag']}" if r.get("cyclical_tag") else ""))
    elif r.get("cyclical_class") == "MID":
        parts.append("경기민감 MID" + (f" — {r['cyclical_tag']}" if r.get("cyclical_tag") else ""))
    f = r.get("flags") or ""
    if "고레버리지" in f:
        parts.append("고레버리지")
    if "이익기저왜곡" in f:
        parts.append("이익기저왜곡")
    return " · ".join(parts)


def fail_reason(r):
    if r.get("tier") == "FAIL_GROWTH":
        parts = []
        g = _num(r.get("implied_eps_growth"))
        c = _num(r.get("eps_cagr_3y"))
        if g is not None:
            parts.append(f"내재 {g*100:+.0f}%")
        if c is not None:
            parts.append(f"3Y EPS {c*100:+.0f}%")
        return "성장 프록시 미달 (" + " / ".join(parts or ["7% 미만"]) + ")"
    parts = []
    te = _num(r.get("trailing_eps"))
    if te is not None and te <= 0:
        parts.append(f"TTM EPS {te:.2f} (적자)")
    fcf = _num(r.get("fcf_ttm_bn"))
    if fcf is not None and fcf <= 0 and "FCF면제" not in (r.get("flags") or ""):
        parts.append(f"TTM FCF {fcf:.1f}B (음수)")
    roe = _num(r.get("roe"))
    if roe is not None and roe <= 0:
        parts.append(f"ROE {roe*100:.0f}%")
    return "내구성 탈락: " + ", ".join(parts or ["내구성 조건 미달"])


def build_sections(recs):
    """전체 레코드(출력형) → JSON의 부가 목록들."""
    by_sym = {r["symbol"]: r for r in recs}
    strict_core = sorted(
        [r for r in recs if r.get("tier") == "PASS_STRICT" and r.get("is_core_candidate")],
        key=lambda r: (-(r.get("buffett_score") or 0), r.get("forward_pe") or 1e9))
    expanded_core = sorted(
        [r for r in recs if r.get("tier") == "PASS_EXPANDED" and r.get("is_core_candidate")],
        key=lambda r: (-(r.get("buffett_score") or 0), r.get("forward_pe") or 1e9))

    strict_high = sorted(
        [r for r in recs if r.get("tier") == "PASS_STRICT" and r.get("cyclical_class") == "HIGH"],
        key=lambda r: (-(r.get("buffett_score") or 0), r.get("forward_pe") or 1e9))
    exp_high = sorted(
        [r for r in recs if r.get("tier") == "PASS_EXPANDED" and r.get("cyclical_class") == "HIGH"],
        key=lambda r: (-(r.get("buffett_score") or 0), r.get("forward_pe") or 1e9))

    def cyc_name(r):
        return {
            "symbol": r["symbol"], "name": r["name"], "sector": r["gics_sector"],
            "tag": r.get("cyclical_tag"), "forward_pe": r.get("forward_pe"),
            "trailing_pe": r.get("trailing_pe"), "score": r.get("buffett_score"),
            "note": r.get("note") or "",
        }

    tag_counts = {}
    for r in strict_high:
        t = r.get("cyclical_tag") or "기타"
        tag_counts[t] = tag_counts.get(t, 0) + 1
    tag_counts = dict(sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0])))

    # 시총 상위 25 → 통과 못 한 대형주
    top25 = sorted(recs, key=lambda r: -(r.get("market_cap_bn") or 0))[:25]
    notable = []
    for r in top25:
        if r.get("tier") in ("PASS_STRICT", "PASS_EXPANDED"):
            continue
        pe = _num(r.get("forward_pe"))
        if r.get("tier") == "REIT_EXCLUDED":
            reason = "REIT — P/E 무의미(P/FFO 필요)"
        elif r.get("tier") == "OUT_OF_RANGE":
            if pe is None:
                reason = "선행 P/E 없음(적자·결측)"
            elif pe <= 0:
                reason = f"선행 P/E {pe:.1f} — 적자"
            else:
                reason = f"선행 P/E {pe:.1f}x — 20x 초과"
        elif r.get("tier") == "FAIL_DURABILITY":
            reason = fail_reason(r)
        else:
            reason = fail_reason(r)
        notable.append({
            "symbol": r["symbol"], "name": r["name"],
            "market_cap_bn": r.get("market_cap_bn"), "forward_pe": pe,
            "tier": r.get("tier"), "reason": reason,
        })

    # 통과했지만 core에서 빠진 대형주 (사이클·고레버리지·이익기저 왜곡)
    flagged = sorted(
        [r for r in recs if r.get("tier") in ("PASS_STRICT", "PASS_EXPANDED") and not r.get("is_core_candidate")],
        key=lambda r: -(r.get("market_cap_bn") or 0))[:15]
    flagged_big = [{
        "symbol": r["symbol"], "name": r["name"], "gics_sector": r["gics_sector"],
        "market_cap_bn": r.get("market_cap_bn"), "forward_pe": r.get("forward_pe"),
        "trailing_pe": r.get("trailing_pe"), "tier": r.get("tier"),
        "cyclical_class": r.get("cyclical_class"), "cyclical_tag": r.get("cyclical_tag"),
        "flags": r.get("flags") or "", "buffett_score": r.get("buffett_score"),
        "reason": flag_reason(r), "note": r.get("note") or "",
    } for r in flagged]

    # 내구성·성장 탈락 대형주: 시총 상위 12 + 메모가 있는 종목
    fails = sorted(
        [r for r in recs if r.get("tier") in ("FAIL_DURABILITY", "FAIL_GROWTH")],
        key=lambda r: -(r.get("market_cap_bn") or 0))
    pick = fails[:12]
    seen = {r["symbol"] for r in pick}
    for r in fails[12:]:
        if (r.get("note") or "") and r["symbol"] not in seen:
            pick.append(r)
            seen.add(r["symbol"])
    failed_big = [{
        "symbol": r["symbol"], "name": r["name"], "gics_sector": r["gics_sector"],
        "market_cap_bn": r.get("market_cap_bn"), "forward_pe": r.get("forward_pe"),
        "trailing_pe": r.get("trailing_pe"), "tier": r.get("tier"),
        "flags": r.get("flags") or "", "reason": fail_reason(r), "note": r.get("note") or "",
    } for r in pick]

    return {
        "strict_core_ranked": strict_core,
        "expanded_core_ranked": expanded_core,
        "cyclical_traps": {
            "strict_high_count": len(strict_high),
            "expanded_high_count": len(exp_high),
            "strict_by_tag": tag_counts,
            "strict_names": [cyc_name(r) for r in strict_high],
            "expanded_names": [cyc_name(r) for r in exp_high],
        },
        "notable_exclusions_biggest_25": notable,
        "flagged_big_passes": flagged_big,
        "failed_big_names": failed_big,
    }


def sector_summary(recs):
    sectors = sorted({r.get("gics_sector") or "" for r in recs if r.get("gics_sector")})
    out = []
    for sec in sectors:
        g = [r for r in recs if r.get("gics_sector") == sec]
        out.append({
            "sector": sec,
            "total": len(g),
            "strict_pass": sum(1 for r in g if r.get("tier") == "PASS_STRICT"),
            "strict_core": sum(1 for r in g if r.get("tier") == "PASS_STRICT" and r.get("is_core_candidate")),
            "expanded_pass": sum(1 for r in g if r.get("tier") == "PASS_EXPANDED"),
            "expanded_core": sum(1 for r in g if r.get("tier") == "PASS_EXPANDED" and r.get("is_core_candidate")),
            "reit_excluded": sum(1 for r in g if r.get("tier") == "REIT_EXCLUDED"),
            "out_of_range": sum(1 for r in g if r.get("tier") == "OUT_OF_RANGE"),
            "fail_durability": sum(1 for r in g if r.get("tier") == "FAIL_DURABILITY"),
            "fail_growth": sum(1 for r in g if r.get("tier") == "FAIL_GROWTH"),
        })
    out.sort(key=lambda x: (-x["strict_pass"], x["sector"]))
    return out


def funnel_of(recs):
    return {
        "total": len(recs),
        "reit_excluded": sum(1 for r in recs if r.get("tier") == "REIT_EXCLUDED"),
        "out_of_range_pe_gt_20_or_negative": sum(1 for r in recs if r.get("tier") == "OUT_OF_RANGE"),
        "fail_durability": sum(1 for r in recs if r.get("tier") == "FAIL_DURABILITY"),
        "fail_growth": sum(1 for r in recs if r.get("tier") == "FAIL_GROWTH"),
        "pass_strict_le_15x": sum(1 for r in recs if r.get("tier") == "PASS_STRICT"),
        "pass_expanded_15_to_20x": sum(1 for r in recs if r.get("tier") == "PASS_EXPANDED"),
        "strict_core_non_cyclical_co": sum(1 for r in recs if r.get("tier") == "PASS_STRICT" and r.get("is_core_candidate")),
        "expanded_core_non_cyclical_co": sum(1 for r in recs if r.get("tier") == "PASS_EXPANDED" and r.get("is_core_candidate")),
    }


def calc_diff(prev, strict_core, expanded_core):
    """직전 JSON의 core 목록과 비교 → 신규/이탈 티커."""
    diff = {"prev_date": None, "added_strict": [], "removed_strict": [],
            "added_expanded": [], "removed_expanded": []}
    if not isinstance(prev, dict) or not prev.get("strict_core_ranked") and not prev.get("expanded_core_ranked"):
        return diff
    diff["prev_date"] = (prev.get("meta") or {}).get("price_asof_date") or (prev.get("meta") or {}).get("asof_date_kst")
    prev_s = {r.get("symbol") for r in prev.get("strict_core_ranked") or []}
    prev_e = {r.get("symbol") for r in prev.get("expanded_core_ranked") or []}
    new_s = {r["symbol"] for r in strict_core}
    new_e = {r["symbol"] for r in expanded_core}
    diff["added_strict"] = sorted(new_s - prev_s)
    diff["removed_strict"] = sorted(prev_s - new_s)
    diff["added_expanded"] = sorted(new_e - prev_e)
    diff["removed_expanded"] = sorted(prev_e - new_e)
    return diff


# ---- 시장 맥락 (S&P 500·VIX·10년물) --------------------------------------
def fetch_market_context(recs):
    import yfinance as yf
    ctx = {}
    asof = None
    try:
        h = yf.Ticker("^GSPC").history(period="1y", auto_adjust=False)
        if h is not None and len(h) >= 2:
            asof = str(h.index[-1])[:10]
            close = float(h["Close"].iloc[-1])
            base = float(h["Close"].iloc[0])
            ctx["sp500_close"] = round(close, 2)
            if base:
                ctx["sp500_1y_change_pct"] = round((close / base - 1) * 100, 1)
    except Exception as e:
        print("warn: ^GSPC", repr(e)[:120], file=sys.stderr)
    for key, sym in (("vix", "^VIX"), ("us10y_pct", "^TNX")):
        try:
            h = yf.Ticker(sym).history(period="5d")
            if h is not None and len(h):
                v = float(h["Close"].iloc[-1])
                if key == "us10y_pct" and v > 20:
                    v = v / 10.0
                ctx[key] = round(v, 2)
        except Exception as e:
            print(f"warn: {sym}", repr(e)[:120], file=sys.stderr)
    fpes = [r["forward_pe"] for r in recs if _num(r.get("forward_pe")) is not None]
    if fpes:
        fpes.sort()
        n = len(fpes)
        med = fpes[n // 2] if n % 2 else (fpes[n // 2 - 1] + fpes[n // 2]) / 2
        ctx["median_forward_pe"] = round(med, 2)
    return ctx, asof


# ---- 직전 JSON 읽기 --------------------------------------------------------
def load_prev(path=OUT):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def prev_maps(prev):
    """직전 JSON → core 전체 레코드, 메모, 2차 소스 값."""
    core, notes, src2 = {}, {}, {}
    if not isinstance(prev, dict):
        return core, notes, src2
    for key in ("strict_core_ranked", "expanded_core_ranked"):
        for r in prev.get(key) or []:
            sym = r.get("symbol")
            if not sym:
                continue
            core[sym] = r
            if r.get("note"):
                notes[sym] = r["note"]
            if r.get("forward_pe_src2") is not None:
                src2[sym] = r["forward_pe_src2"]
    cy = prev.get("cyclical_traps") or {}
    for key in ("strict_names", "expanded_names"):
        for n in cy.get(key) or []:
            if n.get("symbol") and n.get("note"):
                notes.setdefault(n["symbol"], n["note"])
    for r in prev.get("notable_exclusions_biggest_25") or []:
        if r.get("symbol") and r.get("note"):
            notes.setdefault(r["symbol"], r["note"])
    for key in ("flagged_big_passes", "failed_big_names"):
        for r in prev.get(key) or []:
            if r.get("symbol") and r.get("note"):
                notes.setdefault(r["symbol"], r["note"])
    return core, notes, src2


# ---- 메인 ------------------------------------------------------------------
def run_full():
    prev = load_prev(OUT)
    prev_core, prev_notes, prev_src2 = prev_maps(prev)

    now_utc = datetime.now(timezone.utc)
    now_kst = now_utc.astimezone(KST)
    fetched_utc = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"start {fetched_utc} (KST {now_kst:%Y-%m-%d %H:%M})")

    universe = fetch_universe()
    print(f"universe {len(universe)} tickers")

    recs = []
    failed = []
    carried = 0
    for i, u in enumerate(universe):
        sym = u["symbol"]
        raw = None
        err = None
        for attempt in range(3):                 # 3회 시도
            try:
                raw = fetch_raw(sym)
                break
            except Exception as e:
                err = e
                if attempt < 2:
                    time.sleep(2 + 2 * attempt)
        if raw is None:
            failed.append(sym)
            pr = prev_core.get(sym)
            if pr:
                rec = dict(pr)
                dn = rec.get("data_note") or ""
                rec["data_note"] = (dn + " / " if dn else "") + f"수집 실패 — 이전 회차 값 유지"
                recs.append(rec)
                carried += 1
            print(f"fail {sym}: {repr(err)[:100]}", file=sys.stderr)
            continue
        try:
            rec = round_record(evaluate(build_record(u, raw)))
        except Exception as e:
            failed.append(sym)
            print(f"score error {sym}: {repr(e)[:120]}", file=sys.stderr)
            continue
        if rec.get("forward_pe_src2") is None and sym in prev_src2:
            rec["forward_pe_src2"] = prev_src2[sym]
        if not rec.get("note"):
            rec["note"] = prev_notes.get(sym) or auto_note(rec)
        recs.append(rec)
        time.sleep(0.12 + random.random() * 0.1)
        if (i + 1) % 25 == 0:
            print(f"progress {i + 1}/{len(universe)} ok={len(recs)} fail={len(failed)} carried={carried}", flush=True)

    recs.sort(key=lambda r: r["symbol"])
    secs = build_sections(recs)
    sector_counts = sector_summary(recs)
    funnel = funnel_of(recs)
    ctx, price_date = fetch_market_context(recs)
    if not price_date:
        d = now_utc - timedelta(days=1)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
        price_date = d.strftime("%Y-%m-%d")

    prev_meta = (prev or {}).get("meta") or {}
    verification = prev_meta.get("verification") or {}
    if not verification:
        n2 = sum(1 for r in recs if r.get("forward_pe_src2") is not None)
        verification = {"n_cross_checked": n2, "note": "stockanalysis.com(SP Global) 수동 교차검증 — 주간 자동 갱신 아님"}
    src2_asof = prev_meta.get("src2_asof_date")

    meta = {
        "title": "버핏·콤스 3조건 S&P 500 스크린",
        "asof_date_kst": now_kst.strftime("%Y-%m-%d"),
        "price_asof_date": price_date,
        "price_asof": f"{price_date} US close (data fetched {fetched_utc})",
        "generated_utc": fetched_utc,
        "primary_source": "Yahoo Finance via yfinance (info, annual income statement/cashflow, quarterly cashflow/income)",
        "secondary_source": (prev_meta.get("secondary_source") or
                             "stockanalysis.com (S&P Global Market Intelligence) statistics pages — 64 tickers cross-checked 2026-12-30"),
        "universe_source": "Wikipedia List of S&P 500 companies (503 tickers incl. multi-class shares; 500 companies)",
        "universe_total": len(recs) + max(0, len(failed) - carried),
        "retrieved": len(recs) - carried,
        "failed": len(failed),
        "carried_over": carried,
        "reit_excluded": funnel["reit_excluded"],
        "verification": verification,
        "market_context": ctx,
        "funnel": funnel,
        "methodology": (prev_meta.get("methodology") or {
            "valuation": "0 < forward P/E <= 15.0 (Strict) ; 15 < forward P/E <= 20.0 (Expanded). negative/NA excluded. REITs excluded.",
            "durability": "TTM EPS > 0 AND TTM FCF > 0 (banks/insurers/brokers/asset managers exempt) AND ROE > 0 (missing ROE flagged, not auto-failed).",
            "growth_proxy": "implied next-period EPS growth >= 7% OR 3-fiscal-year diluted EPS CAGR >= 7%.",
            "flags": "cyclical HIGH/MID sectors; leverage D/E > 2.0x (or net debt/EBITDA > 2.5x); distortion trailing P/E >= 2.5x forward P/E or implied growth > 300%.",
            "score": "valuation 25 + profitability/cash 30 + balance sheet 15 + growth 30 minus cyclical (HIGH -20, MID -8), distortion -12, net debt/EBITDA>3.5 -10.",
            "fcf_ttm": "TTM FCF = sum of last 4 quarterly Free Cash Flow (info.freeCashflow is unreliable and not used).",
        }),
        "src2_asof_date": src2_asof,
        "notes": prev_meta.get("notes") or [
            "후보 발굴용 참고 화면입니다. 매수·매도·적립 규칙(이번 달 매수·오늘 탭)에 넣지 않습니다.",
            "선행 P/E는 Yahoo(차기 회계연도 컨센서스) 기준이며 2차 소스(stockanalysis.com·S&P Global, NTM)와 중앙값 5% 차이 — 경계 종목은 2차 값 병기.",
            "TTM FCF는 야후 분기 현금흐름 최근 4분기 합. 일부 기업은 최신 분기가 1분기 지연될 수 있음.",
            "AI 캐펙스로 TTM FCF가 급감한 대형주와 사이클 정점 이익(메모리·반도체·은행·보험·에너지) 착시를 플래그로 표시.",
        ],
    }

    diff = calc_diff(prev, secs["strict_core_ranked"], secs["expanded_core_ranked"])

    payload = {
        "meta": meta,
        "sector_counts": sector_counts,
        "strict_core_ranked": secs["strict_core_ranked"],
        "expanded_core_ranked": secs["expanded_core_ranked"],
        "cyclical_traps": secs["cyclical_traps"],
        "notable_exclusions_biggest_25": secs["notable_exclusions_biggest_25"],
        "flagged_big_passes": secs["flagged_big_passes"],
        "failed_big_names": secs["failed_big_names"],
        "diff": diff,
    }

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print(f"wrote {OUT} ({os.path.getsize(OUT)} bytes)")
    print(f"strict_core={len(payload['strict_core_ranked'])} expanded_core={len(payload['expanded_core_ranked'])} "
          f"failed={len(failed)} carried={carried}")
    print(f"diff: {diff}")


# ---- 자체 점검 (네트워크 없음) ---------------------------------------------
def self_test():
    """합성 종목으로 규칙·점수·diff·스키마를 검증한다."""
    import copy

    def mk(sym, sub, sector, pe, te, fcf_bn, roe, de, imp, eps_c, rev_c, fcf_m, om, cyc_tag=None):
        r = {
            "symbol": sym, "name": sym, "gics_sector": sector, "gics_sub_industry": sub,
            "price_usd": 100.0, "market_cap_bn": 50.0, "forward_pe": pe, "forward_pe_src2": None,
            "trailing_pe": pe * 1.2 if pe else None, "forward_eps": 5.0, "trailing_eps": te,
            "implied_eps_growth": imp, "eps_cagr_3y": eps_c, "rev_cagr_3y": rev_c,
            "roe": roe, "debt_to_equity_pct": de, "net_debt_to_ebitda": 0.5,
            "fcf_ttm_bn": fcf_bn, "fcf_margin": fcf_m, "operating_margin": om,
            "dividend_yield_pct": 1.0, "change_52w_pct": 0.0,
            "cyclical_class": "LOW", "cyclical_tag": None, "tier": None,
            "is_core_candidate": False, "flags": "", "buffett_score": None,
            "note": "", "data_note": "",
        }
        cyc, tag = cyc_class(sym, sub)
        r["cyclical_class"], r["cyclical_tag"] = cyc, tag or cyc_tag
        return evaluate(r)

    clean = mk("ADBE", "Application Software", "Information Technology", 8.0, 18.0, 10.0, 0.60, 50.0, 0.5, 0.20, 0.10, 0.40, 0.35)
    assert clean["tier"] == "PASS_STRICT" and clean["is_core_candidate"], clean
    assert clean["buffett_score"] > 85, clean["buffett_score"]

    cyc = mk("MU", "Semiconductors", "Information Technology", 5.0, 8.0, 12.0, 0.30, 20.0, 0.5, 0.20, 0.10, 0.35, 0.40)
    assert cyc["tier"] == "PASS_STRICT" and not cyc["is_core_candidate"] and "사이클" in cyc["flags"], cyc

    lev = mk("ORCL", "Application Software", "Information Technology", 12.0, 16.0, -5.0, 0.25, 230.0, 0.3, 0.10, 0.08, 0.10, 0.25)
    assert lev["tier"] == "FAIL_DURABILITY" and "고레버리지" in lev["flags"], lev

    bank = mk("JPM", "Diversified Banks", "Financials", 12.0, 16.0, -99.0, 0.18, 900.0, 0.2, 0.10, 0.05, 0.0, 0.40)
    assert bank["tier"] == "PASS_STRICT" and not bank["is_core_candidate"] and "FCF면제" in bank["flags"], bank

    reit = mk("PLD", "Industrial REITs", "Real Estate", 18.0, 4.0, 2.0, 0.08, 60.0, 0.1, 0.05, 0.08, 0.3, 0.3)
    assert reit["tier"] == "REIT_EXCLUDED" and not reit["is_core_candidate"], reit

    dist = mk("ABC", "Application Software", "Information Technology", 9.0, 30.0, 5.0, 0.20, 20.0, 0.3, 0.10, 0.08, 0.20, 0.20)
    dist["trailing_pe"] = 30.0   # trailing 30 / fwd 9 = 3.3x ≥ 2.5x
    evaluate(dist)
    assert "이익기저왜곡" in dist["flags"] and not dist["is_core_candidate"], dist

    # 교체: expanded에 넣을 종목
    exp = mk("RMD", "Health Care Equipment", "Health Care", 18.0, 12.0, 1.6, 0.26, 10.0, 0.20, 0.20, 0.10, 0.28, 0.34)
    assert exp["tier"] == "PASS_EXPANDED" and exp["is_core_candidate"], exp

    # 필드·직렬화 점검
    out = round_record(clean)
    assert set(out.keys()) == set(REC_KEYS), set(out.keys()) ^ set(REC_KEYS)
    assert json.dumps(out, allow_nan=False)

    # build_sections + calc_diff
    recs = [round_record(x) for x in (clean, cyc, lev, bank, reit, dist, exp)]
    secs = build_sections(recs)
    assert [r["symbol"] for r in secs["strict_core_ranked"]] == ["ADBE"], secs["strict_core_ranked"]
    assert [r["symbol"] for r in secs["expanded_core_ranked"]] == ["RMD"]
    assert secs["cyclical_traps"]["strict_high_count"] == 2   # MU(반도체) + JPM(은행)
    prev = {"meta": {"price_asof_date": "2026-12-22"}, "strict_core_ranked": [{"symbol": "ADBE"}, {"symbol": "OLD"}],
            "expanded_core_ranked": [{"symbol": "XYZ"}]}
    d = calc_diff(prev, secs["strict_core_ranked"], secs["expanded_core_ranked"])
    assert d == {"prev_date": "2026-12-22", "added_strict": [], "removed_strict": ["OLD"],
                 "added_expanded": ["RMD"], "removed_expanded": ["XYZ"]}, d
    d0 = calc_diff(None, secs["strict_core_ranked"], secs["expanded_core_ranked"])
    assert d0["prev_date"] is None and d0["added_strict"] == [] and d0["removed_strict"] == [], d0

    print("self-test ok")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        self_test()
    else:
        run_full()
