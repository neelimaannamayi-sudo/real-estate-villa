# Villa Lead Agent (Hyderabad)

An AI sales assistant for your villa project. It:

1. **Collects leads** from people who asked to hear from you: Facebook/Instagram lead ads, Google Ads lead forms, your 99acres / MagicBricks / Housing.com listing enquiries, a website enquiry form, and anyone who WhatsApps or calls you first. Each lead is saved with the consent they gave.
2. **Calls new enquiries instantly.** When someone submits your website, Meta or Google form, the agent rings them within seconds. Enquiries after 8 PM are called at 10 AM the next morning.
3. **Answers your customer care number 24x7.** The AI picks up, explains the project, answers questions, books site visits, and transfers the caller to your sales manager when they ask for a person.
4. **Follows up with each lead** using an AI voice agent (Claude + Twilio). It speaks English, Telugu or Hindi, pitches your project from `config/project.yaml`, answers questions, and **books site visits**.
5. **Keeps following up**: call after 4h, call next day, WhatsApp brochure, call, WhatsApp, call, then a monthly update for interested leads. Site-visit reminders go out automatically.
6. **Tracks the pipeline** in a simple CRM dashboard: new, contacted, interested, visit booked, visited, negotiation, won, lost, do not contact.

## Why it doesn't scrape "people searching the web"

No lawful source gives you the names and numbers of people who search Google for villas. Lists sold for that are scraped or leaked data. Calling them breaks India's **DPDP Act 2023** (penalties up to ₹250 Cr) and **TRAI's TCCCPR rules** (numbers on DND/NCPR, unregistered telemarketers can be disconnected and blacklisted).
The lawful version of the same idea is to **run ads that target people searching for villas in Hyderabad and let them leave their number**. Google Ads lead forms, Meta lead ads and portal listings do exactly that, and this agent calls them back within minutes, which is when conversion is highest.

Built-in guardrails:
- No call or message goes out without recorded consent.
- Calls only between 10 AM and 8 PM IST (configurable, TRAI limit is 9 AM to 9 PM).
- Optional NCPR/DND scrub API. If the check fails, the number is treated as DND.
- "STOP", "don't call", "call mat karo", "vaddu" and similar words opt the person out on any channel, for good.
- The agent always says it is an AI assistant and never invents prices or offers.

## Setup (about 1 hour)

1. **Install** (Python 3.11+):
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env
   ```
2. **Fill in `config/project.yaml`** with your project's name, RERA number, location, villa sizes, prices, amenities, possession date, site address and brochure link.
3. **Get keys** and put them in `.env`:
   - Claude API key: https://console.anthropic.com
   - Twilio account, an Indian voice number, and WhatsApp sender: https://www.twilio.com. (Exotel or Plivo also work; only `app/telephony.py` changes.)
   - Register your business, sender IDs and SMS/WhatsApp templates on **DLT** (Jio/Airtel/Vi portal). Required in India.
4. **Run it**:
   ```bash
   uvicorn app.main:server --host 0.0.0.0 --port 8000
   ```
   For testing, expose it with `ngrok http 8000` and set `PUBLIC_BASE_URL` to the ngrok URL. For production, deploy to Render, Railway or any VPS.
5. **Connect lead sources** (all point at your `PUBLIC_BASE_URL`):
   | Source | Where to set it | URL |
   |---|---|---|
   | Website form | Link or embed | `/enquire` |
   | Meta lead ads | Meta app > Webhooks > Page > `leadgen` (verify token = `META_VERIFY_TOKEN`) | `/leads/meta` |
   | Google Ads lead form | Lead form > Webhook integration (key = `WEBHOOK_SHARED_SECRET`) | `/leads/google` |
   | 99acres / MagicBricks / Housing.com | Export leads CSV from your listing dashboard, upload on the CRM page | `/leads/portal-csv` |
   | WhatsApp/SMS replies | Twilio number > Messaging webhook | `/messages/inbound` |
6. **Point your customer care number at the agent** (see the next section).
7. **Hosting at shreedash.com/villa-agent:** deploy this repo on Render with `render.yaml` (Starter plan with a 1 GB disk, about $7.25 a month), then set `VILLA_AGENT_URL` on the shreedash.com app. The website forwards `/villa-agent` here.
8. **Open the CRM** at `PUBLIC_BASE_URL/` (any username, password = `ADMIN_PASSWORD`). Click a lead, then "Call now with AI agent" to test.
9. Keep `DRY_RUN=true` until you've tested with your own number, then set it to `false`.

## Using an ElevenLabs agent instead

You can let your own ElevenLabs agent handle the calls and keep everything else in this app. Set `VOICE_PROVIDER=elevenlabs` and follow [docs/ELEVENLABS.md](docs/ELEVENLABS.md).

## Customer care number setup

The agent answers calls on its Twilio number at `PUBLIC_BASE_URL/voice/inbound`.

**Step 1: set up the Twilio number.** In Twilio Console, go to Phone Numbers > your Indian number > Voice Configuration. Under "A call comes in", choose Webhook, enter `https://<your app>/voice/inbound`, and select HTTP POST. Save. Calls to this number are now answered by the AI.

**Step 2: connect your existing customer care number** (pick one):
- **Advertise the Twilio number** as your customer care number. This is the simplest option, and caller ID always works.
- **Forward your existing mobile number** to the Twilio number. Dial these from the phone that holds the number:
  - All calls: `**21*<Twilio number>#`
  - Only when you don't answer within about 20 s: `**61*<Twilio number>#`. Your staff get the first chance and the AI catches missed calls.
  - Only when busy: `**67*<Twilio number>#`
  - To cancel: `##21#`, `##61#` or `##67#`
- **Landline, toll-free or IVR number** (Airtel, Jio, Tata, Knowlarity, Exotel and so on): ask your provider to forward calls, or the "sales" IVR option, to the Twilio number.

Check that forwarding passes the caller's own number. With some carriers it shows your number instead, and then the CRM can't recognise returning customers. Test with a call from a friend's phone.

**Transfer to a person:** if a caller asks for a person, or wants to negotiate or check exact unit availability, the agent connects them to `sales_contact.phone` in `config/project.yaml`. If nobody answers within 25 seconds, it promises a callback, and the lead appears in the CRM.

If you'd rather use an **Exotel** or **Plivo** number, `app/telephony.py` and the voice routes need adapting to their call-flow format.

## Running costs (rough)
- Twilio India calls (outbound or inbound): about ₹1 to ₹3 per minute. WhatsApp templates: about ₹0.8 per message.
- Claude: a 5-minute call is a few rupees with the default model. To make it cheaper or faster, set `CLAUDE_MODEL=claude-sonnet-5-5` or `claude-haiku-5-5` in `.env`.

## Project layout
```
config/project.yaml   your villa project facts (the agent only says what's here)
app/intake.py         lead sources + consent capture
app/agent.py          Claude sales conversation (voice + WhatsApp)
app/telephony.py      Twilio calls, WhatsApp, SMS
app/followup.py       follow-up cadence + scheduler (runs every 5 min)
app/compliance.py     consent, DND, calling hours, opt-out
app/db.py             SQLite CRM
app/main.py           web server, webhooks, dashboard
tests/                run with: pytest
```

This is not legal advice. Have your lawyer review the consent wording in `static/enquiry_form.html` and your ad forms.
