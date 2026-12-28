from nexus.infrastructure.ratelimit import RateLimiter
from tests.api.test_human_input_e2e import publish
from tests.api.test_runs_api import RUNS, cfg, run_body  # noqa: F401
from tests.api.test_tools_api import H, P


def limiters(client, **kw):
    app = client._transport.app
    app.state.limiters = {**app.state.limiters, **kw}


async def test_api_bucket_refuses_with_429_and_retry_after_per_user(client, issuer, world, cfg):
    limiters(client, api=RateLimiter(6, 2))
    url = f"/api/v1/projects/{P(world)}/runs"
    assert [(await client.get(url, headers=H(issuer, world, "alice"))).status_code for _ in range(2)] == [200, 200]
    r = await client.get(url, headers=H(issuer, world, "alice"))
    assert r.status_code == 429 and r.json()["code"] == "rate.limited" and int(r.headers["retry-after"]) >= 1
    assert (await client.get(url, headers=H(issuer, world, "builder"))).status_code == 200  # another user is unaffected


async def test_unauthenticated_requests_do_not_spend_anyone_s_budget(client, issuer, world, cfg):
    limiters(client, api=RateLimiter(6, 1))
    url = f"/api/v1/projects/{P(world)}/runs"
    for _ in range(5):
        assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers=H(issuer, world, "alice"))).status_code == 200


async def test_run_submission_has_its_own_tighter_bucket(client, issuer, world, cfg):
    limiters(client, submit=RateLimiter(6, 1))
    wid = await publish(client, issuer, world)
    h = H(issuer, world, "quinn")
    assert (await client.post(RUNS(world), json=run_body(wid), headers=h)).status_code == 202
    r = await client.post(RUNS(world), json=run_body(wid), headers=h)
    assert r.status_code == 429 and "retry-after" in r.headers
    assert (await client.get(RUNS(world), headers=h)).status_code == 200  # reading is not throttled by it
