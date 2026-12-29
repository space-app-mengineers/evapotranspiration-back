"""Where evapotranspiration data comes from: Earth Engine or a demo."""

import abc
from concurrent import futures
import datetime
import functools
import io
import math

import ee
from geeet import solar
from geeet.eepredefined import landsat
import numpy as np
import requests

from labkence import models
from labkence.crops import Crop
from labkence.field import Field

DailySeries = dict[datetime.date, float]


def read_pixels(content: bytes) -> np.ndarray:
    """Reads an NPY file from Earth Engine as (bands, rows, columns)."""
    # The header names every band. Where satellite passes overlap, there are
    # enough images to exceed numpy's default limit of 10,000 characters.
    pixels = np.load(io.BytesIO(content), max_header_size=200_000)
    return np.stack([pixels[name] for name in pixels.dtype.names])


class NoDataError(Exception):
    """There are no usable satellite images for the field."""


class EtSource(abc.ABC):
    """Provides evapotranspiration, in mm/day, for a field and period."""

    @abc.abstractmethod
    def et_maps(self, field: Field, crop: Crop, start: datetime.date,
                end: datetime.date) -> tuple[list[datetime.date], np.ndarray]:
        """Returns the date and ET map of each satellite image.

        The maps have shape (images, *field.grid_shape), NaN under clouds.
        """

    @abc.abstractmethod
    def reference_et(self, field: Field, start: datetime.date,
                     end: datetime.date) -> DailySeries:
        """Returns the reference ET of each day with weather data."""


class EarthEngineSource(EtSource):
    """Landsat 8/9 images and ERA5-Land weather from Google Earth Engine.

    Earth Engine only prepares the inputs. The model runs here, once, which is
    much faster than running it there for each result.
    """

    _NO_DATA = -9999
    _EPOCH = datetime.date(1970, 1, 1)
    _BANDS = (
        "albedo", "NDVI", "radiometric_temperature", "air_temperature",
        "dewpoint_temperature", "surface_pressure", "wind_speed",
        "solar_radiation", "thermal_radiation", "day", "doy", "time",
    )
    _DOWNLOADS = 4

    def __init__(self, model: models.EvapotranspirationModel):
        self._model = model
        # Neither depends on the crop, so trying another one is immediate.
        self._cached_inputs = functools.lru_cache(16)(self._download_inputs)
        self._cached_reference_et = functools.lru_cache(16)(
            self._download_reference_et
        )

    def et_maps(self, field, crop, start, end):
        inputs = self._cached_inputs(field, start, end, datetime.date.today())
        days = [
            self._EPOCH + datetime.timedelta(int(day))
            for day in inputs["day"][:, 0, 0]
        ]
        return days, self._model.daily_et(inputs, crop.height_m)

    def reference_et(self, field, start, end):
        return self._cached_reference_et(
            field, start, end, datetime.date.today()
        )

    # `_today` renews the caches daily: recent images arrive with some delay.
    def _download_inputs(self, field, start, end, _today) -> models.Inputs:
        step = (end - start) / self._DOWNLOADS
        limits = [start + step * i for i in range(self._DOWNLOADS)] + [end]
        with futures.ThreadPoolExecutor(self._DOWNLOADS) as pool:
            parts = list(
                pool.map(
                    lambda period: self._download_period(field, *period),
                    zip(limits, limits[1:]),
                )
            )
        bands = np.moveaxis(np.concatenate(parts), 1, 0)
        inputs = dict(zip(self._BANDS, bands))
        if not np.isfinite(inputs["albedo"]).any():
            raise NoDataError("No clear satellite images for this field")
        latitude, longitude = field.cell_centers
        inputs["latitude"] = np.broadcast_to(latitude, bands[0].shape)
        inputs["longitude"] = np.broadcast_to(longitude, bands[0].shape)
        # geeet expects the standard time of the nearest 15° meridian, which
        # is not the clock time in Chile.
        inputs["time"] = (
            inputs["time"] + solar.std_meridian(longitude) / 15
        ) % 24
        return inputs

    def _download_period(self, field, start, end) -> np.ndarray:
        """Returns an array of shape (images, bands, rows, columns)."""

        def prepare(image):
            clear = image.select("cloud_cover").eq(0)
            day = image.date().millis().divide(86_400_000).floor()
            when = ee.Image.constant(
                [day, image.getNumber("doy"), image.getNumber("time")]
            ).rename(["day", "doy", "time"])
            weather_and_surface = image.select(self._BANDS[:-3])
            return weather_and_surface.updateMask(clear).addBands(when).toFloat()

        images = landsat.collection(
            start.isoformat(),
            end.isoformat(),
            region=field.geojson,
            sat_list=["LANDSAT_8", "LANDSAT_9"],
            max_cc=70,
            era5=True,
        ).map(prepare)
        # An empty collection has no bands to download, so add a blank image.
        blank = (
            ee.Image.constant([self._NO_DATA] * len(self._BANDS))
            .rename(self._BANDS)
            .toFloat()
        )
        stack = images.merge(ee.ImageCollection([blank])).toBands()

        south, west, north, east = field.bounds
        rows, cols = field.grid_shape
        content = ee.data.computePixels(
            {
                "expression": stack.unmask(self._NO_DATA, False),
                "fileFormat": "NPY",
                "grid": {
                    "dimensions": {"width": cols, "height": rows},
                    "affineTransform": {
                        "scaleX": (east - west) / cols,
                        "shearX": 0,
                        "translateX": west,
                        "shearY": 0,
                        "scaleY": -(north - south) / rows,
                        "translateY": north,
                    },
                    "crsCode": "EPSG:4326",
                },
            }
        )
        data = read_pixels(content)
        data = data.reshape(-1, len(self._BANDS), rows, cols).astype(float)
        data[data == self._NO_DATA] = np.nan
        is_image = np.isfinite(data[:, self._BANDS.index("day"), 0, 0])
        return data[is_image]

    def _download_reference_et(self, field, start, end, _today):
        center = ee.Geometry(field.geojson).centroid(1)

        def at_center(image):
            values = image.reduceRegion(ee.Reducer.first(), center, 11132)
            date = image.date().format("YYYY-MM-dd")
            return ee.Feature(None, values.set("date", date))

        days = (
            ee.ImageCollection("ECMWF/ERA5_LAND/DAILY_AGGR")
            .filterDate(start.isoformat(), end.isoformat())
            .select(
                [
                    "temperature_2m",
                    "temperature_2m_min",
                    "temperature_2m_max",
                    "dewpoint_temperature_2m",
                    "u_component_of_wind_10m",
                    "v_component_of_wind_10m",
                    "surface_net_solar_radiation_sum",
                    "surface_net_thermal_radiation_sum",
                    "surface_pressure",
                ],
                ["t", "t_min", "t_max", "t_dew", "u", "v", "solar", "thermal",
                 "pressure"],
            )
        )
        rows = ee.FeatureCollection(days.map(at_center)).getInfo()
        series = {}
        for row in rows["features"]:
            day = row["properties"]
            if day.get("t") is None:  # ERA5-Land has no data over water.
                continue
            series[datetime.date.fromisoformat(day["date"])] = (
                models.reference_et(
                    t_mean=day["t"] - 273.15,
                    t_min=day["t_min"] - 273.15,
                    t_max=day["t_max"] - 273.15,
                    t_dew=day["t_dew"] - 273.15,
                    # shortcut: speed of the daily mean wind vector, which is
                    # a bit low; use hourly ERA5 if windy sites look wrong.
                    wind_10m=math.hypot(day["u"], day["v"]),
                    net_radiation=(day["solar"] + day["thermal"]) / 1e6,
                    pressure=day["pressure"] / 1000,
                )
            )
        return series


