# Handover

State of 30 December 2026. This guide covers what the room runs, how the code fits together, how a
change gets into the room & what is still open. The repository is public, so addresses, passwords and
site details are left out. They are passed on in person.

## System

Twelve Raspberry Pi 4 each drive one projector at 1280×800. A thirteenth Pi, the control Pi, runs the
website, the shared clock and the game rules. Together the projectors show one 360° picture. Each render
Pi bends, blends and colours its own part live, with its entry from the room model.

The room shows three kinds of content:

- **Films** are cropped into one clip per projector. The geometry is never baked into them.
- **Games** are Star Crew (`game:space`), Heide Kart (`game:kart`) and the helicopter (`game:heli`).
  The control Pi calculates the rules, and every render Pi draws its own section.
- **Screen sharing** (`game:screen`) shows up to four laptops, one per wall. Guests share through a
  web page, without installing anything.

## Items outside the repository

Ask the owner for these items:

- `site.json` with all addresses, for the project folder
- the root password of the Pis, the website's admin password and the projector logins
- the room backup, with one archive per Pi (it contains passwords and keys)
- the packed helicopter landscape, 28 files with about 308 MB in total
- `heath-360.rgb`, the background for screen sharing
- the workshop folder with the sources of that landscape
- write access to this repository

Keep the rest under `diagnostics/`. Git ignores that folder and `site.json`.

`site.json` is the only place for addresses. The tools, the iPad apps and the Pis take them from there.
`site.example.json` shows the format, and the README section "Room addresses" explains each entry. After an
address change, edit the file and run `tools/room_site.py apply`. No program needs an edit.

The workshop folder also holds old one-off scripts. Do not run them. Some install outdated code in the
room, and some change the calibration.

## Walls and directions

| Wall | Projectors | Direction in games | Half width |
|---|---|---|---|
| Front | 1, 2, 3 | 180° | 39.5° |
| Right | 4, 5, 6 | 270° | 50.5° |
| Back | 7, 8, 9 | 0° | 39.5° |
| Left | 10, 11, 12 | 90° | 50.5° |

Every game starts on the front wall. `TURN` in `control-node/live_game.py` sets that direction, and a test
compares it with the saved room. The long walls are curtains, the short ones are solid. The picture reaches
from about 7.8° above eye level to 17.6° below it, so nothing straight below a viewer is visible.

Black on these walls is a mid grey with about 13 to 15 % of the light of white. Dark scenes sink into it.
Choose bright, saturated colours, and judge them in the room.

## Code

| Part | Files |
|---|---|
| Website, show control, API | `control-node/controller.py`, `control-node/web/` |
| Room model and its history | `control-node/roommodel.py` |
| Check before each start | `control-node/room_gate.py`, `projector_link.py`, `room_devices.py` |
| Game loop, 60 steps a second | `control-node/live_game.py` |
| Rules of the games | `control-node/space_game.py`, `kart_game.py`, `heli_game.py` |
| Permanent best lists | `control-node/leaderboard.py` |
| German wall texts | `control-node/wall_language.py` |
| Controllers and pairing | `control-node/gamepad.py`, `bluetooth_pads.py`, `web/pad.html` |
| Screen sharing | `control-node/screen_share.py`, `share_page.py`, `render-node/screen_scene.py` |
| Drawing on the projectors | `render-node/agent.py`, `gl_pipeline.py`, `*_scene.py` |
| Code used on both sides | `shared/` |
| Room addresses | `site.json`, `shared/site_config.py`, `tools/room_site.py` |

### Interface of a game

`GAMES` in `live_game.py` lists all games. The loop calls these methods on the rules:

- `control(player, **sticks)` for each controller, then `step(dt)`
- `state()`, a small JSON dictionary for the projectors, with the wall texts in `texts`
- `news()` for the website, `leave(player)` when a controller disappears

It also reads `phase`, `crew`, `demo` and `board`. Rules contain no network code & no drawing code, so a test
runs a whole round in seconds.

On the render side, a scene inherits from `GameScene` in `space_scene.py`. `agent.py` picks the scene by name
in `_open_game`. A scene draws a flat section of the panorama, and `gl_pipeline.py` puts it onto the wall.

