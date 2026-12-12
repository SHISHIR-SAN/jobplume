# Vision

## One sentence

**A personal job-search engine that turns a criteria profile into a daily,
ranked, apply-ready shortlist from the entire free job web — optimized for
interviews, not for browsing.**

## The problem this solves

The operator needs income. Job search at mid/senior level fails for four reasons,
in this order:

1. **Relevance** — generic boards return roles that match words, not careers.
2. **Speed** — the best response rates come from applying within 24–48h.
3. **Throughput** — 1 interview per ~15–30 quality applications means you need
   volume of *good* applications, not volume of listings.
4. **Proof** — a resume that does not actually align with the JD gets filtered
   before a human sees it.

JobPlume attacks all four: broad free discovery, aggressive precision gates,
generated apply kits, and funnel measurement.

## Design principles

| Principle | Means |
|---|---|
| **Precision over recall in notifications** | Miss a job in Telegram, never in the database |
| **Everything is criteria-driven** | No hardcoded roles, countries, skills or pay |
| **Truth-locked resumes** | The tailorer may reorder and rephrase; never invent |
| **Free-first** | Every core source must cost $0 and need no credit card |
| **Reversible operations** | Archive before delete; dry-run before send |
| **Manual apply** | The operator clicks send. No automation of applications or DMs. |
| **Operational simplicity** | Prefer a batch job over a server; prefer a config file over a service |

## Who it is for (today)

Exactly one person: an AI-data/annotation + QA/ops/support professional with
~10 years' experience, based in India, targeting worldwide-remote and India
onsite/hybrid lead roles. The architecture is generic; the shipped criteria are not.

## What "good" looks like

- Every morning: a short, ranked list where **at least 70% are roles the operator
  would genuinely consider applying to**.
- Every job arrives with the tailored resume, a keyword-gap report and a one-tap
  apply link.
- After 30 days: response-rate data by source and resume variant, so effort moves
  toward what works.
