"""Speech-to-text stage (call transcription).

This is the production stage that sits *in front of* the transcript loader
(assumption A3, §8 of the system design). It turns call audio into the
**diarized-turns JSON** that ``load_transcripts`` already consumes — same
keys (``call_id``, ``occurred_at``, ``duration_minutes``, ``turns``), plus
``start``/``end`` per turn and an ``stt_model_version`` for attribution. The
loader is unchanged: STT just produces its input.

Two backends implement the same interface, mirroring ``llm.py``:

* ``AzureSpeechBackend`` — production path. Submits Azure AI Speech batch
  transcription with speaker diarization and maps the result to turns.
* ``MockSTTBackend`` — deterministic offline stand-in so the pipeline runs
  and is testable without audio or credentials. There is no real audio in the
  PoC, so it echoes each call's ``reference_turns`` and assigns synthetic
  timestamps; it exists to exercise the contract, not to transcribe anything.

Because the output is written back as JSON in the transcript-fixture shape,
``load_transcripts`` picks it up with no code change — which is the whole
point of A3.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional, Protocol

from pydantic import BaseModel, Field

from .. import config


class STTError(RuntimeError):
    pass


class AudioCall(BaseModel):
    """One recorded call queued for transcription."""

    call_id: str
    audio_uri: str  # blob / recording-API location the backend reads
    title: Optional[str] = None
    occurred_at: str = ""
    duration_minutes: Optional[float] = None
    language: Optional[str] = None  # None => let the backend auto-detect
    # PoC only: the utterances a real STT engine would recover from the audio.
    # The mock echoes these (there is no audio to transcribe); Azure ignores them.
    reference_turns: list[dict] = Field(default_factory=list)


class STTBackend(Protocol):
    name: str
    model_version: str

    def transcribe(self, call: AudioCall) -> list[dict]: ...


# --------------------------------------------------------------------------
# Azure AI Speech backend (production path)
# --------------------------------------------------------------------------

class AzureSpeechBackend:
    """Azure AI Speech batch transcription with speaker diarization.

    Kept behind this one class exactly as ``ClaudeBackend`` isolates the LLM:
    swapping to self-hosted Whisper + ``pyannote.audio`` touches only this file.
    Requires ``AZURE_SPEECH_KEY`` (and region); it is the deployed path, not
    exercised by the offline test suite.
    """

    name = "azure-speech"
    model_version = "azure-speech-batch-v3.2"

    def __init__(self, region: str | None = None):
        self.region = region or config.AZURE_SPEECH_REGION

    def transcribe(self, call: AudioCall) -> list[dict]:
        try:
            import azure.cognitiveservices.speech as speechsdk  # lazy: mock path has no dep
        except ImportError as exc:  # pragma: no cover - production dependency
            raise STTError(
                "azure-cognitiveservices-speech is not installed; "
                "the offline pipeline uses MockSTTBackend"
            ) from exc

        # Production flow (submit batch job with diarizationEnabled, poll,
        # then map each recognized phrase to a turn). Left unimplemented in the
        # PoC because it needs credentials + real audio; the mapping target is
        # the same dict shape MockSTTBackend returns below.
        raise STTError(
            f"AzureSpeechBackend.transcribe not wired for '{call.call_id}' in the PoC; "
            "configure Azure AI Speech and implement the batch-transcription call"
        )


# --------------------------------------------------------------------------
# Deterministic mock backend (offline demos / CI)
# --------------------------------------------------------------------------

class MockSTTBackend:
    """Echoes each call's ``reference_turns`` with synthetic timestamps.

    Diarization and transcription are simulated: speaker labels are passed
    through (in production, diarized ``Speaker N`` labels get mapped to roles),
    and ``start``/``end`` are spread across ``duration_minutes`` in proportion
    to each turn's word count so downstream code sees realistic offsets.
    """

    name = "mock-stt"
    model_version = "mock-stt-v1"

    def transcribe(self, call: AudioCall) -> list[dict]:
        turns = call.reference_turns
        if not turns:
            return []

        weights = [max(len((t.get("text") or "").split()), 1) for t in turns]
        total_words = sum(weights)
        span = (call.duration_minutes or (total_words / 150.0)) * 60.0  # ~150 wpm fallback

        out: list[dict] = []
        cursor = 0.0
        for turn, words in zip(turns, weights):
            length = span * (words / total_words)
            out.append(
                {
                    "speaker": turn["speaker"],
                    "text": turn["text"],
                    "start": round(cursor, 2),
                    "end": round(cursor + length, 2),
                }
            )
            cursor += length
        return out


def default_backend() -> STTBackend:
    """Azure when configured, otherwise the offline mock."""
    if config.azure_speech_configured():
        return AzureSpeechBackend()
    return MockSTTBackend()


# --------------------------------------------------------------------------
# Stage entry points
# --------------------------------------------------------------------------

def transcribe(calls: list[AudioCall], backend: STTBackend | None = None) -> list[dict]:
    """Transcribe audio jobs into diarized-call dicts (the loader's input shape)."""
    backend = backend or default_backend()
    out: list[dict] = []
    for call in calls:
        turns = backend.transcribe(call)
        record: dict = {
            "call_id": call.call_id,
            "occurred_at": call.occurred_at,
            "duration_minutes": call.duration_minutes,
            "turns": turns,
            "stt_model_version": backend.model_version,
        }
        if call.title is not None:
            record["title"] = call.title
        out.append(record)
    return out


def write_transcripts(calls: list[dict], path: Path) -> Path:
    """Persist diarized-call dicts as the JSON ``load_transcripts`` reads."""
    path.write_text(json.dumps(calls, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_audio_jobs(path: Path) -> list[AudioCall]:
    """Read a queue of audio jobs (PoC fixture shape)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [AudioCall(**job) for job in raw]
