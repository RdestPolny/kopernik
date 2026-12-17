# Kopernik

Audyt widoczności firmy w wyszukiwarkach AI (ChatGPT, Gemini, Perplexity, AI Overviews). Ocenia próbkę podstron i daje wynik 0–100.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest httpx
cp .env.example .env
.venv/bin/uvicorn main:root --reload --port 8080   # http://localhost:8080/llms-audit/
.venv/bin/python -m pytest -q                      # testy bez sieci i bez kluczy
```

- [CLAUDE.md](CLAUDE.md): mapa kodu i zasady
- [docs/scoring-review.md](docs/scoring-review.md): skąd bierze się wynik
- [docs/api-v1.md](docs/api-v1.md): API dla integracji
- [docs/audyt-do-oferty.md](docs/audyt-do-oferty.md): od audytu do oferty

## Wdrożenie

Cloud Run (`kopernik`, `europe-west1`) za Firebase Hosting. Z zalogowanym `gcloud`, np. w Cloud Shell:

```bash
bash scripts/deploy_test.sh   # osobny adres testowy, produkcja bez zmian
bash scripts/publish.sh       # cały ruch na wersję testową
```

Audyt działa w tle po odesłaniu odpowiedzi, dlatego usługa ma stale przydzielony procesor (`--no-cpu-throttling`).
