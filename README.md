# Bomet Web Local Run Guide

## Prerequisites
- Python virtual environment exists at `.venv`
- Dependencies installed from `requirements.txt`

Install dependencies once (if needed):

```bash
cd /Users/Timothy.Nyottah/bomet-web
/Users/Timothy.Nyottah/bomet-web/.venv/bin/pip install -r requirements.txt
```

## Start Services
Use two separate terminals.

### 1) Start AI Services

```bash
cd /Users/Timothy.Nyottah/bomet-web
/Users/Timothy.Nyottah/bomet-web/.venv/bin/python ai_service/app.py
```

### 2) Start Main App

```bash
cd /Users/Timothy.Nyottah/bomet-web
/Users/Timothy.Nyottah/bomet-web/.venv/bin/python app.py
```

## Open in Browser
- App UI: http://127.0.0.1:8080/login
- AI Health: http://127.0.0.1:8090/health

## Quick Checks

Check AI service:

```bash
curl -sS -i http://127.0.0.1:8090/health
```

Check app health:

```bash
curl -sS -i http://127.0.0.1:8080/api/health
```

## Notes
- Root app URL `http://127.0.0.1:8080/` redirects to `/login`.
- AI service runs on port 8090.
- Main app runs on port 8080.
