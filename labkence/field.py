"""Geometry of a farmer's field."""

import math

import numpy as np

_METERS_PER_DEGREE = 111_320
_LANDSAT_PIXEL_M = 30
_MIN_CELLS, _MAX_CELLS = 8, 40
MAX_AREA_HA = 1000


class Field:
    """A four-sided field.

    Attributes:
        corners: The four (lat, lng) corners, in order around the field.
        area_ha: Area in hectares.
    """

    def __init__(self, corners: list[tuple[float, float]]):
        """Validates and stores the corners.

        Args:
            corners: The (lat, lng) corners, in order around the field.

        Raises:
            ValueError: If the shape is not a usable four-sided field.
        """
        if len(corners) != 4:
            raise ValueError("The field must have exactly 4 corners")
        self.corners = tuple(corners)
        self._lng_scale = _METERS_PER_DEGREE * math.cos(
            math.radians(corners[0][0])
        )
        if self._sides_cross():
            raise ValueError("The sides of the field cross each other")
        self.area_ha = self._area_ha()
        if not 0.01 <= self.area_ha <= MAX_AREA_HA:
            raise ValueError(
                f"The field must be between 0.01 and {MAX_AREA_HA} hectares"
            )

    def __eq__(self, other):
        return isinstance(other, Field) and self.corners == other.corners

    def __hash__(self):
        return hash(self.corners)

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        """The (south, west, north, east) limits."""
        lats, lngs = zip(*self.corners)
        return min(lats), min(lngs), max(lats), max(lngs)

    @property
    def geojson(self) -> dict:
        """The field as a GeoJSON polygon."""
        ring = [[lng, lat] for lat, lng in self.corners]
        return {"type": "Polygon", "coordinates": [ring + ring[:1]]}

    @property
    def grid_shape(self) -> tuple[int, int]:
        """The (rows, columns) of the heatmap, about one Landsat pixel each."""
        south, west, north, east = self.bounds
        height = (north - south) * _METERS_PER_DEGREE
        width = (east - west) * self._lng_scale
        return tuple(
            min(max(math.ceil(size / _LANDSAT_PIXEL_M), _MIN_CELLS), _MAX_CELLS)
            for size in (height, width)
        )

    @property
    def cell_centers(self) -> tuple[np.ndarray, np.ndarray]:
        """The latitude and longitude of each heatmap cell, row 0 at north."""
        south, west, north, east = self.bounds
        rows, cols = self.grid_shape
        lats = north - (np.arange(rows) + 0.5) * (north - south) / rows
        lngs = west + (np.arange(cols) + 0.5) * (east - west) / cols
        return tuple(np.meshgrid(lats, lngs, indexing="ij"))

    @property
    def cell_mask(self) -> np.ndarray:
        """Which heatmap cells are inside the field, always at least one."""
        lats, lngs = self.cell_centers
        mask = np.vectorize(self.contains)(lats, lngs)
        if not mask.any():  # A sliver between the cell centers.
            lat, lng = np.mean(self.corners, axis=0)
            distance = (lats - lat) ** 2 + (lngs - lng) ** 2
            mask.flat[distance.argmin()] = True
        return mask

    def contains(self, lat: float, lng: float) -> bool:
        """Returns whether a point is inside the field (ray casting)."""
        inside = False
        for (lat1, lng1), (lat2, lng2) in self._sides():
            if (lat1 > lat) != (lat2 > lat) and lng < lng1 + (lat - lat1) * (
                lng2 - lng1
            ) / (lat2 - lat1):
                inside = not inside
        return inside

    def _sides(self):
        return list(zip(self.corners, self.corners[1:] + self.corners[:1]))

    def _sides_cross(self) -> bool:
        def turn(a, b, c):
            return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

        def cross(side1, side2):
            (a, b), (c, d) = side1, side2
            return (
                turn(a, b, c) * turn(a, b, d) < 0
                and turn(c, d, a) * turn(c, d, b) < 0
            )

        sides = self._sides()
        return cross(sides[0], sides[2]) or cross(sides[1], sides[3])

    def _area_ha(self) -> float:
        lat0, lng0 = self.corners[0]  # Relative, to keep float precision.
        doubled = sum(
            (lng1 - lng0) * (lat2 - lat0) - (lng2 - lng0) * (lat1 - lat0)
            for (lat1, lng1), (lat2, lng2) in self._sides()
        )
        square_m = abs(doubled) / 2 * self._lng_scale * _METERS_PER_DEGREE
        return square_m / 10_000
