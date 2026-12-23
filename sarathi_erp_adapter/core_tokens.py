# SPDX-License-Identifier: GPL-3.0-only
"""Signed tokens between the adapter and Core (story P4-14, architecture section 5.3). Pure: nothing here imports Frappe.

Compact JWS, Ed25519, `alg` exactly `EdDSA`, claims as sarathi-contracts `TokenClaims`, exp at most 300 seconds after iat.
Two directions with two key pairs: the adapter SIGNS adapter-to-Core tokens (iss `sarathi-erp-adapter`, aud `sarathi-core`) and
VERIFIES Core-to-adapter tokens (the reverse) with Core's public key only. Replay protection is supplied by the caller
(`seen(jti, exp)` returns True for a repeat), because it must live in the site's shared cache, not in this process.
Errors carry a short code, never the token or a key. Keys are the base64 of the raw 32 bytes, as `provisioning` hands them out.
"""

import base64
import binascii
import json
import re
import time
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

MAX_TOKEN_SECONDS = 300
CLOCK_SKEW_SECONDS = 30
MAX_TOKEN_BYTES = 4096
ADAPTER, CORE = "sarathi-erp-adapter", "sarathi-core"

_TENANT = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")
_CAPABILITY = re.compile(r"^[a-z][a-z0-9_]*:[a-z][a-z0-9_]*$")
_KID = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class TokenError(Exception):
	def __init__(self, code: str):
		super().__init__(f"token rejected: {code}")
		self.code = code


def _b64(data: bytes) -> str:
	return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
	if not re.fullmatch(r"[A-Za-z0-9_-]*", text):
		raise ValueError("not base64url")
	return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _raw(key_b64: str, what: str) -> bytes:
	try:
		raw = base64.b64decode(key_b64, validate=True)
	except (binascii.Error, ValueError, TypeError):
		raise ValueError(f"the {what} key is not base64") from None
	if len(raw) != 32:
		raise ValueError(f"the {what} key must be 32 bytes")
	return raw


def sign(
	private_key_b64: str,
	kid: str,
	tenant: str,
	user: str,
	capabilities,
	ttl: int = MAX_TOKEN_SECONDS,
	now=None,
) -> str:
	"""An adapter-to-Core token. `ttl` is seconds (1 to 300)."""
	if not _KID.match(kid or ""):
		raise ValueError("bad kid")
	if not isinstance(tenant, str) or not _TENANT.match(tenant):
		raise ValueError("tenant is not a valid site name")
	if not isinstance(user, str) or not 1 <= len(user) <= 140:
		raise ValueError("user must be 1 to 140 characters")
	caps = list(capabilities)
	if len(set(caps)) != len(caps) or not all(isinstance(c, str) and _CAPABILITY.match(c) for c in caps):
		raise ValueError("capabilities must be unique resource:action names")
	if isinstance(ttl, bool) or not isinstance(ttl, int) or not 1 <= ttl <= MAX_TOKEN_SECONDS:
		raise ValueError(f"ttl must be 1 to {MAX_TOKEN_SECONDS} seconds")
	key = Ed25519PrivateKey.from_private_bytes(_raw(private_key_b64, "private"))
	iat = int(time.time() if now is None else now)
	claims = {
		"iss": ADAPTER,
		"aud": CORE,
		"iat": iat,
		"exp": iat + ttl,
		"jti": str(uuid.uuid4()),
		"kid": kid,
		"tenant": tenant,
		"user": user,
		"capabilities": caps,
	}
	signing_input = (
		_b64(json.dumps({"alg": "EdDSA", "typ": "JWT", "kid": kid}, separators=(",", ":")).encode())
		+ "."
		+ _b64(json.dumps(claims, separators=(",", ":")).encode())
	)
	return signing_input + "." + _b64(key.sign(signing_input.encode()))


