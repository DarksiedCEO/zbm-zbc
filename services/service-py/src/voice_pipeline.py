"""
RR-F1b wiring - one front-desk call through the voice brain, the call summarizer and the owner-alert decision. Pure:
no clock, no network, no storage; ``service.SupportService.voice_decision`` stores the result and raises the alerts
(the route is ``POST /svc/v1/calls/voice-decision``, caller ``voice_gateway``).

``decide(call, transcript)``:
1. ``voice_brain.handle_call(call)``: the brain's record for the call (the caller's turns only).
2. The transcript (both speakers, with speech-recognition confidence) must carry exactly the brain's caller turns,
   in order; a transcript that says something else is refused (``ValueError``), so the summary and the decision are
   always about the same words.
3. ``call_summarizer.summarize(transcript, pack)`` with the pack in the summarizer's shape.
4. The alerts for the owner, as reason codes (``reasons.CODES``), most urgent first:
   - ``VOICE_EMERGENCY``: the brain heard a danger cue (911 route, "emergency" alert);
   - ``VOICE_POSSIBLE_EMERGENCY``: the brain paged after the emergency question (``possible_emergency``);
   - ``VOICE_UNREADABLE_CALL``: a caller turn could not be read (the brain's ``unreadable_turn`` alert: a gateway
     mis-decode such as U+FFFD or UTF-8 read as cp1252, an emoji, another script) and the caller then said a plain
     no (AEGIS rt-gremlin R1). This fails closed: a "No." answers a question about words nobody could read, so it
     cannot release the call. It is a page, not a CHECK NOW, and it is the same code as a refused call because it
     says the same thing to Andre: part of this call was not read, listen now. It is not
     ``VOICE_POSSIBLE_EMERGENCY`` because the brain did not take the 911 route (the caller who said no is not told to
     hang up and dial 911); the call still has its ticket and its summary;
   - ``VOICE_CHECK_NOW``: the brain did not page, but the summary is urgent or carries CHECK NOW (its broad net).
     This is defence in depth: a missed emergency is the kill condition, so the summarizer's net still reaches the
     owner even when the brain's cut let the call go on;
   - ``ESCALATION_COMPLAINT``: the brain's ``angry_caller`` alert.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import call_summarizer
import voice_brain

# a call the brain or the summarizer refused (too long, malformed, a transcript that disagrees): nobody read it, so it
# pages the owner with no content (Lane E finding LE-4: a size bound must never turn into silence)
UNREADABLE = "VOICE_UNREADABLE_CALL"
PAGE_CODES = ("VOICE_EMERGENCY", "VOICE_POSSIBLE_EMERGENCY", UNREADABLE)


@dataclass(frozen=True)
class VoiceDecision:
    """The brain's record, the owner's summary and the alert codes raised for one call."""

    record: voice_brain.CallRecord
    summary: call_summarizer.Summary
    alerts: tuple[str, ...]

    @property
    def paged(self) -> bool:
        """The owner is paged: an emergency cue, a possible emergency, or a call (or a turn of it) nobody could read."""
        return any(code in PAGE_CODES for code in self.alerts)

    @property
    def owner_alerted(self) -> bool:
        """The owner gets an urgent alert: a page or a CHECK NOW."""
        return self.paged or "VOICE_CHECK_NOW" in self.alerts


def summary_pack(pack: Optional[dict]) -> dict:
    """The brain's vertical pack in the summarizer's shape: service names with "_" for spaces, mapped to prices."""
    if pack is None:
        return {}
    return {"services": {s["service"].replace(" ", "_"): s["price_usd"] for s in pack["services"]},
            "health_sensitive": pack["health_sensitive"], "reason_categories": list(pack["reason_categories"])}


def _caller_texts(transcript: object) -> list[str]:
    """The caller turns' texts of a transcript whose every turn names exactly "caller" or "agent"."""
    if type(transcript) is not dict or type(transcript.get("turns")) is not list:
        raise ValueError("the transcript must be an object with a turn list")
    out = []
    for t in transcript["turns"]:
        if type(t) is not dict or t.get("speaker") not in ("caller", "agent") or type(t.get("speaker")) is not str:
            raise ValueError("every transcript turn names its speaker: caller or agent")
        if type(t.get("text", "")) is not str:
            raise ValueError("every transcript turn needs a text")
        if t["speaker"] == "caller":
            out.append(t.get("text", ""))
    return out


def decide(call: dict, transcript: dict) -> VoiceDecision:
    """One call: the brain's decision, the summary and the owner's alerts. Malformed input raises ValueError."""
    record = voice_brain.handle_call(call)
    if _caller_texts(transcript) != [t["text"] for t in call["turns"]]:
        raise ValueError("the transcript's caller turns are not the call's turns")
    summary = call_summarizer.summarize(transcript, summary_pack(call["pack"]))
    alerts: list[str] = []
    if "emergency" in record.alerts:
        alerts.append("VOICE_EMERGENCY")
    elif "possible_emergency" in record.alerts:
        alerts.append("VOICE_POSSIBLE_EMERGENCY")
    elif "unreadable_turn" in record.alerts:
        alerts.append(UNREADABLE)
    elif summary.urgency == "emergency" or summary.possible_emergency:
        alerts.append("VOICE_CHECK_NOW")
    if "angry_caller" in record.alerts:
        alerts.append("ESCALATION_COMPLAINT")
    return VoiceDecision(record, summary, tuple(alerts))
