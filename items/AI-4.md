title: Voice-note → narrative entry
state: idea
waits_on:
due:
size:
prs:
updated: 2026-12-31T22:47:12Z

**AI-4: Voice-note → narrative entry.** Upload a voice memo (m4a/mp3/wav); transcribe via Whisper API or AWS Transcribe; feed transcript + that day's calendar events + photos to LLM to produce a narrative draft. Closes the "too tired to write" gap. Depends on: C-1 (audio transcription). Likely files: new `routers/voice.py`, `workers/transcription.py`, `workers/llm.py` (new prompt variant).
