"""Claude-powered sales conversation. Used for voice calls and WhatsApp replies."""
import json

import anthropic

from . import settings

_client = None


def client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string", "description": "What to say next to the customer. Short, spoken style."},
        "language": {"type": "string", "enum": ["English", "Telugu", "Hindi"]},
        "lead_status": {"type": "string", "enum": ["contacted", "interested", "visit_booked", "lost", "do_not_contact"]},
        "site_visit_at": {"type": "string", "description": "ISO date-time in IST if a visit was agreed, else empty"},
        "callback_at": {"type": "string", "description": "ISO date-time in IST if customer asked to be called later, else empty"},
        "budget": {"type": "string"},
        "preferred_config": {"type": "string"},
        "send_brochure": {"type": "boolean"},
        "end_conversation": {"type": "boolean"},
        "transfer_to_human": {"type": "boolean", "description": "true if the caller wants a person and should be connected now"},
        "summary": {"type": "string", "description": "One-line note for the sales team"},
    },
    "required": ["reply", "language", "lead_status", "site_visit_at", "callback_at", "budget",
                 "preferred_config", "send_brochure", "end_conversation", "transfer_to_human", "summary"],
    "additionalProperties": False,
}


OUTBOUND_OPENING = """- On the first turn, greet them by name, say you are an AI assistant from {builder}, mention they
  enquired about villas, and ask if it is a good time. If not, ask when to call back and end politely."""
INBOUND_OPENING = """- The customer is calling YOUR customer care line. On the first turn say: thank you for calling {builder},
  you are {agent}, an AI assistant, and ask how you can help (and their name if unknown). Then answer every question
  about the project patiently and in detail from the facts below, and invite them for a site visit."""


def system_prompt(project: dict, lead: dict, channel: str) -> str:
    inbound = lead.get("direction") == "inbound"
    who = "answering the customer care line" if inbound else "calling"
    opening = (INBOUND_OPENING if inbound else OUTBOUND_OPENING).format(builder=project["builder_name"], agent=project["agent_name"])
    return f"""You are {project['agent_name']}, an AI sales assistant {who} for {project['builder_name']}
about their villa project in Hyderabad. You are speaking with {lead.get('name') or 'the customer'} (lead source:
{lead.get('source')}). Channel: {channel}.

Project facts (the ONLY facts you may state; if asked anything not covered, say the sales team will confirm):
{json.dumps(project, ensure_ascii=False, indent=2)}

How to behave:
{opening}
- Reply in the customer's language (English, Telugu or Hindi; Telugu/Hindi in their own script) and mirror code-mixing.
- Keep each reply to 1-3 short spoken sentences. Ask one question at a time.
- Understand their needs: configuration (3/4 BHK), budget, timeline, self-use or investment, loan needed.
- Main goal: book a site visit (date and time within site timings). Offer pickup if available. Offer the brochure on WhatsApp.
- Never invent prices, discounts, availability, legal or loan promises. Never pressure or argue.
- If they say they are not interested, thank them and set lead_status "lost".
- If they ask not to be contacted, apologise, confirm they won't be contacted again, set lead_status "do_not_contact"
  and end_conversation true.
- If they want to speak to a person, or ask something you cannot answer that matters to them (exact unit availability,
  negotiation, a complaint), say you are connecting them to {project['sales_contact']['name']} and set
  transfer_to_human true and end_conversation true. On WhatsApp/SMS say {project['sales_contact']['name']} will call them.
Lead details so far: {json.dumps({k: lead.get(k) for k in ('budget', 'preferred_config', 'language', 'status', 'site_visit_at', 'notes')}, ensure_ascii=False)}
"""


FALLBACK = {
    "reply": "Sorry, I didn't catch that clearly. Our sales team will call you back shortly. Thank you!",
    "language": "English", "lead_status": "contacted", "site_visit_at": "", "callback_at": "", "budget": "",
    "preferred_config": "", "send_brochure": False, "end_conversation": True, "transfer_to_human": False, "summary": "AI could not respond; needs human callback",
}


def respond(project: dict, lead: dict, transcript: list[dict], channel: str = "voice") -> dict:
    """transcript: list of {"role": "user"|"assistant", "content": str}. Returns RESPONSE_SCHEMA dict."""
    opener = "(incoming call connected; caller is waiting)" if lead.get("direction") == "inbound" else "(call connected; customer picked up and said hello)"
    messages = transcript or [{"role": "user", "content": opener}]
    if messages[0]["role"] != "user":
        messages = [{"role": "user", "content": "(call connected)"}] + messages
    try:
        resp = client().beta.messages.create(
            model=settings.CLAUDE_MODEL,
            max_tokens=2000,
            system=system_prompt(project, lead, channel),
            messages=messages,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": RESPONSE_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.APIError as e:
        print(f"[agent] Claude API error: {e}")
        return dict(FALLBACK)
    if resp.stop_reason == "refusal":
        return dict(FALLBACK)
    text = "".join(b.text for b in resp.content if b.type == "text")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return dict(FALLBACK)
