# Skąd bierze się wynik

Wersja punktacji: `2026-12.2`. Wyników nie da się porównać z audytami sprzed tej wersji.

## Obliczenie

1. Każdy czynnik dostaje 0, 1 albo 2 (0, 50 lub 100% punktów). Czynnik podstrony to średnia z podstron, których dotyczy.
2. Kategoria to średnia czynników ważona wpływem (1–3).
3. Wynik to średnia kategorii ważona jak w tabeli.
4. Czego nie udało się sprawdzić, nie liczy się ani na plus, ani na minus. Kategoria sprawdzona w mniej niż połowie nie ma wyniku.

Trzy błędy ograniczają wynik z góry, bo odcinają stronę od AI: strona główna poza indeksem (najwyżej 30), robots.txt blokujący Google i wyszukiwarkę ChatGPT (35), treść niewidoczna bez JavaScriptu (45).

Kolejność napraw wynika z tego, ile punktów całego wyniku zabiera błąd, z korektą na trudność.

## Co świadomie nie wpływa na wynik

- **llms.txt**: Google go ignoruje, a inne wyszukiwarki nie potwierdzają użycia. Pokazujemy informacyjnie.
- **Boty treningowe (GPTBot, Google-Extended)**: ich blokada nie usuwa strony z wyszukiwarki ChatGPT ani z AI Overviews.
- **Odpowiedzi modeli o marce**: zmieniają się między próbami, dlatego mają osobną ocenę.
- **Patenty Google**: dawna kategoria oceniała rzeczy, których nie da się zmierzyć z zewnątrz. Zastąpiło ją topical authority.

Źródła: [Google: AI features](https://developers.google.com/search/docs/appearance/ai-features), [Google: optymalizacja pod AI](https://developers.google.com/search/docs/fundamentals/ai-optimization-guide), [OpenAI: boty](https://developers.openai.com/api/docs/bots), [Perplexity: boty](https://docs.perplexity.ai/guides/bots).

## Czynniki


### Techniczne SEO (20%)

| Czynnik | Wpływ | Gdzie sprawdzamy | Kto ocenia |
|---|---|---|---|
| Wyszukiwarki AI mają dostęp do strony | 3 | cała domena | kod |
| Boty treningowe AI mają dostęp | 1 | cała domena | kod |
| Strony można indeksować | 3 | każda podstrona | kod |
| Treść jest widoczna bez JavaScriptu | 3 | każda podstrona | kod |
| Dane strukturalne pasują do typu strony | 2 | usługa / oferta, produkt, artykuł / blog, kontakt | kod |
| Firma jest opisana w danych strukturalnych | 1 | strona główna | kod |
| Mapa strony działa | 1 | cała domena | kod |
| Strona działa po HTTPS | 1 | cała domena | kod |
| Adresy kanoniczne są poprawne | 1 | strona główna, usługa / oferta, produkt, kategoria / listing, artykuł / blog | kod |
| Plik llms.txt jest dostępny | informacyjnie | cała domena | kod |

### Wydajność (5%)

| Czynnik | Wpływ | Gdzie sprawdzamy | Kto ocenia |
|---|---|---|---|
| Dobry wynik wydajności mobile | 2 | strona główna, usługa / oferta, produkt | kod |
| Główna treść ładuje się szybko | 3 | strona główna, usługa / oferta, produkt | kod |
| Układ strony jest stabilny | 1 | strona główna, usługa / oferta, produkt | kod |
| Serwer odpowiada szybko | 2 | każda podstrona | kod |

### On-page (15%)

| Czynnik | Wpływ | Gdzie sprawdzamy | Kto ocenia |
|---|---|---|---|
| Tytuł strony jest konkretny | 2 | każda podstrona | kod |
| Opis meta jest uzupełniony | 1 | strona główna, usługa / oferta, produkt, kategoria / listing, artykuł / blog | kod |
| Strona ma jeden czytelny nagłówek H1 | 2 | każda podstrona | kod |
| Nagłówki dzielą treść na sekcje | 2 | strona główna, usługa / oferta, produkt, artykuł / blog | kod |
| Treść linkuje do powiązanych podstron | 2 | strona główna, usługa / oferta, produkt, artykuł / blog | kod |
| Obrazy mają opisy alternatywne | 1 | strona główna, usługa / oferta, produkt, artykuł / blog | kod |
| Od razu wiadomo, co oferujesz i komu | 3 | strona główna, usługa / oferta, produkt | model |
| Następny krok jest jasny | 1 | strona główna, usługa / oferta, produkt | model |
| Cena lub sposób wyceny są podane | 2 | usługa / oferta, produkt | model |
| Kategoria ma pomocny opis | 2 | kategoria / listing | model |

### E-E-A-T (25%)

| Czynnik | Wpływ | Gdzie sprawdzamy | Kto ocenia |
|---|---|---|---|
| Artykuły mają podpisanego autora | 3 | artykuł / blog | kod |
| Widać kompetencje autora | 2 | artykuł / blog | model |
| Artykuły mają datę i są aktualne | 2 | artykuł / blog | kod |
| Artykuły podają źródła | 2 | artykuł / blog | kod |
| Widać doświadczenie z praktyki | 3 | usługa / oferta, artykuł / blog, o firmie | model |
| Są dowody jakości | 3 | strona główna, usługa / oferta, produkt | model |
| Wiadomo, kto stoi za firmą | 2 | o firmie | model |
| Są sprawdzalne fakty o firmie | 2 | o firmie | model |
| Dane firmy są pełne i jawne | 2 | kontakt | kod |
| Strona łączy się z profilami firmy | 2 | cała domena | kod |

### Topical authority (15%)

| Czynnik | Wpływ | Gdzie sprawdzamy | Kto ocenia |
|---|---|---|---|
| Strona ma bazę treści eksperckich | 2 | cała domena | kod |
| Treści tworzą klastry tematyczne | 3 | cała domena | kod |
| Oferta ma wsparcie w treściach | 3 | cała domena | kod |
| Treści są regularnie aktualizowane | 1 | cała domena | kod |
| Artykuły łączą się z ofertą i tematem | 2 | artykuł / blog | kod |

### AI / AEO (20%)

| Czynnik | Wpływ | Gdzie sprawdzamy | Kto ocenia |
|---|---|---|---|
| Odpowiedź jest na początku | 3 | usługa / oferta, produkt, artykuł / blog | model |
| Treść łatwo cytować fragmentami | 2 | usługa / oferta, produkt, artykuł / blog | kod |
| Strona odpowiada na pytania klientów | 2 | usługa / oferta, produkt, artykuł / blog | model |
| Wiadomo, czym jest firma | 3 | strona główna, o firmie | model |
| Treść zawiera konkretne dane | 2 | strona główna, usługa / oferta, produkt, artykuł / blog, o firmie | model |
| Serwis pokrywa pytania kupujących | 3 | cała domena | kod |
