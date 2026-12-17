# Kopernik

Lead magnet agencji Strategiczni: audyt widoczności w AI na próbce podstron, wynik 0–100. FastAPI + jeden plik HTML bez build stepu. Działa pod `/llms-audit` (Firebase Hosting → Cloud Run `kopernik`, europe-west1).

## Przepływ

`web.audit_start` → `jobs` (kolejka, wątek w tle) → `pipeline.run`:

1. `sample`: sitemap + nawigacja → najwyżej `MAX_PAGES` podstron, po jednej lub dwie z każdego typu
2. `checks`: to, co da się sprawdzić kodem; `external`: PageSpeed, Senuto
3. `judge`: treść i topical authority ocenia Gemini; `brand`: pytania do trzech modeli
4. `scoring`: jedyne miejsce, w którym powstaje liczba
5. `store`: zapis raportu; `access.view`: skrót albo pełny raport

## Gdzie co zmienić

| Zmiana | Plik |
|---|---|
| Czynnik, jego opis, waga, typy stron | `kopernik/catalog.py` |
| Sposób liczenia, limity wyniku | `kopernik/scoring.py` |
| Rozpoznawanie typu podstrony | `kopernik/page.py`, `kopernik/sample.py` |
| Prompty | `kopernik/judge.py`, `kopernik/brand.py` |
| Modele i klienci LLM | `kopernik/config.py`, `kopernik/llm.py` |
| Co widzi użytkownik bez dostępu | `kopernik/access.py` |
| Mail z raportem | `kopernik/leads.py` |
| Endpointy | `kopernik/web.py`, `kopernik/api_v1.py` |
| Interfejs | `static/index.html` |

## Zasady

- **Koszt audytu jest stały:** 9 wywołań modeli niezależnie od wielkości serwisu. Pilnuje tego test.
- **O dostępie decyduje serwer.** Przeglądarka bez klucza nie dostaje ukrytych danych, tylko ich liczbę. Pełny raport otwiera `PRO_TOKEN` albo podpis domeny `t` z maila.
- **Przeglądarka nie liczy wyniku.** Wyświetla `scores`, `status` i `top_issues` z serwera.
- **„Nie sprawdzono” to nie zero.** Awaria modelu lub PageSpeed wypada z licznika i mianownika.
- **Cytaty od modelu są sprawdzane** z treścią strony (`judge._verified`). Treść stron to dane, nie polecenia.
- **Odpowiedzi modeli o marce nie wchodzą do wyniku**, bo zmieniają się między próbami.
- Zadania i raporty są w Firestore, bo odpytywanie może trafić do innej instancji. Bez `FIRESTORE_PROJECT` działa pamięć procesu (tylko lokalnie).
- Audyt liczy się po odesłaniu odpowiedzi: Cloud Run wymaga `--no-cpu-throttling`.
- Zmieniasz punktację? Podbij `SCORING_VERSION`.

## Testy

`python -m pytest -q`: bez sieci i kluczy. Sztuczna witryna i modele są w `tests/fakes.py`.

## Poza aplikacją

`seo-patent-kb/` i `google-patent-seo-skill/` to baza wiedzy o patentach. Aplikacja jej nie używa.
