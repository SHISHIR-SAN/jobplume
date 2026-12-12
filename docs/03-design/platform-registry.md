# Platform registry (AI annotation / task work)

## Why this is a separate subsystem

Annotation and AI-training work is **not a job feed**. It is **onboarding-gated**:
you complete an assessment once, get approved, and then pick up work continuously.
Polling it like a job board produces almost nothing useful.

So it gets its own two-part model:

1. **Registry** — every platform, with onboarding status.
2. **Poller** — checks known platforms for new roles/projects.

## Registry schema (`config/platforms/*.yaml`)

```yaml
- name: outlier
  company: Scale AI
  careers_url: https://outlier.ai/careers
  apply_url: https://outlier.ai/apply
  ats_type: custom
  pay_model: hourly
  pay_range_usd: [15, 50]
  regions: [worldwide]
  test_required: true
  onboarding_status: applied        # not_started|applied|test_sent|approved|active|rejected
  poll: jsonld                      # jsonld | rss | yaml | manual
  notes: "Assessment ~40 min. Pays weekly."

- name: dataannotation
  company: DataAnnotation.tech
  careers_url: https://www.dataannotation.tech/
  apply_url: https://www.dataannotation.tech/workers
  pay_model: hourly
  pay_range_usd: [20, 40]
  regions: [US, CA, UK, AU, NZ, IN]
  test_required: true
  onboarding_status: not_started
  poll: manual
```

## Seed list (expand to 60–80)

| Platform | Fit | Pay model | Notes |
|---|---|---|---|
| Turing | current | hourly/project | try to move to a different project |
| Outlier (Scale) | direct | hourly | high volume |
| DataAnnotation.tech | direct | hourly | assessment gate |
| Mercor | direct | hourly/project | AI interview |
| Alignerr (Labelbox) | direct | hourly | assessment |
| Handshake AI | direct | hourly | expert data |
| Surge AI | direct | hourly/project | RLHF / red team |
| Invisible Technologies | direct | hourly | ops + AI data |
| Appen Connect | high | hourly/task | large India footprint |
| Telus Digital / AI | very high | hourly | online data analyst, ads assessor |
| Welocalize / Welo Data | very high | hourly | search quality rater |
| RWS TrainAI | high | hourly | linguist / rater |
| OneForma (Pactera) | high | task | rater + annotation |
| Innodata | high | project | India ops |
| Sama | medium | hourly | India + Kenya |
| Toloka | medium | task | global |
| Centific | medium | project | |
| iSoftStone | medium | project | |
| Shaip / Macgence / Cogito | medium | project | India vendors |
| Clickworker | low | task | filler |
| Prolific | low | study | side income |
| Amazon MTurk | low | task | last resort |

## Onboarding tracker (dashboard)

A checklist, not a feed:

```
PLATFORM            STATUS        NEXT ACTION                    PAY
Outlier             applied       wait for assessment invite     $15–50/h
DataAnnotation      not_started   take assessment (40 min)       $20–40/h
Telus               test_sent     complete exam by 2026-12-20    —
Appen               approved      complete profile                —
Mercor              applied       AI interview pending           —
```

Dashboard actions: `Mark applied`, `Mark test sent`, `Mark approved`, `Add note`,
`Open application`.

**The value here is completeness, not automation.** 15–20 approved platforms is a
materially better income floor than any number of job-board alerts, and no scraper
can do the assessments for you.

## Poller

For each platform with `poll != manual`:

| `poll` | Method |
|---|---|
| `jsonld` | fetch `careers_url`, run the JSON-LD extractor |
| `rss` | parse feed |
| `yaml` | use `config/portals/<name>.yaml` |
| `manual` | never polled; shown in the checklist only |

Poll frequency: **daily**, low volume (< 30 requests/day total). These sites are
small and sensitive to load — be conservative.

## Integration with the main pipeline

- Platform job postings enter the normal flow (gates, scoring, tiers) — they are
  not special-cased.
- The registry additionally contributes **onboarding reminders**: if
  `onboarding_status == not_started` and the platform matches the domain, it appears
  in the weekly digest footer as a checklist item, not as a job card.
- Hourly work is tagged `pay_model: hourly` so the pay gate uses hourly bounds.

## Research protocol

The seed list above was compiled from public sources. When expanding:

1. Prefer platforms with an **external job posting** or a **public careers page**.
2. Record the **application URL**, not just the homepage.
3. Note whether an assessment is required — that is the real gate.
4. Never add a platform that requires payment to join.
5. A one-time manual review of community discussion is acceptable for *discovery*
   of platform names, but individual Reddit posts are never treated as job data
   (ADR-007).

## Acceptance criteria

- ≥ 40 platforms in the registry.
- ≥ 12 with `onboarding_status in (approved, active)`.
- Every platform has `apply_url`, `pay_model`, `regions`, `test_required`.
- Dashboard renders the checklist sorted by "highest expected pay × not yet
  onboarded".
