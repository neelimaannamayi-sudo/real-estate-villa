"""Outbound calls, WhatsApp and SMS via Twilio (swap in Exotel/Plivo by re-implementing these 3 functions)."""
from xml.sax.saxutils import escape

from . import db, settings

VOICES = {  # Twilio <Say> voice + <Gather> speech language per customer language
    "English": ("Polly.Raveena", "en-IN"),
    "Hindi": ("Polly.Aditi", "hi-IN"),
    "Telugu": ("Google.te-IN-Standard-A", "te-IN"),
}


def _twilio():
    from twilio.rest import Client
    return Client(settings.env("TWILIO_ACCOUNT_SID"), settings.env("TWILIO_AUTH_TOKEN"))


def place_call(lead) -> str:
    from . import elevenlabs
    if elevenlabs.enabled_for(lead):
        return elevenlabs.place_call(lead)
    url = f"{settings.PUBLIC_BASE_URL}/voice/answer?lead_id={lead['id']}"
    if settings.DRY_RUN:
        print(f"[DRY_RUN] would call {lead['phone']} -> {url}")
        return f"dry-run-{lead['id']}"
    call = _twilio().calls.create(
        to=lead["phone"], from_=settings.env("TWILIO_CALLER_ID"), url=url,
        status_callback=f"{settings.PUBLIC_BASE_URL}/voice/status?lead_id={lead['id']}",
        machine_detection="Enable", record=False,
    )
    return call.sid


def send_whatsapp(lead, body: str) -> None:
    """Outside the 24h customer-service window WhatsApp requires a pre-approved template;
    configure templates in Twilio/Meta and map them here."""
    if settings.DRY_RUN:
        print(f"[DRY_RUN] WhatsApp to {lead['phone']}: {body}")
    else:
        _twilio().messages.create(to=f"whatsapp:{lead['phone']}", from_=settings.env("TWILIO_WHATSAPP_FROM"), body=body)
    db.log(lead["id"], "whatsapp", "out", body)


def send_sms(lead, body: str) -> None:
    """India: SMS must use a DLT-registered sender ID and template, or it will be blocked."""
    if settings.DRY_RUN:
        print(f"[DRY_RUN] SMS to {lead['phone']}: {body}")
    else:
        _twilio().messages.create(to=lead["phone"], from_=settings.env("TWILIO_SMS_FROM"), body=body)
    db.log(lead["id"], "sms", "out", body)


def twiml_say_and_listen(text: str, language: str, lead_id: int, end: bool = False, transfer_to: str = "") -> str:
    voice, lang = VOICES.get(language, VOICES["English"])
    say = f'<Say voice="{voice}" language="{lang}">{escape(text)}</Say>'
    if transfer_to:
        sorry = (f'<Say voice="{voice}" language="{lang}">Sorry, our team is busy right now. '
                 'We will call you back very soon. Thank you.</Say>')
        return (f'<?xml version="1.0" encoding="UTF-8"?><Response>{say}'
                f'<Dial timeout="25" callerId="{escape(settings.env("TWILIO_CALLER_ID"))}">{escape(transfer_to)}</Dial>{sorry}</Response>')
    if end:
        return f'<?xml version="1.0" encoding="UTF-8"?><Response>{say}<Hangup/></Response>'
    action = escape(f"{settings.PUBLIC_BASE_URL}/voice/turn?lead_id={lead_id}")
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response>'
        f'<Gather input="speech" language="{lang}" speechTimeout="auto" action="{action}" method="POST">{say}</Gather>'
        f'<Redirect method="POST">{action}&amp;silence=1</Redirect></Response>'
    )
