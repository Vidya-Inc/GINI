# Publishing GINI for Free ($0, No Domain, No Credit Card)

> **Important Note on Hugging Face Spaces:** Hugging Face now requires a paid **PRO ($9/mo)** plan to create Docker or CPU Basic compute Spaces (only client-side Static HTML spaces and limited Gradio ZeroGPU spaces are free).

You still have **two 100% free, zero-domain, zero-credit-card alternatives**:

---

## Option 1: Free Permanent HTTPS URL From Your PC (Ngrok Free Static Domain)

Runs your local `gini-1.5b` (Ollama) with **zero RAM limit** and gives you **one permanent free `https://<name>.ngrok-free.app` URL** forever (no credit card required), so your Google OAuth redirect URL never changes:

1. Create a free account at <https://dashboard.ngrok.com/signup> (no card needed).
2. In your Ngrok dashboard, copy your authtoken and claim your **1 free static domain** under **Cloud Edge -> Domains** (e.g. `gini-anmol.ngrok-free.app`).
3. Install & configure Ngrok on Windows:
   ```powershell
   winget install Ngrok.Ngrok
   ngrok config add-authtoken <YOUR_NGROK_TOKEN>
   ```
4. Start GINI normally using `start_gini.bat` (`http://127.0.0.1:3000`).
5. Publish it live to the internet:
   ```powershell
   ngrok http --domain=<your-free-domain>.ngrok-free.app 3000
   ```
6. In Google Cloud Console (`Google Auth Platform -> Clients`), add:
   - **Authorized JavaScript origin:** `https://<your-free-domain>.ngrok-free.app`
   - **Authorized redirect URI:** `https://<your-free-domain>.ngrok-free.app/api/auth/google/callback`

*(For a quick one-off link with no signup at all, use Cloudflare Quick Tunnel: `winget install Cloudflare.cloudflared` then `cloudflared tunnel --url http://127.0.0.1:3000` — gives a temporary `https://*.trycloudflare.com` URL.)*

---

## Option 2: Free 24/7 Cloud Hosting Without Your PC (Render Free — 512 MB RAM, No Card)

**Render** (<https://render.com>) gives **750 free hours/month** with **no credit card** and a free HTTPS URL (`https://<app>.onrender.com`), with Python/Docker support:

- **Limitation:** Free tier has **512 MB RAM** (sleeps after 15 min idle), which cannot run a 1.6 GB local Ollama model in cloud RAM.
- To host GINI on Render Free 24/7 without paying for Hugging Face PRO, pair GINI's lightweight Python server (~45 MB RAM) with a free LLM API tier (such as **Gemini API Free Tier** or **Groq Free Tier**) instead of in-container Ollama.
