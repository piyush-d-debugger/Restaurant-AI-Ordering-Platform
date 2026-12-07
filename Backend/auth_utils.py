"""Shared Firebase Auth + Firestore helpers for Backend routers."""
import logging
import os
from functools import lru_cache
from typing import Any

import firebase_admin
from fastapi import Header, HTTPException
from firebase_admin import auth
from google.cloud import firestore

logger = logging.getLogger("restaurant-backend")

PROJECT_ID = os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCLOUD_PROJECT", "")
FIRESTORE_DB = os.getenv("DB_ID", "(default)")
CHECK_REVOKED = os.getenv("FIREBASE_CHECK_REVOKED", "false").lower() == "true"

if not firebase_admin._apps:
    opts = {"projectId": PROJECT_ID} if PROJECT_ID else None
    firebase_admin.initialize_app(options=opts)


@lru_cache(maxsize=1)
def get_firestore() -> firestore.Client:
    return firestore.Client(project=PROJECT_ID or None, database=FIRESTORE_DB)


def verify_firebase_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Verify Firebase Bearer ID token and return decoded token claims."""
    if not authorization:
        raise HTTPException(status_code=401, detail="Firebase sign-in required")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Valid Bearer token required")
    try:
        return auth.verify_id_token(token.strip(), check_revoked=CHECK_REVOKED)
    except auth.InsufficientPermissionError:
        logger.exception("Firebase Admin permissions are insufficient")
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from None
    except (
        auth.InvalidIdTokenError,
        auth.ExpiredIdTokenError,
        auth.RevokedIdTokenError,
        auth.UserDisabledError,
        ValueError,
    ):
        raise HTTPException(status_code=401, detail="Invalid or expired Firebase ID token") from None
    except Exception:
        logger.exception("Firebase Authentication failed")
        raise HTTPException(status_code=503, detail="Authentication service unavailable") from None
