# Running JobHunter on Google Cloud (GCP)

JobHunter can run completely inside the **Google Cloud ecosystem** alongside your Google Drive, Google Sheets, Gmail, and Gemini API. Below are the two recommended GCP architectures and how to deploy each.

---

## Option A (Recommended): Google Compute Engine VM + Docker Compose

Best overall reliability for Playwright + persistent LinkedIn login cookies + SQLite.

- **Cost:**
  - **\$0/month** on Google Cloud's **Always Free `e2-micro`** tier (in `us-central1`, `us-west1`, or `us-east1`, 30 GB standard disk) — our setup script automatically configures a **2 GB swapfile** so Chromium + LibreOffice run smoothly.
  - **~\$12–\$15/month** on **`e2-small`** (2 GB RAM) for faster headless browsing with no swap pressure.
- **Deploy Steps:**
  1. Authenticate once locally so you have `secrets/token.json` and `data/browser_profile/`:
     ```bash
     jobhunter auth-google
     jobhunter login-linkedin
     ```
  2. Provision the GCP VM:
     ```bash
     export GCP_PROJECT_ID="your-gcp-project-id"
     export GCP_ZONE="us-central1-a"
     export MACHINE_TYPE="e2-micro"   # or "e2-small"
     bash deploy/gcp/setup_gce_vm.sh
     ```
  3. Copy your configured directory (including `.env`, `secrets/`, and `data/browser_profile/`) to the VM and start Docker Compose:
     ```bash
     gcloud compute scp --recurse --zone=us-central1-a . jobhunter-vm:~/JobHunter
     gcloud compute ssh --zone=us-central1-a jobhunter-vm --command="cd ~/JobHunter && sudo docker compose up -d --build"
     ```
  4. **Refreshing LinkedIn login later (if cookies expire):** Run `jobhunter login-linkedin` locally and re-upload `data/browser_profile/` via `gcloud compute scp`, or use SSH port-forwarding with VNC.

---

## Option B (Serverless): Cloud Run Jobs + Cloud Scheduler + Cloud Storage

Best if you want **zero VMs to maintain** and pure pay-per-execution billing.

- **Architecture:**
  - **Cloud Run Job 1 (`jobhunter-gmail`):** 512 MiB RAM, triggered every 5 minutes by **Cloud Scheduler** (`*/5 * * * *`).
  - **Cloud Run Job 2 (`jobhunter-apply`):** 2 GiB RAM / 2 vCPU (Chromium + LibreOffice), triggered every 30 minutes by **Cloud Scheduler** (`*/30 * * * *`).
  - **Cloud Storage (GCS) Volume Mount (`/mnt/state`):** Persists SQLite (`jobhunter.db`), OAuth `token.json`, and Playwright's `browser_profile/` across serverless executions.
- **Cost:** **~\$0–\$5/month** (typically within Cloud Run & Cloud Scheduler free tiers at conservative daily caps).
- **Deploy Steps:**
  1. Authenticate locally once (`jobhunter auth-google` and `jobhunter login-linkedin`).
  2. Run the one-command serverless deploy script:
     ```bash
     export GCP_PROJECT_ID="your-gcp-project-id"
     export GCP_REGION="us-central1"
     bash deploy/gcp/deploy_cloud_run.sh
     ```
  3. Monitor executions in **Google Cloud Console → Cloud Run → Jobs → Logs**.

---

## Important Note on LinkedIn from Cloud IPs

Google Cloud datacenter IP ranges are more likely to trigger LinkedIn security checkpoints than a home IP. To keep your account safe on GCP:
1. Keep `DRY_RUN=true` for the first 2–3 days while verifying logs.
2. Start with a conservative `DAILY_APPLICATION_CAP=10` and `MIN_BETWEEN_APPS_SEC=120`.
3. Never try to bypass CAPTCHAs—JobHunter automatically pauses and emails you a **1-Click Manual Apply Packet** if a checkpoint appears.
