---
name: Speaker label YouTube
overview: "Replace hard exclusion of dense media speech with optional speaker labels on words/segments: PhoLog density detection assigns \"YouTube\" vs \"User\", and both the PyQt GUI and Rust transcript browser display those labels."
todos:
  - id: refactor-label
    content: Refactor exclude_dense_media_speech → label YouTube/User; split segments; update process_recordings + tests
    status: completed
  - id: gui-speaker
    content: Add speaker to GUI transcript model and HTML/plain chat rendering
    status: completed
  - id: rust-speaker
    content: Add speaker to Rust model/parse/conversation UI + archive schema v2 segments.speaker
    status: completed
isProject: false
---

# Speaker labels (User / YouTube) instead of discarding media

## Decision (locked)

- **No ML diarization** in v1. Optional `speaker` on words/segments; PhoLog density detector **labels** instead of deleting.
- **Surfaces:** `.words.json` pipeline + **GUI** + **Rust browser**.
- Non-PhoLog formats: leave `speaker` unset until a real diarizer exists.

## Schema

Add optional `"speaker"` on each word and segment in the whisper-timestamped result:

```json
{
  "words": [{"text": " hello", "start": 1.0, "end": 1.3, "speaker": "User"}],
  "segments": [{"start": 1.0, "end": 3.0, "text": " hello", "speaker": "User", "words": [...]}]
}
```

Constants: `User`, `YouTube`. After labeling, **split segments on speaker changes** so each segment has a single speaker (needed for chat UI and archive).

## Pipeline (replace discard)

Refactor [`scripts/exclude_dense_media_speech.py`](whisper-timestamped/scripts/exclude_dense_media_speech.py) into labeling (keep density helpers; change the apply step):

- Rename conceptually to speaker labeling (file can become `scripts/label_media_speakers.py`, or keep the module and replace `exclude_dense_media_speech` with `label_dense_media_speakers`).
- Reuse `find_dense_media_intervals` unchanged.
- New behavior: words overlapping media intervals → `speaker="YouTube"`; other words → `speaker="User"`; rebuild/split segments; **do not drop words**.
- Meta key: `transcription_params.dense_media_speakers_labeled` (intervals + counts), not `dense_media_speech_excluded`.
- Wire in [`scripts/process_recordings.py`](whisper-timestamped/scripts/process_recordings.py): same PhoLog gate (`_should_exclude_dense_media` → rename to `_should_label_dense_media`); call label after `strip_trailing_repetition_loops`.
- Update CLI + [`tests/test_exclude_dense_media_speech.py`](whisper-timestamped/tests/test_exclude_dense_media_speech.py) for label/split assertions (personal kept + YouTube present with correct speaker).

```mermaid
flowchart LR
  ASR[ASR result] --> Strip[strip_trailing_repetition_loops]
  Strip --> Gate{PhoLog format?}
  Gate -->|yes| Label[density intervals to YouTube/User]
  Label --> Split[split segments by speaker]
  Gate -->|no| Write[write_results]
  Split --> Write
```

## GUI

[`scripts/gui/transcript_format.py`](whisper-timestamped/scripts/gui/transcript_format.py):

- Add `speaker: Optional[str]` to `WordTiming` / `SegmentTiming`.
- Load from JSON in `_load_from_json`.
- `render_html` / `render_plain`: show speaker above each bubble; style `YouTube` distinctly (e.g. muted secondary bubble / opposite alignment vs `User`).
- Untimed/SRT/VTT paths: no speaker (unchanged).

## Rust browser

- [`model.rs`](whisper-timestamped/transcript_browser_rs/src/model.rs): `speaker: Option<String>` on `Word`, `Segment`, `Utterance`.
- [`words_json.rs`](whisper-timestamped/transcript_browser_rs/src/parse/words_json.rs): deserialize optional `speaker`; when building utterances, **also split on speaker change**.
- [`conversation.rs`](whisper-timestamped/transcript_browser_rs/src/views/conversation.rs): speaker name on bubble meta; distinct fill for `YouTube`.
- Archive: bump [`SCHEMA_VERSION`](whisper-timestamped/transcript_browser_rs/src/archive.rs) to **2**, add nullable `speaker` column on `segments`. Keep words bincode layout unchanged (speaker lives on segment/utterance for archive); live JSON loads still carry per-word speaker. Migrate on open / require re-export for speaker in archives.

## Out of scope

- pyannote / WhisperX / Cohere diarization
- LSL payload speaker field
- Live streaming diarization