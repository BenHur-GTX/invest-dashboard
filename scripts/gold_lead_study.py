"""금이 증시보다 먼저 바닥을 찍는가 — 나스닥·S&P 약세장별 금 저점 선후행 검증 (12-29 Ben 요청, 참고용)
주장(Threads 글 인용): '금은 증시보다 저점이 먼저 나온 후 먼저 상승한다. 2001·2008년 모두 금이 먼저 저점, 나스닥은 더 늦게 저점.'

방법
- 지수: 나스닥 종합(^IXIC), 보조로 S&P 500(^GSPC). 금: COMEX 금 선물 연속(GC=F, 2000-08-30~)
- 약세장: 종가 기준 20% 하락·20% 반등으로 고점/저점을 번갈아 확정(Pagan-Sossounov식 단순판).
  · 20% 다리(leg): 그대로 전부
  · 큰 약세장(cycle): 다음 고점이 직전 고점을 넘지 못한 다리는 하나로 합침 (2000~02 다섯 다리 → 1개)
- 금 저점: [지수 고점일, 지수 저점일 + 126거래일] 창 안의 금 최저 종가일
  · 시차(거래일) = 지수 저점일 − 금 저점일 (양수면 금이 먼저)
  · '금이 안 빠짐': 금 저점이 창 시작 5% 안에 있거나 금 자체 하락폭이 −5%보다 얕으면 → 선행이 아니라 그냥 계속 올랐던 것
- 기준선(우연 확률): 2000~ 전체에서 같은 길이 창을 무작위로 잡았을 때, 금 최저일이 '창 시작~지수 저점 위치' 안에 들어갈 확률
  (금이 장기 상승 추세면 창 앞부분에 최저가 오는 게 당연 → 이 확률보다 얼마나 높은지가 진짜 근거)
- 이후 수익: 지수 저점일·금 저점일 기준 6개월(126거래일)·12개월(252거래일), 금 저점 뒤 지수 추가 하락폭
→ data/gold_lead_study.json
"""
import json, os, sys, statistics as st
from datetime import datetime
sys.path.insert(0, os.path.dirname(__file__))
from build_data import yahoo  # noqa

OUT = os.path.join(os.path.dirname(__file__), "..", "data", "gold_lead_study.json")
TH = 0.20
POST = 126          # 지수 저점 뒤 금 저점을 찾는 여유(6개월)
H = {"6m": 126, "12m": 252}
G0 = "2000-08-30"   # GC=F 시작일


def turning_points(d, c, th=TH):
    """[(peak_i, trough_i)] 20% 하락·20% 반등 확정. 마지막 진행 중 약세장은 trough=None"""
    out, state, hi, lo = [], "bull", 0, 0
    for i in range(1, len(c)):
        if state == "bull":
            if c[i] > c[hi]:
                hi = i
            elif c[i] <= c[hi] * (1 - th):
                state, lo = "bear", i
        else:
            if c[i] < c[lo]:
                lo = i
            elif c[i] >= c[lo] * (1 + th):
                out.append([hi, lo]); state, hi = "bull", i
    if state == "bear":
        out.append([hi, None, lo])   # 진행 중: 지금까지 최저
    return out


def merge_cycles(legs, c):
    """다음 고점이 이전 고점을 못 넘으면 같은 약세장으로 합침"""
    cyc, prev_peak = [], None
    for lg in legs:
        if lg[1] is None:
            cyc.append(lg); continue
        if cyc and cyc[-1][1] is not None and prev_peak is not None and c[lg[0]] < c[prev_peak]:
            p = cyc[-1][0]
            t = lg[1] if c[lg[1]] < c[cyc[-1][1]] else cyc[-1][1]
            cyc[-1] = [p, t]
        else:
            cyc.append(list(lg))
        prev_peak = lg[0]
    return cyc


