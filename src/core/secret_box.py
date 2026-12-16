"""Symmetric secret encryption for at-rest sensitive strings.

Use for any plaintext that must be stored but never logged or returned in
API responses — currently SMTP relay passwords (FR-R-17 + FR-EI-* admin
extension). The encryption key derives from `JWT_SECRET_KEY` via SHA-256,
which means rotating the JWT secret also rotates this box.

Limitations:
  - Single key, no rotation history. If the JWT secret changes,
    previously-encrypted blobs become unreadable — operator must
    re-enter SMTP credentials.
  - Not appropriate for high-volume PII storage at scale. For that,
    introduce a per-org Data Encryption Key (DEK) wrapped by a Key
    Management Service (Azure Key Vault / AWS KMS). The interface
    here matches that future swap (`encrypt(str) -> str`,
    `decrypt(str) -> str`) so callers won't change.

Spec: docs/StaffMind_Vision_and_Requirements_v2.md §12.5 DP-03.
"""

from __future__ import annotations

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from src.core.config import get_settings


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    """Derive a stable Fernet key from JWT_SECRET_KEY."""
    settings = get_settings()
    digest = hashlib.sha256(settings.JWT_SECRET_KEY.encode("utf-8")).digest()
    # Fernet expects a urlsafe base64-encoded 32-byte key.
    return Fernet(base64.urlsafe_b64encode(digest))


#: Version prefix for per-org ciphertext. Its absence means v1 — a blob
#: encrypted with the single JWT-derived key, which `decrypt_str` still reads.
#: That compatibility is what makes the migration non-breaking: nobody has to
#: re-enter an SMTP password or an API key.
_V2_PREFIX = "v2:"


@lru_cache(maxsize=64)
def _fernet_for_org(org_id: str) -> Fernet:
    """A key derived for ONE organization.

    SEC-04 asks for tenant secrets encrypted per tenant, and says in as many
    words that encryption keys are never derived from token-signing keys. The
    original box breaks both: one Fernet key for every org, derived by SHA-256
    from `JWT_SECRET_KEY`. The second half is also an operational trap wholly
    unrelated to tenancy — rotating the JWT secret silently makes every stored
    integration credential unreadable, which the module's own docstring admits.

    So: a separate master secret, and a per-org key derived from it. HKDF with
    the org id as salt, so one tenant's key tells you nothing about another's.

    SECRETS_MASTER_KEY falls back to JWT_SECRET_KEY when unset, deliberately —
    a deployment that has not yet set the new variable keeps working rather
    than failing to boot. Production config validation is where that fallback
    gets refused; see `core/config.py`.
    """
    import hmac

    settings = get_settings()
    master = (getattr(settings, "SECRETS_MASTER_KEY", "") or settings.JWT_SECRET_KEY)
    # HKDF-Expand, single block — sufficient for a 32-byte key and avoids a
    # dependency for one derivation.
    prk = hmac.new(b"staffmind-secret-box-v2", master.encode("utf-8"), hashlib.sha256).digest()
    okm = hmac.new(prk, org_id.encode("utf-8") + b"", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(okm))


def encrypt_for_org(org_id: str, plaintext: str) -> str:
    """Encrypt under THIS organization's key. Empty in → empty out."""
    if not plaintext:
        return ""
    return _V2_PREFIX + _fernet_for_org(str(org_id)).encrypt(
        plaintext.encode("utf-8")
    ).decode("ascii")


def decrypt_for_org(org_id: str, ciphertext: str) -> str:
    """Decrypt a per-org blob, falling back to the v1 reader.

    The fallback is what makes this safe to deploy: every existing
    `llm_configs.api_key_encrypted` and `settings["email_integration"]` blob
    was written with the old single key and must keep decrypting. A v1 blob
    re-encrypts as v2 next time it is saved; nothing has to be migrated.
    """
    if not ciphertext:
        return ""
    if ciphertext.startswith(_V2_PREFIX):
        try:
            return _fernet_for_org(str(org_id)).decrypt(
                ciphertext[len(_V2_PREFIX):].encode("ascii")
            ).decode("utf-8")
        except InvalidToken:
            return ""
    return decrypt_str(ciphertext)


def encrypt_str(plaintext: str) -> str:
    """Return a base64-urlsafe ciphertext for `plaintext`. Empty string in →
    empty string out (caller can store '' to mean 'no value'). Never raises
    on input shape — caller checks the empty case if they care."""
    if not plaintext:
        return ""
    token = _fernet().encrypt(plaintext.encode("utf-8"))
    return token.decode("ascii")


def decrypt_str(ciphertext: str) -> str:
    """Return the plaintext for `ciphertext`. Returns '' if input is empty
    or the token is unreadable (e.g. key rotation orphaned an old blob).
    Callers that NEED decryption to succeed should check `is_decryptable`."""
    if not ciphertext:
        return ""
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def is_decryptable(ciphertext: str) -> bool:
    """Diagnostic — True if `ciphertext` decrypts under the current key."""
    if not ciphertext:
        return False
    try:
        _fernet().decrypt(ciphertext.encode("ascii"))
        return True
    except (InvalidToken, ValueError):
        return False
