---
name: immersive-room
description: Working rules for the immersive-pi projection room. Use before changing code, adding or changing a game, testing, installing on the Pis, touching the calibration, or contributing to this repository.
---

# Working on the immersive room

Read `docs/HANDOVER.md` first. It explains the system, the walls, the code and the installation. This file
holds the rules and the steps.

## Fixed rules

1. **The repository is public.** Never commit addresses, passwords, keys, guest names, photos of the room or
   site details. Addresses belong in `site.json` and nowhere else. Other private files belong under `diagnostics/`.
2. **The calibration is approved.** Never clear, recalculate or overwrite it. If the picture is in the wrong
   place, check the code first.
3. **The room is in use.** Before installing or stopping anything, check that nobody is playing and tell the
   people there. Never switch the projectors off without being asked.
4. **All projectors are treated alike.** A fix for one projector has to work for all twelve.
5. **Guests get no questions.** They see the walls, the controllers and a remote. Nothing may wait for a
   confirmation, and no guest may reach the control website.
6. **Games run on the Pis alone.** A computer may prepare pictures in advance. It is never needed for playing.
7. **Films stay unbent.** Crop them for each projector. The Pis do the rest live.
8. **Best lists are permanent.** Never delete or shorten them.

## Steps for a change

1. Create a branch from `master`.
2. Change the rules in `control-node/` and the drawing in `render-node/`. Keep them apart.
3. Add a test that fails without the change.
4. Run the tests of the parts you touched, then all tests. The commands are in the handover guide.
5. Look at the picture. Render the scene to a file and judge it before anyone sees it on the wall.
6. Measure the drawing time on a Pi 4. A computer says nothing about it.
7. Check the diff for private data with the search below.
8. Open a pull request. Say what changed, how you tested it & what you did not test.

## Adding or changing a game

- Register it in `GAMES` in `live_game.py`, in `_open_game` in `agent.py` and add its display name in
  `web/app.js`. `test_space_game.py` compares the list of games.
- Put the start and the main action on direction 180, the front wall. Never turn the picture to change that.
- Without players the game shows a demo. Pressing A joins at any time.
- Keep `state()` small. It goes to twelve Pis many times a second.
- Send positions together with speeds. The scene moves things on between two messages.
- Avoid camera shake and strong tilt. People stand inside the picture and get dizzy. The helicopter stays
  below 5° pitch and 7° roll, and a test checks it.
- Write wall texts in English capitals and add the German line to `wall_language.py`. The font has only the
  characters in `FONT` in `space_scene.py`.
- Show help only until the player has used the control once.
- Keep words suitable for children.

## Addresses

- Never write an address or a host name of the room into code, documentation or a test.
- Tools read `site.json` through `shared/site_config.py`. Use `load()` and take what you need from the result.
- A new address gets its own entry in `FIELDS`, a check, a line in `site.example.json` and a test.
- Examples use the range `192.0.2.x`, which is reserved for documentation.

## Drawing speed

- One picture has 33 ms for 30 pictures a second. Aim for less, because the Pis also receive game states and slow down when hot.
- The graphics chip has time for each pixel about once. Draw near, solid things first. Keep soft, see-through areas small.
- Let the graphics chip place many small things. Nine fires calculated in Python took 58 ms per picture. With the
  placement in the shader it was 42 ms, and the smaller picture brought it to 32 ms.
- An even 30 looks calmer than an uneven 45. A scene sets this with `refreshes = 2`.
- Do heavy work in a second process, as `heli_trees.py` does. A thread still stops the picture.

## Installing in the room

1. Run the tests, and make sure the working folder holds only what you want to install.
2. Check that nobody is playing, then stop the show.
3. Install with `tools/rollout_runtime.py`, first without `--activate-staged`, then with it.
4. Start the show. Check `GET /api/status`, the picture rate of all twelve nodes and the log of the render service.
5. Look at all four walls, or ask somebody in the room to do it. A correct status says nothing about the picture.

The SSH login is sometimes refused although the password is right. Try again a few times.

## Search for private data

Run this before each push. It prints lines that need a look. Example addresses and the ranges in
`tools/phone-capture/Config/Info.plist` are fine.

```bash
git grep -nIP '(?<![\d.])(10\.\d+|192\.168|172\.(1[6-9]|2\d|3[01]))\.\d+\.\d+(?![\d.])'
git grep -nIiP '(password|passwd|secret|token)["\x27]?\s*[:=]\s*["\x27][^"\x27{}<$ ]{3,}|BEGIN [A-Z ]*KEY'
git log master..HEAD --format='%an %ae%n%B'
```

Search the history as well when a private value was ever committed. Removing it from the newest version is not enough.

## Commits and pull requests

- Write one short line that says what changes, then the reason if it is not obvious.
- Name only people as authors. Leave out co-author lines and advertising from tools.
- Keep one topic per pull request.
- Do not commit generated files, films, recordings or landscape data.
- Do not rewrite `master`.
