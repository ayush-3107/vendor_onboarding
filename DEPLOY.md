# Deploy to Render (free plan)

**What to expect on the free plan:** the service sleeps after 15 minutes without traffic and takes about a minute
to wake on the next visit. Its disk is temporary, so run history and uploaded files are wiped on every restart or
redeploy. The sample vendors come back automatically, so the app always works; only past runs are lost.

## 1. Put the project on GitHub

In a terminal, inside the project folder:

```bash
git init
git add .
git status
```

Look at the `git status` list. It must NOT contain `.env`, `data/app.db` or `data/uploads`. If `.env` is listed, stop
and run `git rm --cached .env`, then check that `.gitignore` contains `.env`.

```bash
git commit -m "Vendor onboarding"
```

On github.com create a new **empty** repository (no README, no .gitignore; private is fine), then:

```bash
git branch -M main
git remote add origin https://github.com/<your-username>/<repo-name>.git
git push -u origin main
```

## 2. Create the service on Render

1. Sign up at render.com with your GitHub account.
2. **New +** -> **Web Service** -> pick your repository (authorize GitHub access if it is private).
3. Settings: **Language: Docker**, **Instance type: Free**, **Region:** closest to you (Singapore for India),
   **Health Check Path:** `/api/health`.
4. Add these **Environment Variables**:

| Key | Value |
|---|---|
| `GEMINI_API_KEY` | your key (Render keeps it secret; never put it in the repo) |
| `GEMINI_MODEL` | `gemini-2.5-flash` (or `gemini-3.8-flash`) |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.8-flash` |
| `RESET_TOKEN` | a long random string you make up; only you can then reset demo data |

5. **Create Web Service.** The first build takes a few minutes. Your link will be `https://<name>.onrender.com`.

(Alternative: **New +** -> **Blueprint** -> select the repo. It reads `render.yaml` and prompts for the two secrets.)
Button labels in Render's dashboard may differ slightly from this guide.

## 3. Check it works (2 minutes)

- Open the link. The first visit may take up to a minute.
- Top-right pill reads **Gemini: <your model>** (not "no API key").
- New submission -> sample **Happy path** -> Submit -> the run ends **Approved**.
- Sample **Docs: consistent documents** -> Submit -> the Document reading stage says "read by Gemini".
- **Reset demo data** asks for your reset token.

## 4. Before you share the link

- **Warm it up** by opening it 1-2 minutes before anyone else does.
- Tell reviewers the first load can take about a minute, and that history resets when the service restarts.
- Use **fictional vendor data only**: anyone with the link can see the dashboard.
- In Google AI Studio, set a spending or quota limit on your Gemini key. If the key is ever pasted somewhere public,
  create a new one and update `GEMINI_API_KEY` in Render (the service restarts automatically).
- Built-in limits already apply: 60 submissions and 120 uploads per visitor per hour, 600 and 1200 for the whole server.

## 5. Updating later

```bash
git add .
git commit -m "describe the change"
git push
```

Render redeploys automatically on every push.

## 6. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Pill says "no API key" | The variable must be named exactly `GEMINI_API_KEY`. Saving it restarts the service. |
| "Not read (503 UNAVAILABLE)" | Google is overloaded. The app retries and falls back to the second model. If it persists, change `GEMINI_MODEL`. |
| Build fails | Check `requirements.txt` and `Dockerfile` were committed (`git ls-files`). Read the build log in Render. |
| Runs disappeared | Expected on the free plan after a restart or redeploy. |
| Want data to persist | Use a paid instance type, add a Disk mounted at `/data` (see the commented block in `render.yaml`). |
| Page takes a minute to load | The free instance was asleep. |