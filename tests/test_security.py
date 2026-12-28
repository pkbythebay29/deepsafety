import io
import re
import sqlite3
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from deepsafety import DeepSafetyClient, create_app, mcp_server
from deepsafety.data_access import initialize_database
from tests.support import TOKENS, authenticated_client

SCENARIO = {"name": "private", "model_profile": {"domain": "integrated_consequence"}}
MOC = {"title": "test", "change_type": "equipment"}


@pytest.fixture(scope="module")
def alice():
    with authenticated_client() as client:
        yield client


@pytest.fixture(scope="module")
def bob():
    with authenticated_client("bob") as client:
        yield client


def test_all_documented_operations_require_authentication():
    app = create_app()
    with TestClient(app, base_url="http://localhost") as anon:
        assert anon.get("/health").status_code == 200
        for path, methods in app.openapi()["paths"].items():
            if path in {"/", "/health"}:
                continue
            for method in methods:
                url = re.sub(r"{\w+}", "sample", path)
                assert anon.request(method.upper(), url).status_code == 401, (method, path)
        assert anon.get("/models", headers={"Authorization": "Bearer " + TOKENS["alice"]}).status_code == 401


def test_host_and_auth_headers(alice):
    assert alice.get("/models", headers={"Host": "other.invalid"}).status_code == 400
    assert alice.get("/models", headers={"Authorization": "Bearer invalid"}).status_code == 401
    duplicate = [("Authorization", "Bearer " + value) for value in TOKENS.values()]
    assert alice.get("/models", headers=duplicate).status_code == 401
    response = alice.get("/models", headers={"Origin": "https://other.invalid"})
    assert "access-control-allow-origin" not in response.headers
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_invalid_configuration_and_cors(monkeypatch):
    for key, value in (("API_KEYS", '{"local":"invalid"}'), ("API_KEYS", "[]"),
                       ("ALLOWED_HOSTS", "*.invalid"), ("CORS_ORIGINS", "*"), ("MAX_BODY_BYTES", "-1")):
        with monkeypatch.context() as m:
            m.setenv("DEEPSAFETY_" + key, value)
            with pytest.raises(RuntimeError):
                create_app()
    origin = "https://ui.example"
    monkeypatch.setenv("DEEPSAFETY_CORS_ORIGINS", origin)
    with authenticated_client() as client:
        preflight = client.options("/scenarios", headers={
            "Origin": origin, "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        })
        assert preflight.headers["access-control-allow-origin"] == origin


def test_owner_bound_records_and_children(alice, bob):
    key = {"Idempotency-Key": uuid.uuid4().hex}
    scenario = alice.post("/scenarios", json=SCENARIO, headers=key).json()
    sid = scenario["id"]
    assert alice.post("/scenarios", json=SCENARIO, headers=key).json() == scenario
    assert bob.post("/scenarios", json=SCENARIO, headers=key).json()["id"] != sid
    assert bob.patch(f"/scenarios/{sid}", json={"notes": "edit"}).status_code == 404
    assert bob.delete(f"/scenarios/{sid}").status_code == 404
    assert bob.post(f"/scenarios/{sid}/clone").status_code == 404
    assert bob.get(f"/scenarios/{sid}/versions").status_code == 404
    analysis = {"scenario_id": sid, "analysis_type": "integrated_consequence"}
    assert bob.post("/analyses", json=analysis).status_code == 404
    submitted = alice.post("/analyses", json=analysis).json()
    assert bob.get("/jobs/" + submitted["job_id"]).status_code == 404
    aid = submitted["resource_id"]
    simulation = {"scenario_id": sid, "sampling": {"method": "random", "iterations": 3}, "retain_samples": True}
    sim = alice.post("/simulations", json=simulation).json()["resource_id"]
    for child in ("samples", "sensitivity"):
        assert bob.get(f"/simulations/{sim}/{child}").status_code == 404
    grid = dict(x_min=0, x_max=1, y_min=0, y_max=1, dx=1, dy=1)
    heat = {"source": {"id": aid, "type": "analysis"}, "heatmap_type": "deterministic_value",
            "metric": "fatality_risk_index", "grid": grid}
    assert bob.post("/heatmaps", json=heat).status_code == 404
    hid = alice.post("/heatmaps", json=heat).json()["resource_id"]
    grid["dx"] = 0.00001
    assert alice.post("/heatmaps", json=heat).status_code == 400
    tree = alice.post("/fault-trees", json={"name": "test", "root": {"id": "test"}}).json()["id"]
    points = [{"latitude": n, "longitude": n} for n in (1, 2)]
    route = alice.post("/gis/pipeline-routes", json={"name": "test", "points": points}).json()["id"]
    assert bob.post("/mocs", json={**MOC, "baseline_scenario_id": sid}).status_code == 404
    moc = alice.post("/mocs", json=MOC).json()["id"]
    report = {"report_type": "scenario_summary", "source_type": "scenario", "source_id": sid}
    assert bob.post("/reports", json=report).status_code == 404
    rid = alice.post("/reports", json=report).json()["resource_id"]
    assert bob.get("/reports/" + rid).status_code == 404
    for collection, resource in (("scenarios", sid), ("analyses", aid), ("simulations", sim),
                                 ("heatmaps", hid), ("fault-trees", tree), ("mocs", moc),
                                 ("gis/pipeline-routes", route)):
        path = f"/{collection}/{resource}"
        assert alice.get(path).status_code == 200
        assert bob.get(path).status_code == 404
        assert resource not in {item["id"] for item in bob.get("/" + collection).json()["items"]}
    for path in ("/analyses", "/simulations"):
        assert bob.get(path, params={"scenario_id": sid}).json()["items"] == []
    assert sid not in bob.get("/scenarios", params={"q": "private", "status": "draft"}).text


def test_change_workflow_and_action_access(alice, bob):
    change = "/mocs/" + alice.post("/mocs", json=MOC).json()["id"]
    assert alice.post(change + "/close", json={}).status_code == 409
    assert alice.post(change + "/approvals", json={"decision": "approve"}).status_code == 409
    assert alice.post(change + "/submit").status_code == 200
    assert alice.post(change + "/screen", json={}).status_code == 200
    actions = change + "/actions"
    action = actions + "/" + alice.post(actions, json={"title": "test"}).json()["id"]
    assert bob.get(actions).status_code == 404
    assert bob.patch(action, json={"status": "complete"}).status_code == 404
    assert alice.post(change + "/approvals", json={"decision": "approve"}).status_code == 201
    assert alice.get(change).json()["etag"] == 'W/"4"'
    assert alice.post(change + "/close", json={}).status_code == 409
    assert alice.patch(action, json={"status": "complete"}).status_code == 200
    assert alice.post(change + "/close", json={}).status_code == 200
    assert alice.post(actions, json={"title": "new"}).status_code == 409
    sid = alice.post("/scenarios", json=SCENARIO).json()["id"]
    delta = {"baseline_scenario_id": sid, "proposed_scenario_id": sid}
    assert alice.post("/mocs/absent/delta-analysis", json=delta).status_code == 404


def test_result_cache_isolation_and_grid_limit(alice, bob):
    plume = {"releaseRate": 2, "windSpeed": 3, "releaseHeight": 0, "stabilityClass": "D",
             "receptorGrid": {"xMin": 50, "xMax": 100, "dx": 50}}
    result = alice.post("/dispersion/gaussian-plume", json=plume).json()
    lookup = {"dispersionResultId": result["resultId"], "threshold": 1}
    assert alice.post("/dispersion/isopleth", json=lookup).status_code == 200
    assert bob.post("/dispersion/isopleth", json=lookup).status_code == 400
    plume["receptorGrid"]["dx"] = 0
    assert alice.post("/dispersion/gaussian-plume", json=plume).status_code == 400


def test_invalid_and_oversized_input(alice, monkeypatch):
    assert alice.post("/scenarios", content="bad", headers={"Content-Type": "text/plain"}).status_code == 415
    for content in ('{"inputs":{"a":1e999}}', '{"a":NaN}', '[', '[' * 40 + ']' * 40):
        assert alice.post("/scenarios", content=content, headers={"Content-Type": "application/json"}).status_code == 400
    private = "private-validation-marker"
    resp = alice.post("/scenarios", json={"model_profile": private})
    assert resp.status_code == 422 and private not in resp.text
    point = {"latitude": 95, "longitude": 0}
    assert alice.post("/gis/pipeline-routes", json={"name": "test", "points": [point, point]}).status_code == 422
    assert alice.get("/scenarios?page_token=-1").status_code == 400
    assert alice.post("/hazard-evaluation/hazop", json={"nodes": ["a"]*80, "guidewords": ["b"]*80}).status_code == 400
    monkeypatch.setenv("DEEPSAFETY_MAX_BODY_BYTES", "16")
    with authenticated_client() as limited:
        assert limited.post("/scenarios", json=SCENARIO).status_code == 413
        assert limited.post("/scenarios", content=iter([b"A"*8, b"B"*9])).status_code == 413


def test_atomic_writes_and_safe_error(alice, caplog):
    marker = uuid.uuid4().hex
    with patch("deepsafety.core_analysis._store_scenario_version", side_effect=sqlite3.DatabaseError(marker)):
        response = alice.post("/scenarios", json={**SCENARIO, "name": marker})
    assert response.status_code == 500
    assert marker not in response.text + caplog.text
    assert alice.get("/scenarios", params={"q": marker}).json()["items"] == []


def test_two_writers_and_nested_profile_patch(alice):
    path = "/scenarios/" + alice.post("/scenarios", json=SCENARIO).json()["id"]

    def update(domain):
        return alice.patch(path, json={"model_profile": {"domain": domain}}, headers={"If-Match": 'W/"1"'})

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(update, ("dispersion", "source_model")))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert alice.get(path).json()["version"] == 2


def test_legacy_rows_are_unassigned():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE scenarios (id TEXT PRIMARY KEY)")
    db.execute("INSERT INTO scenarios VALUES ('old')")
    initialize_database(db)
    initialize_database(db)
    assert db.execute("SELECT owner_id FROM scenarios").fetchone()[0] == ""
    db.close()


def test_client_boundaries_and_mcp(monkeypatch):
    with pytest.raises(ValueError):
        DeepSafetyClient("http://remote.invalid", token=TOKENS["bob"])
    client = DeepSafetyClient(token=TOKENS["alice"])
    for path in ("//other.invalid", "/%2e%2e/x", "relative", "/a#b"):
        with pytest.raises(ValueError):
            client.request("GET", path)
    with patch.object(httpx.Client, "send") as send:
        send.return_value = httpx.Response(200, json={}, request=httpx.Request("GET", "http://localhost"))
        client.list_scenarios(query="a&status=draft")
        req = send.call_args.args[0]
        assert req.url.params["q"] == "a&status=draft" and "status" not in req.url.params
        assert req.headers["authorization"] == "Bearer " + TOKENS["alice"]
    with patch.object(mcp_server, "_call_api") as call:
        assert mcp_server._handle_tool_call("call_api_path", {"path": "/scenarios"})["isError"]
        assert mcp_server._handle_tool_call("get_model", {"model_id": "../x"})["isError"]
        call.assert_not_called()
        call.side_effect = RuntimeError("private-message")
        assert "private-message" not in str(mcp_server._handle_tool_call("list_models", {}))
    for raw in (b"Content-Length: -1\r\n\r\n", b"Content-Length: 3000000\r\n\r\n", b"Content-Length: 1\r\n\r\nx"):
        monkeypatch.setattr(mcp_server.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(raw)))
        assert mcp_server._read_message() is None


