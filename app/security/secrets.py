"""Secure runtime secret retrieval backed by Google Cloud Secret Manager.

No API keys or database credentials are hardcoded anywhere in the codebase.
In deployed environments (``ENVIRONMENT != "local"``), secrets are loaded from
Google Cloud Secret Manager with bounded in-memory TTL caching. Local
development may fall back to environment variables explicitly.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any


class SecretNotFoundError(RuntimeError):
    """Raised when a required secret cannot be resolved securely."""


@dataclass
class _CachedSecret:
    value: str
    expires_at: float


@dataclass
class SecretManagerClient:
    """Retrieves secrets from GCP Secret Manager with local-dev env fallback."""

    gcp_project_id: str | None = None
    environment: str = "local"
    cache_ttl_seconds: int = 300
    _cache: dict[str, _CachedSecret] = field(default_factory=dict, init=False, repr=False)
    _gcp_client: Any = field(default=None, init=False, repr=False)

    def _get_gcp_client(self) -> Any | None:
        if not self.gcp_project_id:
            return None
        if self._gcp_client is None:
            try:
                from google.cloud import secretmanager  # type: ignore[import-not-found]

                self._gcp_client = secretmanager.SecretManagerServiceClient()
            except Exception:
                return None
        return self._gcp_client

    def _fetch_from_gcp(self, secret_id: str, version: str = "latest") -> str | None:
        client = self._get_gcp_client()
        if client is None or not self.gcp_project_id:
            return None
        resource_name = (
            f"projects/{self.gcp_project_id}/secrets/{secret_id}/versions/{version}"
        )
        response = client.access_secret_version(request={"name": resource_name})
        return str(response.payload.data.decode("utf-8"))

    def get_secret(
        self,
        secret_id: str,
        *,
        env_var: str | None = None,
        version: str = "latest",
        required: bool = False,
    ) -> str | None:
        """Resolve a secret from Secret Manager (or env var in local dev).

        Args:
            secret_id: GCP Secret Manager secret identifier (e.g., ``google-api-key``).
            env_var: Optional environment variable name populated by Cloud Run
                ``secret_key_ref`` mounts or local developer ``.env``.
            version: Secret version to access (defaults to ``"latest"``).
            required: If True, raises ``SecretNotFoundError`` when unresolved.
        """
        cache_key = f"{secret_id}:{version}"
        now = time.monotonic()
        cached = self._cache.get(cache_key)
        if cached and cached.expires_at > now:
            return cached.value

        # 1. Check mounted environment variable (Cloud Run Secret Manager mount or local .env).
        if env_var:
            env_val = os.getenv(env_var)
            if env_val and not env_val.startswith("REPLACE_WITH_"):
                self._cache[cache_key] = _CachedSecret(
                    value=env_val, expires_at=now + self.cache_ttl_seconds
                )
                return env_val

        # 2. Fetch directly from GCP Secret Manager API when GCP project is configured.
        if self.gcp_project_id:
            try:
                secret_val = self._fetch_from_gcp(secret_id, version=version)
                if secret_val:
                    self._cache[cache_key] = _CachedSecret(
                        value=secret_val, expires_at=now + self.cache_ttl_seconds
                    )
                    return secret_val
            except Exception as exc:
                if required and self.environment != "local":
                    raise SecretNotFoundError(
                        f"Failed to retrieve secret '{secret_id}' from GCP Secret Manager."
                    ) from exc

        if required:
            raise SecretNotFoundError(
                f"Required secret '{secret_id}' (env: {env_var}) is not configured. "
                "Provision it in GCP Secret Manager or set it in your local environment."
            )
        return None

    def clear_cache(self) -> None:
        """Clear cached secret values (e.g., during key rotation or testing)."""
        self._cache.clear()


_DEFAULT_SECRET_MANAGER: SecretManagerClient | None = None


def get_secret_manager() -> SecretManagerClient:
    """Return the process-wide ``SecretManagerClient`` singleton."""
    global _DEFAULT_SECRET_MANAGER
    if _DEFAULT_SECRET_MANAGER is None:
        from app.config import load_settings

        settings = load_settings()
        _DEFAULT_SECRET_MANAGER = SecretManagerClient(
            gcp_project_id=settings.gcp_project_id,
            environment=settings.environment,
        )
    return _DEFAULT_SECRET_MANAGER
