"""Live check of every LLM provider in the scoring fallback chain.

Run anywhere the repo is deployed (keys come from config.json / env):
    ./venv/bin/python scripts/test_llm_band.py

Part 1 pings each provider with a tiny prompt.
Part 2 scores one synthetic borderline job through score_job() end-to-end
so you can see which provider actually judged it ([groq]/[openrouter]/[gemini]).
"""
import sys
sys.path.insert(0, ".")

from types import SimpleNamespace as NS  # noqa: E402

import config  # noqa: E402
from scorer import _providers, _llm_score, score_job  # noqa: E402


def part1_ping() -> None:
    provs = _providers()
    if not provs:
        print("NO PROVIDERS CONFIGURED — add keys to config.json")
        return
    for name, client, model in provs:
        try:
            r = client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": 'Reply with exactly {"ok": true}'}],
                max_tokens=300, temperature=0, timeout=30)
            txt = (r.choices[0].message.content or "").strip().replace("\n", " ")
            print(f"OK   {name:<11} {model}  →  {txt[:60]}")
        except Exception as e:
            print(f"FAIL {name:<11} {model}  →  {type(e).__name__}: {str(e)[:90]}")


def part2_band() -> None:
    profile = NS(
        skill_list=["python", "pytorch", "llm", "nlp", "rag", "docker", "aws", "sql",
                    "transformers", "fastapi"],
        kw_list=["machine learning", "deep learning"],
        role_list=["AI Engineer", "ML Engineer"],
        resume={"summary": "3 years building LLM apps, RAG pipelines and fine-tuned "
                           "transformers in Python. Deployed on AWS with Docker."},
    )
    job = NS(title="AI Engineer Intern", company="Acme AI", location="Bengaluru",
             description="Work on cutting-edge generative AI projects alongside our "
                         "research team. Stipend-based, conversion to full time possible.")
    threshold = int(getattr(config, "SCORE_THRESHOLD", None) or 70) if hasattr(
        config, "SCORE_THRESHOLD") else 70
    sc, why, m, miss = score_job(profile, job, threshold)
    verdict = "QUEUED" if sc >= threshold else ("band→LLM judged below bar" if sc else "skip")
    print(f"\nscore={sc:.0f}  ({verdict})")
    print(f"reason : {why}")
    print(f"matched: {m}")
    print(f"missing: {miss}")
    # also show raw band call so provider tag is visible even when local >= threshold
    if "[gemini]" not in why and "[groq]" not in why and "[openrouter]" not in why:
        try:
            lsc, lwhy, *_ = _llm_score(profile, job)
            print(f"direct LLM check → {lsc:.0f} · {lwhy}")
        except Exception as e:
            print(f"direct LLM check failed: {e}")


if __name__ == "__main__":
    print("== Part 1: provider ping ==")
    part1_ping()
    print("\n== Part 2: borderline job through full chain ==")
    part2_band()