def verify(token: str, public_keys: dict, seen, expected_tenant: str, now=None) -> dict:
	"""A Core-to-adapter token: return its claims, or raise TokenError. `public_keys` maps kid to the base64 public key.
	Order: size and shape, algorithm, key, signature, claims, issuer and audience, tenant, time, replay."""
	if not isinstance(token, str) or len(token.encode()) > MAX_TOKEN_BYTES:
		raise TokenError("malformed")
	parts = token.split(".")
	if len(parts) != 3:
		raise TokenError("malformed")
	try:
		header, payload, signature = (_unb64(p) for p in parts)
		header, claims = json.loads(header), json.loads(payload)
	except (ValueError, binascii.Error):
		raise TokenError("malformed") from None
	if not isinstance(header, dict) or not isinstance(claims, dict):
		raise TokenError("malformed")
	if header.get("alg") != "EdDSA":
		raise TokenError("algorithm")
	kid = header.get("kid")
	if not isinstance(kid, str) or kid not in public_keys:
		raise TokenError("unknown_key")
	try:
		Ed25519PublicKey.from_public_bytes(_raw(public_keys[kid], "public")).verify(
			signature, f"{parts[0]}.{parts[1]}".encode()
		)
	except (InvalidSignature, ValueError):
		raise TokenError("signature") from None
	_shape(claims, kid)
	if claims["iss"] != CORE or claims["aud"] != ADAPTER:
		raise TokenError("audience")
	if claims["tenant"] != expected_tenant:
		raise TokenError("tenant")
	t = int(time.time() if now is None else now)
	if claims["exp"] - claims["iat"] > MAX_TOKEN_SECONDS or claims["exp"] <= claims["iat"]:
		raise TokenError("lifetime")
	if t > claims["exp"] + CLOCK_SKEW_SECONDS:
		raise TokenError("expired")
	if claims["iat"] > t + CLOCK_SKEW_SECONDS:
		raise TokenError("not_yet_valid")
	if seen(claims["jti"], claims["exp"]):
		raise TokenError("replay")
	return claims


def _is_int(x) -> bool:
	return isinstance(x, int) and not isinstance(x, bool)


def _shape(c: dict, header_kid: str) -> None:
	ok = (
		all(isinstance(c.get(k), str) and c[k] for k in ("iss", "aud", "jti", "kid", "tenant", "user"))
		and _is_int(c.get("iat"))
		and _is_int(c.get("exp"))
		and c["iat"] >= 0
		and _UUID.match(c["jti"])
		and c["kid"] == header_kid
		and _TENANT.match(c["tenant"])
		and 1 <= len(c["user"]) <= 140
		and isinstance(c.get("capabilities"), list)
		and len(set(c["capabilities"])) == len(c["capabilities"])
		and all(isinstance(x, str) and _CAPABILITY.match(x) for x in c["capabilities"])
	)
	if not ok:
		raise TokenError("claims")


def verify_own(token: str, private_key_b64: str, expected_tenant: str, now=None) -> dict:
	"""The user's signed request reference (story P4-11): a token THIS adapter signed earlier (iss adapter, aud core) that comes back
	inside a command. Checked against the public half of our own key; not replay-checked, because the command's own idempotency key
	already makes the command run once and the reference is only an identity proof. Raises TokenError."""
	if not isinstance(token, str) or len(token.encode()) > MAX_TOKEN_BYTES or token.count(".") != 2:
		raise TokenError("malformed")
	try:
		header = json.loads(_unb64(token.split(".")[0]))
		claims = json.loads(_unb64(token.split(".")[1]))
		signature = _unb64(token.split(".")[2])
	except (ValueError, binascii.Error):
		raise TokenError("malformed") from None
	if not isinstance(header, dict) or not isinstance(claims, dict):
		raise TokenError("malformed")
	if header.get("alg") != "EdDSA":
		raise TokenError("algorithm")
	public = Ed25519PrivateKey.from_private_bytes(_raw(private_key_b64, "private")).public_key()
	try:
		public.verify(signature, ".".join(token.split(".")[:2]).encode())
	except InvalidSignature:
		raise TokenError("signature") from None
	_shape(claims, header.get("kid"))
	if claims["iss"] != ADAPTER or claims["aud"] != CORE:
		raise TokenError("audience")
	if claims["tenant"] != expected_tenant:
		raise TokenError("tenant")
	t = int(time.time() if now is None else now)
	if claims["exp"] - claims["iat"] > MAX_TOKEN_SECONDS or claims["exp"] <= claims["iat"]:
		raise TokenError("lifetime")
	if t > claims["exp"] + CLOCK_SKEW_SECONDS:
		raise TokenError("expired")
	return claims
