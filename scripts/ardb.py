"""ARDB Phnom Penh market prices for priority crops that AMIS does not cover.

ARDB (Agricultural and Rural Development Bank) publishes a daily PDF price
table for several Phnom Penh markets at
https://www.ardb.com.kh/publication/commodity-prices/ . This script reads the
PDFs listed there, keeps the daily wholesale and retail prices of the crops in
ITEMS, and writes:

  data/ardb_daily.json  every daily price seen so far (grows over time)
  data/ardb.json        weekly averages (Monday-Sunday), complete weeks only,
                        in the same row shape as data/weekly.json

Run: python scripts/ardb.py [YYYY-MM-DD]   (Monday of the latest week to keep;
                                            default = last complete week)
     python scripts/ardb.py --debug FILE.pdf   (print the parsed table)
"""
import datetime as dt
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import socket
import urllib.request

socket.setdefaulttimeout(60)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIST = "https://www.ardb.com.kh/publication/commodity-prices/"
UA = {"User-Agent": "Mozilla/5.0 (cambodia-weekly-prices; +https://github.com/economic-angel/cambodia-weekly-prices)"}

# code, Khmer name as printed by ARDB, Korean, English, Khmer display name
ITEMS = [
    ("ardb-kale", "ដើមខាត់ណា", "카이란(줄기)", "Khmer kale (stem)", "ដើមខាត់ណា"),
    ("ardb-bellpepper", "ម្ទេសប្លោក", "피망", "Bell pepper", "ម្ទេសប្លោក"),
    ("ardb-cauliflower", "ផ្កាខាត់ណាស", "흰 콜리플라워", "White cauliflower", "ផ្កាខាត់ណាស"),
    ("ardb-chili", "ម្ទេសធម្មតា", "고추", "Chili", "ម្ទេស"),
]
MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"], 1)}


def norm(s):
    s = unicodedata.normalize("NFC", s)
    return re.sub(r"[\s​‌‍()]", "", s)


def get(url, tries=4):
    for i in range(tries):
        try:
            safe = urllib.parse.quote(url, safe=":/%?=&#")  # file names are in Khmer
            with urllib.request.urlopen(urllib.request.Request(safe, headers=UA), timeout=60) as r:
                return r.read()
        except Exception as e:
            if i == tries - 1:
                raise
            print("retry", url, e)
            time.sleep(3 * (i + 1))


def list_pdfs(pages=4):
    """[(date, pdf_url)] from the ARDB listing, newest first."""
    out = []
    for p in range(1, pages + 1):
        url = LIST if p == 1 else f"{LIST}page/{p}/"
        try:
            html = get(url).decode("utf-8", "replace")
        except Exception as e:
            print("listing page", p, "failed:", e)
            break
        for href, label in re.findall(r'<a[^>]+href="([^"]+\.pdf)"[^>]*>(.*?)</a>', html, flags=re.S):
            m = re.search(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})", re.sub(r"<[^>]+>", " ", label))
            if not m or m.group(2) not in MONTHS:
                continue
            out.append((dt.date(int(m.group(3)), MONTHS[m.group(2)], int(m.group(1))), urllib.parse.urljoin(url, href)))
    seen, res = set(), []
    for d, u in out:
        if d not in seen:
            seen.add(d)
            res.append((d, u))
    return res


def num(t):
    t = t.replace(",", "").strip()
    return int(float(t)) if re.fullmatch(r"\d+(\.\d+)?", t) else None


