"""Master §7: every route under /api/agent/chemstation/ checks the agent's
token itself: no token 401, a bad token 401, a disabled instrument 403, and
another instrument's sequence, run or request 404."""
from __future__ import annotations

import pytest

from lane_h_helpers import cshub, make_sequence  # noqa: F401

flask = pytest.importorskip("flask")

import chemstation_api  # noqa: E402
import cs_control  # noqa: E402

PREFIX = "/api/agent/chemstation/"


@pytest.fixture()
def env(cshub):
    app = flask.Flask(__name__)
    app.register_blueprint(chemstation_api.bp)
    seq_id, (run_id,) = make_sequence(cshub.db, [{"name": "Blank", "kind": "blank", "vial": 1}])
    req = cs_control.issue("gc2", "wake", {}, by="t", db=cshub.db)
    routes = [("POST", PREFIX + "events", {"events": []}),
              ("POST", PREFIX + "inventory", {"methods": []}),
              ("GET", PREFIX + "control?wait=1", None),
              ("POST", PREFIX + f"control/{req['id']}", {"state": "accepted"}),
              ("POST", PREFIX + f"sequences/{seq_id}/next", {"restarted": False, "status": None}),
              ("POST", PREFIX + f"sequences/{seq_id}/table", {}),
              ("POST", PREFIX + f"runs/{run_id}", {"state": "started", "data_file": "GC2_R000001"})]
    return app.test_client(), cshub, routes


def _call(client, method, path, body, token):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if method == "GET":
        return client.get(path, headers=headers)
    return client.post(path, json=body, headers=headers)


@pytest.mark.parametrize("i", range(7))
def test_no_token_bad_token_and_disabled(env, i):
    client, cshub, routes = env
    method, path, body = routes[i]
    assert _call(client, method, path, body, None).status_code == 401
    assert _call(client, method, path, body, "not-a-token").status_code == 401
    assert _call(client, method, path, body, cshub.tokens["gc3"]).status_code == 403


@pytest.mark.parametrize("i", [3, 4, 5, 6])
def test_another_instruments_ids_are_404(env, i):
    client, cshub, routes = env
    method, path, body = routes[i]
    assert _call(client, method, path, body, cshub.tokens["gc1"]).status_code == 404


def test_every_route_is_under_the_prefix(env):
    client, _cshub, _routes = env
    rules = [r.rule for r in client.application.url_map.iter_rules() if r.endpoint != "static"]
    assert len(rules) == 7 and all(r.startswith(PREFIX) for r in rules)
