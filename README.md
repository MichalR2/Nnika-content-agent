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
NIKA_CHAT_ID=...
```
`NIKA_CHAT_ID` zisti príkazom `/start` v Telegrame (bot ho pošle späť) —
potrebuje ho scheduler (Krok 4), aby vedel kam sám napísať.

Spustenie:
```bash
./.venv/bin/python3 bot.py
```

## Stav (podľa krokov zo zadania)

- **Krok 1 — echo bot**: hotovo (`bot.py`). `/start` potvrdí že bot žije
  a vráti chat ID, echo overí že token a chat fungujú.
- **Krok 2 — content generator**: hotovo (`content_generator.py`). Berie
  článok zo znalostnej bázy Niky (`../znalostna_baza/{overene,vseobecne}/<slug>.md`)
  a tón skupiny z `groups_config.json`, vygeneruje draft cez Claude API.
  Testovateľné cez CLI:
  ```bash
  ./.venv/bin/python3 content_generator.py <slug-clanku> "<presný názov skupiny>"
  ```
- **Krok 3 — prepojenie bot + generator**: hotovo. `/draft <časť názvu skupiny>`
  vygeneruje draft (vyberá článok, ktorý sa danej skupine ešte neposielal) a pošle
  ho s tlačidlami ✅ (ready to post) / ✏️ (over draft) / ❌ (zahoď). Reakcia sa
  zapíše do `log.jsonl`.
- **Krok 4 — scheduler**: hotovo (`scheduler.py`). Denná úloha (9:00
  Europe/Bratislava) v `bot.py` skontroluje `groups_config.json` a pre každú
  skupinu, ktorej `frequency_days` od posledného draftu už uplynulo (podľa
  `log.jsonl`), automaticky pošle nový draft na `NIKA_CHAT_ID`. Logiku "kto je
  na rade" vieš overiť samostatne: `./.venv/bin/python3 scheduler.py`.

## Súbory

- `bot.py` — Telegram bot handler (`/start`, echo, `/draft`, reakcie, denný scheduler job)
- `content_generator.py` — generovanie draftov cez Claude API
- `log_store.py` — čítanie/zápis `log.jsonl` (zdieľané medzi bot.py a scheduler.py)
- `scheduler.py` — rozhoduje, ktorá skupina je na rade podľa `frequency_days`
- `groups_config.json` — zoznam FB skupín (názov, tón, frekvencia, pravidlá)
  — reálne dáta dopĺňa Michal po ručnom overení skupín na FB
- `log.jsonl` — história draftov a ich stavov, mimo gitu

## Bezpečnostné pravidlá

- Žiadna browser automatizácia na Facebook — riziko banu účtu
- Token a API kľúče len v `.env`, nikdy v kóde ani v gite
- Žiadne automatické postovanie — vždy len príprava, človek postuje ručne