### Heide Kart courses

Each Pi paints the eleven courses once and keeps them in `/var/cache/immersive/heide-<hash>`. The hash covers
`heide_track.py`, `heide_themes.py` and everything in `heide_scene.py` before `class HeideScene`. A change there
makes all twelve Pis paint again. `HeideScene` has to stay the last class in its file.

### Helicopter

`heli_game.py` holds four rescue missions, crashes and the sightseeing flight. `heli_scene.py` draws the
landscape, `heli_things.py` draws everything the missions add, and `heli_trees.py` lists the visible trees
in a second process.

The landscape is real terrain from the open data of the Lower Saxony survey office (LGLN, CC BY 4.0). Trees and
sky come from Poly Haven (CC0). Keep the LGLN credit wherever the game is published.

The packed files belong in `/var/lib/immersive/heli`. Each render Pi needs all 28. The control Pi needs only
`heights.f32` and `trees.f32`. Screen sharing reads `heath-360.rgb` from the same folder. `tools/screen-share/prepare_heath.py`
makes it from a panorama photo. For work on a computer, set `IMMERSIVE_HELI_DIR` to a local copy. The tests build
their own small country and need none of these files.

`tools/heli/pack.py` turns baked pictures into the packed files. The scripts that download the survey data and
bake the pictures in Blender are in the workshop folder.

## Tests

The tests need Docker, but no room and no Pi.

```bash
docker build -t immersive-test -f tests/Dockerfile .
docker build -t immersive-browser-test -f tests/browser.Dockerfile .
docker run --rm -v "$PWD:/workspace" immersive-test python3 -m pytest -q -p no:cacheprovider tests
docker run --rm -v "$PWD:/workspace" immersive-browser-test python3 -m pytest -q -p no:cacheprovider tests/test_browser.py tests/test_share_page.py
```

The second image builds on the first. The kart and space tests play whole rounds and take longest.
Tests that need a missing tool or a private file are skipped.

## Installation of a change

`tools/rollout_runtime.py` packs the code, copies it to all 13 Pis, compares every file and restarts the
services. If one Pi fails, it puts the previous version back on all of them.

```bash
python3 tools/rollout_runtime.py
python3 tools/rollout_runtime.py --activate-staged
```

Stop the show before the first command, because both stop with an error while one runs. The first command only
copies and checks. The second one switches over. The tool installs code only; films, the landscape and the calibration stay as they are. It
needs `sshpass` and expects it at the Homebrew path of an Apple Silicon Mac.

Start a game from the website or with this request.

```bash
curl -X POST 'http://<control-pi>:8080/api/play?media=game:heli'
```

`GET /api/status` answers with `off`, `starting`, `ready`, `playing` or `error`.

## Calibration and backup

`room/room-model.json` is the approved calibration of 29 December 2026. The overlaps, the corners and the grey
correction are right. Do not recalculate it, and do not clear it. The README section "Saved room and restore"
explains how to put it back and how to restore a whole Pi.

The room backup is older than the helicopter missions and the front wall fix. After a restore, install the
current code again. Make a new backup before the next larger change.

## Open work

- **Room addresses.** The control Pi does not have the code that reads `site.json` yet. Until the next installation
  it takes the Node-RED address from its room model. Install first, then run `tools/room_site.py --yes apply`.
- **Helicopter.** No person has played the missions to the end yet, so times and crash rules are untested. Cockpit
  and sound are missing. Tents & sheep are simple shapes without textures.
- **Screen sharing.** Browsers warn about the self-signed certificate. A certificate and a fixed
  address would fix that. Safari, Edge and Windows are untested.
- **Guest network.** Port 8080 of the control Pi must not be reachable for guests.
- **Remote control.** Node-RED needs buttons for the games and for sharing.
- **Films.** The control Pi should split uploaded 360° films itself. Today a computer does it with
  `tools/media-library/`.
- **Updates.** Signed updates from GitHub are planned. `immersive-updater.service` fails at the moment.
- **SD card image.** The last built image is older than the installed code, and Bluetooth was installed on the Pis afterwards.
- **Calibration.** Repeating it still takes manual steps.
