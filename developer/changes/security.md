# Protect stored studies across API clients

This change targets the 1.0.2 source tree at bbf5bb53137effa3657123a345690d45d045157e.
It retains the existing calculations. It changes access, storage, workflow and client contracts.

## Deployment and migration

1. Stop writers. Back up the entire existing SQLite database consistently, including any pending journal or WAL state. Keep backups private. The old default was the temporary directory's deepsafety.sqlite3. Never import an unverified file from shared storage.
2. Place the trusted copy in a dedicated directory accessible only to the service account. Use 0700 on the directory and 0600 on the database on Unix. Set DEEPSAFETY_DB_PATH to its absolute path. New default paths use the user's local data directory. The old file is never moved automatically. Use a file-backed database across HTTP worker threads.
3. Start once in an isolated environment to add owner columns and indexes. Existing rows get an empty owner. No API identity can claim them. Keep writes offline during reassignment. Verify each record against a trusted inventory. Assign the stable principal name to the verified rows of scenarios, analyses, simulations, heatmaps, fault_trees, mocs, jobs, reports and pipeline_routes. Check all cross-references, including job results and embedded JSON, for consistent ownership. Child rows inherit the parent. Leave disputed records hidden. Clear historic idempotency records under the approved retention policy before changing ownership. Never transfer an identity to a new user.
4. Configure independent random credentials as described in README.md. Only server operators should control the environment and database files. Test two distinct principals against the migrated copy before admitting traffic. Confirm read, update, list and dependent record isolation. In-process library users and local database administrators remain trusted. The reserved local identity belongs to direct Python operations.
5. Terminate TLS at a trusted proxy. Restrict backend reachability and apply request rate, concurrency, storage and timeout limits at deployment. Disable access logging of headers, path parameters, queries and bodies. Monitor rejection rates and server errors. Review retention of scenario history, personal action fields, cached responses and backups.

Rollback requires stopping traffic and restoring both the prior application and a matching pre-migration backup inside an isolated environment. Reconcile subsequent writes separately. The former server has no ownership enforcement. Never point it at a live multi-user database.

## Contract changes

- Unauthenticated protected calls return 401. Missing and foreign records use the same error. Owner names come exclusively from the configured token mapping. This is a single-owner service. The action owner field is descriptive. MOC approval records an owner's decision and supplies no independent sign-off. Only draft changes are editable. Submit, screen, decide, then resolve or cancel all actions before closing.
- Requests default to 2 MiB via DEEPSAFETY_MAX_BODY_BYTES. JSON limits include depth 32, 10,000 nodes, 10,000 characters per ordinary string and 256 per key. Non-finite numeric strings are rejected too. Optional sign images have separate signature and size checks. The application does not decode pixels or perform OCR.
- Simulations permit up to 10,000 iterations within a serialized input budget. Grids allow 10,000 cells. The 32 most recent dispersion results share a process-local cache keyed by principal and result ID. Restart, eviction or a different worker can make a result unavailable. Use one process when chaining these calls.
- Scenarios, heatmaps and fault trees default to 10 per page with a maximum of 20. Versions and actions default to 25 with a maximum of 50. Follow pagination.next_page_token as page_token. Pipeline routes use offset and next_offset. Use a fresh Idempotency-Key per logical operation. Replay does not compare the request body.
- Report URLs are relative metadata. This service still has no report-file renderer. Do not send private identifiers to an external report service.
- Deployments and CI use hash-checked Linux Python 3.11 locks. Library version ranges remain for downstream packaging. Optional notebook tooling is outside these locks. Regenerate both locks together from pyproject.toml and its build requirements, review package metadata, hashes and advisories, then retest before upgrades.

## Review and verification

The first review traced ownership through lookup, lists, writes, nested resources, references, caches and replay. The second checked pagination, auth metadata, file handling, credential destinations, error redaction, migration and build reproducibility. Use the accompanying PR evidence for the exact patch digest, test results and exclusions. Manual review and native checks substitute for unavailable gstack skills. No release or infrastructure action is included.
