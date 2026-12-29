"""Evapotranspiration models.

They run locally on numpy arrays of shape (images, rows, columns). The inputs
are Landsat and ERA5 bands, as prepared by `geeet`, plus the day of the year
("doy"), standard "time" in hours, "latitude" and "longitude".
"""

import abc
from collections.abc import Mapping
import math

from geeet import solar, tseb
import numpy as np

Inputs = Mapping[str, np.ndarray]

# The 2 m air temperature must stay above the canopy's displacement height.
# shortcut: orchards are modeled as 2 m tall, use blended weather heights if
# their accuracy matters.
_MAX_MODEL_HEIGHT_M = 2.0


class EvapotranspirationModel(abc.ABC):
    """Computes the evapotranspiration of a field."""

    @abc.abstractmethod
    def latent_heat(self, inputs: Inputs, height_m: float) -> np.ndarray:
        """Returns the latent heat flux when each image was taken, in W/m²."""

    def daily_et(self, inputs: Inputs, height_m: float) -> np.ndarray:
        """Returns the evapotranspiration of each image's day, in mm/day.

        Args:
            inputs: Satellite and weather data, NaN where there are clouds.
            height_m: Crop height.
        """
        # The numpy version: in geeet 0.3.0 the Earth Engine one computes days
        # that are too long, which overestimates ET.
        daily_ratio = solar.rad_ratio(
            doy=inputs["doy"],
            time=inputs["time"],
            longitude=inputs["longitude"],
            latitude=inputs["latitude"],
        )
        with np.errstate(all="ignore"):  # Clouds are NaN.
            flux = self.latent_heat(inputs, height_m)
        return np.maximum(flux, 0) * daily_ratio


class TsebModel(EvapotranspirationModel):
    """Two-source energy balance: soil and canopy are solved separately."""

    def latent_heat(self, inputs, height_m):
        return tseb.tseb_series(
            Tr=inputs["radiometric_temperature"],
            NDVI=inputs["NDVI"],
            P=inputs["surface_pressure"],
            Ta=inputs["air_temperature"],
            Td=inputs["dewpoint_temperature"],
            U=inputs["wind_speed"],
            Sdn=inputs["solar_radiation"],
            Ldn=inputs["thermal_radiation"],
            Alb=inputs["albedo"],
            doy=inputs["doy"],
            time=inputs["time"],
            longitude=inputs["longitude"],
            latitude=inputs["latitude"],
            Vza=0,
            CH=min(height_m, _MAX_MODEL_HEIGHT_M),
            zU=10,
            zT=2,
        )["LE"]


class EnergyBalanceModel(EvapotranspirationModel):
    """Single-source energy balance, LE = Rn - G - H."""

    _EMISSIVITY = 0.98
    _STEFAN_BOLTZMANN = 5.67e-8  # W/m²/K⁴
    _AIR_HEAT_CAPACITY = 1005  # J/kg/K
    _DRY_AIR_GAS_CONSTANT = 287.05  # J/kg/K
    _VON_KARMAN = 0.41

    @classmethod
    def resistance_factor(cls, height_m: float) -> float:
        """Returns ra * wind speed for a crop height (FAO-56 equation 4)."""
        height = min(height_m, _MAX_MODEL_HEIGHT_M)
        displacement = 2 / 3 * height
        roughness = 0.123 * height
        return (
            math.log((10 - displacement) / roughness)
            * math.log((2 - displacement) / (0.1 * roughness))
            / cls._VON_KARMAN**2
        )

    def latent_heat(self, inputs, height_m):
        ts = inputs["radiometric_temperature"]
        ta = inputs["air_temperature"]
        rn = (1 - inputs["albedo"]) * inputs["solar_radiation"] + (
            self._EMISSIVITY
            * (inputs["thermal_radiation"] - self._STEFAN_BOLTZMANN * ts**4)
        )
        soil_heat = rn * (0.05 + 0.18 * np.exp(-0.521 * inputs["NDVI"]))
        air_density = inputs["surface_pressure"] / (
            self._DRY_AIR_GAS_CONSTANT * ta
        )
        # Calm air would make the resistance infinite.
        resistance = self.resistance_factor(height_m) / np.maximum(
            inputs["wind_speed"], 0.5
        )
        sensible_heat = (
            air_density * self._AIR_HEAT_CAPACITY * (ts - ta) / resistance
        )
        return rn - soil_heat - sensible_heat


MODELS = {"tseb": TsebModel, "energy_balance": EnergyBalanceModel}


def reference_et(
    t_mean: float,
    t_min: float,
    t_max: float,
    t_dew: float,
    wind_10m: float,
    net_radiation: float,
    pressure: float,
) -> float:
    """Returns daily reference evapotranspiration (FAO-56 Penman-Monteith).

    Args:
        t_mean: Mean air temperature, °C.
        t_min: Minimum air temperature, °C.
        t_max: Maximum air temperature, °C.
        t_dew: Dew point, °C.
        wind_10m: Wind speed at 10 m, m/s.
        net_radiation: Net radiation, MJ/m²/day.
        pressure: Air pressure, kPa.

    Returns:
        Reference evapotranspiration in mm/day, never negative.
    """

    def saturation(t):
        return 0.6108 * math.exp(17.27 * t / (t + 237.3))

    wind = wind_10m * 0.748  # 10 m to 2 m, FAO-56 equation 47.
    slope = 4098 * saturation(t_mean) / (t_mean + 237.3) ** 2
    gamma = 0.000665 * pressure
    deficit = (saturation(t_min) + saturation(t_max)) / 2 - saturation(t_dew)
    et0 = (
        0.408 * slope * net_radiation
        + gamma * 900 / (t_mean + 273) * wind * deficit
    ) / (slope + gamma * (1 + 0.34 * wind))
    return max(et0, 0.0)
