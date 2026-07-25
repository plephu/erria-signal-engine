"""Source-specific loaders that normalize raw exports into domain models.

In production each loader becomes a connector (Microsoft Graph delta sync,
CRM export drop, transcript queue, market-data API poller). In the PoC they
read fixture files shaped like the real payloads.
"""

from .crm import load_crm
from .emails import load_emails
from .market import load_market_data
from .stt import AudioCall, load_audio_jobs, transcribe, write_transcripts
from .transcripts import load_transcripts

__all__ = [
    "load_crm",
    "load_emails",
    "load_market_data",
    "load_transcripts",
    "AudioCall",
    "load_audio_jobs",
    "transcribe",
    "write_transcripts",
]