def test_schema_duplicate_input_photo_and_pagination(alice):
    schema = alice.get("/openapi.json").json()["paths"]
    assert schema["/scenarios"]["post"]["security"] == [{"BearerToken": []}]
    assert "security" not in schema["/health"]["get"]
    assert alice.post("/signs/analyze", json={
        "observed_text": "test", "image_base64": "bad", "image_media_type": "image/png",
    }).status_code == 422
    assert alice.post("/scenarios", content='{"name":"a","name":"b"}',
                      headers={"Content-Type": "application/json"}).status_code == 400
    scenario = alice.post("/scenarios", json=SCENARIO).json()
    path = "/scenarios/" + scenario["id"]
    assert alice.patch(path, json={"notes": "change"}).status_code == 200
    page = alice.get(path + "/versions?page_size=1").json()
    assert page["pagination"]["next_page_token"] == "1"
    assert alice.get(path + "/versions?page_size=1&page_token=1").json()["items"][0]["version"] == 1
    assert alice.post("/models/fire.point_source_heat_flux/calculate", json={
        "inputs": {"distance_m": 35, "burning_rate_kg_s": 2.5, "heat_of_combustion_kj_kg": 46000},
        "constants": {"fire.default_radiative_fraction": "invalid"},
    }).status_code == 400


def test_workflow_and_container_references_are_pinned():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for workflow in (root / ".github/workflows").glob("*.yml"):
        for ref in re.findall(r"uses:\s*(\S+)", workflow.read_text()):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", ref)
    for image in re.findall(r"^FROM (\S+)", (root / "Dockerfile").read_text(), re.M):
        assert re.fullmatch(r".+@sha256:[0-9a-f]{64}", image)


def test_mcp_criteria_defaults_reach_the_authenticated_api(alice):
    def forward(method, path, body):
        response = alice.request(method, path, json=body)
        response.raise_for_status()
        return response.json()

    with patch.object(mcp_server, "_call_api", side_effect=forward):
        result = mcp_server._handle_tool_call("lookup_toxic_criteria", {"chemical": "ammonia"})
    assert result["structuredContent"]["outputs"]["criteria"]
