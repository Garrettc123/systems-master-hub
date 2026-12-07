from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from governance.outreach_compliance import Contact, Message, check

CT = ZoneInfo("America/Chicago")
NOON_THU = datetime(2026, 11, 26, 12, 0, tzinfo=CT)


def ok_email():
    return Message("email", "hi", "1 Main St, Cleburne TX", "https://x/unsub", "garrett")


def test_email_allowed_with_footer_and_approval():
    assert check(Contact("c1", suppressed=False), ok_email(), NOON_THU).allowed


def test_suppressed_blocked():
    assert "contact_suppressed" in check(Contact("c1", suppressed=True), ok_email(), NOON_THU).reasons


def test_email_without_unsubscribe_blocked():
    m = ok_email(); m.unsubscribe_link = ""
    assert "email_missing_unsubscribe" in check(Contact("c1"), m, NOON_THU).reasons


def test_no_approval_blocked():
    m = ok_email(); m.approved_by = ""
    assert not check(Contact("c1"), m, NOON_THU).allowed


def test_sms_needs_consent_and_dnc():
    r = check(Contact("c1"), Message("sms", "hi", approved_by="g"), NOON_THU).reasons
    assert "sms_prior_written_consent_missing" in r and "dnc_scrub_stale_or_missing" in r


def test_sms_allowed_with_consent_and_fresh_scrub():
    c = Contact("c1", suppressed=False, timezone="America/Chicago", sms_consent_at=NOON_THU, sms_consent_text="I agree", dnc_scrubbed_at=NOON_THU - timedelta(days=5))
    assert check(c, Message("sms", "hi", approved_by="g"), NOON_THU).allowed


def test_night_blocked():
    c = Contact("c1", suppressed=False, timezone="America/Chicago", dnc_scrubbed_at=NOON_THU)
    late = datetime(2026, 11, 26, 21, 30, tzinfo=CT)
    assert "outside_calling_hours" in check(c, Message("call", approved_by="g"), late).reasons


def test_sunday_morning_blocked():
    c = Contact("c1", suppressed=False, timezone="America/Chicago", dnc_scrubbed_at=datetime(2026, 11, 29, 8, tzinfo=CT))
    sun = datetime(2026, 11, 29, 10, 0, tzinfo=CT)
    assert "outside_calling_hours" in check(c, Message("call", approved_by="g"), sun).reasons


def test_unknown_suppression_status_blocked():
    assert "suppression_status_unknown" in check(Contact("c1"), ok_email(), NOON_THU).reasons


def test_missing_email_address_blocked():
    m = ok_email()
    m.sender_postal_address = " "
    assert "email_missing_postal_address" in check(Contact("c1", suppressed=False), m, NOON_THU).reasons


def test_blank_approval_blocked():
    m = ok_email()
    m.approved_by = " "
    assert "human_approval_missing" in check(Contact("c1", suppressed=False), m, NOON_THU).reasons


def test_timezone_missing_rejected_for_call():
    c = Contact("c1", suppressed=False, dnc_scrubbed_at=NOON_THU)
    assert "recipient_timezone_missing" in check(c, Message("call", approved_by="g"), NOON_THU).reasons


def test_timezone_invalid_rejected_for_sms():
    c = Contact("c1", suppressed=False, timezone="Invalid/Timezone", sms_consent_at=NOON_THU,
                sms_consent_text="yes", dnc_scrubbed_at=NOON_THU)
    assert "recipient_timezone_invalid" in check(c, Message("sms", approved_by="g"), NOON_THU).reasons


def test_naive_now_rejected():
    assert check(Contact("c1", suppressed=False), ok_email(), datetime(2026, 11, 26, 12)).reasons == ["invalid_now_timestamp"]


def test_naive_dnc_timestamp_rejected():
    c = Contact("c1", suppressed=False, timezone="America/Chicago",
                dnc_scrubbed_at=datetime(2026, 11, 26, 12))
    assert "dnc_scrub_stale_or_missing" in check(c, Message("call", approved_by="g"), NOON_THU).reasons


def test_future_dnc_scrub_rejected():
    c = Contact("c1", suppressed=False, timezone="America/Chicago",
                dnc_scrubbed_at=NOON_THU + timedelta(minutes=1))
    assert "dnc_scrub_stale_or_missing" in check(c, Message("call", approved_by="g"), NOON_THU).reasons


def test_expired_dnc_scrub_rejected():
    c = Contact("c1", suppressed=False, timezone="America/Chicago",
                dnc_scrubbed_at=NOON_THU - timedelta(days=32))
    assert "dnc_scrub_stale_or_missing" in check(c, Message("call", approved_by="g"), NOON_THU).reasons


def test_future_sms_consent_rejected():
    c = Contact("c1", suppressed=False, timezone="America/Chicago",
                sms_consent_at=NOON_THU + timedelta(minutes=1), sms_consent_text="yes", dnc_scrubbed_at=NOON_THU)
    assert "sms_prior_written_consent_invalid" in check(c, Message("sms", approved_by="g"), NOON_THU).reasons


def test_naive_sms_consent_rejected():
    c = Contact("c1", suppressed=False, timezone="America/Chicago",
                sms_consent_at=datetime(2026, 11, 26, 12), sms_consent_text="yes", dnc_scrubbed_at=NOON_THU)
    assert "sms_prior_written_consent_invalid" in check(c, Message("sms", approved_by="g"), NOON_THU).reasons


def test_cell_call_requires_manual_review():
    c = Contact("c1", suppressed=False, timezone="America/Chicago",
                dnc_scrubbed_at=NOON_THU, is_cell=True)
    assert "cell_call_requires_manual_review" in check(c, Message("call", approved_by="g"), NOON_THU).reasons


def test_utc_scrub_same_instant_allowed():
    from datetime import timezone
    c = Contact("c1", suppressed=False, timezone="America/Chicago",
                dnc_scrubbed_at=NOON_THU.astimezone(timezone.utc))
    assert check(c, Message("call", approved_by="g"), NOON_THU).allowed


def test_email_review_only_subject_blocks_dispatch():
    m = ok_email()
    m.subject = "[REVIEW — ADDRESS REQUIRED] Garland school roof bid"
    assert "email_review_only_subject" in check(Contact("c1", suppressed=False), m, NOON_THU).reasons


def test_email_body_postal_placeholder_blocks_dispatch():
    m = ok_email()
    m.body = "Hello\n[Insert valid business postal mailing address before sending]\n"
    assert "email_unresolved_placeholder" in check(Contact("c1", suppressed=False), m, NOON_THU).reasons


def test_postal_placeholder_field_blocks_dispatch():
    m = ok_email()
    m.sender_postal_address = "[Insert valid business postal mailing address before sending]"
    assert "email_missing_postal_address" in check(Contact("c1", suppressed=False), m, NOON_THU).reasons
