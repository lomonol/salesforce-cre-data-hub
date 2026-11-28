# Salesforce CRE Data Hub

**Property, owner and lease data from three sources lands in Salesforce de-duplicated, and an LLM turns it into call notes, outreach drafts and answers for a broker, who approves anything the agent writes and sends every email.**

![n8n](https://img.shields.io/badge/n8n-7_workflows_+_1_agent-EA4B71) ![Salesforce](https://img.shields.io/badge/Salesforce-custom_data_model-00A1E0) ![Flows](https://img.shields.io/badge/Flows-8-00A1E0) ![LLM](https://img.shields.io/badge/LLM-extraction_and_drafting-6E56CF) ![Status](https://img.shields.io/badge/status-tested_on_synthetic_data-lightgrey)

| | |
|---|---|
| **Type** | Portfolio build (a reference implementation, not a client engagement) |
| **My role** | Sole designer and builder of every part: the Salesforce data model and security, Flows, the n8n pipelines, matching and scoring rules, the LLM steps, the agent, reports and dashboards |
| **Scale** | 7 n8n workflows (113 nodes) and 1 agent with 4 tools; 5 custom objects, plus custom fields on standard objects; 8 Flows; 3 permission sets; 12 reports and 3 dashboards |
| **Stack** | Salesforce (SFDX, Flow Builder, Named and External Credentials, External Services, duplicate rules), n8n, Google Drive, Google Sheets, Gmail, Discord, n8n Data Tables, a hosted LLM behind an OpenAI-compatible API |
| **Status** | Tested with synthetic data in a Salesforce Developer org (results below). It has not been run on real county, listing or owner data. The enrichment providers are mock tables. |
| **Results** | 290 of 290 unique parcels saved with their owners. 5 of 5 planted person-to-company links found in the listings feed, with 0 false matches. 19 of 19 answerable agent questions correct (all synthetic). |

---

## The problem
Commercial real estate brokers find prospects in county assessor exports, listing feeds and spreadsheets from other brokers. The same parcel and the same owner arrive several times, spelled differently. A person and their holding company look like two unrelated owners. Phone numbers are missing, and call notes stay in someone's head. Importing all of this by hand fills the CRM with duplicates and buries the useful signal, such as a tenant whose lease ends soon.

## Outcome
- Each parcel is keyed by its APN, each owner by a cleaned-up owner key and each lease by parcel and tenant. Sending the same data again updates records.
- A blank value from a later source does not overwrite a stored property value or remove the stored owner.
- Possible same-owner pairs become review records with a confidence score. Only the strongest person-to-company match is approved automatically; the rest go to a data team queue with a due date.
- Property rows Salesforce rejects are kept in a dead-letter table and can be replayed from a form.
- The LLM only drafts and extracts. Emails are saved as Gmail drafts to one configured address, and the agent needs approval before it creates a task.
- In a run of 40 synthetic listings, 40 of 40 owners and 40 of 40 properties were saved.

---

## Architecture

```mermaid
flowchart TB
  subgraph IN["Sources"]
    C["County CSV on Drive (weekly)"]
    L["Listings webhook"]
    S["Broker sheet (15 min poll)"]
    R["Replay failed (form)"]
  end
  IN --> I["sfcre-ingest"] --> U["sfcre-upsert: clean, fill gaps, upsert, match"]
  U --> SF[("Salesforce")]
  U --> DL[("Dead letter table")]
  DL --> R
  SF --> F["Flows: lease priority, review queue, deal checklist, quality score"]
  E["sfcre-enrich: button or nightly"] --> U
  E --> SF
  SF --> P["sfcre-prospecting: score and draft"]
  CN["sfcre-call-notes: transcript form"] --> SF
  SF --> AI["sfcre-ai-content: listing campaign and weekly summary"]
  P --> G["Gmail drafts"]
  AI --> G
  A["sfcre-broker-agent: chat"] <--> SF
  H["sfcre-error-handler"] --> D["Discord alert"]
  H --> LOG[("Integration Log")]
  LOG --- SF
```

### Stage by stage
| # | Stage | What it does | Why it is built this way |
|---|---|---|---|
| 1 | `sfcre-ingest` | Takes a county CSV every Monday at 06:00, a listings webhook, new rows in a broker sheet, or a replay of failed rows. Maps each source to one set of field names with a `batch_id`. | One trigger node per source, one shared path after mapping. |
| 2 | `sfcre-upsert` | Cleans and de-duplicates rows, fills blanks from stored values, upserts owners, properties and leases, looks for owner matches, writes the run log. | Every source goes through the same rules. |
| 3 | Salesforce Flows | Set lease priority and call tasks, assign each new review in turn with a two-day due date, apply approved reviews, create deal checklist tasks, score property data quality nightly. | Rules that must also apply to records people edit by hand live in Salesforce. |
| 4 | `sfcre-enrich` | A property button or a 01:00 schedule (20 properties) looks the owner up in provider A, then provider B, saves phone and contact, and marks the property `Enriched`, `Requested` or `Not_Found`. | The second provider is only asked when the first has nothing. |
| 5 | `sfcre-prospecting` | On weekdays at 07:00, scores every property with a known owner, takes the top N, asks the LLM for reasons and a short email, saves the score and creates a Gmail draft. | The score is a fixed formula; the LLM explains it and drafts. |
| 6 | `sfcre-call-notes` | A form takes an APN, a contact and a transcript. The LLM returns summary, outcome, next step and date. A completed task and a follow-up task are created. | Output is parsed against a schema before anything is written. |
| 7 | `sfcre-ai-content` | Hourly, for each opportunity at `Listing Signed`: writes copy, creates a campaign, adds up to 25 opted-in contacts as `Planned`, drafts the blast and marks the opportunity done. On Monday at 07:30: drafts a summary from query results and warns in Discord when API or storage limits run low. | The facts come from queries; nothing is sent. |
| 8 | `sfcre-broker-agent` | Chat agent that finds a property and its owner, reads recent activity and open deals, and creates a task after approval. | It has no edit or delete tool, and its queries are fixed. |
| 9 | `sfcre-error-handler` | Posts the failed workflow, node, message and execution link to Discord, then writes a `Failed` log record. | The alert goes first, so it still arrives when Salesforce is the thing that failed. |

---

## Deep dives

### The LLM contracts
| Step | Input facts | Required output |
|---|---|---|
| Call notes | contact, today's date, transcript | `summary`, `outcome` (`Interested`, `Not_Interested`, `Call_Back`, `No_Answer`), `next_step`, `next_step_date` |
| Prospecting | owner, lease priority, year built, last activity, quality score, score | `reasons`, `subject`, `body` |
| Listing copy | street, city, property type, building size | `flyer_text`, `email_subject`, `email_body` |

The prompts tell the model to use only the facts given. A missing follow-up date defaults to seven days ahead. If the prospecting step fails, the score is still saved with the reason `AI unavailable` and no draft is made.

### Owner matching, in code
`Find matches` compares owners in the batch with stored owners on normalised mailing street, ZIP code and phone.

| Pair | Evidence | Result |
|---|---|---|
| Person and company | same street, ZIP and phone | `Person_Link` 0.95, approved automatically, contact created |
| Person and company | same street and ZIP | `Person_Link` 0.6, assigned to the data team |
| Company and company | same street, ZIP and phone | `Owner_Match` 0.8, assigned to the data team |

Each pair has a `Review_Key__c`, so the same pair is not raised twice. Approving an owner match marks the second company as merged and moves its properties to the first; later imports follow that pointer.

### Prospect score
| Signal | Points |
|---|---|
| Hot lease / Warm lease | 40 / 20 |
| No activity in 90 days | 20 |
| Built before 1990 | 15 |
| Owner is a company | 15 |
| Quality score of 75 or more | 10 |

### Owner key
The key is the owner name in upper case, without punctuation and legal suffixes (`LLC`, `INC`, `CORP`, `CO`, `LP`, `LLP`, `LTD`, `TRUST`), joined with `-`. "Acme Holdings, L.L.C." and "acme holdings llc" both become `ACME-HOLDINGS`. A blank name becomes `UNKNOWN-OWNER`, one seeded account. Rows with no owner, no mailing address, a bad phone number or no ZIP code are saved and flagged with the reason.

### Calls from Salesforce into n8n
Both webhooks require a token header. Salesforce stores it in an External Credential and calls through the Named Credential `n8n_SFCRE`; the enrich endpoint is also registered as an External Service, so a Flow can call it without code.

---

## Decision log

### Decision 1: Upsert by external ID
- **Options:** search then create or update, or upsert on an external ID.
- **Chose:** upsert on `APN__c`, `Owner_Key__c`, `Lease_Key__c`, `Contact_Key__c` and `Batch_Id__c`.
- **Cost or safeguard:** the key rules must stay stable; they are single expressions in one place.

### Decision 2: Review records instead of automatic merges
- **Options:** merge likely duplicates during import, or record them for a person.
- **Chose:** review records, with automatic approval only for the 0.95 person link.
- **Cost or safeguard:** the queue needs someone to work it; a dashboard shows open, oldest and on-time reviews.

### Decision 3: One upsert workflow for every source
- **Options:** a pipeline per source, or one shared sub-workflow.
- **Chose:** one `sfcre-upsert`.
- **Cost or safeguard:** a change there affects every source, so it is re-tested with listings, county and enrichment inputs.

### Decision 4: Drafts and approvals, not actions
- **Options:** let the AI send and write freely, or stop at drafts and approvals.
- **Chose:** Gmail drafts only, campaign members as `Planned`, agent task creation behind approval.
- **Cost or safeguard:** a person has to finish each action.

### Decision 5: Only the owner-key duplicate rule is active
- **Options:** keep Salesforce's standard fuzzy Account duplicate rule, or rely on the owner key.
- **Chose:** the owner key. The fuzzy rule blocks API saves of different owners with similar names.
- **Cost or safeguard:** owners whose names clean to the same key become one account; the key drops only punctuation and legal suffixes.

---

## Failure modes I designed for
| What goes wrong | What happens |
|---|---|
| The same parcel or owner arrives again | Upsert on external ID updates the record. |
| A later source has blank fields | Stored property values and the owner are kept. |
| Salesforce rejects one property row | Other rows continue; the row goes to the dead-letter table and the run is `Partial`. |
| No property in an import is saved | The run is logged `Failed`, stops with an error, and the error workflow alerts. |
| Replayed rows fail again | The replay run is logged `Failed` without stopping, the old dead-letter rows are marked replayed and each failure is stored as a new row. |
| A lease row is rejected | The property is saved; the lease is not counted or dead-lettered, so check the execution log. |
| A webhook call has no token or a wrong one | Rejected with 403 before the workflow runs. |
| Provider data cannot be saved | The property stays `Requested`, not `Enriched`. |
| The LLM fails during prospecting | Score saved, no draft. |
| The LLM or Gmail fails during listing marketing | `Marketing_Done__c` stays false, so the listing is tried again. A campaign created before the failure is left in place. |
| Any scheduled or webhook run errors | Discord alert and a `Failed` log record. |

## Data model
| Object | Purpose and main fields |
|---|---|
| Account (owner) | `Owner_Key__c`, `Is_Entity__c`, `Needs_Review__c`, `Merged_Into__c` |
| Contact | `Contact_Key__c` |
| `Property__c` | `APN__c`, address, type, size, year, owner, quality score, enrich status, prospect score and reason |
| `Lease__c` | `Lease_Key__c`, tenant, dates, rent, priority |
| `Comp__c` | sale date, price, price per square foot |
| `Data_Review__c` | type, both accounts, confidence, status, assigned and due dates |
| `Integration_Log__c` | batch id, counts, status, error sample, times |
| Opportunity | property lookup, commission rate and estimate, `Marketing_Done__c` |
| Campaign | `Source_Opportunity__c` |

Access is controlled by the permission sets `CRE Broker`, `CRE Data Team` and `CRE Manager`.

## Testing and verification

**How it was tested.** All data is synthetic, generated with fixed seeds by [`samples/gen_county.py`](samples/gen_county.py) and [`samples/gen_phase23.py`](samples/gen_phase23.py). Expected matches, call-note answers and agent answers were written before the runs ([`samples/phase23/`](samples/phase23/)). Runs used a Salesforce Developer org and the model set in the exported nodes (a Nemotron model at temperature 0.2). Each live case ran once, except where a fix was re-run as noted below. Branches that cannot be forced live were run with pinned data in n8n.

**County file** (first run, then the same file again): 300 rows, 290 unique parcels.

| Measure | First run | Second run |
|---|---|---|
| Owners saved | 290 of 290 rows | 290 of 290 rows |
| Properties saved | 290 of 290 | 290 of 290 |
| Flagged for review | 18 of 18 planted problem rows (18 of 290) | 18 of 290 |
| Errors | 0 | 0 |
| New records | 290 properties, 272 accounts | 0 |
| Run time | about 3.9 minutes | |

**Leases** (bulk load of 60): 15 of 15 leases ending within 365 days got a priority and a task (5 Hot, 10 Warm).

**Listings webhook** (run 2545): 40 rows, of which 30 update stored parcels and 10 are new, planted owner pairs.

| Measure | Result |
|---|---|
| Owners and properties saved | 40 of 40 and 40 of 40, about 52 seconds |
| Differently spelled owner names that matched the stored account | 10 of 10 |
| Rows without an owner that kept the stored owner | 10 of 10 |
| Leases created from tenant rows | 12 of 12 |
| Planted person-to-company pairs found | 5 of 5 (3 auto-approved with a contact, 2 assigned) |
| False matches | 0 |

**Broker sheet** (runs 2575 and 2576, pass criteria written before reading the result): 15 new rows, picked up by the sheet poll.

| Measure | Result |
|---|---|
| Owners saved | 15 of 15 |
| Properties saved | 14 of 15; the run is `Partial` and the row with an invalid property type is in the dead-letter table |
| Planted owner pairs found | 5 of 5 (1 person-to-company at 0.6, 4 company-to-company at 0.8), all assigned with a due date |
| False matches | 0 |
| Owners or properties changed by a pair that is not approved | 0 |
| Leases created from tenant rows | 0 of 1 (see below) |

**Re-runs and replay.** Each row is one run.

| Run | Case | Result |
|---|---|---|
| 2583 and 2584 | One tenant row appended to the sheet, after the date fix | 1 of 1 lease saved with the right end date; no new property or review |
| 2581 and 2582 | Replay of the rejected row, stored twice because of the replay defect below | 2 rows in, 1 after de-duplication, rejected again as expected; both old rows marked replayed; 1 new dead-letter row; no error alert |
| 2585 | The same 40 listings again | 40 of 40 owners and properties saved; review records 13 before and 13 after; no owner changed; no new accounts, properties, leases or contacts |
| 2587 | An owner match approved, then its 2 rows sent again under the old names through the listings webhook | The moved property stayed with the surviving owner (1 of 1) and the survivor's own property was unchanged; no new account or review; the review was resolved inside its due date |

**Enrichment** (nightly run 2563): 20 properties, 11 marked `Enriched` with a phone number saved, 9 marked `Not_Found`. A separate call from Salesforce through the External Service also saved a phone number (1 of 1).

**Call notes** (runs 2533 to 2542): 10 invented transcripts.

| Field | Correct |
|---|---|
| Outcome | 10 of 10 |
| Follow-up date | 10 of 10 |
| Next step | 10 of 10 |
| Summary | 9 of 10 |

An unknown APN showed a "no property" page and created no task (1 of 1).

**Prospecting** (run 2548): 5 of 5 scores matched the formula and were saved with reasons. Gmail drafts: 0 of 5 (see below).

**Agent** (20 labelled questions): 19 of 19 answerable questions correct, including not-found cases, a quote in a street name and a refusal to delete. The 20th asked for a task, and the agent paused for approval.

**Access** (both webhooks, no token and a wrong token): 4 of 4 calls rejected with 403.

**Error handler** (a workflow made to fail): Discord alert and `Failed` log record, 1 of 1.

### What did not go perfectly
- **First listings run found a defect.** The owner upsert sent a state name field that conflicts with the org's state picklist. 30 of 40 owner saves failed, 20 stored properties lost their owner and 10 accounts lost their state. After the fix the records were restored and the same 40 rows saved 40 of 40. Figures above are from that second run.
- **First enrichment run marked properties `Enriched` without saving the phone,** because a stored state name was sent as a state code. Fixed, flags reset and run again.
- **The sheet delivered a lease date as a serial number,** so Salesforce rejected the one lease in the broker sheet run. The mapping converts serial numbers to dates, and the re-run saved the lease.
- **A rejected lease is not reported.** It is not counted in `errors`, not sampled in the run log and not dead-lettered. Fixable by routing lease results into the same failure handling.
- **The first replay stored a duplicate.** A replay whose row failed again stopped before the old row was marked replayed, giving a second dead-letter row and two alerts. A replay batch no longer stops, and the re-run is in the table above.
- **Prospecting drafts failed** because the Gmail connection had expired. The error handler raised the alert. Draft creation has been checked only with pinned data.
- **Listing marketing and the weekly summary** (`sfcre-ai-content`) have been checked only with pinned data.
- **One call summary added a detail** ("is interested") that the transcript did not state.
- **Not exercised:** the property button in the Salesforce screen, the agent's deny path, the scheduled quality-score Flow, and a live LLM parse failure.
- **Review timing:** an automatically approved review has no due date, so the within-due-date flag reads false for it.
- **Scope.** Synthetic data, one Developer org, one reviewer, single runs. A regression baseline, not production accuracy.

## Configuration and swap-ins
| What | Default here | Change it to |
|---|---|---|
| County source | Google Drive file id in the settings table | S3, SFTP or HTTP |
| Broker sheet | Google Sheet, polled every 15 minutes | Any sheet with the same headers |
| LLM | Hosted Nemotron model through an OpenAI-compatible node | Any chat model node |
| Enrichment providers | Two n8n data tables (mock) | HTTP calls to real providers |
| Alerts | Discord ids in the settings table | Slack, email or Teams |
| Drafts | Gmail drafts to `draft_to` | Another mail node, kept in draft mode |
| Prospect list size | `prospect_top_n` | Any number |
| Limit warnings | `api_warn_pct`, `storage_warn_mb` | Any threshold |

## Skills used
- **Salesforce data modelling and security**: custom objects, external IDs, duplicate rules, permission sets, public group queue
- **Flow Builder and integration**: record-triggered, scheduled and screen Flows, Named and External Credentials, External Services
- **n8n**: sub-workflows, webhooks with header auth, forms, polling triggers, dead-letter replay, error workflow
- **Data quality**: entity-name normalisation, gap filling, owner matching with a human review queue
- **LLM engineering**: schema-parsed extraction, grounded drafting, a tool-using agent with approval
- **Testing**: seeded synthetic data with planted cases, pinned branch tests, measured live runs

## Repository
| File | Purpose |
|---|---|
| `force-app/` | Salesforce metadata: objects, Flows, layouts, credentials, permission sets, reports, dashboards, rules |
| `workflows/sfcre-ingest.json` | Sources, mapping, replay |
| `workflows/sfcre-upsert.json` | Clean, upsert, match, log |
| `workflows/sfcre-enrich.json` | Owner enrichment |
| `workflows/sfcre-prospecting.json` | Scoring and outreach drafts |
| `workflows/sfcre-call-notes.json` | Transcript to tasks |
| `workflows/sfcre-ai-content.json` | Listing campaign and weekly summary |
| `workflows/sfcre-error-handler.json` | Alert and failure log |
| `agent/sfcre-broker-agent.json` | Agent instructions and tools |
| `samples/` | Generators, synthetic files and expected answers |
| `data/Account-seed.json` | The "Unknown Owner" account |

### Run it yourself
1. **Prepare the org.** Use a Developer org, tick **Marketing User** on your user, and note whether state and country picklists are on.
2. **Replace placeholders** in `force-app/`: the URL in the Named Credential (`https://your-n8n.example.com`) and `REPLACE_WITH_ORG_USERNAME` in each dashboard.
3. **Deploy** with `sf project deploy start`, by folder if a rule blocks a single deploy. Load the seed account: `sf data import tree --files data/Account-seed.json`.
4. **Set up access.** Assign the permission sets, add data team users to `CRE Data Team Queue`, and set a token value in the External Credential. Turn off the standard Account duplicate rule if it blocks API saves.
5. **Create the n8n data tables:** settings (`county_file_id`, `discord_guild_id`, `discord_channel_id`, `draft_to`, `prospect_top_n`, `api_warn_pct`, `storage_warn_mb`, `sf_instance_url`), a dead-letter table and two mock provider tables keyed by `owner_key`. Column names are in the node parameters.
6. **Import the workflows.** They are exported **inactive**. Replace every `TABLE_ID_*`, `WORKFLOW_ID_*`, `YOUR_*` and `REPLACE_ME`, re-select credentials, create the header-auth credential with the same token, and set `sfcre-error-handler` as the error workflow.
7. **Create the agent** from `agent/sfcre-broker-agent.json` and keep approval on `create_task`.
8. **Send a test listing:**
   ```bash
   curl -X POST "https://your-n8n.example.com/webhook/sfcre-listings" -H "X-SFCRE-Token: YOUR_TOKEN" -H "Content-Type: application/json" --data @samples/phase23/listings.json
   ```

### Responsible use
Outreach is drafted, never sent. Before using real owner data, check the source's terms and the rules that apply to your outreach (opt-out, postal address, CAN-SPAM, GDPR, PECR). The campaign audience skips contacts who opted out of email.

All names, addresses, phone numbers and APNs are fictional demo data. MIT licensed.
