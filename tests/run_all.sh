#!/usr/bin/env bash
# Testy Kopernika BEZ SIECI — całe I/O (Gemini, Firecrawl, PSI, OpenAI, Perplexity,
# Senuto, sitemapy) jest zamockowane. Uruchom z katalogu repo:
#
#   bash tests/run_all.sh
#
# Wymaga: fastapi, requests, beautifulsoup4, httpx (dla test_api_v1).
# test_api_v1 potrzebuje resolvera DNS (POST /v1/audits waliduje domenę), więc
# w środowiskach bez DNS podmieniamy getaddrinfo. KOPERNIK_TEST_REAL_DNS=1 wyłącza stub.
set -u
cd "$(dirname "$0")/.."
fail=0

run() {  # run <opis> <komenda...>
  printf "%-34s " "$1"; shift
  if timeout 150 "$@" >/tmp/kopernik_test.log 2>&1; then
    echo "PASS"
  else
    echo "FAIL"; grep -vE "Deprecation|from starlette" /tmp/kopernik_test.log | tail -15; fail=1
  fi
}

for t in tests/test_salvage.py tests/test_gemini_fallback.py tests/test_gemini_layer.py tests/test_audit_stream.py; do
  run "$t" python3 "$t"
done

run "tests/test_api_v1.py" env PYTHONPATH=. python3 -c '
import os, socket, sys, unittest
os.environ.setdefault("FIRECRAWL_KEY", "test"); os.environ.setdefault("GEMINI_KEY", "test")
if not os.getenv("KOPERNIK_TEST_REAL_DNS"):
    socket.getaddrinfo = lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
sys.path.insert(0, "."); sys.path.insert(0, "tests")
import test_api_v1
r = unittest.TextTestRunner(verbosity=0).run(unittest.defaultTestLoader.loadTestsFromModule(test_api_v1))
sys.exit(0 if r.wasSuccessful() else 1)
'

exit $fail