def main():
    raw = {}
    for k, s in (("ndx", "^IXIC"), ("spx", "^GSPC"), ("gold", "GC=F")):
        raw[k] = {r[0]: r[4] for r in yahoo(s, "max")}
        print(s, len(raw[k]), min(raw[k]), max(raw[k]))
    gd = sorted(raw["gold"])
    out = {"generated": datetime.utcnow().strftime("%Y-%m-%dT%H:%MZ"), "gold_from": gd[0], "to": None,
           "src": "Yahoo Finance ^IXIC · ^GSPC · GC=F(금 선물 연속, 종가)", "indices": {}}

    for key in ("ndx", "spx"):
        days = sorted(d for d in raw[key])
        c = [raw[key][d] for d in days]
        # 금을 지수 거래일에 맞춤 (없는 날은 직전 값)
        g, last = [], None
        for d in days:
            last = raw["gold"].get(d, last); g.append(last)
        i0 = next(i for i, d in enumerate(days) if d >= G0)
        out["to"] = days[-1]

        def ret(a, i, n):
            j = i + n
            if j >= len(days) or a[i] is None or a[j] is None:
                return None
            return round((a[j] / a[i] - 1) * 100, 1)

        legs = turning_points(days, c)
        cycles = merge_cycles(legs, c)     # 합치기는 금 시작일 전 다리까지 포함해서 (2000-03 고점이 잘리지 않게)
        keep = lambda lg: (lg[1] if lg[1] is not None else lg[2]) >= i0 + 21   # 지수 저점이 금 데이터 시작 1개월 뒤 이후인 구간만
        legs = [lg for lg in legs if keep(lg)]
        cycles = [lg for lg in cycles if keep(lg)]

        # 기준선: 무작위 창에서 금 최저일이 앞 k/L 안에 들 확률
        def base_rate(L, k):
            hit = tot = 0
            for s in range(i0, len(days) - L, 5):
                w = g[s:s + L]
                m = min(range(L), key=lambda x: w[x])
                hit += m <= k; tot += 1
            return round(hit / tot * 100) if tot else None

        def episode(lg):
            p, t = lg[0], lg[1]
            ongoing = t is None
            if ongoing:
                t = lg[2]
            ws = max(p, i0)
            we = min(len(days) - 1, t + POST)
            gi = min(range(ws, we + 1), key=lambda x: g[x])
            gpk = max(range(max(i0, gi - 252), gi + 1), key=lambda x: g[x])      # 금 저점 전 1년 고점
            gdd = round((g[gi] / g[gpk] - 1) * 100, 1)
            lead = t - gi
            trivial = (gi - ws) <= 0.05 * (we - ws) or gdd > -5
            L, k = we - ws + 1, t - ws
            e = {"peak": days[p], "trough": days[t], "ongoing": ongoing, "partial_gold": p < i0,
                 "idx_dd": round((c[t] / c[p] - 1) * 100, 1), "bear_days": t - p,
                 "gold_low": days[gi], "gold_dd": gdd, "gold_peak": days[gpk],
                 "lead_td": lead, "lead_mo": round(lead / 21, 1),
                 "verdict": "금이 안 빠짐" if trivial and lead > 0 else ("금 먼저" if lead > 5 else "금 나중" if lead < -5 else "거의 동시"),
                 "trivial": trivial,
                 "gold_low_to_idx_trough": None if gi > t else round((c[t] / c[gi] - 1) * 100, 1),
                 "gold_gain_by_idx_trough": None if gi > t else round((g[t] / g[gi] - 1) * 100, 1),
                 "base_rate": base_rate(L, k)}
            for h, n in H.items():
                e[f"idx_{h}_from_trough"] = ret(c, t, n)
                e[f"gold_{h}_from_trough"] = ret(g, t, n)
                e[f"idx_{h}_from_gold_low"] = ret(c, gi, n)
                e[f"gold_{h}_from_gold_low"] = ret(g, gi, n)
            return e

        cy = [episode(x) for x in cycles]
        lg = [episode(x) for x in legs]

        def tally(eps):
            done = [e for e in eps if not e["ongoing"]]
            n = len(done)
            first = [e for e in done if e["lead_td"] > 5]
            real = [e for e in first if not e["trivial"]]
            leads = [e["lead_td"] for e in done]
            # 우연 기준: 구간마다 '금 최저가 앞쪽에 올' 확률(base_rate)로 독립 시행 → 관측 이상 나올 확률
            ps = [e["base_rate"] / 100 for e in done]
            dist = [1.0]
            for q in ps:
                dist = [a * (1 - q) + (dist[k - 1] * q if k else 0) for k, a in enumerate(dist + [0])]
            pval = round(sum(dist[len(first):]), 2) if n else None
            return {"n": n, "gold_first": len(first), "expected_first": round(sum(ps), 1), "p_value": pval, "gold_first_real": len(real),
                    "same": sum(-5 <= e["lead_td"] <= 5 for e in done), "gold_after": sum(e["lead_td"] < -5 for e in done),
                    "median_lead_td": round(st.median(leads)) if leads else None,
                    "median_base_rate": round(st.median([e["base_rate"] for e in done])) if done else None,
                    "avg_idx_12m_from_trough": round(st.mean([e["idx_12m_from_trough"] for e in done if e["idx_12m_from_trough"] is not None]), 1) if done else None,
                    "avg_gold_12m_from_trough": round(st.mean([e["gold_12m_from_trough"] for e in done if e["gold_12m_from_trough"] is not None]), 1) if done else None,
                    "median_further_drop_after_gold_low": round(st.median([e["gold_low_to_idx_trough"] for e in first if e["gold_low_to_idx_trough"] is not None]), 1) if first else None}

        # 주간 상관 (금 vs 지수)
        def corr(a, b):
            ma, mb = st.mean(a), st.mean(b)
            return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b)) ** 0.5
        wa, wb, bear_a, bear_b = [], [], [], []
        inbear = set()
        for x in cycles:
            inbear.update(range(x[0], (x[1] if x[1] is not None else x[2]) + 1))
        for i in range(i0 + 5, len(days), 5):
            a, b = c[i] / c[i - 5] - 1, g[i] / g[i - 5] - 1
            wa.append(a); wb.append(b)
            if i in inbear:
                bear_a.append(a); bear_b.append(b)

        ath = max(range(len(c)), key=lambda x: c[x])
        gath = max(range(i0, len(g)), key=lambda x: g[x])
        g52 = min(range(len(g) - 252, len(g)), key=lambda x: g[x])
        now = {"date": days[-1], "idx": round(c[-1], 2), "idx_dd_ath": round((c[-1] / c[ath] - 1) * 100, 1), "idx_ath": days[ath],
               "gold": round(g[-1], 1), "gold_dd_ath": round((g[-1] / g[gath] - 1) * 100, 1), "gold_ath": days[gath],
               "gold_52w_low": days[g52], "gold_vs_52w_low": round((g[-1] / g[g52] - 1) * 100, 1),
               "idx_1y": ret(c, len(c) - 253, 252), "gold_1y": ret(g, len(g) - 253, 252)}
        # 차트용 주간 시계열 (2000-08~, 금요일 단위 대신 5거래일 간격)
        wk = [[days[i], round(c[i], 2), round(g[i], 1)] for i in range(i0, len(days), 5)]
        if wk[-1][0] != days[-1]:
            wk.append([days[-1], round(c[-1], 2), round(g[-1], 1)])
        out["indices"][key] = {"cycles": cy, "legs": lg, "tally_cycles": tally(cy), "tally_legs": tally(lg),
                               "corr_weekly_all": round(corr(wa, wb), 2), "corr_weekly_bear": round(corr(bear_a, bear_b), 2) if len(bear_a) > 30 else None,
                               "now": now}
        if key == "ndx":
            out["weekly"] = wk   # [날짜, 나스닥, 금]
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    for k, v in out["indices"].items():
        print(k, json.dumps({x: v[x] for x in ("tally_cycles", "tally_legs", "corr_weekly_all", "corr_weekly_bear", "now")}, ensure_ascii=False))
        for e in v["cycles"]:
            print(" C", json.dumps(e, ensure_ascii=False))
        for e in v["legs"]:
            print(" L", e["peak"], e["trough"], e["idx_dd"], e["gold_low"], e["lead_td"], e["verdict"], e["base_rate"])


if __name__ == "__main__":
    main()
