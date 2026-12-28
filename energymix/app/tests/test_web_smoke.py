"""Rooktest van de hele add-on: engine met nepdata (zoals de demo), plannen, en elke API-route.

Bedoeld om updates van aiohttp, highspy, Python of de HA-basisimage te vangen: als iets hier
breekt, draait de add-on bij Erik ook niet meer. Raakt geen HA, Tibber of Victron.
"""

import asyncio
import shutil
from datetime import date, timedelta

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

from energymix import demo
from energymix.config import Config
from energymix.store import Store
from energymix.web import create_app


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    """Eén keer een maand nephistorie aanmaken (kost een paar seconden); elke test krijgt een kopie."""
    path = tmp_path_factory.mktemp("demo") / "db.sqlite"
    store = Store(path)
    asyncio.run(demo.build(None, store))
    store.db.close()
    return path


@pytest.fixture
async def client(tmp_path, monkeypatch, demo_db):
    # Instellingen uit het dashboard niet naar /data/settings.json schrijven
    monkeypatch.setattr(Config.update, "__defaults__", (tmp_path / "settings.json",))
    shutil.copy(demo_db, tmp_path / "db.sqlite")
    async with aiohttp.ClientSession() as session:
        engine = await demo.build(session, Store(tmp_path / "db.sqlite"))
        async with TestClient(TestServer(create_app(engine))) as c:
            c.engine = engine
            yield c


async def get_json(client, path, status=200):
    r = await client.get(path)
    assert r.status == status, f"{path}: {r.status} {await r.text()}"
    return await r.json()


async def test_engine_plans_without_errors(client):
    e = client.engine
    assert e.errors == [], e.errors
    assert e.plan is not None and len(e.plan.slots) >= 24 * 4
    # Elk kwartier heeft een geldig accuniveau en een prijs
    for s in e.plan.slots:
        assert 0 <= s.soc <= 100
        assert s.price is not None


async def test_status_has_everything_the_dashboard_needs(client):
    body = await get_json(client, "/api/status")
    for key in ("plan", "state", "live", "today", "helpers", "story", "errors", "actions"):
        assert key in body, key
    assert body["errors"] == []
    assert body["plan"]["slots"]
    assert body["state"]["soc"] is not None


@pytest.mark.parametrize("path", [
    "/api/live", "/api/decisions", "/api/stats", "/api/review", "/api/hindsight",
    "/api/appliances", "/api/settings", "/api/entities?q=sensor",
])
async def test_get_routes_answer(client, path):
    await get_json(client, path)


async def test_review_and_hindsight_for_yesterday(client):
    day = (date.today() - timedelta(days=1)).isoformat()
    body = await get_json(client, f"/api/review?day={day}")
    assert len(body["slots"]) in (92, 96, 100)  # zomer/wintertijd
    await get_json(client, f"/api/hindsight?day={day}")
    await get_json(client, "/api/review?day=gisteren", status=400)


async def test_settings_round_trip(client):
    r = await client.post("/api/settings", json={"battery_margin_pct": 7, "niet_bestaand": 1})
    assert r.status == 200
    fields = {f["key"]: f for f in (await r.json())["fields"]}
    assert fields["battery_margin_pct"]["value"] == 7
    assert client.engine.base_cfg.battery_margin_pct == 7


async def test_helper_and_boost(client):
    # (/api/replan haalt eerst verse Tibber-prijzen op, dat kan hier niet)
    r = await client.post("/api/helper", json={"key": "car_charge", "value": "cheapest"})
    assert r.status == 200
    r = await client.post("/api/helper", json={"key": "bestaat_niet", "value": 1})
    assert r.status == 400
    r = await client.post("/api/battery_boost", json={"kwh": 5, "hours": 12})
    assert r.status == 200
    r = await client.post("/api/battery_boost", json={"cancel": True})
    assert r.status == 200
    r = await client.post("/api/battery_boost", json={"kwh": "veel"})
    assert r.status == 400
    assert client.engine.errors == []


async def test_index_served_or_clear_message(client):
    r = await client.get("/")
    # In de image is de frontend gebouwd; in een kale checkout zegt hij dat netjes
    assert r.status in (200, 503)
    if r.status == 200:
        assert "<div" in await r.text()
