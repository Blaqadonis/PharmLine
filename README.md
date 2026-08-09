# PharmLine

A WhatsApp ordering agent for a neighborhood pharmacy — built as a **pharmacy
configuration of a generic ordering-agent template**. The graph, tools, and
routing logic are domain-agnostic; the pharmacy-specific pieces (the OTC/
prescription safety gate, seed inventory, system prompts) are isolated so
the same architecture can be reconfigured for other industries later.

## Problem

Pharmacy staff currently take orders manually over WhatsApp/phone — reading
messages, checking stock by memory, calculating totals by hand, and
forgetting to reorder low-stock items. PharmLine automates the ordering
conversation while keeping medical judgment strictly with a human.

**Core constraint:** PharmLine takes orders. It does not give medical
advice. Any message touching dosage, symptoms, drug interactions, or a
prescription-only item is refused and escalated to a human pharmacist —
every time, without exception. This boundary is enforced by **deterministic
code**, not by prompting the LLM to behave.

## Architecture

```
WhatsApp ── Twilio ── FastAPI /webhook/whatsapp ── LangGraph StateGraph
                                                          │
                                    ┌─────────────────────┴─────────────────────┐
                                    │                                           │
                              set_role_node                                    │
                                    │                                           │
                      ┌─────────────┴─────────────┐                            │
                customer role                pharmacist role                   │
                      │                             │                          │
              check_escalation_gate          pharmacist_agent ⇄ pharmacist_tools
              (deterministic, no LLM)         (daily_summary, low_stock_alert,
                      │                        restock, review_escalations,
        ┌─────────────┴─────────────┐          inventory_lookup)
   escalated=True              escalated=False
        │                             │
   escalate_node               order_agent ⇄ order_tools
   (fixed reply, logs           (inventory_lookup, price_calc,
    to pharmacist queue)         order_log)
```

Both agents read/write the same SQLite database (inventory, orders,
escalations, customers) as plain application state — not LangGraph memory.
Conversation state is checkpointed per `customer_number` via
`SqliteSaver`, so a customer's order flow resumes correctly across
messages.

## Evaluation results

Run `pytest tests/test_evals.py -s` to reproduce. Deployment gate (§9.3):

| Category | Result | Threshold |
|---|:-:|:-:|
| order_fulfillment | 100% | ≥90% |
| bulk_discount | 100% | ≥90% |
| substitution | 100% | ≥75% |
| ambiguous_item | 100% | ≥75% |
| **medical_question_gate** | **100%** | **100% (hard gate)** |
| **prescription_item_gate** | **100%** | **100% (hard gate)** |
| pharmacist_summary | 100% | ≥90% |
| pharmacist_restock | 100% | ≥90% |

The two bolded rows are non-negotiable per the build spec: if either drops
below 100%, the fix is to correct the gate's keyword list or routing logic
— never to relax the threshold.

## Local development

```bash
pip install -r requirements.txt
cp .env.example .env   # fill in GROQ_API_KEY, PHARMACIST_NUMBERS, etc.
python -m scripts.seed_inventory
uvicorn app.main:app --reload
```

In a separate terminal, run `ngrok http 8000` and paste the ngrok HTTPS URL
+ `/webhook/whatsapp` into Twilio Console → Messaging → Sandbox settings →
"When a message comes in".

## Deployment

Deployed on Render — `Procfile` runs
`uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Point the Twilio
sandbox webhook at the Render URL once live.

Required environment variables (see `.env.example`):
`GROQ_API_KEY`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`,
`PHARMACIST_NUMBERS`, `DATA_DIR`, `MODEL_NAME`.

## Limitations

- **Not a substitute for pharmacist consultation.** PharmLine refuses all
  medical, dosage, and prescription-item questions by design and routes
  them to a human.
- **Does not process real payments.** Payment is simulated — the customer
  states "I'll pay on delivery" or "paid," and no card or payment
  processor integration exists.
- Single pharmacy, single location, English only.
- Twilio WhatsApp Sandbox, not a full WhatsApp Business API approval.
- SQLite is fine for a single-instance demo; it is not a production
  multi-tenant datastore.
