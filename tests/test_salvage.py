"""Testy _salvage_truncated_json / _extract_json na realnych ksztaltach odpowiedzi."""
import os, sys, json
os.environ.setdefault("FIRECRAWL_KEY", "x")
os.environ.setdefault("GEMINI_KEY", "x")
sys.path.insert(0, "/sessions/intelligent-youthful-mccarthy/mnt/Kopernik")
import main  # noqa: E402

full = {f"factor_{i}": {"score": i % 3, "note": f'obserwacja "{i}" z cytatem, przecinkiem'}
        for i in range(23)}
s = json.dumps(full, ensure_ascii=False, indent=2)

# 1) pelny JSON dziala jak dotad
assert main._extract_json(s) == full
print("1) pelny JSON: OK,", len(full), "wpisow")

# 2) uciecie w losowych miejscach -> zawsze poprawny prefix, nigdy wyjatek po >1 wpisie
recovered = []
for cut in range(40, len(s), 7):
    try:
        got = main._extract_json(s[:cut])
    except Exception as e:
        recovered.append((cut, None, type(e).__name__))
        continue
    # kazdy odzyskany wpis MUSI byc identyczny z oryginalem (zero zgadywania)
    for k, v in got.items():
        assert k in full and full[k] == v, (cut, k, v)
    recovered.append((cut, len(got), None))
ok = [r for r in recovered if r[1]]
fail = [r for r in recovered if not r[1]]
print(f"2) uciecia: {len(recovered)} prob, odzyskano wpisy w {len(ok)}, brak w {len(fail)}")
assert len(ok) > len(recovered) * 0.8, recovered[:10]
print(f"   max odzyskanych wpisow: {max(r[1] for r in ok)}/23, min: {min(r[1] for r in ok)}")

# 3) uciecie w SRODKU stringa z przecinkiem i escapem - nie moze zgubic balansu
tricky = '{"a": {"score": 2, "note": "cena 100 zl, \\"cytat\\" tu"}, "b": {"score": 1, "note": "urwan'
got = main._extract_json(tricky)
assert got == {"a": {"score": 2, "note": 'cena 100 zl, "cytat" tu'}}, got
print("3) escape + przecinek w stringu:", got)

# 4) markdown fence + uciecie
got = main._extract_json('```json\n{"x": {"score": 0, "note": "aa"}, "y": {"score":')
assert got == {"x": {"score": 0, "note": "aa"}}, got
print("4) fence + uciecie:", got)

# 5) nic sensownego -> wyjatek (nie cichy pusty dict)
for bad in ['{"a": {"sc', "{", "kompletne smieci"]:
    try:
        main._extract_json(bad)
        raise AssertionError(f"powinien byc wyjatek dla {bad!r}")
    except (ValueError, AssertionError) as e:
        if isinstance(e, AssertionError):
            raise
print("5) nieratowalne wejscie -> ValueError: OK")

# 6) zagniezdzone listy (fan_out: {"queries": [...]}) - uciecie w liscie
fan = '{"queries": [{"query": "a", "coverage": "full"}, {"query": "b", "cov'
got = main._extract_json(fan)
assert got == {"queries": [{"query": "a", "coverage": "full"}]}, got
print("6) lista urwana ->", got)

# 7) glebsze zagniezdzenie (synthesis: listy obiektow z listami)
deep = ('{"top_recommendations": [{"title": "A", "steps": ["x", "y"]}, '
        '{"title": "B", "steps": ["z"]}, {"title": "C", "st')
got = main._extract_json(deep)
assert got == {"top_recommendations": [{"title": "A", "steps": ["x", "y"]},
                                       {"title": "B", "steps": ["z"]}]}, got
print("7) glebokie zagniezdzenie ->", len(got["top_recommendations"]), "rekomendacje odzyskane")

print("\nWSZYSTKIE TESTY SALVAGE OK")
