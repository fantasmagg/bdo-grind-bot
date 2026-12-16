# BDO Grind Bot

A grind bot for **Black Desert Online** that works only from what it sees on screen. It follows a recorded route by reading the **minimap**, fights at the spots you mark, and looks around to finish off anything left nearby. Everything is calibrated and controlled from a **graphical interface**, with no need to touch the code. There is also a **phone panel** with the live map, lap stats and start, pause and stop buttons.

> ⚠️ **Important notice.** Using bots goes against the Black Desert Terms of Service and can get your account banned. This project is published **for educational purposes only**, as an example of computer vision (OpenCV) applied to a game. Use it at your own risk; the authors are not responsible for bans or any other problems.

> 🌎 The interface is in Spanish. Button and tab names below are shown as they appear in the app, with the English meaning next to them.

![Live route map](docs/img/mapa.png)

## What it does

- **Follows a recorded route using the minimap.** It works out where it is by comparing the minimap with snapshots of each point (OpenCV ORB) and walks or runs to the next point.
- **Arrives precisely at fight spots.** Each point learns on its own where to release the sprint so the character stops right on top of it without overshooting.
- **Fights and cleans up.** At each fight spot it uses your skill rotation, checks the minimap in front and behind, and only hits what is right next to it. It never chases.
- **Gets itself unstuck.** If it gets stuck on a rock or a fence, it tries both sides and learns a "free passage" for next time.
- **Has an HP safety check.** It reads your HP number; if it drops, it looks around and throws one hit.
- **Takes micro-pauses** like a person would (picking up loot) and uses them to look around.
- **Counts the items mobs drop** (optional, with OCR): how many you have, how many per lap and how many per hour.
- **Keeps statistics** for every lap, every arrival and every time it gets stuck.

## 🧪 Testing

What I'm testing right now in this version. Once something is confirmed in game, it moves to "My bot".

### 🎥 Video: calibrating the bot

