import hashlib
import json
import secrets
from unittest.mock import patch

from fastapi.testclient import TestClient

from deepsafety.api import create_app

TOKENS = {name: secrets.token_urlsafe(32) for name in ("alice", "bob")}
KEYS = json.dumps({name: hashlib.sha256(token.encode()).hexdigest() for name, token in TOKENS.items()})


def authenticated_client(name="alice"):
    with patch.dict("os.environ", DEEPSAFETY_API_KEYS=KEYS):
        app = create_app()
    return TestClient(app, base_url="http://localhost", headers={"Authorization": "Bearer " + TOKENS[name]})
