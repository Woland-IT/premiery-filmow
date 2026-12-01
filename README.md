# Premiery filmów w Polsce

Prosta lista nadchodzących premier kinowych w Polsce oraz zapowiedzi w serwisach streamingowych. Publikowana na GitHub Pages i odświeżana automatycznie co kilka dni.

- Strona: [https://woland-it.github.io/premiery-filmow/](https://woland-it.github.io/premiery-filmow/)
- Repozytorium: [https://github.com/Woland-IT/premiery-filmow](https://github.com/Woland-IT/premiery-filmow)

## Jak to działa

`index.html` wczytuje `data/premieres.json` i pokazuje dwie zakładki: **Kino** (z filtrem gatunku) oraz **Streaming** (filmy i seriale, z filtrem platformy). Przy każdej pozycji są data polskiej premiery, tytuł polski i oryginalny oraz link do Filmwebu.

Dane pochodzą z publicznych stron Filmwebu, bez płatnego API i bez klucza. Skrypt `scripts/update.py` zapisuje też `data/premieres.csv` oraz podręczną pamięć tytułów `data/titles.json` (żeby nie odpytywać ponownie tych samych identyfikatorów).

GitHub Action (`.github/workflows/update.yml`) uruchamia się co 3 dni około 7:00 czasu warszawskiego (`0 6 */3 * *` UTC) oraz ręcznie (`workflow_dispatch`). Jeśli lista się zmieni, bot zatwierdza nowy JSON i CSV.

## Źródła

- [Kalendarz premier kinowych Filmwebu](https://www.filmweb.pl/premiere) — miesiące z adresów `/premiere/RRRR/MM`.
- [Zapowiedzi VOD Filmwebu](https://www.filmweb.pl/vod/upcoming) — platformy: Netflix, HBO Max, Disney+, Amazon Prime Video, SkyShowtime, Apple TV, CANAL+, CANALVOD, Player, TVP VOD, POLSAT BOX GO i CDA Premium.

Okno dat: od dzisiaj (strefa `Europe/Warsaw`) do końca piątego kolejnego miesiąca kalendarzowego, czyli około sześciu miesięcy. Jeśli pobranie jednego miesiąca albo jednej platformy się nie uda, zostaje poprzednia lista tego źródła (bez pozycji, które już minęły).

Filmweb podaje daty zapowiedziane przez dystrybutorów — mogą się przesunąć. Część pozycji VOD ma tylko miesiąc premiery, bez konkretnego dnia.

## Aktualizacja lokalna

```bash
python3 scripts/update.py
python3 -m http.server   # i otwórz http://localhost:8000
```

Skrypt używa tylko biblioteki standardowej Pythona 3.

## Włączenie GitHub Pages

W ustawieniach repozytorium: **Settings → Pages → Source: Deploy from a branch**, gałąź `main`, katalog `/ (root)`.
