# StudyPilot — Complete Learning Platform Upgrade

This is the independent StudyPilot project. It extends the existing React + Vite frontend and FastAPI + Groq + SQLite backend; it is not a replacement of the original learning foundation.

## Included features

### Phase 1 — Discovery experience
- Topic-first learning homepage, subject navigation and course catalogue.
- Country and curriculum guidance profiles, including South African CAPS/IEB/university routes and other supported systems. Curriculum profiles are guidance, not a guarantee of official syllabus alignment.

### Phase 2 — Adaptive AI tutor
- Existing tutor, uploads, topic extraction, lesson generation and chat retained.
- Learning-path builder, starter diagnostics, Learning DNA mastery signals and prerequisite maps (Knowledge Graph).
- Learn Anything: generate a level-aware lesson for a topic without uploading notes.

### Phase 3 — Interactive learning
- Starter interactive learning labs and visual explainers for selected physics, mathematics, chemistry and coding concepts. Coverage is a foundation to expand, not a complete simulation library.

### Phase 4 — Examination and revision
- Existing quizzes, flashcards and exam preparation retained.
- Timed quiz mode, revision queue and spaced-repetition review.
- Lesson print-to-PDF and server-generated PDF export for learning paths and the Proof of Mastery Passport.

### Phase 5 — Learning community
- Community, study-battle, teacher and guardian areas are presented as product previews. Real multi-user collaboration and dashboards are not enabled until secure accounts, permissions, moderation and child-safety controls exist.

### Phase 6 — Commercial platform
- Subscription and school licensing concepts are documented in the UI. Real authentication, payments, billing and school tenancy are not implemented in this local MVP.

### Signature capabilities
- **Knowledge Graph:** starter prerequisite maps that show how concepts depend on one another.
- **Learn Anything:** topic-to-lesson flow for learners across education levels.
- **Proof of Mastery Passport:** progress-backed learning record with export; it is not an accredited qualification or externally verified credential.

### Performance and loading experience
- Lightweight page transitions, animated generation states and skeleton loading.
- Reduced expensive blur/paint effects and reduced-motion support.
- Topic research and AI generation still depend on network/provider response times; true token streaming is a future enhancement.

## Requirements
- Windows 10/11, Node.js 18+ and npm.
- Python 3.10+ and pip.
- A Groq API key for AI generation.

## Install on Windows (independent project)

Extract the ZIP. The expected folder layout is:

```text
StudyPilot_Complete_Upgrade\
  frontend\
  backend\
  README.md
```

Open **PowerShell window 1** for the backend:

```powershell
cd "$env:USERPROFILE\Desktop\StudyPilot_Complete_Upgrade\StudyPilot_Complete_Upgrade\backend"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
# If activation is blocked in this window only:
# Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
# .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

In `.env`, replace `your_actual_groq_api_key` with your Groq API key. Keep `.env` private and do not upload it. Then start the API:

```powershell
uvicorn main:app --reload --port 8000
```

Check the backend at http://localhost:8000/api/health (it should return `{"status":"ok"}`). API documentation is at http://localhost:8000/docs.

Open **PowerShell window 2** for the frontend:

```powershell
cd "$env:USERPROFILE\Desktop\StudyPilot_Complete_Upgrade\StudyPilot_Complete_Upgrade\frontend"
npm install
npm run dev
```

Open the Vite URL printed in the terminal, normally http://localhost:5173. Keep both terminals running. If the backend is hosted on a different address, set `VITE_API_URL` in `frontend/.env` and restart Vite.

## Troubleshooting: “Failed to fetch”
1. Open http://localhost:8000/api/health. If it does not load, the backend is not running or failed during startup.
2. Check the backend terminal for a missing Groq configuration, missing Python package or port error.
3. Keep the frontend and backend running in separate terminals. This package allows both `localhost:5173` and `127.0.0.1:5173` as local frontend origins.
4. If using a different frontend host/port, set `FRONTEND_ORIGIN` in `backend/.env` to that exact origin and restart the backend.

## Important production limitations
This is a local development MVP, not a production-ready service. Before real deployment, especially for minors, implement real authentication and server-side authorisation, per-user database scoping, guardian/teacher consent, age-appropriate privacy controls, rate limits, request timeouts, secure secrets, backups, monitoring, retention/deletion workflows and legal review (including POPIA where relevant). Review AI-generated answers and assessment keys before using them for high-stakes grading.
