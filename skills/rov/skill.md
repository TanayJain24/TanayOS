# Skill: Purdue ROV

## Purpose
Context for agents working in `~/code/ROV`: Tanay's Purdue ROV
(underwater robotics team) work — computer vision, photogrammetry / 3D reconstruction, and
topside surface software. The ROV folder itself is NOT a git repo; it is a collection of
subprojects, two of which are git repos owned by the team org (github.com/purduerov).

## Subprojects
| Folder | Git? | What |
|---|---|---|
| `X19-Surface/X19-Surface` | yes, `purduerov/X19-Surface`, branch currently `controller-config-cameras` | Topside control station for the X-19 vehicle: Flask + Socket.IO UI, ZMQ pub/sub nodes, Protobuf telemetry, go2rtc video |
| `X18-CV/X18-CV` | yes, `purduerov/X18-CV`, `main` (has uncommitted changes) | Team CV code: rect/shape detection (`main.py`, `otsu.py`, `ratio.py`), crab detection, stereo/monocular depth, calibration, Jetson photo stream (ROS2 pkg), `model_viewer/` (Vite+React+three), `realityCapture/` (Autodesk Forge photo→3D) |
| `OpenCV/` | no | Personal scripts: depth maps (MiDaS) → point clouds → meshes (`.ply`), floor removal, photosphere / 360 viewer |
| `pngTo3DPointCloud/` | no | MiDaS depth → point cloud scripts; has its own `venv310/` (1.3 GB, don't touch) |
| `3DReconstructions/` | no | Output data (PVC, Qdoba test reconstructions) |
| `IcebergTask/image-measure-viewer` | no | Vite + React 19 + TS app for measuring objects (iceberg task) in images |
| `RealityCaptureViewer/` | no | Vite + React-three-fiber viewer for reconstructed models |
| `RealityCaptureWalkthrough/` | no | Autodesk Forge Reality Capture sample (Node/Express, `start.js`) |
| `oldRC/`, `oldRC2/` | no | Earlier reality-capture workflow attempts (Python) |
| `Images/`, `*.pdf` | no | Data/media and documents — not code |

## X19-Surface (main active code)
- Layout: `launch` + `launch.yaml` (tmux orchestrator, session `rov_x19`), `proto/telemetry.proto`,
  `scripts/{setup.sh,compile_protos.sh,install_go2rtc.sh,run.sh,stop}`,
  `src/frontend/src/app.py` (Flask app; port from `FLASK_PORT`, default 5013),
  `src/frontend/src/templates/` (Jinja + Tailwind), `src/zmq/python/messaging/`
  (publisher/subscriber wrappers, nodes), `src/zmq/python/videos/go2rtc_node.py`,
  `src/zmq/protocols/` (generated bindings — regenerate, don't hand-edit), `testing/` (hello_pub/sub).
- Commands (cwd repo root): setup `./scripts/setup.sh` (apt-based, Linux; installs system
  packages — ask first), protos `./scripts/compile_protos.sh`, run all `./launch --dev`,
  field `./launch --field`, stop `./launch --stop`. CSS: in `src/frontend`,
  `npm run dev:css` / `npm run build:css` (Tailwind 3 via npx).
- Ports: Flask 5013, go2rtc API/WebRTC 1984, RTSP 8554, WebRTC 8555, ZMQ surface-IP PUB 5556.
- No test suite or linter; `testing/` holds manual ZMQ demos.
- Target is the topside Linux laptop + Raspberry Pi (`X19-Core`); much won't run on macOS.

## X18-CV
- Python CV scripts run directly (`python main.py`, etc.); deps in `requirements.txt`
  (opencv 4.9, numpy 1.26, cadquery) and `torch-conda.yml`. No tests.
- `model_viewer/`: `npm run dev|build|preview` (Vite). `realityCapture/`: `node start.js`.
- `data/`, `local/`, crab training data are gitignored.

## Frontends outside git
- `IcebergTask/image-measure-viewer`: `npm run dev|build|lint|preview`.
- `RealityCaptureViewer`: Vite (`npm run dev|build`). `RealityCaptureWalkthrough`: `npm start`.

## Conventions
- Team repos are shared with the Purdue ROV team: keep commits small, descriptive, and on a
  feature branch; never rewrite shared history. Respect the current branch in X19-Surface.
- Python scripts are standalone tools; keep CLI paths/args explicit rather than hardcoding
  new absolute paths.

## Safety rules
- Secrets: never print, copy or commit credentials. `X19-Surface/.env`, any `.env`,
  `RealityCaptureWalkthrough/start-server.sh` and `X18-CV/realityCapture/start.js` contain or
  load Autodesk Forge client IDs/secrets — do not open them to display values, do not add
  more hardcoded keys; read credentials from env vars.
- Only `X18-CV/X18-CV` and `X19-Surface/X19-Surface` are git repos. Everything else has NO
  version control: never delete, overwrite or bulk-move files there (point clouds, meshes,
  reconstructions, images are irreplaceable outputs). Write new outputs to new filenames.
- Don't touch `node_modules/`, `venv310/`, `.venv/`, `dist/` or large data dirs.
- Don't run `scripts/setup.sh`, `install_go2rtc.sh`, apt/brew installs, or Forge API jobs
  (paid cloud processing) without explicit confirmation.
- Pushing to purduerov repos affects teammates: always ask before any push.

## Preferred agent workflow
1. Identify the subproject; `cd` into it and check whether it is a git repo
   (`git rev-parse --is-inside-work-tree`).
2. In git repos: check `git status` first — uncommitted teammate/user work may exist; don't
   discard it. Work on a branch.
3. Outside git: before editing an existing file, mention it; prefer creating a new script.
4. Verify with the lightest run possible (single image / short video), not full pipelines.
