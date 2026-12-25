<p align="center">
  <img src="assets/banner.png" alt="Phamdat Selfbot">
</p>

---

## PREVIEW

<details>
<summary><b>Terminal</b></summary>

<p align="center">
  <img src="assets/previews/terminal.png" alt="Terminal">
</p>

</details>

<details>
<summary><b>Data</b></summary>

<p align="center">
  <img src="assets/previews/data.png" alt="Data">
</p>

</details>

<details>
<summary><b>Captcha</b></summary>

<p align="center">
  <img src="assets/previews/captcha.png" alt="Captcha">
</p>

</details>

---

## ABOUT

| | |
|---|---|
| **GitHub** | [github.com/realphamdat/phamdat-selfbot](https://github.com/realphamdat/phamdat-selfbot) |
| **Profile** | [realphamdat.github.io](https://realphamdat.github.io) |
| **Discord** | [discord.gg/GhfuaDTWQY](https://discord.gg/GhfuaDTWQY) |
| **Youtube** | [youtu.be/gqtXxDjQlhg](https://youtu.be/gqtXxDjQlhg) |
| **Render** | [youtu.be/9LdrSc7xH-o](https://youtu.be/9LdrSc7xH-o) |

---

## CAPTCHA SOLVER

Third-party services supported for automatic captcha solving (`captcha_solver` in `data/settings.json`). **If you appreciate this project and would like to support me, please register through my referral links below**:

| | |
|---|---|
| **CaptchaSonic** | [captchasonic.com/?ref=ref_641d4049121aa24f](https://captchasonic.com/?ref=ref_641d4049121aa24f) |
| **NoneCap** | [nonecap.com/r?c=E4ADWKKX](https://nonecap.com/r?c=E4ADWKKX) |
| **YesCaptcha** | [yescaptcha.com/i/VlR5tk](https://yescaptcha.com/i/VlR5tk/) |

---

## INSTALLATION

**Requirements**

- **Python 3.10–3.13**: [python.org](https://www.python.org/downloads/). Check **Add Python to PATH** on Windows (`paddlepaddle` wheels currently top out at 3.13; non-OCR setups also work on 3.14).
- **Git**: [git-scm.com](https://git-scm.com/downloads), needed by `pip` to install `discord.py-self` from GitHub.
- **Chrome & Captcha Models**: Downloaded automatically on first use when their feature is enabled. To set them up manually instead:
  - Extract [Chrome for Testing](https://googlechromelabs.github.io/chrome-for-testing) next to `main.py` (`chrome-win64/`, `chrome-linux64/`, etc. - layout in [assets/tips/chrome_binary.png](assets/tips/chrome_binary.png)), or use an installed system Google Chrome / Chromium.
  - Put [owo_captcha.onnx](https://github.com/realphamdat/phamdat-selfbot/releases/download/assets/owo_captcha.onnx) and [pokemeow_captcha.pt](https://github.com/realphamdat/phamdat-selfbot/releases/download/assets/pokemeow_captcha.pt) in `assets/models/`.

**1. Get the code (and OS foundation on VPS / Termux)**

On a headless Linux VPS or Android Termux, download and run [install.py](install.py) first. It installs system packages that `requirements.txt` cannot provide (`git`, C build tools, headless Chrome libraries, OpenCV/OCR shared libs, and Termux native `pkg` packages including Chromium and `cloudflared`), then clones the repository:

```bash
curl -O https://raw.githubusercontent.com/realphamdat/phamdat-selfbot/main/install.py
python install.py
cd phamdat-selfbot
```

On Windows or macOS, clone directly (or extract the ZIP from the [repository page](https://github.com/realphamdat/phamdat-selfbot)):

```bash
git clone https://github.com/realphamdat/phamdat-selfbot.git
cd phamdat-selfbot
```

**2. Install Python dependencies**

```bash
pip install -r requirements.txt
```

On Ubuntu 24.04 / Debian 12+, create a virtual environment (`python3 -m venv .venv && source .venv/bin/activate`) before `pip install` if your system Python enforces PEP 668.

On a small VPS or container with tight disk/RAM limits, remove any of the heavy optional lines at the bottom of `requirements.txt` that you don't need before running `pip install`:

| Package in `requirements.txt` | Size | Feature | VPS / Linux note |
|---|---|---|---|
| `torch`, `torchvision` | ~3.5 GB Linux CUDA / ~200 MB CPU | PokeMeow local captcha (`captcha.solve: true`) | On CPU-only Linux, install CPU wheels first to save ~3 GB: `pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu` |
| `paddlepaddle==3.2.2`, `paddleocr` | ~600 MB disk, ~1 GB RAM | Karuta local OCR (`grab: true` with `filter.bot: false`) | Remove if you don't run Karuta or if you use `filter.bot: true`. Automatically skipped on Python 3.14; on Termux, set `filter.bot: true` |
| `onnxruntime` | ~60 MB | OwO local image captcha (`solve_image_captcha: true`) | Without it, OwO image captchas go to the web UI |
| `DrissionPage` | ~400 MB with Chrome | Top.gg voting (`vote: true` or `topgg.txt`) | Chrome for Testing downloads on first vote; headless Linux needs the system libraries installed by `install.py` |

**3. Run**

```bash
python main.py
```

Open `http://localhost:2010` (or the LAN IP printed in the terminal) to edit `data/`, solve captchas, and start or stop the macro. Hosting panels that set `PORT` or `SERVER_PORT` use that port automatically. To start all configured bots immediately on launch without opening the web UI, set `"auto_start": true` in `data/settings.json`.

To reach the dashboard from outside your network, set `"cloudflared": true` in `data/settings.json`. A `https://*.trycloudflare.com` link is printed in the terminal on every launch. Anyone with the link can control your accounts, so keep it private.

---

## SETUP

All configs live in `data/`. Edit them on disk or from the **Data** tab on the web UI. Changes apply the next time you press **Start**.

<details>
<summary><b>MODULES &amp; FILES</b></summary>

| Module | Type | Path | Purpose |
|---|---|---|---|
| OwO | Bot | `data/bots/owo.json` | OwO farming and multi-account friend quests |
| PokeMeow | Bot | `data/bots/pokemeow.json` | PokeMeow hunting, fishing, shop and catchbot |
| Karuta | Bot | `data/bots/karuta.json`, `data/bots/karuta/*.txt` | Multi-account Karuta drops, grabs, event items and daily |
| Chat | Extension | `data/extensions/chat/*.txt` | Multi-account channel chat simulation |
| Quest | Extension | `data/extensions/quest.txt` | Discord quest auto-completer |
| Top.gg | Extension | `data/extensions/topgg.txt` | Top.gg voter for any bot ID |

- **Per-account JSON (`owo.json`, `pokemeow.json`)**: Each top-level key is a Discord user token (`"TOKEN_A": { ... }`). Replace the sample `"token"` key with your real token, add more keys for extra accounts, or leave `"token"` untouched to keep the bot off.
- **Shared pool (`karuta.json`)**: One config shared across all tokens listed in `data/bots/karuta/tokens.txt`.
- **Text files (`*.txt`)**: One entry per line. Lines starting with `#` are ignored, and leaving a file empty keeps that module off.
- **Defaults**: Omitted JSON keys keep their default values. A minimal OwO or PokeMeow account only needs `"YOUR_TOKEN": {"channel": {"ids": [123456789]}}`. Do not edit `data/caches.json`.

</details>
<details>
<summary><b>OwO</b> · <code>data/bots/owo.json</code></summary>

```json
{
    "YOUR_TOKEN": {
        "prefix": "owo",
        "channel": {
            "ids": [123456789],
            "cooldown": { "min": 300, "max": 600 }
        },
        "spam": { "hunt": true, "battle": true }
    }
}
```

**Top level**

| Key | Type | Default | Purpose |
|---|---|---|---|
| `prefix` | String | `"owo"` | Command prefix |
| `check_status` | Boolean | `true` | Pause if OwO stops responding |
| `solve_image_captcha` | Boolean | `true` | Solve image captchas locally via `owo_captcha.onnx` (falls back to web UI) |
| `solve_hcaptcha` | Boolean | `true` | Solve hCaptchas via `captcha_solver` in `data/settings.json` (falls back to web UI) |
| `checklist` | Boolean | `true` | Complete daily and weekly checklists (enables `quest`, `vote`, `daily`, `boss`) |
| `quest` | Boolean | `true` | Complete OwO quests (with 2+ accounts, coordinates `battle`, `cookie`, `pray`, `curse`, `action` quests automatically) |
| `vote` | Boolean | `true` | Vote OwO on top.gg |
| `daily` | Boolean | `true` | Claim daily reward |
| `boss` | Boolean | `true` | Join guild boss battles |
| `huntbot` | Boolean | `true` | Claim huntbot and submit solved passwords |
| `giveaway` | Boolean | `true` | Join giveaways |

**Nested blocks**

| Key | Type | Default | Purpose |
|---|---|---|---|
| `channel.ids` | List | `[]` | Working channel IDs (rotates when more than one is listed) |
| `channel.cooldown` | Object | `{"min": 300, "max": 600}` | Delay before switching channels (seconds) |
| `spam.hunt` | Boolean | `true` | Send `h` |
| `spam.battle` | Boolean | `true` | Send `b` |
| `spam.owo/uwu` | Boolean | `true` | Send `owo` or `uwu` |
| `spam.delay` | Object | `{"min": 0.5, "max": 1}` | Delay between commands in a cycle (seconds) |
| `spam.cooldown` | Object | `{"min": 15, "max": 20}` | Delay between spam cycles (seconds) |
| `gem.use` | Boolean | `false` | Auto-equip hunting gems when active gems expire |
| `gem.couple` | Boolean | `true` | Equip a matching tier set together |
| `gem.best` | Boolean | `false` | Pick highest tier available instead of lowest |
| `gem.star` | Boolean | `false` | Include star gems |
| `gem.glitch` | Boolean | `true` | Check `dt` and equip gems during double-time glitch |
| `gamble.lottery` | Object | `{"mode": false, "amount": 1}` | Daily lottery entry |
| `gamble.slot` | Object | `{"mode": false, "bet": 1, "rate": 2, "max": 250000}` | Slots |
| `gamble.coinflip` | Object | `{"mode": false, "bet": 1, "rate": 2, "max": 250000}` | Coinflip |
| `gamble.blackjack` | Object | `{"mode": false, "bet": 1, "rate": 2, "max": 250000}` | Blackjack |
| `gamble.highlow` | Object | `{"mode": false, "bet": 10, "rate": 2, "max": 250000}` | HighLow (`bet` is clamped to at least `10`) |
| `gamble.delay` | Object | `{"min": 10, "max": 15}` | Delay between games (seconds) |
| `gamble.cooldown` | Object | `{"min": 30, "max": 60}` | Delay between gamble cycles (seconds) |

In gambling games, `rate` multiplies the bet after a loss and `max` resets the bet back to `bet` once exceeded.

</details>
<details>
<summary><b>PokeMeow</b> · <code>data/bots/pokemeow.json</code></summary>

```json
{
    "YOUR_TOKEN": {
        "prefix": ";",
        "channel": {
            "ids": [123456789],
            "cooldown": { "min": 300, "max": 600 }
        },
        "captcha": { "solve": true, "attempt": 4 },
        "pokemon": { "Crystal Onix": "masterball" }
    }
}
```

| Key | Type | Default | Purpose |
|---|---|---|---|
| `prefix` | String | `";"` | Command prefix |
| `channel` | Object | `{"ids": [], "cooldown": {"min": 300, "max": 600}}` | Working channels and rotation timer (seconds) |
| `captcha` | Object | `{"solve": true, "attempt": 4}` | Local solver (`pokemeow_captcha.pt`) and max attempts per captcha |
| `vote` | Boolean | `true` | Vote PokeMeow on top.gg |
| `daily` | Boolean | `true` | Claim `;daily` |
| `catchbot` | Boolean | `true` | Claim and restart `;cb` |
| `hunt` | Object | `{"enabled": true, "cooldown": {"min": 8, "max": 11}}` | `;p` encounter loop |
| `fish` | Object | `{"enabled": true, "cooldown": {"min": 21, "max": 24}}` | `;f` fishing loop |
| `pokemon` | Object | `{}` | Ball overrides by Pokemon name (e.g. `{"Crystal Onix": "masterball"}`) |
| `rarity` | Object | *(table below)* | Default balls per rarity for `hunt` and `fish` |
| `buy` | Object | `{"pokeball": 50, "greatball": 25, "ultraball": 5, "masterball": 1, "diveball": 0}` | Restock quantity bought via `;shop buy` when a ball hits `0` (`0` disables buying that ball) |

**Default `rarity` mapping** (valid ball names: `pokeball`, `greatball`, `ultraball`, `premierball`, `diveball`, `masterball`):

| Rarity | `rarity.hunt` | `rarity.fish` |
|---|---|---|
| `common` | `pokeball` | `pokeball` |
| `uncommon` | `pokeball` | `greatball` |
| `rare` | `greatball` | `ultraball` |
| `super_rare` | `ultraball` | `ultraball` |
| `legendary` | `masterball` | `diveball` |
| `shiny`, `shiny_event` | `masterball` | `masterball` |
| `shiny_full_odds` | `premierball` | `premierball` |
| `golden` | - | `masterball` |

</details>
<details>
<summary><b>Karuta</b> · <code>data/bots/karuta.json</code> &amp; <code>data/bots/karuta/</code></summary>

**Pool files (`data/bots/karuta/`)**

| File | Format | Purpose |
|---|---|---|
| `tokens.txt` | `TOKEN` or `TOKEN\|SOURCE` per line | Accounts in the Karuta pool |
| `cards.txt` | `character \| series` or `series` per line | Target characters or series |

**Config (`data/bots/karuta.json`)**

| Key | Type | Default | Purpose |
|---|---|---|---|
| `prefix` | String | `"k!"` | Command prefix |
| `vote` | Boolean | `true` | Vote Karuta on top.gg |
| `daily` | Boolean | `true` | Claim `k!daily` (`🧠 Quiz`) |
| `grab` | Boolean | `true` | Grab matching cards |
| `event` | Boolean | `true` | Grab seasonal event items on drops (no grab cooldown) |
| `channel` | List | `[]` | Channel IDs for commands and drop watching |
| `drop.enabled` | Boolean | `true` | Run scheduled `k!d` player drops |
| `drop.cooldown` | Object | `{"min": 1800, "max": 3600}` | Per-account delay between drops (seconds) |
| `filter.bot` | Boolean | `false` | Read replies from `CardCompanion`, `Karibbit` and `Queen's Right Leg` instead of running PaddleOCR and `k!lu` |
| `filter.wishlist` | Number | `50` | Minimum wishlist count outside `cards.txt` (`0` disables) |
| `filter.print` | Number | `100` | Maximum print number (`<=`) when `filter.bot` is `false` (`0` disables) |
| `filter.rare_print` | Boolean | `true` | Grab cards tagged single/low/mid print by analyzer bots when `filter.bot` is `true` |

Priority order: `character | series` in `cards.txt` -> `series` in `cards.txt` -> `filter.wishlist` (highest first) -> `filter.rare_print` (`single` > `low` > `mid`) or `filter.print` (lowest first). Each account only grabs from its own `k!d` drop; skipped drops keep that account's grab ready for random server drops.

</details>
<details>
<summary><b>Chat</b> · <code>data/extensions/chat/</code></summary>

Rotates accounts from `tokens.txt` across `channels.txt` using lines from `assets/messages.txt` (typing, sending, replying, reacting, editing and deleting). Can also run standalone via `python modules/extensions/chat/main.py`.

| File | Format | Purpose |
|---|---|---|
| `tokens.txt` | `TOKEN` or `TOKEN\|SOURCE` per line | Accounts in the chat pool |
| `channels.txt` | `CHANNEL_ID` per line | Target channels |

</details>
<details>
<summary><b>Quest</b> · <code>data/extensions/quest.txt</code></summary>

Completes Discord platform quests (video, desktop play, stream, activity) over HTTP. Can also run standalone via `python modules/extensions/quest/main.py`.

```txt
# TOKEN, TOKEN|SOURCE, or captured JSON per line
TOKEN_A
TOKEN_B|firefox
TOKEN_C|discord_desktop
```

`SOURCE` is the client the token came from (`chrome`, `brave`, `edge`, `firefox`, `safari`, `opera`, `discord_desktop`, `browser`, or `auto`); lines without it fall back to `client_source` in `data/settings.json`. Mismatched sources are auto-corrected from active sessions when unambiguous to prevent invalidation.

</details>
<details>
<summary><b>Top.gg</b> · <code>data/extensions/topgg.txt</code></summary>

Votes for arbitrary bot IDs on top.gg and schedules the next run from the exact cooldown shown on the vote page.

```txt
# 1 token (or TOKEN|SOURCE) + 1 bot id per line
TOKEN_A 408785106942164992
TOKEN_B|firefox 664508672713424926
```

</details>
<details>
<summary><b>Settings</b> · <code>data/settings.json</code></summary>

Global settings shared by all modules.

```json
{
    "auto_start": false,
    "client_source": "chrome",
    "cloudflared": false,
    "captcha_solver": {
        "auto_open": false,
        "captchasonic": ["KEY_1", "KEY_2"],
        "nonecap": ["KEY_1"],
        "yescaptcha": ["KEY_1"]
    },
    "discord_webhook": {
        "url": "https://discord.com/api/webhooks/...",
        "content": "@everyone @here <@&role_id> <@user_id>"
    }
}
```

| Key | Type | Default | Purpose |
|---|---|---|---|
| `auto_start` | Boolean | `false` | Start all configured bots and extensions automatically when `main.py` launches |
| `client_source` | String | `"chrome"` | Default client identity (`chrome`, `brave`, `edge`, `firefox`, `safari`, `opera`, `discord_desktop`, `browser`, or `auto`). Can also be overridden per account via `"client_source"` in OwO/PokeMeow JSON or `TOKEN\|SOURCE` in token files |
| `cloudflared` | Boolean | `false` | Expose the web UI through a public `trycloudflare.com` link |
| `captcha_solver.auto_open` | Boolean | `false` | Pop open pending captchas automatically on any open web UI tab so browser extensions can solve them immediately |
| `captcha_solver.<service>` | List | `[]` | API keys for a [CAPTCHA SOLVER](#captcha-solver) provider (keys out of balance pause temporarily and resume once topped up) |
| `discord_webhook.url` | String | `""` | Discord webhook URL for captcha alerts |
| `discord_webhook.content` | String | `"@everyone @here"` | Mention text sent with webhook alerts |

</details>

---

## IMPORTANCE

<details>
<summary><b>Tips</b></summary>

- **Remote access**: Open `http://<IP shown in terminal>:2010` from another device on the network (or your VPS IP/domain) to control the dashboard remotely.
- **Distinct display names**: Avoid short, generic or symbol-only nicknames (`bear`, `pink`, `.,;:?!`). Reply matching checks your display name, so common names can collide with other players in shared channels.
- **Spread accounts across channels**: Putting too many accounts in one channel floods message history and slows command responses.

</details>

<details>
<summary><b>OwO</b></summary>

- **Keep inventory compact**: Large stacks of rings or dozens of item rows can push hunting gems off the first `owoinv` message so they cannot be read. Example: [assets/tips/owo_inventory.png](assets/tips/owo_inventory.png).
- **Configure `owobs` display mode**: Checklist and quest parsing require text display mode in `owobs`, as shown in [assets/tips/owo_settings.png](assets/tips/owo_settings.png).

</details>

---

## License

This project is licensed under the **Phamdat Selfbot - Educational License**. See [LICENSE](LICENSE) for details.

- Educational use only.
- Selling or commercial use is strictly prohibited.
- Credit required when referencing or borrowing code.
- Provided "as is" - the author assumes no liability for misuse or any consequences arising from use.
