# Skill: Racing AI (EvoRacingSim + RacingGenerations)

## Purpose
Context for agents working on Tanay's evolutionary racing projects. Two separate git repos,
same author, same design (one `Config` dataclass tree, `ai/` networks, `evolution/`
algorithms, `visualization/server.py` + `web/index.html` dashboard, `main.py` entry):

| | RacingGenerations (older) | EvoRacingSim (current) |
|---|---|---|
| Path | `PurdueSem5/RacingGenerations` | `PurdueSem5/EvoRacingSim` |
| Remote | github.com/TanayJain24/racecar-simulator | github.com/TanayJain24/evo-racing-sim |
| Sim | highway-env tracks + vectorised bicycle model (pure Python/NumPy) | TORCS 1.3.7 + SCR in Docker (arm64), UDP lock-step |
| Deps | highway-env, gymnasium, numpy, pygame-ce, matplotlib | numpy (+ Docker image) |

Both: Python 3.12, repo-local `.venv`, branch `main`, stdlib `ThreadingHTTPServer` dashboard
on http://127.0.0.1:8000 by default (they collide — use `--port` to run both).

## Shared concepts
- Algorithms (`evolution/algorithms.py` `ALGORITHMS`): `ga` (default), `map_elites`, `neat`,
  `layers` (layer evolution). Population default 100, elite 5, tournament 3,
  mutation rate 0.10 / strength 0.25.
- `config.py` holds EVERY tunable number (Physics/Sensor/Network/Fitness/Evolution/Race…);
  change behaviour there, not with magic numbers. The UI edits a live copy.
- Fitness = weighted sum in `FitnessConfig` (progress, lap bonus, time bonus, avg speed,
  crash/stuck/steering/brake penalties; EvoRacingSim adds `sector_bonus`).
- Saves are `.npz` in `saved_models/` (gitignored). Replays are deterministic given seeds.

## EvoRacingSim
- `main.py` — dashboard + trainer. Flags: `--track`, `--track-mode fixed|rotate`,
  `--algorithm`, `--population`, `--containers` (default 6), `--first-container K`
  (containers `evo-racer-K`, host ports 9100+K, lets pools coexist), `--cars-per-race`
  (≤10 ghost cars), `--laps`, `--max-time`, `--seed`, `--port` (8000),
  `--viewer-port` (noVNC 6080), `--viewer-udp` (3501), `--load saved_models/X.npz`,
  `--autosave-every N` (→ `saved_models/latest.npz`). Ctrl+C/SIGTERM removes its containers.
- `simulation/` — `client.py` (SCR protocol), `pool.py`, `evaluator.py` (in-container race
  workers, image `evo-torcs:evo`), `race.py`, `race_config.py`, `racer.py`,
  `track_geometry.py` (`TRACK_NAMES`, 38 TORCS tracks), `viewer.py` (3D GUI container
  `evo-torcs-gui`, image `evo-torcs:dev`).
- `evolution/trainer.py` — `Trainer`; `ai/` — MLP / NEAT / layered networks, `driver.py`.
- `visualization/` — `server.py`, `live.py`, `human_race.py` ("Race the AI"), `web/index.html`.
- `docker/torcs/` — `Dockerfile` (base `evo-torcs:dev`, ~15 min build), `Dockerfile.evo`
  (`FROM evo-torcs:dev` → tag `evo-torcs:evo`), `gui_race.sh`, `patches/`.
- `scripts/` — `drive_demo`, `benchmark`, `benchmark_bots.sh`, `train_smoke`, `watch_3d`
  (run as modules: `.venv/bin/python -m scripts.train_smoke --gens 5 --population 40`).
- `tests/` — pytest (`test_track_geometry.py`, `test_tuning.py`); no Docker needed.
- Gitignored runtime dirs: `shared/` (per-container TORCS race.xml), `scratch/`, `saved_models/`.
- README is partly stale: it still says `evoracing/torcs/...`; the code is now `simulation/`.
- Benchmark context: best evolved lap 46.91 s on g-track-1 vs TORCS bots 44.6–50.4 s.

Commands (cwd = repo root):
- Test: `.venv/bin/python -m pytest -q`
- Dev: `.venv/bin/python main.py` (needs Docker running and images `evo-torcs:dev` +
  `evo-torcs:evo`; starts 6 containers)
- Images: `docker build -t evo-torcs:dev docker/torcs` then
  `docker build -t evo-torcs:evo -f docker/torcs/Dockerfile.evo docker/torcs`
- No build step, no linter configured.

## RacingGenerations
- `main.py` — dashboard. Flags: `--track` (racetrack/oval/large/hairpins/technical/random),
  `--track-mode fixed|random|poet` (default random), `--difficulty 0-1`, `--algorithm`,
  `--population`, `--seed`, `--port` (8000).
- `simulation/` — `tracks.py`, `vehicle.py` (`VehicleBatch`, must match highway-env to 1e-9;
  guarded by `tests/test_vehicle_matches_highway.py`), `sensors.py`, `environment.py`.
- `evolution/` — `evolution.py` (`Race`, `Trainer`), `curriculum.py`, `poet.py`, `neat.py`,
  `map_elites.py`, `layer_evolution.py`, `population.py`, etc.
- `experiments/` — headless scripts writing to `experiments/results/<name>/` (gitignored):
  `.venv/bin/python -m experiments.curriculum_experiment --gens 150` etc. These are long runs.
- Commands: test `.venv/bin/python -m pytest -q`; dev `.venv/bin/python main.py`.
  No build, no linter.

## Conventions
- Small focused commits; subject is a plain-English sentence describing the effect
  ("Let the brain drive the gearbox: rpm + gear inputs, gear-shift output").
- Keep `config.py` the single source of tunables; keep save format backward compatible
  (`--load` of old `.npz` runs like `run2-ai-gears-44.15s.npz` must keep working).
- Batched NumPy over the population; avoid per-car Python loops in hot paths.
- Update README tables/results only from real runs; never invent benchmark numbers.

## Safety rules
- Never delete or overwrite `saved_models/*.npz` or `scratch/*.npz` (trained runs, hours of
  compute; e.g. `scratch/run2-full-backup.npz`) or `experiments/results/`.
- Docker: only remove containers you started (`evo-racer-*`, `evo-torcs-gui`); don't
  `docker system prune` or delete images (`evo-torcs:*` take ~15 min to rebuild).
- Long training/experiments (>2–3 min) or starting container pools: ask first, or use
  `scripts.train_smoke` with tiny settings.
- EvoRacingSim may have uncommitted work in the main checkout; don't discard it.
- No secrets in these repos; still never commit `.venv/`, saves, or results.

## Preferred agent workflow
1. Identify which repo the task means (TORCS/Docker/3D → EvoRacingSim; highway-env,
   POET, generalisation experiments → RacingGenerations).
2. Read `config.py` and the relevant module; mirror the existing style.
3. Run `.venv/bin/python -m pytest -q` before and after changes.
4. For dashboard changes, run `main.py --port <free port>` briefly only if asked/needed.
5. Commit on your assigned branch; ask before pushing.
