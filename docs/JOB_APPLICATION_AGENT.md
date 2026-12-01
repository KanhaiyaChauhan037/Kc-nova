# Job Application Agent (K.C.)

Extends the existing `job_agent` Gemini Live tool. No separate app.

## Architecture

```
Voice / UI → main.py → actions/job_agent.py → actions/jobs/*
```

| Module | Role |
|--------|------|
| `resume_agent.py` | PDF/DOCX extract, versions, corrections |
| `prefs.py` | CTC, locations, notice period (never invent) |
| `discovery.py` + `portals/` | Search URLs per portal |
| `matching.py` | Structured match scores (advisory) |
| `application_prep.py` | Draft answers + packets |
| `approval.py` | Human gate + content-hash binding |
| `tracking.py` | Application statuses / duplicates |
| `browser_session.py` | Dedicated Chromium profile |
| `activity.py` | Timeline → UI log + `activity.jsonl` |

## Storage (gitignored runtime data)

- `memory/jobs/resume.json` — active profile  
- `memory/jobs/prefs.json` — editable prefs (from `prefs.example.json`)  
- `memory/jobs/resumes/` — versioned resume copies  
- `memory/jobs/applications.json` — tracking  
- `memory/jobs/browser_profile/` — Playwright sessions  
- `memory/jobs/approvals/` — approval artifacts  

## Voice / tool actions

`set_resume`, `analyze`, `update_prefs`, `search`, `apply_assist`, `match`, `prepare`/`draft`, `setup_browser`, `open_job`, `track`, `history`, `approve`, `reject`, `pause`, `stop`, `improve_resume`, `policy`, `status`

## Autopilot (default)

`auto_apply: true` — agent picks jobs with score ≥ `min_match_score`, applies without asking, tracks in `memory/jobs/applications.json`.

Default **`max_auto_applications_per_run`: 100** (edit in `memory/jobs/prefs.json`).

If match score is below 70 but ≥ 45, the agent **tailors your resume to the JD** (real skills only — no fake experience), re-scores, and applies if ≥ 60.

Say: **“start my job search”** / **“find React Native jobs and apply”**.

- LinkedIn: open only (no Easy Apply bot)  
- Naukri / Indeed / Instahyre / Wellfound: auto apply attempts  
- Uses **your real Google Chrome profile** (`browser_mode: my_chrome`) so Naukri/LinkedIn stay logged in  
- May briefly restart Chrome to attach (keeps cookies)  
- CAPTCHA/OTP: cannot bypass  
- Check counts: **“show my application history”** (`action=history` / `track`)  

## Compliance

- No CAPTCHA/OTP/MFA bypass  
- LinkedIn auto Easy Apply disabled (account safety)  

## Setup

```bash
cp memory/jobs/prefs.example.json memory/jobs/prefs.json
# edit notice_period when you know it

python -c "from actions.jobs import job_agent; print(job_agent({'action':'setup_browser'}))"
```

## Tests

```bash
python -m unittest tests.test_jobs_agent -v
```
