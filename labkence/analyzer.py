"""Turns evapotranspiration data into a yearly water report for a field."""

from concurrent import futures
import datetime

import numpy as np

from labkence.crops import Crop
from labkence.field import Field
from labkence.sources import EtSource, NoDataError


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


class WaterUseAnalyzer:
    """Compares the water a field used with what its crop needs."""

    def __init__(self, source: EtSource):
        self._source = source

    def analyze(self, field: Field, crop: Crop, today: datetime.date) -> dict:
        """Analyzes the last 12 complete months.

        Args:
            field: The field.
            crop: The crop growing on it.
            today: Current date.

        Returns:
            The report sent by the API. 1 mm of water is 10 m³ per hectare.

        Raises:
            NoDataError: If no image shows the field without clouds.
        """
        end = today.replace(day=1)
        start = end.replace(year=end.year - 1)
        with futures.ThreadPoolExecutor(1) as pool:
            weather = pool.submit(self._source.reference_et, field, start, end)
            image_days, maps = self._source.et_maps(field, crop, start, end)
            reference = weather.result()
        mask = field.cell_mask
        actual = self._field_means(image_days, maps, mask)
        if not actual:
            raise NoDataError("No clear satellite images for this field")

        months = []
        compared_used = compared_need = 0.0
        for offset in range(12):
            years, month0 = divmod(start.month - 1 + offset, 12)
            first = datetime.date(start.year + years, month0 + 1, 1)
            days = [
                first + datetime.timedelta(n)
                for n in range(31)
                if (first + datetime.timedelta(n)).month == first.month
            ]
            # shortcut: the clear images of a month stand for all its days;
            # interpolate ET/ET0 between images if cloudy months look off.
            daily_used = _mean([actual[d] for d in days if d in actual])
            daily_reference = _mean(
                [reference[d] for d in days if d in reference]
            )
            kcs = [k for k in map(crop.kc_on, days) if k is not None]
            used = None if daily_used is None else daily_used * len(days)
            need = (
                daily_reference * sum(kcs)
                if kcs and daily_reference is not None
                else None
            )
            # Months only partly in season would compare unequal periods.
            if used is not None and need is not None and len(kcs) == len(days):
                compared_used += used
                compared_need += need
            months.append(
                {
                    "month": first.strftime("%Y-%m"),
                    "used_mm": _round(used),
                    "need_mm": _round(need),
                }
            )

        used_mm = sum(m["used_mm"] or 0 for m in months)
        return {
            "area_ha": round(field.area_ha, 2),
            "used_mm": round(used_mm, 1),
            "used_m3": round(used_mm * 10 * field.area_ha),
            "used_vs_need": (
                round(compared_used / compared_need, 2)
                if compared_need
                else None
            ),
            "months": months,
            "heatmap": self._heatmap(field, maps, mask),
        }

    def _field_means(self, days, maps, mask) -> dict[datetime.date, float]:
        means = {}
        for day, et in zip(days, maps):
            clear = et[mask & np.isfinite(et)]
            if clear.size:
                means.setdefault(day, []).append(float(clear.mean()))
        return {day: _mean(values) for day, values in means.items()}

    def _heatmap(self, field: Field, maps: np.ndarray, mask) -> dict:
        valid = np.isfinite(maps)
        counts = np.where(mask, valid.sum(axis=0), 0)
        totals = np.where(valid, maps, 0).sum(axis=0)
        south, west, north, east = field.bounds
        return {
            "bounds": [[south, west], [north, east]],
            "values": [
                [
                    round(float(total / count), 2) if count else None
                    for total, count in zip(*row)
                ]
                for row in zip(totals, counts)
            ],
        }
