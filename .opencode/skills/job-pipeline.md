---
name: job-pipeline
description: JobPlume project architecture, conventions, and deployment patterns
summary: Project context for JobPlume job-search pipeline
---

# JobPlume - Job Search Pipeline

## Project Overview
Telegram-native job-search copilot with GPT-powered analysis and dual delivery.

## Architecture
- **3 processes**: Bot Daemon (port 8443), Pipeline Worker (systemd timer), Web Dashboard (FastAPI)
- **Database**: SQLite WAL mode, SQLAlchemy ORM
- **Deployment**: GCP e2-micro (free tier), GitHub Actions CI/CD

## Key Files
- `worker.py` - Main pipeline engine, hybrid scoring
- `scorer.py` - Local rules + LLM scoring
- `tailor.py` - Truth-locked resume tailoring
- `bot_daemon.py` - Telegram bot daemon
- `connectors/` - 10 job source connectors
- `web/app.py` - FastAPI dashboard + Mini App
- `models.py` - SQLAlchemy ORM models

## Conventions
- Python 3.12+
- SQLAlchemy for ORM
- FastAPI for web services
- python-telegram-bot v22
- Groq/OpenAI/Gemini/OpenRouter for LLMs

## Deployment
- GCP Compute Engine e2-micro
- systemd services for bot and worker
- GitHub Actions for CI/CD
- NGINX reverse proxy for HTTPS

## Token Efficiency
- Use async/await for I/O operations
- Batch database operations
- Cache LLM responses
- Use connection pooling
