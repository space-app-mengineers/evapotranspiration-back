"""Tests that need no Earth Engine credentials."""

import datetime
import io
import os

from geeet import solar
import numpy as np
import pytest

os.environ["DEMO_MODE"] = "true"

from fastapi.testclient import TestClient

import main
from labkence import models, sources
from labkence.analyzer import WaterUseAnalyzer
from labkence.config import Settings
from labkence.crops import CROPS
from labkence.field import Field
from labkence.rate_limit import RateLimiter

SQUARE = [(-35.13, -71.27), (-35.13, -71.266), (-35.134, -71.266),
          (-35.134, -71.27)]
client = TestClient(main.app)


@pytest.fixture(autouse=True)
def fresh_rate_limit(monkeypatch):
    monkeypatch.setattr(main, "rate_limiter", RateLimiter())


def _body(corners=SQUARE, crop="tomato"):
    return {"crop": crop,
            "corners": [{"lat": lat, "lng": lng} for lat, lng in corners]}


def test_field_geometry():
    field = Field(SQUARE)
    assert field.area_ha == pytest.approx(0.445 * 0.364 * 100, rel=0.01)
    assert field.contains(-35.132, -71.268)
    assert not field.contains(-35.132, -71.28)


@pytest.mark.parametrize("corners", [
    SQUARE[:3],
    [SQUARE[0], SQUARE[2], SQUARE[1], SQUARE[3]],  # Bow tie.
    [(-35, -71), (-35, -70), (-36, -70), (-36, -71)],  # Too large.
    [SQUARE[0]] * 4,
])
def test_invalid_fields_are_rejected(corners):
    assert client.post("/analysis", json=_body(corners)).status_code == 422


def test_kc_curve():
    tomato = CROPS["tomato"]
    assert tomato.kc_on(datetime.date(2025, 10, 1)) == 0.6
    assert tomato.kc_on(datetime.date(2026, 1, 1)) == 1.15  # Crosses the year.
    assert tomato.kc_on(datetime.date(2026, 7, 1)) is None
    assert CROPS["avocado"].kc_on(datetime.date(2026, 7, 1)) == 0.85


def test_reference_et_matches_fao56_example_18():
    # Brussels, 6 July: ET0 = 3.9 mm/day. Dew point gives ea = 1.409 kPa.
    assert models.reference_et(
        t_mean=16.9, t_min=12.3, t_max=21.5, t_dew=12.09,
        wind_10m=2.078 / 0.748, net_radiation=13.28, pressure=100.1,
    ) == pytest.approx(3.88, abs=0.05)


# A clear summer morning over a tomato field near Talca, as downloaded from
# Earth Engine for 10 January 2026.
def _inputs(**changes):
    values = {
        "albedo": 0.18, "NDVI": 0.7, "radiometric_temperature": 306.0,
        "air_temperature": 297.0, "dewpoint_temperature": 283.0,
        "surface_pressure": 99500.0, "wind_speed": 2.0,
        "solar_radiation": 820.0, "thermal_radiation": 330.0,
        "doy": 10.0, "time": 9.57, "latitude": -35.13, "longitude": -71.27,
    } | changes
    return {name: np.full((1, 1, 1), value) for name, value in values.items()}


@pytest.mark.parametrize("name", models.MODELS)
def test_models_give_plausible_daily_et(name):
    model = models.MODELS[name]()
    for crop in CROPS.values():
        assert 1 < model.daily_et(_inputs(), crop.height_m).item() < 10
    assert np.isnan(model.daily_et(_inputs(NDVI=np.nan), 0.6)).all()


def test_day_length_is_real():
    # At this latitude, twilight to twilight in January is about 15 hours.
    sunrise, sunset = solar.compute_sunset_sunrise(
        doy=10.0, longitude=-71.27, latitude=-35.13)
    assert 14.4 < sunset - sunrise < 15.5


def test_every_crop_has_a_finite_resistance():
    for crop in CROPS.values():
        assert models.EnergyBalanceModel.resistance_factor(crop.height_m) > 0


