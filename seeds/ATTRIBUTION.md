# Vendored ATS slug datasets — attribution & licensing

Files in this directory are third-party datasets of public ATS company slugs,
vendored so the pipeline can seed `ats_companies` without network dependence.

| File(s) | Source | License |
|---|---|---|
| `{ashby,greenhouse,lever,bamboohr,icims,paylocity_clean,workday}_companies*.json` | github.com/Feashliaa/job-board-aggregator (`data/`) | **CC BY-NC 4.0** |
| `figshare_ats_directory.csv` + `figshare_README.txt` | Figshare DOI 10.6084/m9.figshare.33154145 ("ATS Company Directory", LastroundAI) | **CC BY 4.0** |

## Constraints

- **CC BY-NC** (Feashliaa files): attribution required, **non-commercial use only**.
  Fine for personal job-hunting use today. If the project ever commercializes,
  these seven JSON files must be removed/re-derived (the Figshare CSV and
  self-harvested slugs may stay).
- **CC BY** (Figshare CSV): attribution only — safe in all scenarios.

Refresh with `scripts/fetch_slug_pools.py`. Ingest is automatic via
`harvest.reseed()` (gated to once per 7 days).
