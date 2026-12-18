from __future__ import annotations

import pytest

from test_community_unified_actions import MUTATION, UNIFIED_ONLY, rest, service  # noqa: F401
from vinc_mcp.rest_api import _failure

FORBIDDEN = "Only community operators can do that."
PICK_HANDLE = "Pick a public handle before writing."
REPLAYED = "This mutation identifier already belongs to another request."

REFUSALS = [
    ("forbidden topic_save", "/v1/community",
     {"action": "topic_save", "client_name": "Codex", "payload": {"path": "physics", "nameEn": "Physics"}},
     403, {"code": "forbidden", "message": FORBIDDEN, "request_id": "req-f"}, "role_forbidden"),
    ("write without a public handle", "/v1/community",
     {"action": "share_withdraw", "client_name": "Codex", "payload": {"shareId": MUTATION, "reason": "x", "mutationId": MUTATION}},
     400, {"code": "username_required", "message": PICK_HANDLE, "request_id": "req-u"}, "invalid_argument"),
    ("replayed mutation with another body", "/v1/community",
     {"action": "share_withdraw", "client_name": "Codex", "payload": {"shareId": MUTATION, "reason": "y", "mutationId": MUTATION}},
     409, {"code": "edit_conflict", "message": REPLAYED, "request_id": "req-r"}, "conflict"),
    ("agent read outside the unified space", "/v1/community/read",
     {"action": "agent_detail", "payload": {"shareId": MUTATION, "version": 1}},
     400, {"code": "bad_request", "message": UNIFIED_ONLY, "request_id": "req-b"}, "invalid_argument"),
]


@pytest.mark.parametrize("why,path,body,status,error,rest_code", REFUSALS, ids=[r[0] for r in REFUSALS])
def test_rest_shows_the_account_message_and_code(service, why, path, body, status, error, rest_code):  # noqa: F811
    service["answer"] = (status, {"error": error})
    got_status, got = rest(service, path, body)
    assert got_status == status
    assert got["error"]["code"] == rest_code
    assert got["error"]["message"] == error["message"]
    assert got["error"]["details"] == {"account_code": error["code"],
                                       "account_request_id": error["request_id"]}
    assert got["error"]["request_id"].startswith("req_")
    assert len(service["requests"]) == 1


def test_extra_fields_of_the_account_error_stay_in_details(service):  # noqa: F811
    service["answer"] = (409, {"error": {"code": "edit_conflict", "message": "Someone changed this Agent while you were editing.",
                                         "request_id": "req-c", "currentRevision": 7}})
    status, got = rest(service, "/v1/community", {"action": "share_withdraw", "client_name": "Codex",
                                                  "payload": {"shareId": MUTATION, "reason": "Edit",
                                                              "mutationId": MUTATION}})
    assert status == 409 and got["error"]["code"] == "conflict"
    assert got["error"]["message"] == "Someone changed this Agent while you were editing."
    assert got["error"]["details"] == {"account_code": "edit_conflict", "account_request_id": "req-c",
                                       "currentRevision": 7}


@pytest.mark.parametrize("error,message,details", [
    ({"code": "username_required", "message": PICK_HANDLE}, PICK_HANDLE, {"account_code": "username_required"}),
    ({"code": "forbidden"}, "forbidden", {"account_code": "forbidden"}),
    ("share_withdrawn", "share_withdrawn", {"account_code": "share_withdrawn"}),
    ("Community request refused.", "Community request refused.", {}),
])
def test_failure_keeps_the_status_mapping_for_every_error_shape(error, message, details):
    got = _failure("vinc_community_share_withdraw", {"executed": False, "isError": True, "status": 400, "error": error})
    assert got == (400, "invalid_argument", message, details)
