"""Labkence HTTP API."""

import dataclasses
import datetime
import logging
import time

import ee
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import pydantic
import requests

from labkence import models, sources
from labkence.analyzer import WaterUseAnalyzer
from labkence.config import Settings
from labkence.crops import CROPS
from labkence.field import Field
from labkence.rate_limit import RateLimiter

logger = logging.getLogger("uvicorn.error")
settings = Settings.from_env()

if settings.demo_mode:
    source = sources.DemoSource()
else:
    key = settings.ee_service_account_key
    ee.Initialize(
        ee.ServiceAccountCredentials(key_data=key) if key else "persistent",
        project=settings.ee_project,
    )
    source = sources.EarthEngineSource(models.MODELS[settings.et_model]())
analyzer = WaterUseAnalyzer(source)
images = sources.SatelliteImageRetriever()
rate_limiter = RateLimiter()

app = FastAPI(title="Labkence")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


class Corner(pydantic.BaseModel):
    """A corner of the field."""

    lat: float = pydantic.Field(ge=-85, le=85)
    lng: float = pydantic.Field(ge=-180, le=180)


class AnalysisRequest(pydantic.BaseModel):
    """What the farmer selected."""

    corners: list[Corner]
    crop: str
    planting_month: int | None = pydantic.Field(None, ge=1, le=12)


@app.exception_handler(ee.EEException)
@app.exception_handler(requests.RequestException)
def satellite_error(_: Request, error: Exception) -> JSONResponse:
    """Hides provider errors from the client but keeps them in the log."""
    logger.error("Satellite data request failed", exc_info=error)
    return JSONResponse({"detail": "satellite_unavailable"}, status_code=502)


def _field(corners: list[tuple[float, float]]) -> Field:
    try:
        return Field(corners)
    except ValueError as error:
        raise HTTPException(422, "invalid_field") from error


def _limit_rate(request: Request):
    # Render's proxy, Cloudflare, sets this header. Without it, everyone behind
    # a proxy shares one limit, which is still safe.
    visitor = request.headers.get("cf-connecting-ip", request.client.host)
    if not rate_limiter.allow(visitor, time.monotonic()):
        raise HTTPException(429, "too_many_requests")


def _require_satellite():
    if settings.demo_mode:
        raise HTTPException(503, "not_available_in_demo_mode")


@app.get("/")
def root():
    """Returns a health message."""
    return {"message": "Labkence", "demo": settings.demo_mode}


@app.get("/crops")
def list_crops():
    """Lists the crops that can be analyzed."""
    return [
        {
            "id": crop.id,
            "name": {"es": crop.name_es, "en": crop.name_en},
            "emoji": crop.emoji,
            "planting_month": crop.planting_month,
        }
        for crop in CROPS.values()
    ]


@app.post("/analysis", dependencies=[Depends(_limit_rate)])
def analyze(request: AnalysisRequest):
    """Reports a field's water use over the last 12 complete months."""
    crop = CROPS.get(request.crop)
    if crop is None:
        raise HTTPException(422, "unknown_crop")
    if request.planting_month is not None:
        crop = dataclasses.replace(crop, planting_month=request.planting_month)
    field = _field([(c.lat, c.lng) for c in request.corners])
    try:
        report = analyzer.analyze(field, crop, datetime.date.today())
    except sources.NoDataError as error:
        raise HTTPException(404, "no_clear_images") from error
    return {
        "demo": settings.demo_mode,
        "model": None if settings.demo_mode else settings.et_model,
        **report,
    }


@app.get("/get-image/{lat}/{lon}", dependencies=[Depends(_limit_rate)])
def get_image(lat: float, lon: float):
    """Returns a satellite picture around a point."""
    _require_satellite()
    return Response(images.around_point(lat, lon), media_type="image/png")


@app.get(
    "/get-polygon-image/{x1}/{y1}/{x2}/{y2}/{x3}/{y3}/{x4}/{y4}",
    dependencies=[Depends(_limit_rate)],
)
def get_polygon_image(
    x1: float, y1: float, x2: float, y2: float,
    x3: float, y3: float, x4: float, y4: float,
):
    """Returns a satellite picture of a field (x is longitude)."""
    _require_satellite()
    field = _field([(y1, x1), (y2, x2), (y3, x3), (y4, x4)])
    return Response(images.of_field(field), media_type="image/png")
