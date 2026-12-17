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

- **Python 3.9–3.13** – [python.org](https://www.python.org/downloads/).<br>
  Required for PaddleOCR-based Karuta OCR. During installation, check **Add Python to PATH**.

- **Git** – [git-scm.com](https://git-scm.com/install/windows).<br>
  Required because one dependency is installed directly from GitHub.

- **Chrome for Testing** – [googlechromelabs.github.io/chrome-for-testing](https://googlechromelabs.github.io/chrome-for-testing).<br>
  Download the build for your OS and extract its folder (e.g. `chrome-win64/`) into the project root next to `main.py` (required for top.gg voting). Reference image: [assets/tips/chrome_binary.png](assets/tips/chrome_binary.png)

- **Captcha Models** – [owo_captcha.onnx](https://github.com/realphamdat/phamdat-selfbot/releases/download/assets/owo_captcha.onnx) · [pokemeow_captcha.pt](https://github.com/realphamdat/phamdat-selfbot/releases/download/assets/pokemeow_captcha.pt).<br>
  Download the models you need from [Releases](https://github.com/realphamdat/phamdat-selfbot/releases/tag/assets) and place them in `assets/models/`.

**Get the code**

- **Download ZIP** - on the [repo page](https://github.com/realphamdat/phamdat-selfbot), press *Code* then *Download ZIP*, and extract the folder.
- **Or clone** - open a terminal anywhere:

```bash
git clone https://github.com/realphamdat/phamdat-selfbot.git
```

**Install dependencies**

Open a terminal inside the project folder and run:

```bash
pip install -r requirements.txt
```

**Add your data**

Put your settings and tokens into the `data/` folder first - this is covered in [SETUP](#setup). The tool reads these files when it starts, or you can edit them directly from the **Data** tab on the web UI.

**Run**

```bash
python main.py
```

The tool starts a local web page. Open `http://localhost:2010` in your browser to **start/stop the macro, solve captchas and edit your data**. From another device on the same network, open `http://<IP shown in terminal>:2010`.

---

## SETUP

Everything lives in the `data/` folder, split into `data/bots/` and `data/extensions/` alongside `data/settings.json` and `data/caches.json`. Edit the files, then press **Start** on the web UI - any changes saved on disk are loaded automatically. Fill a file to turn its module on, leave the sample placeholder or empty it to keep it off.

<details>
<summary><b>MODULES & MULTI-ACCOUNT</b></summary>

| Module | Kind | Path | Purpose |
|--------|------|------|---------|
| OwO | Bot | `data/bots/owo.json` | Full OwO farm (daily, quests, hunt, battle, gamble...) |
| PokeMeow | Bot | `data/bots/pokemeow.json` | PokeMeow grinder (hunt, fish, shop, daily, catchbot, vote) |
| Karuta | Bot | `data/bots/karuta.json` + `data/bots/karuta/*.txt` | Multi-account Karuta drop, analyzer-bot/OCR card selection, grab, seasonal event items, daily and vote |
| Chat | Extension | `data/extensions/chat/*.txt` | Multi-account realistic chat simulation across channels (send, reply, react, edit, delete) using lines from `assets/messages.txt` |
| Quest | Extension | `data/extensions/quest.txt` | Discord quest auto-completer |
| Top.gg | Extension | `data/extensions/topgg.txt` | Standalone top.gg voter for any bot ID |

Each module reads only its own file - list an account in each file where you want it to work.

In `owo.json` and `pokemeow.json`, each top-level key is a Discord account token - one key per account. Replace the sample `"token"` key with your real token, add another key to add an account, or delete a key to remove one.

```json
{
    "TOKEN_A": { "...": "..." },
    "TOKEN_B": { "...": "..." }
}
```

Karuta shares one config in `data/bots/karuta.json` across a pool of accounts listed in `data/bots/karuta/tokens.txt` (one token per line).

Plain-text files take one entry per line, and `#` starts a comment.

**Data types** (JSON files)

| Type | Meaning | Example |
|------|---------|---------|
| String | text, inside quotes | `"owo"` |
| Number | a number, no quotes | `12` |
| Boolean | true or false, no quotes | `true` |
| List | several values inside `[ ]` | `[1, 2, 3]` |
| Object | a nested group inside `{ }` | `{"min": 5, "max": 10}` |

**Rules to know**

- A key you leave out keeps its **default** value. A minimal account is just `"YOUR_TOKEN": {"channel": {"ids": [123456789]}}`.
- Channel lists (`ids`, `channel`) take one or more channel IDs inside `[ ]`.
- `data/settings.json` is **global** and is not keyed by token. `data/caches.json` is managed by the tool - do not edit it.

</details>
<details>
<summary><b>OwO</b> - Bot - <code>data/bots/owo.json</code></summary>

The full OwO farm: hunt, battle, daily, checklist, quests, huntbot, giveaway, boss, gems, gambling and captcha solving.

```json
{
    "YOUR_TOKEN": {
        "prefix": "owo",
        "solve_image_captcha": true,
        "solve_hcaptcha": true,
        "channel": {
            "ids": [123456789],
            "cooldown": { "min": 300, "max": 600 }
        },
        "daily": true,
        "spam": { "hunt": true, "battle": true }
    }
}
```

**Top level**

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `prefix` | String | `"owo"` | Prefix for every OwO command |
| `check_status` | Boolean | `true` | Pause the account if OwO seems offline |
| `solve_image_captcha` | Boolean | `true` | Local auto-solve on image captchas (`assets/models/owo_captcha.onnx`, still shown on web UI) |
| `solve_hcaptcha` | Boolean | `true` | Auto-solve hCaptchas via `captcha_solver` in `data/settings.json` (falls back to web UI) |
| `channel` | Object | *(below)* | Working channels and rotation timer |
| `checklist` | Boolean | `true` | Complete OwO daily and weekly checklists |
| `quest` | Boolean | `true` | Complete OwO quests |
| `vote` | Boolean | `true` | Vote OwO on top.gg |
| `daily` | Boolean | `true` | Claim the daily reward |
| `boss` | Boolean | `true` | Join guild boss battles |
| `huntbot` | Boolean | `true` | Claim huntbot rewards and submit solved passwords |
| `giveaway` | Boolean | `true` | Join giveaways |
| `spam` | Object | *(below)* | The hunt / battle / owo loop |
| `gem` | Object | *(below)* | Gem usage and double-time glitch |
| `gamble` | Object | *(below)* | Gambling games |

**channel** - rotates automatically when `ids` has more than one channel:

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `ids` | List | `[]` | Channel IDs this account can work in |
| `cooldown` | Object | `{"min": 300, "max": 600}` | Time before switching to another channel (seconds) |

**spam** - the XP loop:

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `hunt` | Boolean | `true` | Send the hunt command |
| `battle` | Boolean | `true` | Send the battle command |
| `owo/uwu` | Boolean | `true` | Send a random `owo` or `uwu` |
| `delay` | Object | `{"min": 0.5, "max": 1}` | Pause between commands (seconds) |
| `cooldown` | Object | `{"min": 15, "max": 20}` | Pause between cycles (seconds) |

**gem**:

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `use` | Boolean | `false` | Auto-use gems when active gems run out |
| `couple` | Boolean | `true` | Equip a matching set of gems together |
| `best` | Boolean | `false` | Pick the highest-tier gem instead of the lowest |
| `star` | Boolean | `false` | Also equip star gems |
| `glitch` | Boolean | `true` | Check and farm during the double-time glitch |

**gamble**:

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `lottery` | Object | `{"mode": false, "amount": 1}` | Daily lottery submission |
| `slot` | Object | *(below)* | Slot machine |
| `coinflip` | Object | *(below)* | Coin flip |
| `blackjack` | Object | *(below)* | Blackjack |
| `highlow` | Object | *(below)* | High / low |
| `delay` | Object | `{"min": 10, "max": 15}` | Pause between games (seconds) |
| `cooldown` | Object | `{"min": 30, "max": 60}` | Pause between cycles (seconds) |

Each game has a `mode` switch (default `false`) to turn it on. All games are off by default.

| Game | `mode` | `bet` | `rate` | `max` |
|------|--------|-------|--------|-------|
| slot | false | 1 | 2 | 250000 |
| coinflip | false | 1 | 2 | 250000 |
| blackjack | false | 1 | 2 | 250000 |
| highlow | false | 10 | 2 | 250000 |

For every game: `bet` is the base bet (highlow is forced to a minimum of 10), `rate` multiplies the next bet after a loss and `max` caps the bet before resetting to base. `lottery` uses `amount` (default `1`) per daily reset.

When **two or more** accounts are set up, friend quests (battle, cookie, pray, curse, action) are coordinated across your accounts automatically.

</details>
<details>
<summary><b>PokeMeow</b> - Bot - <code>data/bots/pokemeow.json</code></summary>

Grinds `;p` encounters and `;f` fishing, throws balls by rarity or Pokemon name override, restocks empty balls from the shop, claims `;daily`, runs `;cb` and solves numeric captchas locally via `pokemeow_captcha.pt` with live web UI fallback.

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

**Top level**

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `prefix` | String | `";"` | Prefix for PokeMeow commands |
| `channel` | Object | `{"ids": [], "cooldown": {"min": 300, "max": 600}}` | Working channels and rotation timer |
| `captcha` | Object | `{"solve": true, "attempt": 4}` | Local auto-solver switch (`assets/models/pokemeow_captcha.pt`) and max attempts per captcha |
| `vote` | Boolean | `true` | Vote PokeMeow on top.gg |
| `daily` | Boolean | `true` | Claim `;daily` |
| `catchbot` | Boolean | `true` | Claim and restart `;cb` |
| `hunt` | Object | `{"enabled": true, "cooldown": {"min": 8, "max": 11}}` | `;p` encounter loop |
| `fish` | Object | `{"enabled": true, "cooldown": {"min": 21, "max": 24}}` | `;f` fishing loop |
| `pokemon` | Object | `{}` | Per-Pokemon ball overrides (e.g. `{"Crystal Onix": "masterball"}`) |
| `rarity` | Object | *(below)* | Ball rules for `hunt` and `fish` |
| `buy` | Object | *(below)* | Shop restock amounts when a ball reaches `0` |

**Ball names** (always write full names, never short aliases):
`pokeball`, `greatball`, `ultraball`, `premierball`, `diveball`, `masterball`.

**rarity**:
- `rarity.hunt` keys: `common`, `uncommon`, `rare`, `super_rare`, `legendary`, `shiny`, `shiny_event`, `shiny_full_odds`.
- `rarity.fish` keys: `common`, `uncommon`, `rare`, `super_rare`, `legendary`, `shiny`, `shiny_event`, `shiny_full_odds`, `golden`.

**buy** - restock count sent to `;shop buy <id> <amount>` when a ball hits `0` (`0` disables buying that ball):

| Key | Default |
|-----|---------|
| `pokeball` | `50` |
| `greatball` | `25` |
| `ultraball` | `5` |
| `masterball` | `1` |
| `diveball` | `0` |

</details>
<details>
<summary><b>Karuta</b> - Bot - <code>data/bots/karuta.json</code> &amp; <code>data/bots/karuta/</code></summary>

Coordinates accounts from `data/bots/karuta/tokens.txt` to sync cooldowns via `k!reminders`, claim `k!daily` (`🧠 Quiz`), vote on top.gg, trigger scheduled `k!d` drops, collect seasonal event drop items, evaluate drops via dedicated analyzer bot parsers (`filter.bot: true`) or local PaddleOCR + `k!lu` (`filter.bot: false`), and route random server drops to accounts with a free grab.

**Files inside `data/bots/karuta/`**

| File | Format | Purpose |
|------|--------|---------|
| `tokens.txt` | 1 token per line | Accounts in the Karuta pool |
| `cards.txt` | `character \| series` or `series` per line | Target cards (specific character in a series, or any card in a series) |

**Config (`data/bots/karuta.json`)**

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `prefix` | String | `"k!"` | Prefix for Karuta commands |
| `vote` | Boolean | `true` | Vote Karuta on top.gg for each account |
| `daily` | Boolean | `true` | Claim `k!daily` via the `🧠 Quiz` button and submit a quiz answer |
| `grab` | Boolean | `true` | Enable card grabbing |
| `event` | Boolean | `true` | Grab seasonal event items spawned on player and server drops (no grab cooldown) |
| `channel` | List | `[]` | Channel IDs where accounts run Karuta commands and watch drops |
| `drop.enabled` | Boolean | `true` | Turn scheduled `k!d` player drops on or off |
| `drop.cooldown` | Object | `{"min": 1800, "max": 3600}` | Per-account random delay between drops (seconds) |
| `filter.bot` | Boolean | `false` | Parse drop analysis replies from `CardCompanion`, `Karibbit` and `Queen's Right Leg` instead of running OCR and `k!lu` |
| `filter.wishlist` | Number | `50` | Minimum wishlist count to grab cards outside `cards.txt` (`0` disables) |
| `filter.print` | Number | `100` | Maximum print number (`<=`) to grab when `filter.bot` is `false` (`0` disables; ignored when `filter.bot` is `true`) |
| `filter.rare_print` | Boolean | `true` | Grab cards flagged with single, low or mid print badges by analyzer bots when `filter.bot` is `true` (ignored when `filter.bot` is `false`) |

Cards are ranked in priority order: `character | series` in `cards.txt` first, `series` in `cards.txt` second, `filter.wishlist` third (highest wishlist first), and print fourth (`filter.rare_print` with `single` > `low` > `mid` when `filter.bot` is `true`, or `filter.print` with lowest print first when `filter.bot` is `false`). Each account grabs cards only from its own drop; if no card meets the criteria, the drop is skipped so its grab stays free for random server drops.

</details>
<details>
<summary><b>Chat</b> - Extension - <code>data/extensions/chat/</code></summary>

Connects accounts in `data/extensions/chat/tokens.txt` and simulates live conversations across every channel in `data/extensions/chat/channels.txt` using lines from `assets/messages.txt` - typing, sending, replying, adding or removing emoji reactions, editing and deleting recent messages. `modules/extensions/chat/main.py` can also be run standalone.

| File | Format | Purpose |
|------|--------|---------|
| `tokens.txt` | 1 token per line | Accounts rotating in the chat pool |
| `channels.txt` | 1 channel ID per line | Target channels receiving messages |

</details>
<details>
<summary><b>Quest</b> - Extension - <code>data/extensions/quest.txt</code></summary>

Completes Discord quests (watch a video, play on desktop, stream, play an activity). This is separate from the OwO `quest` key - it targets Discord's own quest system over HTTP without opening a gateway connection. `modules/extensions/quest/main.py` can also be run standalone.

```txt
# 1 token per line
TOKEN_A
TOKEN_B
```

There is nothing else to configure.

</details>
<details>
<summary><b>Top.gg</b> - Extension - <code>data/extensions/topgg.txt</code></summary>

Votes for any bot on top.gg. Unlike the per-bot `vote` option inside OwO, PokeMeow and Karuta, this file lets any token vote for any bot ID. Chrome for Testing is required.

```txt
# 1 token + 1 bot id per line
TOKEN_A 408785106942164992
TOKEN_B 664508672713424926
```

After voting (or if already voted), the exact remaining cooldown is read directly from the top.gg vote page before scheduling the next vote.

</details>
<details>
<summary><b>settings.json</b> - Global - <code>data/settings.json</code></summary>

Not keyed by token - one file for the whole tool. Optional.

```json
{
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

**captcha_solver** - controls automatic popup behavior and maps each solver service to a list of API keys (keys that run out of balance or hit quota errors enter a temporary cooldown and recover automatically when topped up):

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `auto_open` | Boolean | `false` | Automatically open pending captchas in a modal on any open tab (`/`, `/terminal`, `/data`, `/captcha`) so browser extensions or external solvers can solve them immediately |
| `<service>` | List | `[]` | List of API keys for a supported [CAPTCHA SOLVER](#captcha-solver) service |

**discord_webhook** - sends a Discord alert with a link to the captcha message when any account hits a captcha:

| Key | Type | Default | Purpose |
|-----|------|---------|---------|
| `url` | String | *(none)* | Webhook URL that receives the alert |
| `content` | String | `@everyone @here` | Mention text sent with the alert |

</details>

---

## IMPORTANCE

<details>
<summary><b>Tips</b></summary>

- **Open the web UI from another device** on the same network: `http://<IP shown in terminal>:2010`.
- **Avoid using overly short or generic names** such as "bear", "pink", ".,;:?!@#$%^&*" or similar. These names are highly likely to overlap with other players, which can confuse the system during message recognition and may even cause serious errors. Choose a distinct, clear, and uncommon name instead. A name like "Phamdat" can still work if it is not commonly used, because the system relies on the name to accurately match bot replies.
- **Do not attach too many accounts to the same channel**. Doing so can flood the message flow, reduce efficiency, and make the system less reliable. If it is unavoidable, proceed with caution and only when absolutely necessary.

</details>

<details>
<summary><b>OwO</b></summary>

- **Do not let the inventory become too large**. An overloaded inventory can trigger excessive message overflow, and the system may only recognize the first inventory message while later ones are skipped. This prevents important information from being scanned correctly. Avoid buying large quantities of rings, stacking thousands of boxes, crates, and other bulk inventory items. A case in point is [assets/tips/owo_inventory.png](assets/tips/owo_inventory.png)
- **Checklist/Quest features require the correct OWO settings**. To make checklist/quest work properly, you must configure the settings from the `owobs` command, as shown in the image at [assets/tips/owo_settings.png](assets/tips/owo_settings.png). Without this setup, the checklist/quest system may not function correctly.

</details>

---

## License

This project is licensed under the **Phamdat Selfbot - Educational License**. See [LICENSE](LICENSE) for details.

- Educational use only.
- Selling or commercial use is strictly prohibited.
- Credit required when referencing or borrowing code.
- Provided "as is" - the author assumes no liability for misuse or any consequences arising from use.
