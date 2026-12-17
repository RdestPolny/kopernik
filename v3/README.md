# Kopernik · audyt domeny dla Strategiczni

Samodzielna wersja pod /llms-audit/. Nie nadpisuje starej bazy, raportów, skryptów ani API. Zastępuje publiczny formularz. Stary klient /audit/start i /audit/result, integracja Senuto, PageSpeed, analiza patentów, fan-out i powiadomienia dla handlowców pozostają poza tym wydaniem. Stare linki do raportów wymagają zachowania archiwum.

## Test online

[Otwórz audyt testowy](https://kopernik-v3-preview-32715656088.europe-west1.run.app/llms-audit/). W usłudze kopernik-v3-preview zmienna DEMO_CODES=1 udostępnia kod na ekranie. Formularz używa przykładowego adresu, bez wysyłki i zapisu leada. Raporty testowe są dostępne dla każdego, kto zna adres aplikacji. Nie używaj tej konfiguracji do zbierania kontaktów. Wysyłka produkcyjna wymaga działających danych SMTP i osobnej usługi z wyłączonym DEMO_CODES.

## Podgląd na swoim komputerze

Wymagany Python 3.12 lub 3.13. W katalogu aplikacji uruchom

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
LOCAL_PREVIEW=1 .venv/bin/python -m uvicorn main:root --host 127.0.0.1 --port 8734
```

Otwórz http://127.0.0.1:8734/llms-audit/ i wpisz domenę. W podglądzie użyj preview@example.org do odblokowania. Podgląd zapisuje dane do kopernik.sqlite i pomija wysyłkę. Jeśli w środowisku są klucze dostawców, zapytania są rzeczywiste. Ustaw AI_DAILY_LIMIT=0, aby je wyłączyć.

## Uruchomienie publiczne

1. Użyj oddzielnej usługi testowej. Kontener uruchamia uvicorn main:root. Zachowaj prefiks /llms-audit/ w reverse proxy. Ustaw timeout co najmniej 45 s. Kieruj ruch przez zaufane proxy przekazujące prawidłowy adres klienta. Limituj ruch także na brzegu sieci. Wersja testowa używa KOPERNIK_FIRESTORE z identyfikatorem projektu Google Cloud i kolekcji kopernik_v3_preview. Konto usługi potrzebuje uprawnień do danych Firestore. Skonfiguruj TTL dla pola deleteAt tej kolekcji. Wdrażaj z katalogu v3. Nie kieruj na tę wersję ruchu z produkcyjnego Firebase Hosting przed akceptacją. W Cloud Run można też podać DATABASE_URL dla PostgreSQL. Firestore ma pierwszeństwo. Bez obu zmiennych lokalnie działa SQLite na DB_PATH. Cloud Run odmawia startu w trybie podglądu i bez trwałej bazy.
2. Usuń LOCAL_PREVIEW. Ustaw SMTP_USER, SMTP_PASS i w razie potrzeby SMTP_HOST, SMTP_PORT. Domyślne połączenie to smtp.gmail.com z STARTTLS na porcie 587. Sprawdź odbiór kodu na kontrolowanej skrzynce. Kod działa 10 minut, maksymalnie 5 prób, tylko z tym samym raportem i adresem. Po odświeżeniu trzeba ponownie potwierdzić dostęp. Nie wysyłamy raportu w załączniku.
3. Przekaż sekrety przez menedżer sekretów. Obsługiwane są GPT_KEY lub OPENAI_API_KEY, GEMINI_KEY lub GEMINI_API_KEY, PERPLEXITY_KEY lub PERPLEXITY_API_KEY. Modele konfiguruje się przez OPENAI_MODEL i GEMINI_MODEL. Domyślne modele to gpt-4.1-mini, gemini-3.1-flash-lite i sonar. Sprawdź na stagingu komplet trzech odpowiedzi oraz rozliczenia. Nie używaj prywatnych kluczy w publicznym serwisie. Zweryfikuj tekst zgody, politykę prywatności i retencję z osobą odpowiedzialną w agencji.
4. Przed przełączeniem ruchu sprawdź audyt usług, sklepu i bloga oraz druk na telefonie i komputerze. Zachowaj poprzednią usługę i konfigurację routingu do czasu akceptacji. Dotychczasowy klient do ofert wymaga osobnego adaptera.

## Koszty i dane

Budżet AI_DAILY_LIMIT wynosi domyślnie 20 zestawów przez 24 h od pierwszego użycia. Zestaw to maksymalnie po jednym wywołaniu API na dostawcę. To limit wywołań aplikacji, nie kwoty na fakturze. Ustaw też limity u dostawców. Jeden adres IP może rozpocząć 6 zestawów na godzinę. Wyniki i błędy są przechowywane przez 24 h dla domeny. Odblokowanie nie ponawia zapytań. Pełna odpowiedź AI jest widoczna przed podaniem e-maila. Modele dostają nazwę wyprowadzoną z og:site_name lub domeny, bez treści stron i bez danych kontaktowych użytkownika. Perplexity korzysta z wyszukiwania. Pozostałe modele są odpytywane bez narzędzi. Sprawdzamy obecność domeny w tekście. To pojedyncza próba, nie badanie pamięci modeli ani pozycji w ChatGPT.

Raporty i odpowiedzi wygasają po 24 h, kody po 10 minutach, a leady po 90 dniach. Aplikacja nie zwraca wygasłych danych. Firestore fizycznie usuwa je asynchronicznie przez TTL. W SQL czyszczenie następuje w kolejnej transakcji. Dane kontaktowe są w dokumentach z prefiksem lead- w polu value (w SQL tabela v3_records i kolumna payload). Do kontaktu wybieraj wyłącznie rekordy z contact równym true. Nie udostępniaj kolekcji klientom przeglądarkowym.

## Zakres pomiaru

Badamy główny adres HTTPS podanego hosta i wariant www. Obsługiwane są publiczne IPv4, port 443, HTML z serwera, robots.txt, mapy XML i XML.gz oraz linki. Nie uruchamiamy skryptów. Pomijamy parametry zapytania i oddzielne subdomeny. Do 20 żądań z przekierowaniami, 8 ocenionych stron, maksymalnie 4 równoległe pobrania. Limit treści odpowiedzi wynosi 2,5 MB, rozpakowanej mapy 4 MB. Raport obejmuje próbkę. Może pomijać część typów i treści renderowane w przeglądarce.

Ocena jest własną listą kontrolną Strategicznych. Grupy i wagi są w scoring.py. W ramach grupy dzielimy sumę wag spełnionych warunków przez sumę wag warunków mających zastosowanie. Każda strona wnosi taki sam udział do średniej grupy. Reguły są heurystyczne. Na przykład obecność podpisu nie dowodzi kwalifikacji. Powtarzające się słowa w adresach artykułów sugerują tematy do analizy. Nie mierzą pozycji ani autorytetu. Punkty nie wynikają z oficjalnych wag wyszukiwarek.

Punkty odniesienia do metody to [Google Search Central](https://developers.google.com/search/docs/fundamentals/ai-optimization-guide) i [dokumentacja robotów OpenAI](https://developers.openai.com/api/docs/bots).

## Testy

```sh
.venv/bin/python -m pip install pytest
.venv/bin/python -m pytest -q
```

Testy wykorzystują sztuczne strony, modele i wysyłkę. Domyślnie pracują na tymczasowej bazie SQLite. TEST_DATABASE_URL można ustawić wyłącznie na pustą, jednorazową bazę testową PostgreSQL.
