#!/usr/bin/env bash
# Local residential-IP scan for portals that block GitHub Actions.
#
#   ./scripts/local_scan.sh                 # one scan (JobSpy portals)
#   ./scripts/local_scan.sh --send-digest   # scan then push the digest
#
# Reads secrets from .env.local (git-ignored). Naukri / Bayt / LinkedIn work
# from a home IP; they return 406/403/429 from datacenter IPs.
set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -f .env.local ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env.local
  set +a
fi

if [[ -x .venv/bin/python ]]; then
  PY=.venv/bin/python
else
  PY=python3
fi

# Include onsite/hybrid India roles. Worldwide-remote comes from lane_a sources.
# (Gulf removed by operator choice; add locations back only if needed.)
export JSP_JOPSPY_SITES="${JSP_JOPSPY_SITES:-naukri,bayt,linkedin,indeed,google}"
export JSP_JOPSPY_LOCATIONS="${JSP_JOPSPY_LOCATIONS:-India}"
export JSP_JOPSPY_REMOTE_ONLY="${JSP_JOPSPY_REMOTE_ONLY:-0}"
export JSP_JOPSPY_RESULTS="${JSP_JOPSPY_RESULTS:-25}"
export JSP_JOPSPY_MAX_QUERIES="${JSP_JOPSPY_MAX_QUERIES:-24}"

# JobSpy is the point of running locally. Add open APIs if you want extras:
#   JSP_LOCAL_SOURCES=jobspy,workable,bamboohr,weworkremotely,foundit
SOURCES="${JSP_LOCAL_SOURCES:-jobspy}"

echo "Local scan: sources=$SOURCES sites=$JSP_JOPSPY_SITES"
exec "$PY" -m jobpipeline.run --once --sources "$SOURCES" "$@"
