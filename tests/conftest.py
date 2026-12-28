"""Isolate even module-level app imports and registry writes from real data."""
import os
import tempfile

_runtime = tempfile.TemporaryDirectory()
os.environ["DEEPSAFETY_DB_PATH"] = os.path.join(_runtime.name, "test.sqlite3")
for name in ("API_KEYS", "ALLOWED_HOSTS", "CORS_ORIGINS", "MAX_BODY_BYTES", "API_TOKEN"):
    os.environ.pop("DEEPSAFETY_" + name, None)
