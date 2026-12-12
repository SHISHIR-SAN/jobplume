# Title taxonomy and the parser

## The core idea

**Never enumerate titles. Parse them.**

Employers write `[seniority modifier] [function head] [domain qualifier]` in
endless combinations. A list of known strings always loses. A parser wins.

```
"Assistant Manager – Client Success (AI Data)"
   └── seniority: assistant_manager
   └── function:  customer_success
   └── domain:    ai_data_annotation
```

## The three vocabularies

### 1. Seniority modifiers (`config/taxonomy/seniority.yaml`)

```yaml
bands:
  lead_manager:
    label: "Lead / Manager"
    tokens: [lead, team lead, teamlead, manager, asst manager, assistant manager,
             deputy manager, team manager, head, supervisor, sme, principal,
             staff, chief, director]
  senior:
    label: "Senior"
    tokens: [senior, sr, sr., snr, experienced, specialist, iii, iv]
  mid:
    label: "Mid"
    tokens: [executive, analyst, associate, consultant, officer, engineer, ii]
  entry:
    label: "Entry"
    tokens: [junior, jr, trainee, intern, internship, fresher, graduate,
             apprentice, i, entry level]
```

**Matching is longest-token-first.** `assistant manager` must beat `manager`, and
`team lead` must beat `lead`. Sort tokens by descending length before building the
regex.

### 2. Function heads (`config/taxonomy/functions.yaml`)

Function heads are **stems**, matched as prefixes so `annotat` covers annotator,
annotation, annotating.

```yaml
ai_training_annotation:
  label: "AI training / annotation"
  stems: [annotat, label, rater, rating, trainer, training, evaluat, red team,
          redteam, rlhf, human feedback, data quality, ground truth, linguist,
          transcri, moderation, content review, prompt]
  strong_titles: [ai trainer, data annotator, ai data annotator, rlhf specialist,
                  search quality rater, ads assessor, ai tutor, subject matter
                  expert ai, content moderator, ai quality analyst]

qa_quality:
  stems: [quality, qa, qc, audit, assurance, process excellence, six sigma]
  strong_titles: [quality analyst, qa analyst, qc analyst, quality lead,
                  quality manager, process excellence lead, audit analyst]

customer_success:
  stems: [customer success, client success, account success, customer experience,
          cx, customer support, client support, customer care, service desk]
  strong_titles: [customer success manager, csm, client success manager,
                  customer support lead, customer experience manager]

trust_and_safety:
  stems: [trust, safety, abuse, policy, integrity, content moderation, moderation]
  strong_titles: [trust and safety analyst, trust & safety lead, policy analyst,
                  content moderation lead, integrity analyst]

operations:
  stems: [operations, ops, process, workflow, delivery, back office, bpo,
          shared services, service delivery]
  strong_titles: [operations analyst, operations manager, process lead,
                  team lead operations, service delivery lead]

kyc_transactions:
  stems: [transaction, kyc, aml, fraud, dispute, chargeback, payments, invoice,
          reconciliation, billing, compliance]
  strong_titles: [transaction analyst, kyc analyst, aml analyst, fraud analyst,
                  dispute analyst, invoice analyst, reconciliation analyst]

inside_sales_bd:
  stems: [business development, bd, sales, lead generation, lead gen, inside sales,
          account executive, pre-sales, presales]
  strong_titles: [business development executive, bdr, sdr, inside sales
                  representative, lead generation specialist]
```

### 3. Domain qualifiers (`config/taxonomy/domains.yaml`)

