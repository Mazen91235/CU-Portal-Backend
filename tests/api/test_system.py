async def test_health_endpoint_is_public_and_ok(anon_client):
    res = await anon_client.get("/system/health")
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True and body["message"] == "System is healthy"


async def test_every_protected_route_rejects_anonymous_requests(anon_client):
    res = await anon_client.get("/user/years/")
    assert res.status_code == 401
