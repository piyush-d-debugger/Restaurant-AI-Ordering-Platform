# Restaurant Bot — Unified Cloud Run Backend

Production FastAPI backend that connects your frontend to:
- **Firebase Authentication** (`Authorization: Bearer <id_token>`)
- **Vertex AI Agent Runtime** (`POST /api/chat` / `POST /api/agent/chat` with multi-turn `sessionId` for cart & Memory Bank)
- **Razorpay TEST MODE Checkout** (`POST /api/payments/create-order`, `POST /api/payments/verify` — re-prices dishes from Firestore `dishes`, refuses `rzp_live_` keys)
- **Order History** (`GET /api/orders`, `GET /api/orders/{order_id}`)

## Deploy to Cloud Run

```powershell
cd c:\Users\piyus\Restaurant-bot\Backend
gcloud run deploy restaurant-bot-api `
  --source . `
  --project=YOUR_GCP_PROJECT_ID `
  --region=us-central1 `
  --allow-unauthenticated `
  --min-instances=0 `
  --cpu-boost `
  --set-env-vars="^@^GOOGLE_CLOUD_PROJECT=YOUR_GCP_PROJECT_ID@AGENT_RUNTIME_LOCATION=us-central1@AGENT_RESOURCE_NAME=projects/YOUR_PROJECT_NUMBER/locations/us-central1/reasoningEngines/YOUR_AGENT_ENGINE_ID@FRONTEND_ORIGINS=https://YOUR_GCP_PROJECT_ID.web.app,https://YOUR_GCP_PROJECT_ID.firebaseapp.com,http://localhost:5500,http://localhost:5173"
```

### Add Razorpay Test Secrets (for `/api/payments/*`)

Store `rzp_test_...` credentials in Secret Manager and attach to Cloud Run:

```powershell
gcloud run services update restaurant-bot-api `
  --project=YOUR_GCP_PROJECT_ID `
  --region=us-central1 `
  --update-secrets="RAZORPAY_KEY_ID=razorpay-test-key-id:latest,RAZORPAY_KEY_SECRET=razorpay-test-key-secret:latest"
```
