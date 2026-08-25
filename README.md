# nika-content-agent

Telegram bot, ktorý pomáha pripravovať návrhy FB postov na propagáciu Niky
(chytranika.sk) do facebookových skupín. Nikdy nepostuje sám — vždy len
pripraví draft, človek ho ručne skopíruje a postne.

Samostatný projekt, oddelený od Gabo/Nobl automatizácií (vlastné `.env`,
vlastné virtuálne prostredie).

## Nastavenie

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
```

`.env` musí obsahovať:
```
NIKA_TELEGRAM_TOKEN=...
ANTHROPIC_API_KEY=...
```

## Stav (podľa krokov zo zadania)

- **Krok 1 — echo bot**: hotovo (`bot.py`). `/start` potvrdí že bot žije,
  echo overí že token a chat fungujú.
- **Krok 2 — content generator**: hotovo (`content_generator.py`). Berie
  článok zo znalostnej bázy Niky (`../znalostna_baza/{overene,vseobecne}/<slug>.md`)
  a tón skupiny z `groups_config.json`, vygeneruje draft cez Claude API.
  Testovateľné cez CLI:
  ```bash
  ./.venv/bin/python3 content_generator.py <slug-clanku> "<presný názov skupiny>"
  ```
- **Krok 3 — prepojenie bot + generator (`/draft <skupina>`)**: zatiaľ nie.
- **Krok 4 — scheduler**: zatiaľ nie.

## Súbory

- `bot.py` — Telegram bot handler
- `content_generator.py` — generovanie draftov cez Claude API
- `groups_config.json` — zoznam FB skupín (názov, tón, frekvencia, pravidlá)
  — reálne dáta dopĺňa Michal po ručnom overení skupín na FB
- `scheduler.py` — (bude, Krok 4)
- `log.jsonl` — história draftov (bude, Krok 3), mimo gitu

## Bezpečnostné pravidlá

- Žiadna browser automatizácia na Facebook — riziko banu účtu
- Token a API kľúče len v `.env`, nikdy v kóde ani v gite
- Žiadne automatické postovanie — vždy len príprava, človek postuje ručne
