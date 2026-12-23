---
name: Exclude YouTube speech
overview: Add a PhoLog-only post-transcription filter in whisper-timestamped that drops sustained high-density speech (YouTube/media) while keeping short sparse personal-log utterances, using the same postprocess pattern as trailing-repetition stripping.
todos: []
isProject: false
---

# Exclude dense media speech from PhoLog transcripts:Detect YouTube-like speech by sustained word density and remove it from PhoLog transcripts after ASR, before writing outputs. Personal logs stay: short sparse bursts (typically 1–2 sentences). Media goes: dense speech sustained for 5+ minutes.## ApproachSliding-window density over word timestamps (not segment text alone). Cohere often emits one giant segment; word-level timing is required.- Flatten words `(start, end, text)` from `result[