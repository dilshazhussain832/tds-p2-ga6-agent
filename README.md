# TDS Project 2 & GA6 24/7 Cloud Agent

Runs every 5 minutes on GitHub Actions (zero laptop/phone uptime needed) using free **GitHub Models** (`GITHUB_TOKEN`).

## One-Time Setup (3 Minutes)

1. **Create a public GitHub repo** (needed so GA6 chart commit permalinks are publicly verifiable; **no secrets are ever committed to files**).
2. **Push this `p2-agent/` folder** to that repo.
3. **Add GitHub Repository Secrets** (**Settings → Secrets and variables → Actions → New repository secret**):
   - `TG_API_ID` & `TG_API_HASH` (from https://my.telegram.org → *API development tools*)
   - `TG_SESSION` (run `python setup_telegram_session.py` once locally to generate it)
   - `GA6_EMAIL` (`24f3003988@ds.study.iitm.ac.in`)
   - `GA6_QUIZ_SIGN` (your `quizSign` from `exam.sanand.workers.dev` `localStorage.user`)
   - *(Optional)* `GROQ_API_KEY` as a backup LLM
4. In GitHub **Actions**, enable workflows and click **Run workflow** once to test!
