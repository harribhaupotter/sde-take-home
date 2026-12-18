"""The fixed contract: sample calls, GET /tools, POST /reset and the request envelope."""

import json

import jsonschema
import pytest

from tests.conftest import DATA, error_code

SAMPLES = json.loads((DATA / "sample_calls.json").read_text())
TOOL_NAMES = {
    "list_students",
    "get_roadmap",
    "list_sessions",
    "get_progress",
    "search_faqs",
    "reschedule_session",
    "escalate_to_coach",
    "log_feedback",
}


@pytest.mark.parametrize("case", SAMPLES, ids=[c["tool"] for c in SAMPLES])
def test_sample_call_matches_exactly(client, case):
    response = client.post(f"/tools/{case['tool']}", json=case["request"])
    assert response.status_code == 200
    assert response.json() == case["response"]


def test_tools_endpoint_lists_every_tool_with_valid_schema(client):
    tools = client.get("/tools").json()["tools"]
    assert {t["name"] for t in tools} == TOOL_NAMES
    for tool in tools:
        schema = tool["input_schema"]
        jsonschema.Draft202012Validator.check_schema(schema)
        assert schema["type"] == "object"
        assert schema["additionalProperties"] is False
        assert len(tool["description"]) > 150, f"{tool['name']} description is too thin for a model"
        assert "not_found" in tool["description"] or "invalid_request" in tool["description"]


@pytest.mark.parametrize("case", SAMPLES, ids=[c["tool"] for c in SAMPLES])
def test_sample_args_validate_against_published_schema(client, case):
    schemas = {t["name"]: t["input_schema"] for t in client.get("/tools").json()["tools"]}
    jsonschema.validate(case["request"]["args"], schemas[case["tool"]])


def test_schema_rejects_what_the_service_rejects(client):
    schemas = {t["name"]: t["input_schema"] for t in client.get("/tools").json()["tools"]}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"student_id": "ST001", "caller_id": "C01"}, schemas["get_roadmap"])
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {"student_id": "ST009", "reason": "x" * 61, "summary": "help"}, schemas["escalate_to_coach"]
        )


def test_tools_endpoint_documents_conventions_for_the_model(client):
    body = client.get("/tools").json()
    assert set(body["error_codes"]) == {"forbidden", "not_found", "invalid_request", "needs_clarification"}
    assert "never from what the user types" in body["identity"]
    for tool in body["tools"]:  # the same schema under the Anthropic and the OpenAI key
        assert tool["parameters"] == tool["input_schema"]


def test_unknown_tool_is_not_found(call):
    assert error_code(call("delete_student", "C01", "coach", student_id="ST001")) == "not_found"


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b'{"role": "teen", "args": {}}',
        b'{"caller_id": "", "role": "teen", "args": {}}',
        b'{"caller_id": "ST001", "role": "admin", "args": {}}',
        b'{"caller_id": "ST001", "role": "teen", "args": []}',
        b'{"caller_id": 1, "role": "teen", "args": {}}',
    ],
)
def test_malformed_envelope_is_invalid_request(client, body):
    response = client.post("/tools/list_students", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 200
    assert response.json()["error"]["code"] == "invalid_request"


def test_missing_args_means_no_args(client):
    body = client.post("/tools/list_students", json={"caller_id": "ST001", "role": "teen"}).json()
    assert body["ok"] and body["data"]["students"][0]["student_id"] == "ST001"


def test_every_response_is_http_200(client):
    assert (
        client.post(
            "/tools/get_roadmap", json={"caller_id": "P001", "role": "parent", "args": {"student_id": "ST002"}}
        ).status_code
        == 200
    )