class DemoSource(EtSource):
    """Synthetic data with a plausible shape, for use without credentials."""

    def et_maps(self, field, crop, start, end):
        reference = self.reference_et(field, start, end)
        days = list(reference)[::8]
        means = np.array(
            [
                reference[day]
                * ((crop.kc_on(day) or 0.25) * 0.9 + 0.08 * math.sin(8 * i))
                for i, day in enumerate(days)
            ]
        )
        rows, cols = field.grid_shape
        row, col = np.indices((rows, cols))
        pattern = 1 + 0.25 * np.sin(3 * row / rows) * np.cos(4 * col / cols)
        return days, means[:, None, None] * pattern

    def reference_et(self, field, start, end):
        days = (
            start + datetime.timedelta(n) for n in range((end - start).days)
        )
        # Central Chile: about 6.5 mm/day in January and 1 in July.
        return {
            day: 3.75
            + 2.75 * math.cos(2 * math.pi * (day.timetuple().tm_yday - 10) / 365)
            for day in days
        }


class SatelliteImageRetriever:
    """Downloads true-color Landsat 8 pictures from Earth Engine."""

    def around_point(self, lat: float, lng: float) -> bytes:
        """Returns a PNG of the 20 km around a point."""
        return self._download(ee.Geometry.Point([lng, lat]).buffer(10000))

    def of_field(self, field: Field) -> bytes:
        """Returns a PNG of a field."""
        return self._download(ee.Geometry(field.geojson))

    def _download(self, region: ee.Geometry) -> bytes:
        today = datetime.date.today()
        image = (
            ee.ImageCollection("LANDSAT/LC08/C02/T1_TOA")
            .filterDate(
                (today - datetime.timedelta(365)).isoformat(),
                today.isoformat(),
            )
            .filterBounds(region)
            .median()
            .select(["B4", "B3", "B2"])
        )
        url = image.getThumbURL(
            {
                "region": region.bounds(),
                "dimensions": 512,
                "format": "png",
                "min": 0,
                "max": 0.3,
            }
        )
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        return response.content
