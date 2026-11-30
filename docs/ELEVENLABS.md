# Using your ElevenLabs agent for calls

With `VOICE_PROVIDER=elevenlabs`, your ElevenLabs agent does the talking on every call. This app still decides **who** gets called and **when**. It handles enquiry intake and consent, the instant callback, the 10 AM to 8 PM window, DND and opt-outs, the follow-up schedule, WhatsApp, and the CRM.

```
enquiry form ─▶ this app (consent, hours, schedule) ─▶ ElevenLabs outbound call ─▶ customer
customer ─▶ your number (in ElevenLabs) ─▶ agent ─▶ asks this app "who is calling?"
after every call ─▶ ElevenLabs posts transcript + results ─▶ this app updates the lead
```

## 1. Phone number (ElevenLabs needs one)
ElevenLabs doesn't give you an Indian number. Connect one under **Phone numbers**:
- **Twilio:** import your Twilio number with its Account SID and Auth Token. ElevenLabs sets up the number's webhooks itself, so remove `/voice/inbound` from it.
- **SIP trunk:** use this for an Indian provider such as Exotel or Plivo, and set `ELEVENLABS_TELEPHONY=sip_trunk`.

Assign the number to your agent. Copy its **Phone number ID** into `ELEVENLABS_PHONE_NUMBER_ID`.

## 2. Agent settings
Run `python scripts/elevenlabs_prompt.py`. It prints the text below, filled in from `config/project.yaml`.

| Where in ElevenLabs | What to set |
|---|---|
| Agent > System prompt | Paste the **SYSTEM PROMPT** printed by the script |
| Agent > First message | `{{opening_line}}`. The app fills in a different greeting for outbound and inbound calls |
| Agent > Language | English. Add **Hindi** and **Telugu** under Additional languages |
| Agent > Voice | An Indian voice that sounds right in all three languages. Test Telugu specifically |
| Tools > System tools | Turn on **End call**, **Language detection**, and **Transfer to number**. For the transfer, use your sales manager's number in +91 format, with the condition "customer asks for a person, wants to negotiate, or has a complaint" |
| Analysis > Data collection | Add each **DATA COLLECTION FIELD** printed by the script, all of type string, with the same names |
| Security > Overrides | Turn on **Fetch conversation initiation data for inbound Twilio calls** |
| Settings > Webhooks (workspace) | **Conversation initiation webhook:** `https://shreedash.com/villa-agent/elevenlabs/initiation`, with a header secret `X-Webhook-Secret` equal to `ELEVENLABS_INITIATION_SECRET`. **Post-call webhook:** `https://shreedash.com/villa-agent/elevenlabs/post-call`, transcription type. Copy its secret into `ELEVENLABS_WEBHOOK_SECRET` |

Dynamic variables the prompt uses (the app sends all of them on every call): `opening_line`, `lead_id`, `customer_name`, `lead_source`, `budget`, `preferred_config`, `preferred_language`, `call_direction`, `site_visit_at`. In the agent's test panel, give them any sample values.

## 3. App settings (`.env` or Render)
```
VOICE_PROVIDER=elevenlabs
ELEVENLABS_API_KEY=...            # Profile > API keys, with Agents (ConvAI) permission
ELEVENLABS_AGENT_ID=...           # shown on the agent page
ELEVENLABS_PHONE_NUMBER_ID=...
ELEVENLABS_TELEPHONY=twilio       # or sip_trunk
ELEVENLABS_LANGUAGES=English,Hindi,Telugu
ELEVENLABS_WEBHOOK_SECRET=...
ELEVENLABS_INITIATION_SECRET=...
```
If Telugu doesn't sound good on ElevenLabs, set `ELEVENLABS_LANGUAGES=English,Hindi`. Telugu leads then use the built-in Twilio + Claude voice instead.

To switch back fully, set `VOICE_PROVIDER=twilio`.

## 4. Test
1. Keep `DRY_RUN=true` and submit the enquiry form. The log shows the exact request the app would send to ElevenLabs.
2. Set `DRY_RUN=false`, enquire with your own number, and take the call. Check that the lead page shows the transcript and the right status.
3. Call your customer care number from another phone. The agent should greet you as an inbound caller and can transfer you.

## Costs (ElevenLabs pricing page, November 2026)
- **ElevenLabs free plan:** 15 call minutes a month, which is about 5 calls. After that you pay $0.08 a minute (about ₹7) on pay-as-you-go or any plan. The Creator plan is $22 a month for 275 minutes; Pro is $99 for 1,238 minutes.
- **LLM:** billed at cost on top. The agent settings show the estimate per minute for the model you pick.
- **Phone calls:** your Twilio or Exotel minutes and number rental are billed by them separately, roughly ₹1 to ₹4 a minute.
- **Example:** 300 enquiries a month, 2 calls each, 3 minutes per call is about 1,800 minutes. That's about $145 (₹12,500) on ElevenLabs, plus phone charges.
