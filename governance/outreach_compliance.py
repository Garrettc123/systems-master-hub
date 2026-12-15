"""Fail-closed outreach compliance gate. Pure logic: no network, no sends.

Conservative defaults; have counsel confirm before enabling any live channel.
"""
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DNC_MAX_AGE = timedelta(days=31)

# Drafting tools mark unfinished copy with bracketed notes or template tags.
# Any of these anywhere in an email means it is not ready to send (GAR-582).
_PLACEHOLDER_TAG = re.compile(
    r"\[\s*(?:review|do\s+not\s+send|(?:insert|todo|tbd|tbc|placeholder|fill\s*in)\b)[^\]]*\]",
    re.IGNORECASE,
)
# No word boundary after "review", so "[REVIEWED ...]" stays blocked as before.
_REVIEW_TAG = re.compile(r"\[\s*(?:review|do\s+not\s+send)[^\]]*\]", re.IGNORECASE)


def _has_placeholder(text: str) -> bool:
    """Return whether text still holds a bracketed placeholder or template tag."""
    return bool(_PLACEHOLDER_TAG.search(text)) or "{{" in text or "}}" in text


@dataclass
class Contact:
    contact_id: str
    timezone: str | None = None  # Explicit timezone required for voice/SMS.
    suppressed: bool | None = None  # Unknown must fail closed.
    sms_consent_at: datetime | None = None
    sms_consent_text: str = ""
    dnc_scrubbed_at: datetime | None = None
    is_cell: bool = False


@dataclass
class Message:
    channel: str  # "email" | "sms" | "call"
    body: str = ""
    sender_postal_address: str = ""
    unsubscribe_link: str = ""
    approved_by: str = ""
    subject: str = ""  # Review-only subjects can never be dispatched.


@dataclass
class Decision:
    allowed: bool
    reasons: list = field(default_factory=list)



def _aware(value: object) -> bool:
    """Return whether a datetime is timezone-aware and has a valid offset."""
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() is not None
    )


def check(contact: Contact, msg: Message, now: datetime) -> Decision:
    """Evaluate policy without sending. Passing does not authorize dispatch."""
    if msg.channel not in {"email", "sms", "call"}:
        return Decision(False, ["unknown_channel"])
    if not _aware(now):
        return Decision(False, ["invalid_now_timestamp"])

    reasons: list[str] = []
    if contact.suppressed is True:
        reasons.append("contact_suppressed")
    elif contact.suppressed is not False:
        reasons.append("suppression_status_unknown")
    if not isinstance(msg.approved_by, str) or not msg.approved_by.strip():
        reasons.append("human_approval_missing")

    if msg.channel == "email":
        if (not isinstance(msg.subject, str)
                or _REVIEW_TAG.search(msg.subject)
                or msg.subject.lstrip().upper().startswith(("[REVIEW", "[DO NOT SEND"))):
            reasons.append("email_review_only_subject")
        if (not isinstance(msg.sender_postal_address, str)
                or not msg.sender_postal_address.strip()
                or msg.sender_postal_address.lstrip().startswith("[")):
            reasons.append("email_missing_postal_address")
        if not isinstance(msg.unsubscribe_link, str) or not msg.unsubscribe_link.strip():
            reasons.append("email_missing_unsubscribe")
        fields = (msg.subject, msg.body, msg.sender_postal_address, msg.unsubscribe_link)
        if (any(not isinstance(f, str) or _has_placeholder(f) for f in fields)
                or "[insert valid business postal mailing address" in msg.body.lower()):
            reasons.append("email_unresolved_placeholder")
    else:
        if not isinstance(contact.timezone, str) or not contact.timezone.strip():
            reasons.append("recipient_timezone_missing")
        else:
            try:
                local = now.astimezone(ZoneInfo(contact.timezone))
            except (ZoneInfoNotFoundError, ValueError, TypeError, KeyError):
                reasons.append("recipient_timezone_invalid")
            else:
                earliest = 12 if local.weekday() == 6 else 9
                if not (earliest <= local.hour < 21):
                    reasons.append("outside_calling_hours")

        if not _aware(contact.dnc_scrubbed_at):
            reasons.append("dnc_scrub_stale_or_missing")
        else:
            age = now.astimezone(timezone.utc) - contact.dnc_scrubbed_at.astimezone(timezone.utc)
            if age < timedelta(0) or age > DNC_MAX_AGE:
                reasons.append("dnc_scrub_stale_or_missing")

    if msg.channel == "sms":
        if (
            not isinstance(contact.sms_consent_text, str)
            or not contact.sms_consent_text.strip()
            or contact.sms_consent_at is None
        ):
            reasons.append("sms_prior_written_consent_missing")
        elif not _aware(contact.sms_consent_at) or contact.sms_consent_at > now:
            reasons.append("sms_prior_written_consent_invalid")

    if msg.channel == "call" and contact.is_cell:
        reasons.append("cell_call_requires_manual_review")
    return Decision(not reasons, reasons)
