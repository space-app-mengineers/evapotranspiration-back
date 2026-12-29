"""Crop parameters.

Kc and heights: FAO-56 table 12 (initial Kc from the crop group where the crop
has none). Stage lengths: FAO-56 table 11, Mediterranean row or the nearest
climate listed. https://www.fao.org/4/x0490e/x0490e0b.htm

The latent heat of vaporization is a property of water, not of the crop, so it
lives in `models.py`.
"""

import dataclasses
import datetime


@dataclasses.dataclass(frozen=True)
class Crop:
    """A crop and its FAO-56 single crop coefficient curve.

    Attributes:
        id: Stable identifier used by the API.
        name_es: Spanish name, as used in Chile.
        name_en: English name.
        emoji: Icon for the interface.
        kc: Crop coefficient at the initial, mid and end stages.
        height_m: Maximum crop height.
        stages: Days in the initial, development, mid and late stages. None for
            crops that stay green all year, which use the mid-stage Kc.
        planting_month: Default month of planting (or budbreak). None for crops
            that stay green all year.
    """

    id: str
    name_es: str
    name_en: str
    emoji: str
    kc: tuple[float, float, float]
    height_m: float
    stages: tuple[int, int, int, int] | None = None
    # Assumed typical months for central Chile, not from a published calendar.
    # The farmer can choose another one.
    planting_month: int | None = None

    def kc_on(self, day: datetime.date) -> float | None:
        """Returns the crop coefficient on a date, or None out of season."""
        kc_ini, kc_mid, kc_end = self.kc
        if self.stages is None:
            return kc_mid
        planted = datetime.date(day.year, self.planting_month, 1)
        if planted > day:
            planted = planted.replace(year=day.year - 1)
        age = (day - planted).days
        initial, development, mid, late = self.stages
        if age < initial:
            return kc_ini
        age -= initial
        if age < development:
            return kc_ini + (kc_mid - kc_ini) * age / development
        age -= development
        if age < mid:
            return kc_mid
        age -= mid
        if age < late:
            return kc_mid + (kc_end - kc_mid) * age / late
        return None


_ALL = (
    Crop("tomato", "Tomate", "Tomato", "🍅", (0.6, 1.15, 0.8), 0.6,
         (30, 40, 45, 30), 10),
    Crop("lettuce", "Lechuga", "Lettuce", "🥬", (0.7, 1.0, 0.95), 0.3,
         (20, 30, 15, 10), 9),
    Crop("sweet_corn", "Choclo", "Sweet corn", "🌽", (0.3, 1.15, 1.05), 1.5,
         (20, 25, 25, 10), 10),
    Crop("potato", "Papa", "Potato", "🥔", (0.5, 1.15, 0.75), 0.6,
         (25, 30, 45, 30), 9),
    Crop("onion", "Cebolla", "Onion", "🧅", (0.7, 1.05, 0.75), 0.4,
         (15, 25, 70, 40), 9),
    Crop("table_grape", "Uva de mesa", "Table grape", "🍇", (0.3, 0.85, 0.45),
         2.0, (20, 50, 75, 60), 9),
    Crop("avocado", "Palta", "Avocado", "🥑", (0.6, 0.85, 0.75), 3.0),
    Crop("alfalfa", "Alfalfa", "Alfalfa", "🌿", (0.4, 0.95, 0.9), 0.7),
)

CROPS = {crop.id: crop for crop in _ALL}