[![Calibrating the bot](https://img.youtube.com/vi/wlt-3lbi7G0/hqdefault.jpg)](https://youtu.be/wlt-3lbi7G0)

| What | Status | Notes |
| --- | --- | --- |
| In-game calibration (F7, F7 and F6 to save, with beeps) | 🟡 testing | |
| HP number found automatically when marking the bar by its ends | 🟡 testing | |
| 🗑 Delete button for each calibration | 🟡 testing | |
| Cancel a route recording or camera-turn calibration halfway through | 🟡 testing | |
| Route recording that doesn't break when moving fast | 🟡 testing | |

Status: 🟡 testing · ✅ works · ❌ fails

## ✅ My bot (tuned and calibrated)

How it runs for me, already tuned. Use it as a reference; your numbers will change depending on your class, your route and your gear.

### 🎥 Video: the bot running

[![The bot running](https://img.youtube.com/vi/2doe8yLctH8/hqdefault.jpg)](https://youtu.be/2doe8yLctH8)

| | |
| --- | --- |
| Area | Gahaz Bandit's Lair |
| Class | Striker |
| Route | 38 points, 24 of them fight spots |
| Movement | Always sprints with Shift; learns at each point where to release the sprint |
| Fight-spot skill | "Daños colaterales" (Spanish client name, right click), 1 per spot |
| On arrival | Checks in front and behind (180°) and only hits what is right next to it; never chases |
| Micro-pauses | Every 8–20 hits, 1.5 to 2 s, looking around |
| HP safety check | If HP drops, looks around and throws 1 hit |
| Time per lap | ≈ 2:05 (median of 213 laps on 2026-12-15; fastest 1:45) |
| Fights per lap | ≈ 24 |

## Requirements

- Windows 10 or 11.
- [Python 3.11 or 3.12](https://www.python.org/downloads/). When installing, check **"Add python.exe to PATH"**.
- Black Desert in **windowed** or **windowed fullscreen** mode, preferably with the **minimap fixed with north up** (not rotating with the camera).

## Installation

1. Download the project (**Code → Download ZIP**) and unzip it.
2. Double-click **`Abrir interfaz.bat`** ("open interface").
   - It asks for administrator rights. They are needed because the game runs as administrator and otherwise ignores the bot's key presses.
   - The first time, it installs what it needs on its own (`requirements.txt`).
   - It creates your `config.json` from `config.ejemplo.json`.

## First steps (all from the interface)

The **Calibrar** (Calibrate) tab has a "Primeros pasos" (first steps) checklist that shows what is still missing.

![Calibration](docs/img/calibrar.png)

1. **HP bar and minimap.** At the top of the card, choose what you are marking (it starts with the HP bar). With the game in front: **F7** on the top-left corner, **F7** on the bottom-right corner and **F6** to save. It beeps at each step and, after saving, moves on to the minimap by itself, so you don't need to go back to the interface. If you make a mistake, press **F7** again to start that box over. For the HP bar, marking its two ends (left and right) with full HP is enough: the bot finds the HP number (`3716 / 3716`) used by the safety check above the bar on its own.
2. **Check what it sees.** Turn on the live view. It should show only the minimap, with mobs marked.
3. **Calibrate the camera turn.** Find open ground, press the button and then **F8** in game.
4. **Record the route.** Go to the start, press the button and, in game:
   - **F6**: first point (after that, points are saved automatically every few meters).
   - **F5**: **fight** spot.
   - **F9**: finish and save. End near the start to close the loop.
5. **Skills.** In the **Habilidades** (Skills) tab, press **🎹 Grabar teclas** (record keys) and press the key or combination (for example, `Shift + right click`). With **▶ Probar** (test) you see it in game after 3 seconds.
6. Press **💾 Guardar** (save).

Optional:
- **Item counter** (step 5): same as above, with F7, F7 and F6.

## Usage

- **F8** in game: start or pause. **F9**: stop. The buttons at the top of the interface do the same.
- **Mapa** (Map): the route seen from above, the character live and the point it is heading to. Click a point to see its data, turn it into a fight spot or a walking point, or erase what it learned.
- **Ajustes** (Settings): every `config.json` option by section, with explanations for the important ones. Changes apply immediately.
- **Estadísticas** (Statistics): lap times, average, best lap and a chart.
- **Log (right side):** everything the bot does, color-coded. It is also saved to `estadisticas/consola_YYYYMMDD.log`.

| Skills | Statistics |
|---|---|
| ![Skills](docs/img/habilidades.png) | ![Statistics](docs/img/estadisticas.png) |

## Phone panel

**📱 Celular** (phone) button: scan the QR code with your phone, which must be on the **same Wi-Fi** as the PC. From there you can see the status, the lap, the average, the map with the character and the log, and you can start, pause or stop. The link includes a key so nobody else on the network can use it.

<img src="docs/img/celular.png" width="300" alt="Phone panel">

**If the phone can't open the page:**

- Open it with **Chrome or Brave**. Some Firefox for Android setups won't open it.
- Mark your network as **private** and open the port in Windows Firewall. In PowerShell as administrator:
  ```powershell
  Set-NetConnectionProfile -NetworkCategory Private
  New-NetFirewallRule -DisplayName "BDO Grind Bot 8765" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Private
  ```

**Phone notifications (optional):** install the free [ntfy](https://ntfy.sh) app, subscribe to a topic with a hard-to-guess name and enter it in **Ajustes → remoto → ntfy_tema**. You get a notification if the bot stops on its own.

## How it works (under the hood)

| File | What it does |
|---|---|
| `gui.py` | Interface (customtkinter): map, skills, calibration, settings, statistics, log. |
| `bot.py` | The bot: navigation, fights, per-point learning and statistics. It also runs from the console (`python bot.py --help`). |
| `vision.py` | Minimap vision: localization with ORB and an affine transform, red mob dots, camera heading from the view cone. |
| `hpnum.py` | Tells whether HP is full by comparing the shape of the "current / max" digits. |
| `objetos.py` | Item counter with OCR (RapidOCR, works offline). |
| `remoto.py` | Small web server for the phone panel and ntfy notifications. |
| `config.ejemplo.json` | Starting configuration; the interface creates `config.json` from it. |

Everything the bot generates while you use it (`config.json`, `ruta/`, `estadisticas/`, captures) **is not uploaded to git**: it is listed in `.gitignore`.

Note: I’ve only tested this with the Fighter class. I could test it with other classes, but it will take some time since I don’t have many classes at a high enough level.


## License

[MIT](LICENSE).
