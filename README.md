# Optiflow

**A desktop traffic-monitoring and incident-management system for traffic personnel.**

Optiflow brings four camera feeds, vehicle detection, traffic-signal visualization, and incident records into one dashboard. It helps personnel monitor traffic, review possible collisions and red-light violations, and track incident responses. Administrators manage user access through an account-approval workflow.

Built with Python, PySide6, OpenCV, YOLO, PyTorch, and Supabase.

## Windows installer and release build

Windows builds are published from the `new-update` branch in [GitHub Releases](https://github.com/dager33x/SystemOptiflow/releases). Run `Optiflow-3.0-Setup.exe` to install the application for the current Windows user. It includes the Python runtime, CPU inference dependencies, and required model files. `Preview.cmd` opens the simulated dashboard without signing in.

The installer is preconfigured for the shared Supabase project using its public anon key (never a service-role key), so group members use the same database. SMTP credentials and incident records are not included. Packaged app logs and records are saved under `%LOCALAPPDATA%\SystemOptiflow`. See [Windows setup](packaging/README-WINDOWS.txt).

To rebuild on Windows with Python 3.12 and the application dependencies installed, install `requirements-build.txt` and Inno Setup 6, then run `build.bat`. Set `OPTIFLOW_BUILD_PYTHON` or `INNO_SETUP_COMPILER` if the tools are installed outside their standard locations. The build performs an offline executable check, then writes `dist/Optiflow-3.0-Setup.exe`, a portable ZIP, and `dist/SHA256SUMS.txt`. The installer uses CPU inference and is unsigned.

## Key features

- **Four-camera monitoring** — Use webcams, video files, network streams, or simulated traffic sources.
- **Vehicle detection and signal management** — Detect supported vehicle classes and run adaptive signal timing with emergency-vehicle priority in the application.
- **Red-light violation alerts** — Configure a visible stop line for each camera and flag tracked vehicles crossing it during the application's red phase.
- **Incident review** — Mark possible collisions as Confirmed, False detection, or Needs investigation, with a note and retained evidence.
- **Response tracking** — Move incidents through Pending → Acknowledged → Responding → Resolved, recording who acted, when, and why.
- **Notifications and records** — Receive visual alerts and sound chimes, search incident and violation history, and export records to CSV or PDF.
- **Account approval** — New users verify their email and wait for an administrator to approve or reject access.

## Getting started

Use Python 3.12 on Windows. Run these commands from the folder containing `app.py`:

```powershell
python -m venv .venv-pyside6
.\.venv-pyside6\Scripts\python.exe -m pip install -r requirements.txt
```

Create a local `.env` file beside `app.py`:

```ini
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_KEY=your-project-key
SMTP_SERVER=smtp.gmail.com
SMTP_PORT=587
SENDER_EMAIL=your-sender@gmail.com
SENDER_PASSWORD=your-gmail-app-password
```

For a fresh database, review and run [unified_schema.sql](unified_schema.sql) in Supabase SQL Editor and provision an approved, active administrator. For an existing installation, apply the [user-approval migration](migrations/20260930_user_approval.sql) and [incident-workflow migration](migrations/20260930_incident_workflow.sql). Incident review and response actions require the workflow migration.

Keep `opti-model.pt` and `yolo26n.pt` beside `app.py`; detector weights are loaded locally. The pretrained YOLO26 nano detector displays cars, trucks, buses, motorcycles, bicycles, and people. Pedestrians are displayed and tracked but do not contribute to vehicle queue counts. The specialist pipeline uses the `emergency vehicle` and `accident` classes from `opti-model.pt`. The specialist runs independently at image size 640, with a 35% confidence threshold for accident and emergency vehicle predictions. Accepted fresh predictions are available from the first observation: no repeated-frame delay, stationary-region rule, or YOLO26 vehicle context is required. The `non-accident` class is hidden and cannot veto an accepted accident prediction. Invalid boxes, stale results and source-generation mismatches are still rejected; repeated reports for the same accident region are suppressed. Lower thresholds can increase false positives. Confidence scores are model outputs, not measured accuracy. Retain the supplied `checkpoints/dqn/` weights for the adaptive controller.

You can also double-click `../start_optiflow.bat`. The launcher checks the virtual environment first and falls back to the project-local portable Python at `../.runtime/python312` when available. This local runtime was added because the existing virtual environment pointed to a missing Python installation; it is excluded from Git.

```powershell
.\.venv-pyside6\Scripts\python.exe app.py
```

To explore the simulated dashboard without login or database writes:

```powershell
.\.venv-pyside6\Scripts\python.exe app.py --preview
```

## Upload videos for four cameras

On **Traffic Live Camera**, click **Upload videos for four cameras…**. Choose a local video for North, South, East, and West, then click **Load videos**. You can also use **Upload video…** below an individual camera to change only that panel. Blank rows keep their current source.

Each selected file is checked for readable video before any camera changes. Valid videos start automatically, play at their recorded speed with preview frames sampled as needed, and loop independently, including when the same file is used in multiple panels. Unsupported or damaged files show an error and keep the current feeds. MP4, AVI, MKV, MOV, M4V, WMV, WebM, and MPEG files can be selected; playback depends on the file's codec.

AI detection processes the footage when enabled in Settings. Settings also lets you restart a video, return to a USB/network camera or simulation, and adjust each stop line. Logged-in sessions remember the video paths, so keep the files in the same location. Files are read from your computer; they are not uploaded to a cloud service. Preview mode does not save source preferences.

## Scope and limitations

Vehicle and emergency detection use the two small local traffic models at 416-pixel input. Vehicle results are published before the larger specialist model runs; accident and pedestrian checks run less frequently and have their own result/evidence channel. Four high-frame-rate files use bounded decoder threads and at most about 30 preview frames per second. Each camera shows its measured AI update rate and result age; processing speed depends on CPU load.

Emergency priority starts from the first fresh ambulance detection. The controller gives a yellow warning and an all-red interval before granting the emergency lane exclusive green, then clears through yellow/all-red before resuming the paused countdown. Confirmed review candidates are logged to Accident Reports with duplicate suppression by camera, source generation and incident region. Specialist boxes appear directly on the camera view without confirmation insets. These are application signals, not physical traffic-light controls.

Use **Stop line…** below a camera to set the road boundary and travel direction. Left/right-moving traffic needs a vertical line; down/up-moving traffic needs a horizontal line. An uncalibrated line can miss crossings. Red-light records use the signal stamped on the detection frame.

YOLO26 person detections use a separate invisible vertical boundary at exactly 50% of each camera's width, spanning top to bottom. The center of a person's box must move from left to right or right to left across the boundary to create a **Jaywalking** violation with a captured evidence image. Diagonal crossings count too, regardless of signal color. The recorder consumes original YOLO results independently of display optical flow and tolerates up to ten seconds between detections on slower multi-camera systems. Stationary people and small boundary jitter do not trigger it; each continuous matched person is recorded once. The boundary is never drawn on the camera or evidence image. Camera changes reset crossing history.

Normal vehicle boxes are drawn on the live feed. Image-feature tracking updates their positions between model predictions and compensates for model delay using recent video frames. Tracks expire when image features are lost, the source changes, video loops, or a vehicle is not reconfirmed within 3.5 seconds. Emergency priority still requires fresh classifier observations and retains its two-second capture-age limit. Accident and ambulance detections appear directly on the camera view. See the [four-camera live verification](REALTIME_VERIFICATION.md) for measured tracking and inference rates, regression checks, and remaining limitations.

Uncalibrated stop lines now watch both crossing directions. **Stop line…** also offers horizontal or vertical lines restricted to one direction. Crossings use tracked vehicle identities and the signal recorded on each live frame. A vehicle already beyond the line when first detected, mere box overlap, and a crossing on green do not create a red-light record.

Accident alerts use `opti-model.pt` independently of YOLO26 vehicle detections. Only newly confirmed regions create reports. Duplicate suppression uses the incident's region, camera and generation for 30 seconds, so an unrelated accident elsewhere in a camera is not blocked by an earlier report. Alerts remain review candidates rather than confirmed crashes or severity assessments.

An independent temporal collision check is also enabled (`enable_collision_motion_detection`). It checks relative closing movement and new contact, including rear-end and moving-versus-stationary approaches. It then requires fresh localized stopping evidence. For an incoming vehicle that disappears into a previously stationary truck, an observed approach and persistent expansion of the target box can produce a review candidate; the pre-existing stationary truck alone cannot confirm impact. Camera changes, long gaps and large scene cuts reset contact history. The older `enable_motion_incident_alerts` heuristic remains disabled. Actual-image replay through YOLO, application state and local persistence captured three scenes in `asd.mp4.mp4`: the car collision around 17.4 seconds, parked-truck impact around 39.8 seconds, and overturned dashcam vehicle around 54.5 seconds. Other single-vehicle, barrier, low-light or sparse-detection scenes are still not reliably covered. These clips are regression examples, not a general accuracy benchmark.

Community accident weights are available, including [Enos-123/traffic-accident-detection-yolo11x](https://huggingface.co/Enos-123/traffic-accident-detection-yolo11x). Its epoch61 checkpoint was evaluated locally on sampled frames; it missed the car collision and flagged a parked truck before impact, so it is not installed as a replacement.

Combined evidence can also confirm a contact while vehicles are still moving: after an observed closing approach and new box contact, at least two of sudden deceleration, abrupt direction change and accident-model support must coincide with three continuing-contact observations spanning at least 0.4 seconds. Model support must come from the same camera and generation, within 1.5 seconds of the traffic observation, and overlap the contact region. Supporting classifier candidates do not enter vehicle counts or emergency signal control. Overlap plus a classifier hint without a motion change is insufficient. Incident descriptions list the triggering evidence; these remain **Possible collision** review records with screenshots rather than guaranteed crash classifications.

Red-light checks use the application's signal state, not recognition of an external traffic light. In each camera's settings, place the stop line on the actual road boundary and choose the travel direction. Down/up uses a horizontal line; left/right uses a vertical line. The tracker needs observations on both sides during the same red phase and retains a track for up to four seconds between detections. A vehicle first seen beyond the line is not sufficient evidence of a violation. For repeatable testing, choose the original video file with the camera's Video control; a webcam pointed at a phone screen adds glare, blur, and display artifacts. Detection quality depends on camera placement, calibration, footage, and hardware; this repository does not establish field accuracy or physical traffic-signal integration.

New incident and violation records, including evidence images, are saved locally before a background upload is attempted. Uploaded records are deduplicated in the history; the local backup survives a database outage. Failed uploads and historical local records are retained on the computer; there is no automatic retry/sync of those records. Authentication uses the application's custom users table; database access policies need review before deployment. Keep `.env`, credentials, and private incident evidence out of the public repository.

## Project structure

```text
dashboard/
├── controllers/   # Application actions and workflow coordination
├── models/        # Data, database access, detection, and traffic logic
├── views/         # PySide6 screens and widgets
├── services/      # Camera capture, inference, and background tasks
└── utils/         # Configuration and shared helpers
assets/            # Logo, interface assets, and alert sounds
migrations/        # Database updates
tests/             # Automated checks
app.py             # Application entry point
```
