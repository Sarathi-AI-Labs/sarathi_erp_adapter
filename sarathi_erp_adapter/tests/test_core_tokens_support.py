# SPDX-License-Identifier: GPL-3.0-only
"""A test-only signer that builds Core-to-adapter tokens the way Core does (the adapter never signs in this direction)."""

import base64
import json
import time
import uuid

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from sarathi_erp_adapter import core_tokens as tk


def forge(core_private_b64, user, tenant, kid="core-t-1", caps=("forecasting:read",), ttl=300):
	key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(core_private_b64))
	now = int(time.time())
	claims = {
		"iss": tk.CORE,
		"aud": tk.ADAPTER,
		"iat": now,
		"exp": now + ttl,
		"jti": str(uuid.uuid4()),
		"kid": kid,
		"tenant": tenant,
		"user": user,
		"capabilities": list(caps),
	}
	enc = lambda d: tk._b64(json.dumps(d, separators=(",", ":")).encode())  # noqa: E731
	si = enc({"alg": "EdDSA", "typ": "JWT", "kid": kid}) + "." + enc(claims)
	return si + "." + tk._b64(key.sign(si.encode()))
