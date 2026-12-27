# True Stretched Toggle

Switch your desktop between native and stretched resolution with one key, for NVIDIA GPUs on Windows. Made for playing stretched in games like VALORANT, Counter-Strike and Fortnite without digging through the NVIDIA App every time.

![True Stretched Toggle window](screenshot.png)

Press **F12** to go stretched. Press it again to go back to native.

## What it does

- Changes your desktop to the resolution and refresh rate you picked
- Sets NVIDIA scaling for you, so the image fills the screen instead of showing black bars:
  - Mode: **Full-screen**
  - Scaling device: **Display** by default, or **GPU**
- Lets you bind any key, key combo or mouse side button
- Can stretch only while you are in a game and go back to native when you alt-tab or quit
- Can start with Windows, start minimized and play a sound when it switches
- Remembers all your choices
- Goes back to native when you close it

## Download

Get `TrueStretchedToggle.exe` from the [latest release](../../releases/latest) and run it. Python is not needed.

The exe is not code-signed, so Windows SmartScreen may warn about an unknown publisher. If you would rather not run it, use the source below.

## How to use

1. Open the app and pick a resolution under **Switch to**. 1440x1080 is the default if your driver offers it.
2. Pick a **Refresh rate**, or leave it on **Highest available**.
3. Leave **Scale on** set to **Display**. Try **GPU** if the picture does not fill the screen.
4. To change the hotkey, click the hotkey button and press a new key.
5. Press the hotkey. Keep the window open or minimized while you play.

Your choices are saved in `%APPDATA%\TrueStretchedToggle\settings.json`, so they stay when you move or update the app.

### Options

| Option | What it does |
|---|---|
| Only in game | Stretches while a listed game is focused and returns to native when you leave it. The hotkey pauses and resumes this |
| Start with Windows | Opens the app when you sign in. If you move the exe, open it once so Windows gets the new location |
| Start minimized | Opens in the taskbar instead of on screen |
| Play a sound when switching | Plays the Windows alert sound on each switch |

VALORANT, CS2 and Fortnite are in the game list already. To add another, open the game, click **Games** and pick it from the list.

**Only in game** works best with windowed fullscreen. Exclusive fullscreen games may minimize when the desktop resolution changes.

Before deleting the app, turn off **Start with Windows**.

### In your game

The app changes the desktop, not the game's own settings. Start with one of these:

- **Windowed fullscreen / borderless:** the game follows the desktop resolution. Set the aspect ratio option to **Fill** if there is one, as in VALORANT.
- **Exclusive fullscreen:** the game sets its own resolution. Pick the same stretched resolution in the game's video settings.

Which one works depends on the game and can change with updates. Some games or competitive modes limit stretched resolutions or add black bars themselves, and this app cannot override that.

## Missing a resolution?

The list shows what your driver offers. Create a custom resolution in the NVIDIA App or NVIDIA Control Panel, then restart this app.

## Troubleshooting

| Problem | Fix |
|---|---|
| Hotkey does nothing in game | If the game runs as administrator, run this app as administrator too |
| F12 also takes a Steam screenshot | Change the hotkey in this app or in Steam |
| Black bars | Check the game's display mode and aspect ratio settings above, set your monitor's own menu to full/wide instead of aspect or 4:3, or change **Scale on** |
| Stuck on the stretched resolution | Reopen the app and press the hotkey, or restart your PC |

## Limitations

- Works on the primary display only, and it must be connected to the NVIDIA GPU
- "Native" means the resolution saved in Windows display settings

## Is it safe with anti-cheat?

The app does not read, change or inject into any game. It uses the Windows display API and NVIDIA's driver API, checks whether your hotkey is pressed and, for **Only in game**, looks up the name of the focused program in the Windows process list. It has not been reviewed or approved by any game or anti-cheat company, so use it at your own risk.

## Run from source

Needs Windows, an NVIDIA driver and Python 3.8 or newer. There are no packages to install.

```powershell
pythonw res_toggle.pyw
```

To print your display status and test the resolutions without changing anything:

```powershell
python res_toggle.pyw --check
```

To build the exe:

```powershell
pip install pyinstaller
python -m PyInstaller --onefile --windowed --name TrueStretchedToggle --icon icon.ico --add-data "icon.ico;." res_toggle.pyw
```

## License

[MIT](LICENSE)

---

Not affiliated with NVIDIA, Riot Games, Valve or Epic Games.
