"""12-26 시나리오·거시 백테스트 재검증용 원자료 덤프 → data/recheck_raw.json (임시, 분석 후 삭제)"""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(__file__))
from build_data import fred, yahoo  # noqa

OUT = os.path.join(os.path.dirname(__file__), "..", "data", "recheck_raw.json")
FRED_IDS = ["DGS10", "DGS2", "ICSA", "SAHMREALTIME", "UNRATE", "BAMLH0A0HYM2", "BAA10Y", "WALCL", "WTREGEN",
            "RRPONTSYD", "DFEDTARU", "DFEDTAR", "DTB3", "DEXKOUS"]
YH = ["QQQ", "QLD", "TQQQ", "SPY", "SCHD", "DVY", "SGOV", "BIL", "^VIX", "^NDX", "^SP500TR", "^IRX", "^GSPC", "KRW=X"]


def main():
    out = {"fred": {}, "yahoo": {}, "errors": []}
    for sid in FRED_IDS:
        for t in range(3):
            try:
                rows = fred(sid, "1980-01-01")
                out["fred"][sid] = [[d, v] for d, v in rows]
                print(sid, len(rows), rows[-1], flush=True)
                break
            except Exception as e:  # noqa
                print("fail", sid, e, flush=True); time.sleep(3)
        else:
            out["errors"].append(sid)
    for sym in YH:
        try:
            rows = yahoo(sym, "max")
            out["yahoo"][sym] = [[r[0], round(r[2], 4), round(r[3], 4), round(r[4], 4), round(r[5], 4)] for r in rows]
            print(sym, len(rows), rows[0][0], rows[-1][0], flush=True)
        except Exception as e:  # noqa
            print("fail", sym, e, flush=True); out["errors"].append(sym)
        time.sleep(0.4)
    json.dump(out, open(OUT, "w"), separators=(",", ":"))


if __name__ == "__main__":
    main()