def parse_pdf(data):
    """{date: {code: (wholesale, retail)}} for both date columns of one ARDB PDF."""
    import pdfplumber
    res = {}
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        dates = None
        for page in pdf.pages:
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False, extra_attrs=[])
            lines = {}
            for w in words:
                lines.setdefault(round(w["top"] / 3), []).append(w)
            keys = sorted(lines)
            if dates is None:
                for k in keys:
                    ds = [w for w in lines[k] if re.fullmatch(r"\d{2}-\d{2}-\d{2}", w["text"])]
                    if len(ds) >= 2:
                        ds.sort(key=lambda w: w["x0"])
                        dates = [dt.datetime.strptime(w["text"], "%d-%m-%y").date() for w in ds[:2]]
                        break
            for k in keys:
                row = sorted(lines[k] + lines.get(k - 1, []) + lines.get(k + 1, []), key=lambda w: w["x0"])
                text = norm("".join(w["text"] for w in sorted(lines[k], key=lambda w: w["x0"]) if w["x0"] < 290))
                for code, name, *_ in ITEMS:
                    if norm(name) not in text:
                        continue
                    if code == "ardb-cauliflower" and "ខៀវ" in text:
                        continue
                    vals = {}
                    for w in row:
                        v = num(w["text"])
                        if v is None or w["x0"] < 290:
                            continue
                        x = w["x0"]
                        col = "pw" if x < 350 else "pr" if x < 430 else "cw" if x < 500 else "cr" if x < 580 else None
                        if col and col not in vals:
                            vals[col] = v
                    if dates:
                        res.setdefault(dates[0], {})[code] = (vals.get("pw"), vals.get("pr"))
                        res.setdefault(dates[1], {})[code] = (vals.get("cw"), vals.get("cr"))
    return res


def main():
    if sys.argv[1:2] == ["--debug"]:
        print(json.dumps({str(k): v for k, v in parse_pdf(open(sys.argv[2], "rb").read()).items()}, ensure_ascii=False, indent=1))
        return
    today = dt.date.today()
    if len(sys.argv) > 1:
        anchor = dt.date.fromisoformat(sys.argv[1])
    else:
        anchor = today - dt.timedelta(days=today.weekday()) - dt.timedelta(days=7)
    anchor -= dt.timedelta(days=anchor.weekday())
    end = anchor + dt.timedelta(days=6)

    path_daily = os.path.join(ROOT, "data", "ardb_daily.json")
    daily = json.load(open(path_daily, encoding="utf-8")) if os.path.exists(path_daily) else {}
    have = set(daily.get("_files", []))
    pdfs = list_pdfs()
    print("ARDB listing:", len(pdfs), "PDFs", pdfs[-1][0] if pdfs else "", "→", pdfs[0][0] if pdfs else "")
    for d, url in pdfs:
        if d > end or url in have:
            continue
        try:
            parsed = parse_pdf(get(url))
        except Exception as e:
            print("PDF failed", d, e)
            continue
        found = 0
        for day, items in parsed.items():
            for code, (w, r) in items.items():
                daily.setdefault(code, {})[day.isoformat()] = [w, r]
                found += 1
        print(d, "→", found, "values")
        if found:
            have.add(url)
    daily["_files"] = sorted(have)
    with open(path_daily, "w", encoding="utf-8") as f:
        json.dump(daily, f, ensure_ascii=False, indent=0, sort_keys=True)

    rows = []
    for order, (code, _, ko, en, km) in enumerate(ITEMS):
        byweek = {}
        for day, (w, r) in daily.get(code, {}).items():
            d = dt.date.fromisoformat(day)
            if d > end:
                continue
            mon = (d - dt.timedelta(days=d.weekday())).isoformat()
            for t, v in (("도매", w), ("소매", r)):
                if v:
                    byweek.setdefault((mon, t), []).append(v)
        for (mon, t), vs in sorted(byweek.items()):
            rows.append({"key": f"{code}|{t}", "code": code, "cat": "채소", "item": ko, "item_en": en, "item_km": km,
                         "type": t, "week": mon, "price": int(sum(vs) / len(vs) + 0.5), "days": len(vs), "order": order,
                         "source": "ARDB"})
    with open(os.path.join(ROOT, "data", "ardb.json"), "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False)
    latest = [r for r in rows if r["week"] == anchor.isoformat()]
    print("ARDB weekly rows:", len(rows), "| latest week", anchor, ":", ", ".join(f"{r['item']} {r['type']} {r['price']} ({r['days']}d)" for r in latest))


if __name__ == "__main__":
    main()
