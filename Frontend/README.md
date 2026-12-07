# DARBAR — Frontend Storefront (Firebase Hosting)

Minimal, AI-first storefront for **DARBAR — Multi-Cuisine Restaurant** featuring dark/light dual themes, live 25-dish catalog with local photos, interactive order slip chat, and express checkout powered by:
- **Firebase Authentication** (Email/Password + Google Sign-In)
- **Firestore** (`dishes`, `cuisines`, and per-user `users/{uid}/cartItems/{dishId}`) + `./assets/menu.json` local fallback
- **Cloud Run Backend (`restaurant-bot-api`)**:
  - `POST /api/chat` (multi-turn `sessionId`, `ORDER_UPDATED`, `CHECKOUT_REVIEW`, `SHOW_DISHES`)
  - `POST /api/payments/create-order` & `/api/payments/verify` (Razorpay test mode)
  - `GET /api/orders` (authenticated order history)
- **Local browser address autofill** (`public/js/shipping-parser.js`)

## Setup

1. Open [Firebase Console](https://console.firebase.google.com/) → select or create your project (`YOUR_FIREBASE_PROJECT_ID`).
2. Enable **Authentication** (Email/Password and Google providers) and add `localhost` and your hosting domain under Authorized domains.
3. Copy `Frontend/.firebaserc.example` to `Frontend/.firebaserc` and `Frontend/public/js/config.example.js` to `Frontend/public/js/config.js`, then register a **Web App** in Project settings → Your apps and paste `apiKey`, `appId`, project IDs, and `CLOUD_RUN_URL` into `public/js/config.js`.
4. Ensure Firestore security rules allow public read on `dishes` & `cuisines`, and authenticated user-only read/write on `users/{uid}/cartItems/{dishId}`:
   ```
   rules_version = '2';
   service cloud.firestore {
     match /databases/{database}/documents {
       match /dishes/{id} { allow read: if true; }
       match /cuisines/{id} { allow read: if true; }
       match /users/{uid}/cartItems/{dishId} {
         allow read, write: if request.auth != null && request.auth.uid == uid;
       }
     }
   }
   ```
5. Preview locally at `http://localhost:5500/`, or deploy to Firebase Hosting:
   ```powershell
   cd c:\Users\piyus\Restaurant-bot\Frontend
   npx firebase-tools login
   npx firebase-tools deploy --only hosting --project YOUR_FIREBASE_PROJECT_ID
   ```
