
from __future__ import annotations

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from src.core.config import get_settings


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    settings = get_settings()
    digest = hashlib.sha256(settings.JWT_SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


_V2_PREFIX = "v2:"


@lru_cache(maxsize=64)
def _fernet_for_org(org_id: str) -> Fernet:
    import hmac

    settings = get_settings()
    master = (getattr(settings, "SECRETS_MASTER_KEY", "") or settings.JWT_SECRET_KEY)
    prk = hmac.new(b"staffmind-secret-box-v2", master.encode("utf-8"), hashlib.sha256).digest()
    okm = hmac.new(prk, org_id.encode("utf-8") + b"", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(okm))


def encrypt_for_org(org_id: str, plaintext: str) -> str:
    if not plaintext:
        return ""
    return _V2_PREFIX + _fernet_for_org(str(org_id)).encrypt(
        plaintext.encode("utf-8")
    ).decode("ascii")


def decrypt_for_org(org_id: str, ciphertext: str) -> str:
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
    if not plaintext:
        return ""
    token = _fernet().encrypt(plaintext.encode("utf-8"))
    return token.decode("ascii")


def decrypt_str(ciphertext: str) -> str:
    if not ciphertext:
        return ""
    try:
        return _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return ""


def is_decryptable(ciphertext: str) -> bool:
    if not ciphertext:
        return False
    try:
        _fernet().decrypt(ciphertext.encode("ascii"))
        return True
    except (InvalidToken, ValueError):
        return False
