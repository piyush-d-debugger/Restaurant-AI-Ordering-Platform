/**
 * Copy this file to `Frontend/public/js/config.js` and fill in your Firebase Web App
 * & Cloud Run Backend values (do not commit real project config if keeping repo public).
 */
export const firebaseConfig = {
  apiKey: "PASTE_YOUR_FIREBASE_WEB_API_KEY",
  authDomain: "YOUR_PROJECT_ID.firebaseapp.com",
  projectId: "YOUR_PROJECT_ID",
  storageBucket: "YOUR_PROJECT_ID.firebasestorage.app",
  messagingSenderId: "YOUR_MESSAGING_SENDER_ID",
  appId: "PASTE_YOUR_FIREBASE_WEB_APP_ID"
};

/** Deployed Cloud Run unified Backend URL (without trailing slash). */
export const CLOUD_RUN_URL = "https://YOUR_CLOUD_RUN_SERVICE_URL";

/** Firestore collections seeded for the restaurant menu. */
export const DISHES_COLLECTION = "dishes";
export const CUISINES_COLLECTION = "cuisines";
