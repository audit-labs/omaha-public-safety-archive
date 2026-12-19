"""Locate Lincoln PD dispatch addresses against the city's address points.

LPD publishes dispatch records as tables with no coordinates. Their ADDRESS is
one of three forms, often with free text after the street name:

    1830 MONTINI DR              a street address
    1400 BLOCK E ST              a hundred-block
    N 9TH ST / Q ST SEC          an intersection

The city's Address Points layer (~104k Lincoln points, split into STPRE / STNAME /
STTYPE / STSUF) resolves all three without an outside geocoder: an exact
house number, the centroid of the points in that hundred-block, or the midpoint
of the closest pair of points on the two named streets. Street names are matched
as the longest run of leading words that names a known street, which drops the
trailing text dispatchers add ("SEC", "IN INTERSECTION", "@ 37TH").
"""

import re

import numpy as np

POINTS = ("https://services1.arcgis.com/wpJGOi6N4Rq5cqFv/arcgis/rest/services"
          "/Addresses/FeatureServer/1")
CITY = "LINCOLN"
# Two streets whose nearest address points are further apart than this do not
# meet, or meet somewhere without addresses; better unplaced than misplaced.
MAX_GAP_M = 250
EARTH_M = 6371000.0
NUMBERED = re.compile(r"^(\d+)\s+(BLOCK\s+)?(.+)$")


class Streets:
    def __init__(self, features):
        by_street = {}
        for f in features:
            a, g = f["attributes"], f.get("geometry")
            # The layer covers Lancaster County, and towns such as Hickman and
            # Waverly reuse Lincoln's street names.
            if not g or (a.get("CITY") or "").strip().upper() != CITY:
                continue
            key = " ".join(p.strip().upper() for p in
                           (a.get("STPRE"), a.get("STNAME"), a.get("STTYPE"), a.get("STSUF"))
                           if p and p.strip())
            house = re.match(r"\d+", a.get("HOUSENO") or "")
            by_street.setdefault(key, []).append(
                (int(house.group()) if house else -1, g["y"], g["x"]))
        self.streets = {k: np.array(v, dtype=float) for k, v in by_street.items()}
        self.longest = max(len(k.split()) for k in self.streets)

    def street(self, words):
        """The known street named by the longest prefix of words, or None."""
        for n in range(min(len(words), self.longest), 0, -1):
            key = " ".join(words[:n])
            if key in self.streets:
                return key
        return None

    def locate(self, address):
        """(lat, lon, method) for an LPD address; lat/lon None when unplaced."""
        text = " ".join((address or "").upper().split())
        if "/" in text:
            left, right = text.split("/", 1)
            a, b = self.street(left.split()), self.street(right.split())
            if a and b and a != b:
                return self._crossing(a, b)
            return None, None, "unmatched"
        m = NUMBERED.match(text)
        if not m:
            return None, None, "unmatched"
        number, block, rest = int(m.group(1)), m.group(2), m.group(3)
        key = self.street(rest.split())
        if key is None:
            return None, None, "unmatched"
        pts = self.streets[key]
        if not block:
            exact = pts[pts[:, 0] == number]
            if len(exact):
                return round(exact[0, 1], 6), round(exact[0, 2], 6), "address"
        base = number // 100 * 100
        hits = pts[(pts[:, 0] >= base) & (pts[:, 0] < base + 100)]
        if not len(hits):
            return None, None, "unmatched"
        return (round(float(hits[:, 1].mean()), 6),
                round(float(hits[:, 2].mean()), 6), "block")

    def _crossing(self, a, b):
        pa, pb = self.streets[a], self.streets[b]
        k = np.cos(np.radians(pa[:, 1].mean()))
        dy = (pa[:, None, 1] - pb[None, :, 1])
        dx = (pa[:, None, 2] - pb[None, :, 2]) * k
        d2 = dx * dx + dy * dy
        i, j = np.unravel_index(np.argmin(d2), d2.shape)
        if np.radians(np.sqrt(d2[i, j])) * EARTH_M > MAX_GAP_M:
            return None, None, "unmatched"
        return (round(float((pa[i, 1] + pb[j, 1]) / 2), 6),
                round(float((pa[i, 2] + pb[j, 2]) / 2), 6), "intersection")
