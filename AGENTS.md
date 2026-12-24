## Learned User Preferences

- Never add fallbacks or optional-import guards for core libraries (`phopymnehelper`, `pyphotimeline`, `phopylslhelper`, etc.); all of them are required dependencies.
- When committing, stage only the agent's own changes; other agents often have uncommitted work in the same tree.
- Prefer PyQt for desktop GUI work.
- Expose useful run scripts as ActionButtons in the `.code-workspace` files (e.g. `PhoOfflineEEGAnalysis_OnlyImportant.code-workspace`).
- Show times of day in 12-hour format with an a/p suffix (e.g. `8:55a`, `11:50p`), never 24h, in both PODM and the timeline.
- The environment must keep resolving and working on both Windows x64 and macOS arm64; platform-specific dependency fixes (uv overrides/markers) must not break the other platform.

## Learned Workspace Facts

- PhoOfflineEEGAnalysis default branch is `main`; PhoPyMNEHelper, PhoPyLSLhelper and pyPhoTimeline use `master` (no `main`). Day-to-day work happens on `develop`.
- Private behavioral routines / classification live in sibling `PhoPyBehavioralHelper` (`phopybehavioralhelper`), not in this public tree; pin via `[tool.uv.sources] phopybehavioralhelper = { path = "../PhoPyBehavioralHelper", editable = true }` (private GitHub: CommanderPho/PhoPyBehavioralHelper). Call `phopybehavioralhelper.bootstrap.ensure_loaded()` at PODM/MCP startup.
- The Offline Analysis Manager ("PODM", `run_offline_analysis_manager.py`) replaced `run_session_calendar.py`; its code lives in `src/phoofflineeeganalysis/offline_data_manager/` (session_catalog, media_catalog, computation_recipe, calendar -> pyPhoTimeline IPC handoff).
- The session catalog tracks per-computation provenance (which computations ran with which parameters), so newly added computations show up as needed for previously computed sessions.
- Per-session batch compute runs through `main_analyze_run.py` (`process_XDFs_main`); multi-step orchestration is `run_batch_pipeline.py` (default `all`: discover, media, transcripts-db, backfill, compute, binge, behavior, screen, interaction, eye, run; opt-in via `--also`: transcribe, transcripts-lsl).
- Cross-session analyses live in `src/phoofflineeeganalysis/analysis/cross_session/` (registry, cohort_runner); the Qt + Jupyter Batch Analysis Lab lives in `src/phoofflineeeganalysis/batch_lab/`.
- Webcam behavior-video analyses live in `src/phoofflineeeganalysis/behavior_video/`; screen-recording analyses live in PhoPyMNEHelper `analysis/computations/specific/screen_recording` as `SpecificComputationBase` nodes run via `ScreenRecordingRegistryHelper`, bridged by `offline_data_manager/screen_recording_analysis.py`; interaction-events live in `src/phoofflineeeganalysis/interaction_events/` (CLI `pho-interaction-events`, catalog category `InteractionEvents`, timeline env `PHO_INTERACTION_OUTPUT_ROOT`); eye-camera pupillometry lives in `src/phoofflineeeganalysis/eye_video/` (CLI `pho-eye-video`, catalog category `EyeRecordings`, timeline env `PHO_EYE_OUTPUT_ROOT`). USB EyeCam files named `CAM_epocXEyeCamUSB_*` and 176x176 EyeTrackVR IR crops are recategorized to EyeRecordings at ingest, including copies found under WebcamRecordings.
- Video catalog CLI is `pho-video-catalog` (`video_catalog_cli:main`); it resolves .mkv -> .mp4 duplicates and consolidates copies under `H:\PhoBehaviorProject\RECORDINGS` in WebcamRecordings / ScreenRecordings / EyeRecordings subfolders.
- Recorder filename datetimes are local wall-clock time while XDF times are real UTC; the calendar uses naive-as-UTC day keys (`MediaCatalog.load_videos_df` has opt-in `localize_naive`).
- FlutterEpocEEG app sessions live under `E:\Dropbox (Personal)\Apps\FlutterEpocEEG\EmotivSessions\session_<local-datetime>\recording.xdf`; every file is named `recording.xdf`, so anything keyed by bare XDF filename collides (key by full path or meas_date instead).
- The analysis artifact folder used on this machine is `F:\FastSwap\Databases\AnalysisData\MNE_preprocessed\PICKLED_COLLECTION`.
- LAN clients query pho-behavioral-server at `http://127.0.0.1:8770`; agents use pho-behavioral-mcp at `http://127.0.0.1:8765/mcp`. Start both with `scripts/launch_behavioral_servers.ps1`. Demo queries, explicit compute, and compute-as-needed with `scripts/demo_behavioral_servers.py`.
