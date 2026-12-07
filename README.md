# DARBAR — Multi-Cuisine Restaurant

Multi-agent ordering system for **DARBAR** deployed across **Vertex AI Agent Runtime**, a **Cloud Run Unified Backend**, and **Firebase Hosting Frontend**:

- [`Agents/`](./Agents/) — Self-contained Vertex AI Agent Runtime deployment package (`restaurant_agents/`, `pyproject.toml`, `requirements.txt`, `deploy.py`, `runner.py`, `test_runtime.py`, `seed/`, `tests/`). See [`Agents/README.md`](./Agents/README.md).
- [`Backend/`](./Backend/) — Unified Cloud Run FastAPI backend (`restaurant-bot-api`) combining SSE/JSON Agent Runtime chat (`POST /api/chat/stream`, `/api/chat`, `/api/chat/session`), multi-dish Razorpay test checkout (`POST /api/payments/create-order`, `/api/payments/verify`), and order history (`GET /api/orders`). See [`Backend/README.md`](./Backend/README.md).
- [`Frontend/`](./Frontend/) — Minimal dual-theme **DARBAR** Firebase Hosting SPA (`public/index.html`, `styles.css`, `js/config.js`, `js/firebase.js`, `js/shipping-parser.js`, `js/app.js`, 25 local dish photos under `public/assets/dishes/`) with Firebase Auth, live Firestore menu sync, AI chat with inline live order slip, local one-sentence delivery autofill, express Razorpay checkout, and order history. See [`Frontend/README.md`](./Frontend/README.md).