def test_gaps_stay_empty_instead_of_zero():
    class OneImage(sources.DemoSource):
        def et_maps(self, field, *_):
            maps = np.full((2, *field.grid_shape), np.nan)
            maps[0, 2:] = 5.0  # Partly cloudy. The second image is all clouds.
            days = [datetime.date(2026, 1, 15), datetime.date(2026, 2, 15)]
            return days, maps

    report = WaterUseAnalyzer(OneImage()).analyze(
        Field(SQUARE), CROPS["tomato"], datetime.date(2026, 3, 9))
    assert report["months"][0]["month"] == "2025-03"
    assert report["months"][-1]["month"] == "2026-02"
    used = {m["month"]: m["used_mm"] for m in report["months"]}
    assert used["2026-01"] == 155 and used["2026-02"] is None
    assert report["used_mm"] == 155
    assert report["heatmap"]["values"][0][5] is None
    assert report["heatmap"]["values"][5][5] == 5.0


def test_field_without_clear_images():
    class Cloudy(sources.DemoSource):
        def et_maps(self, field, *_):
            return [datetime.date(2026, 1, 15)], np.full(
                (1, *field.grid_shape), np.nan)

    with pytest.raises(sources.NoDataError):
        WaterUseAnalyzer(Cloudy()).analyze(
            Field(SQUARE), CROPS["tomato"], datetime.date(2026, 3, 9))


def test_thin_fields_still_have_a_cell():
    sliver = Field([(-35.13, -71.27), (-35.13, -71.26998),
                    (-35.1305, -71.26), (-35.1305, -71.26002)])
    lats, lngs = sliver.cell_centers
    assert not any(map(sliver.contains, lats.flat, lngs.flat))
    assert sliver.cell_mask.sum() == 1


@pytest.mark.parametrize("crop", CROPS)
def test_analysis_endpoint(crop):
    report = client.post("/analysis", json=_body(crop=crop)).json()
    assert report["demo"] is True
    assert len(report["months"]) == 12
    assert report["used_m3"] > 0
    assert 0.5 < report["used_vs_need"] < 1.5
    cells = [v for row in report["heatmap"]["values"] for v in row]
    assert any(v is not None for v in cells)


def _needed_months(**extra):
    response = client.post("/analysis", json=_body() | extra)
    return {int(m["month"][-2:]) for m in response.json()["months"]
            if m["need_mm"] is not None}


def test_planting_month_moves_the_season():
    assert _needed_months() == {10, 11, 12, 1, 2}
    assert _needed_months(planting_month=12) == {12, 1, 2, 3, 4}


def test_planting_month_is_ignored_by_evergreen_crops():
    assert len(_needed_months(crop="avocado", planting_month=3)) == 12


@pytest.mark.parametrize("month", [0, 13])
def test_invalid_planting_month_is_rejected(month):
    body = _body() | {"planting_month": month}
    assert client.post("/analysis", json=body).status_code == 422


def test_rate_limit_per_visitor_and_day():
    limiter = RateLimiter(per_visitor_hour=2, per_day=4)
    assert [limiter.allow("a", now) for now in (0, 1, 2)] == [True, True, False]
    assert limiter.allow("b", 3)
    assert limiter.allow("a", 3601)  # The first request is over an hour old.
    assert not limiter.allow("c", 3602)  # The day is full.
    assert limiter.allow("c", 86_401)


def test_rate_limited_response(monkeypatch):
    monkeypatch.setattr(main, "rate_limiter", RateLimiter(per_visitor_hour=1))
    headers = {"cf-connecting-ip": "1.1.1.1", "Origin": "http://localhost:3000"}
    assert client.post(
        "/analysis", json=_body(), headers=headers).status_code == 200
    blocked = client.post("/analysis", json=_body(), headers=headers)
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == "too_many_requests"
    # Without this header the browser hides the reason from the page.
    assert "access-control-allow-origin" in blocked.headers
    headers["cf-connecting-ip"] = "2.2.2.2"
    assert client.post(
        "/analysis", json=_body(), headers=headers).status_code == 200


def test_service_account_key_is_not_printed():
    settings = Settings(ee_project="p", ee_service_account_key="secret")
    assert "secret" not in repr(settings)


def test_unknown_crop_and_bad_model():
    assert client.post("/analysis", json=_body(crop="x")).status_code == 422
    with pytest.raises(ValueError):
        Settings(et_model="x", demo_mode=True)


def test_reads_downloads_with_many_bands():
    names = [f"{i}_LC08_233085_20260101_surface_pressure" for i in range(600)]
    pixels = np.zeros((2, 3), dtype=[(name, "<f4") for name in names])
    pixels[names[7]] = 5
    content = io.BytesIO()
    np.save(content, pixels)
    data = sources.read_pixels(content.getvalue())
    assert data.shape == (600, 2, 3)
    assert (data[7] == 5).all() and data.sum() == 30
