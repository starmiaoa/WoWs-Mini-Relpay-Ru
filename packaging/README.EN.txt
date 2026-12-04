============================================================
  WoWs-Mini-Relpay-Ru — Mir Korabley Minimap Replay Renderer
============================================================

[Download & Launch]
Three Windows release packages are available on GitHub Releases:
- Windows Installer (Recommended): WoWs-Mini-Relpay-Ru-v<version>-Setup-win64.exe
  Run the installer (supports 简体中文 / 繁體中文 / Русский / English) to set up
  Start Menu and Desktop shortcuts automatically.
- Portable Archives (No Install): WoWs-Mini-Relpay-Ru-v<version>-win64.7z / .zip
  Extract the entire archive to any folder first (do not launch directly from
  inside an archive viewer), then run WoWs-Mini-Relpay-Ru.exe.

[Quick Start]
1. On launch, the app automatically detects your local Mir Korabley Live and Public
   Test (PT) installations and lists all .korablireplay files in replays/ (if not
   detected, click "Browse" in the top-right corner to choose the folder manually).
2. On first launch, the app quietly extracts maps, official icons, and localization
   data from your local game client in the background (~3-5 seconds).
3. Check the battles you want to render, or drag and drop .korablireplay files
   directly into the window.
4. Pick your export settings on the right and click "Render":
   - Resolution: standard 16:9 presets — 720p / 1K (1920x1080, default) / 2K / 4K;
   - Frame Rate: 25fps default (25 / 30 / 60 fps available; decoupled from playback
     speed so higher FPS improves smoothness without speeding up the battle);
   - Playback Speed: defaults to the upstream 20x battle speed; adjust from 0.5x
     (2x slower) to 4x (4x faster) in the "Settings" tab, where you can also switch
     UI/render language and theme.
5. Each run writes videos into a new timestamped subfolder under output/ and opens
   it automatically when finished.

[Highlights (v0.2.3+)]
- Full Mir Korabley (Lesta) 26.11.1 / 26.12.0 .korablireplay compatibility;
- Unified POV status, consumables & ribbons panel: bottom-left full-height three-tier
  colored HP bar header (live HP + ship name) flowing seamlessly into core battle
  stats, POV consumables bar (official icons, hotkeys, remaining charges, active
  countdown, and cooldown progress), and official main ribbon counters;
- Real-time bidirectional damage breakdown: bottom-right two-column live rankings
  for damage dealt per enemy and damage taken per attacker (independently toggleable
  in the "Advanced" tab);
- Accurate per-ship Radar/Hydro detection rings, crisp stroke-free minimap ship
  names, and accurate "REPLAY ENDED" handling when leaving a match early.

[Updating Game Assets, Mods & the App]
- After a major game patch: open "Settings" -> click "Resync Client Assets" (~a few seconds);
- After updating a localization mod: open "Settings" -> click "Sync Localization Only" (~1 second);
- When a new app version is released: open "About" -> click "Check for Updates",
  then click "Quick Update" to automatically download and apply the latest GitHub
  Release while preserving your local data/ cache and output/ videos.

[Project Homepage]
https://github.com/starmiaoa/WoWs-Mini-Relpay-Ru