```yaml
ai_data_annotation:
  label: "AI / data annotation"
  boost: 15
  strict: false
  terms: [ai, a.i., artificial intelligence, ml, machine learning, llm, rlhf,
          annotation, labeling, red team, prompt, model, dataset, training data,
          computer vision, nlp, generative, genai, foundation model]
  companies: [scale ai, outlier, surge ai, labelbox, alignerr, mercor, turing,
              appen, telus, welocalize, rws, innodata, sama, handshake ai,
              invisible technologies, snorkel, dataannotation, toloka, centific]

fintech_banking:
  label: "Fintech / banking"
  boost: 8
  strict: false
  terms: [fintech, banking, neobank, payments, lending, credit, cards, aml, kyc,
          transactions, wallet, upi, insurance]

tech_saas:
  label: "Tech / SaaS"
  boost: 5
  strict: false
  terms: [saas, platform, b2b, cloud, api, product, startup, scale-up]

bpo_services:
  label: "BPO / shared services"
  boost: 3
  strict: false
  terms: [bpo, shared services, gcc, captiv, outsourcing, managed services,
          customer operations]
```

## Parsing algorithm

```python
def parse_title(title: str, company: str, description: str) -> ParsedTitle:
    t = normalize(title)                       # lowercase, strip punctuation/parentheses

    # 1. seniority — longest match wins, search the title then the JD
    band = match_band(t) or match_band(description[:2000]) or "mid"

    # 2. function — strong_titles (exact-ish) beat stems
    fn, fn_score = best_function(t, description)

    # 3. domain — terms in title+description, plus company-name lookup
    dom, dom_score = best_domain(t, description, company)

    return ParsedTitle(band=band, function=fn, function_score=fn_score,
                       domain=dom, domain_score=dom_score,
                       parsed=True)
```

### Scoring details

| Signal | Weight |
|---|---|
| `strong_titles` exact/phrase match in title | 1.00 |
| function stem in title | 0.75 |
| function stem in JD body | 0.55 |
| function stem in company name | 0.40 |
| domain term in title | +0.5 to domain score |
| domain term in JD (first 2,000 chars) | +0.3 |
| domain company lookup match | +0.6 |
| domain `strict: true` and no match | → gate fail |

**Unparsed titles** (`fn_score < 0.4`) go to the **review queue** — they are not
silently dropped. The dashboard shows "seen N×, match to function?" and one click
adds the token to the vocabulary (stored in `criteria.taxonomy_overrides`, so it
survives deploys).

## Where the vocabularies come from

1. **Seed** — ESCO (`occupations` + `altLabels`) and O*NET (`alternate_titles`).
   Both are free/open; extract title strings once into
   `config/taxonomy/seed_esco.json` and `seed_onet.json`. This gives thousands of
   real variants on day one.
2. **Observed corpus** — the review queue described above.
3. **LLM expansion per domain** — one call, not per job:
   > "Given these 3 seed titles and this domain, return 20 title variants,
   > the seniority forms, and 5 adjacent functions. JSON only."
   Output is **reviewed and committed** to `config/taxonomy/`, never applied at
   runtime.

## Query-matrix generation

The same taxonomy drives sourcing, not just filtering:

```python
for fn in criteria.functions:
    for loc in criteria.locations:            # India, Remote, Worldwide, ""
        for variant in query_variants(fn):    # base, "remote", "senior"
            yield Query(text=f"{fn.label} {variant}", location=loc)
```

This is what turns 100 Jooble calls into full coverage and what stops the app from
searching only "data annotation" forever.

## Adding a new domain (the DevOps example)

1. Dashboard → Taxonomy → **Add domain** → `devops`
2. Add terms: `devops, sre, platform engineering, ci/cd, kubernetes, terraform`
3. Add functions: `platform_engineering, sre, cloud_operations`
4. Optional: one LLM expansion, reviewed
5. Save → the next run sources and filters for it. **No code change.**

## Acceptance tests

- `parse_title("Assistant Manager – Client Success (AI Data)")` → lead_manager /
  customer_success / ai_data_annotation
- `parse_title("Data Annotator")` → mid / ai_training_annotation / ai_data
- `parse_title("Senior Data Engineer")` → senior / **not** matched (data engineer
  is not in any function) → reject with `stage=function`
- `parse_title("Customer Success Manager")` at an AI company → domain boost applies
- Longest-token precedence: `team lead` ≠ `lead`, `assistant manager` ≠ `manager`
