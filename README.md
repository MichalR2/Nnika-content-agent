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

- **Hook review**: hotovo (`hook_review.py`). Každý draft z `/draft` aj
  zo schedulera pred odoslaním do Telegramu prejde kontrolou prvého riadku
  (diagnostiky delay / confusion / irrelevance / disinterest, skóre 1–5, kde 5 = ok).
  Do Telegramu ide draft s vymeneným hookom, pod ním „🪝 Hook: čo sa zmenilo a prečo“
  a 2 alternatívy. Ak `promise_check` = false (návrh sľubuje viac, než post obsahuje),
  správa je označená ⚠️ a ostáva pôvodný hook. Ak review zlyhá, draft ide bez úpravy
  s poznámkou „Hook review neprebehla“.
  - prompt: `prompts/hook_review.md` (upravuj voľne, kód sa nemení)
  - model, effort, zapnutie: `agent_config.json` → `hook_review`
  - log: `hook_reviews.jsonl` (draft id, pôvodný/nový hook, scores, promise_check), mimo gitu
  - video scenár ručne — len návrh, scenár sa neprepisuje (nová prvá veta by sa
    bila so zvyškom úvodu, ten treba prestavať ručne):
    ```bash
    ./.venv/bin/python3 hook_review.py --video ../video/nika_vysvetluje_01.md
    ```
  - testy: `./.venv/bin/python3 -m unittest test_hook_review -v` (bez API),
    `./.venv/bin/python3 test_hook_review.py --live` (2 vzorky cez API)

## Súbory

- `bot.py` — Telegram bot handler (`/start`, echo, `/draft`, reakcie, denný scheduler job)
- `content_generator.py` — generovanie draftov cez Claude API
- `log_store.py` — čítanie/zápis `log.jsonl` (zdieľané medzi bot.py a scheduler.py)
- `scheduler.py` — rozhoduje, ktorá skupina je na rade podľa `frequency_days`
- `groups_config.json` — zoznam FB skupín (názov, tón, frekvencia, pravidlá)
  — reálne dáta dopĺňa Michal po ručnom overení skupín na FB
- `hook_review.py` — kontrola a oprava hooku (prompt v `prompts/hook_review.md`)
- `agent_config.json` — nastavenia agenta (model pre hook review)
- `log.jsonl` — história draftov a ich stavov, mimo gitu
- `hook_reviews.jsonl` — história hook review, mimo gitu

## Bezpečnostné pravidlá

- Žiadna browser automatizácia na Facebook — riziko banu účtu
- Token a API kľúče len v `.env`, nikdy v kóde ani v gite
- Žiadne automatické postovanie — vždy len príprava, človek postuje ručne

## Kontrola obsahu od Muse (12/2026)

Obsah na FB stránku Niky pripravuje Meta Muse AI. Bot ho kontroluje podľa
`../PRAVIDLA_OBSAHU_Muse.md` (jediný zdroj pravidiel) a voči článku zo znalostnej bázy.

- **Pred zverejnením:** text od Muse vlož do chatu s botom (skontroluje ho ako príspevok),
  alebo `/kontrola <text>`, `/kontrolareel <text videa>`; príkaz ako odpoveď na správu
  skontroluje tú správu. Odpoveď: ✅ / ✏️ / ⛔ + konkrétne problémy a návrhy opráv.
- **Po zverejnení:** denne o 21:30 `fb_audit.py` načíta nové príspevky a Reels stránky
  (FB token z `../credentials.env`) a pošle report; keď nie je nič nové, mlčí.
  Ručne kedykoľvek `/fb`. Stav skontrolovaných postov: `fb_audit_state.json`.
- Bot reaguje **len na `NIKA_CHAT_ID`** (verejne dohľadateľný bot, platené API).
- Prompt `prompts/content_check.md`, model a denný strop (`max_za_den`) v
  `agent_config.json` → `content_check`. Log: `content_checks.jsonl`.
- Automatické drafty do skupín (9:00) vypneš v `agent_config.json` →
  `skupiny_drafty.enabled: false`.
- CLI test: `./.venv/bin/python3 content_check.py <subor.txt>`,
  `./.venv/bin/python3 fb_audit.py` (bez `--uloz` nič neukladá).

Služba: `nika-content-agent.service` (kópia v `systemd/`), reštart
`sudo systemctl restart nika-content-agent`, log `journalctl -u nika-content-agent -n 50`.
