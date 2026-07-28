# BuildHomer Predictor

A full-stack application for building/construction cost prediction with Google OAuth authentication.

## Architecture

- **Backend**: Python FastAPI (`main.py`, `buildhomer/` directory), served on port 8000
- **Frontend**: React + Vite (`buildhomer-predictor/`), served on port 5000 in dev, built to `dist/` for production
- **Database**: Supabase (PostgreSQL)
- **Auth**: Google OAuth 2.0

## Running Locally

Two workflows run in parallel:
- `Start application` — `npm --prefix buildhomer-predictor run dev` (port 5000)
- `Backend API` — `python -m uvicorn main:app --reload --reload-dir buildhomer --host 0.0.0.0 --port 8000`

## Deployment

Deployment target: Autoscale on Replit.

Build command:
```
pip install -r buildhomer/requirements.txt && npm --prefix buildhomer-predictor install && npm --prefix buildhomer-predictor run build
```

Run command:
```
gunicorn -k uvicorn.workers.UvicornWorker -w 2 --bind 0.0.0.0:5000 main:app
```

## GitHub Sync

The repository is mirrored to `https://github.com/dmon28/buildhomer.git`.

**Auto-push on every task publish**: After each agent task is merged, the post-merge script (`scripts/post-merge.sh`) installs dependencies and rebuilds. The agent then calls Replit's `gitPush` integration to push the merged code to GitHub automatically — no manual push step needed.

Post-merge config: `scripts/post-merge.sh` with a 180-second timeout.

## User Preferences

- Keep frontend and backend as separate directories (`buildhomer-predictor/` and `buildhomer/`)
