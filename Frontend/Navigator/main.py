#!/usr/bin/env python3
"""
MTU Cork campus indoor navigator
================================
Finds the shortest walking route between two rooms, across floors if needed.

Usage
-----
    python navigator.py B101 C230                  # route between two rooms
    python navigator.py A171 "LC2.25" --plot r.png # also save a map image
    python navigator.py B101 T117 --geojson r.geojson   # open in QGIS
    python navigator.py B101 C230 --map route.html      # interactive map (needs folium)
    python navigator.py --search theatre           # find rooms by name/number
    python navigator.py                            # interactive prompt (also writes route.html)
    python navigator.py --serve                    # local web app with start/end boxes
    python navigator.py --serve --demo-sensors     # same, with fake noise/air readings in 3 rooms

Room names are matched on Room_Number first ("b101", "B 101" also work), then
on Room_Description ("Rory Gallagher Theatre"). If a room number exists on more
than one level, add "@level", e.g. "LC0.18@0".

How it works
------------
The GeoJSON files contain room outlines and stair footprints, but no corridor
or door network. So the navigator derives one:

 1. Everything is projected to metres and rasterised onto a grid (default 0.5 m).
 2. Walkable floor comes from the corridors mapped in map.geojson (features with
    room=corridor and a level tag), plus stair footprints, indoor bridges
    (highway=corridor) and, on the ground floor, outdoor space (except OSM
    buildings with no mapped rooms). Room polygons are obstacles; double-height
    VOIDs are never walkable. Space that is enclosed by rooms/corridors but not
    mapped as corridor (stair landings, foyers) is allowed at 3x cost, and short
    gaps between enclosed areas upstairs at 6x, so routes still work where the
    data is incomplete. The route report says how much of it was assumed.
 2b. On the ground floor, open space is split into tiers so routes between buildings
    follow the footpaths: highway=footway/path/pedestrian is cheapest (0.7x), corridors
    1x, service roads/cycleways 1.3x and open ground/grass 2x (see --footway-cost).
 3. Stair footprints that overlap between levels become vertical connectors
    (stairs/lifts). Single-level stair files (Le Cheile, Tourism) are applied to
    every floor of that building.
 4. Dijkstra (scipy) over the 8-connected 3-D grid, then line-of-sight
    smoothing to remove grid zig-zag.

The start/end rooms are made walkable, so the route "enters" a room through
whichever wall is nearest the corridor (doors aren't in the data).
"""
import argparse
import difflib
import hashlib
import hmac
import json
import math
import os
import random
import re
import sys
import threading
import time
from collections import defaultdict
from typing import Any

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import dijkstra

# --------------------------------------------------------------------------- #
# Configuration
# --------------------------------------------------------------------------- #
HERE = os.path.dirname(os.path.abspath(__file__))


def _find_data_dir():
    """NAV_DATA_DIR if set, else this folder, else the first subfolder holding the data."""
    env = os.environ.get("NAV_DATA_DIR")
    if env:
        return env
    for base in [HERE] + sorted(os.path.join(HERE, d) for d in os.listdir(HERE)
                                if os.path.isdir(os.path.join(HERE, d))):
        if os.path.exists(os.path.join(base, "corkRooms.geojson")):
            return base
    return HERE


DATA_DIR = _find_data_dir()
FILES = {
    "map": "map.geojson",
    "rooms": "corkRooms.geojson",
    "stairs": ["cork_main_building_stairs.geojson", "Le_Cheile_Stairs.geojson"],
}
WALK_SPEED = 1.3  # m/s

# Outdoor ways (OSM highway=*) used to steer ground-level routes between buildings
PREFERRED_WAYS = ("footway", "pedestrian", "path")
MINOR_WAYS = ("service", "cycleway")

# Which levels do single-level stair files serve? (building name -> room test)
SINGLE_LEVEL_STAIR_BUILDINGS = {
    "LCR": lambda p: (p.get("Block") or "") in ("LCR", "LRC"),
    "Tourism": lambda p: re.match(r"^T\d", (p.get("Room_Number") or "").upper()) is not None,
}


# --------------------------------------------------------------------------- #
# Loading helpers
# --------------------------------------------------------------------------- #
def load_features(name):
    path = name if os.path.isabs(name) else os.path.join(DATA_DIR, name)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["features"]


def norm(s):
    return re.sub(r"[\s_]+", "", str(s)).upper()


def to_int_level(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


class Projector:
    """Equirectangular lon/lat -> local metres (fine at campus scale)."""

    def __init__(self, lon0, lat0):
        self.lon0, self.lat0 = lon0, lat0
        self.kx = 111_320.0 * math.cos(math.radians(lat0))
        self.ky = 110_574.0

    def fwd(self, lon, lat):
        return (lon - self.lon0) * self.kx, (lat - self.lat0) * self.ky

    def inv(self, x, y):
        return self.lon0 + x / self.kx, self.lat0 + y / self.ky


def rings_of(geom):
    """Yield (outer_ring, [hole_rings]) for Polygon/MultiPolygon/closed LineString."""
    t, c = geom["type"], geom["coordinates"]
    if t == "Polygon":
        yield c[0], c[1:]
    elif t == "MultiPolygon":
        for poly in c:
            yield poly[0], poly[1:]
    elif t == "LineString":
        yield c, []


# --------------------------------------------------------------------------- #
# The campus model (grid + rooms + stairs)
# --------------------------------------------------------------------------- #
class Campus:
    def __init__(self, res=0.5, floor_gap=2.5, air_gap=7.0, bridge_width=2.5, path_width=3.0,
                 verbose=True):
        self.res, self.floor_gap, self.bridge_width = res, floor_gap, bridge_width
        self.air_gap = air_gap
        self.path_width = path_width
        self.verbose = verbose
        t0 = time.time()
        self._load()
        self._rasterise()
        if verbose:
            print(f"[model] built {self.L} levels, grid {self.W}x{self.H} @ {res} m "
                  f"in {time.time() - t0:.1f}s", file=sys.stderr)

    # ---- loading ---------------------------------------------------------- #
    def _load(self):
        self.room_feats = [f for f in load_features(FILES["rooms"])
                           if f.get("geometry") and to_int_level(f["properties"].get("Level")) is not None]
        self.stair_feats = [f for n in FILES["stairs"] for f in load_features(n)]
        self.map_feats = load_features(FILES["map"])

        pts = [p for f in self.room_feats + self.stair_feats
               for ring, _ in rings_of(f["geometry"]) for p in ring]
        a = np.array(pts)
        lon0, lat0 = a[:, 0].min(), a[:, 1].min()
        self.proj = Projector(lon0, lat0)
        margin = 15.0
        xs, ys = zip(*(self.proj.fwd(*p) for p in pts))
        self.x0, self.y0 = min(xs) - margin, min(ys) - margin
        self.W = int(math.ceil((max(xs) + margin - self.x0) / self.res))
        self.H = int(math.ceil((max(ys) + margin - self.y0) / self.res))

        levels_set = {to_int_level(f["properties"]["Level"]) for f in self.room_feats}
        self.levels = sorted(lv for lv in levels_set if lv is not None)
        self.L = len(self.levels)
        self.lidx = {lv: i for i, lv in enumerate(self.levels)}

    def px(self, lon, lat):
        x, y = self.proj.fwd(lon, lat)
        return (x - self.x0) / self.res, (y - self.y0) / self.res  # col, row

    def cell_to_lonlat(self, lv, i, j):
        x = self.x0 + (j + 0.5) * self.res
        y = self.y0 + (i + 0.5) * self.res
        return self.proj.inv(x, y)

    # ---- rasterising ------------------------------------------------------ #
    def _new_img(self):
        im = Image.new("L", (self.W, self.H), 0)
        return im, ImageDraw.Draw(im)

    def _draw_poly(self, draw, geom, fill=255, holes=True, outline=True):
        for outer, hs in rings_of(geom):
            pts = [self.px(*p) for p in outer]
            if len(pts) < 3:
                continue
            draw.polygon(pts, fill=fill, outline=fill if outline else None)
            if holes:
                for h in hs:
                    draw.polygon([self.px(*p) for p in h], fill=0 if fill else 255)

    def _rasterise(self):
        H, W, L = self.H, self.W, self.L

        # --- rooms: merge polygons that share number+level into one logical room
        self.rooms = {}          # key -> dict(number, desc, level, mask(bool HxW), centre)
        self.room_mask = np.zeros((L, H, W), bool)   # all blocking room cells
        self.void_mask = np.zeros((L, H, W), bool)   # double-height voids: never walkable
        groups = defaultdict(list)
        for k, f in enumerate(self.room_feats):
            p = f["properties"]
            num = (p.get("Room_Number") or "").strip()
            lv = to_int_level(p["Level"])
            key = (norm(num), lv) if num and num != "?" else ("#anon", k)
            groups[key].append(f)

        for key, fs in groups.items():
            lv = to_int_level(fs[0]["properties"]["Level"])
            if lv is None:
                continue
            im, dr = self._new_img()
            for f in fs:
                self._draw_poly(dr, f["geometry"], holes=False)
            m = np.asarray(im, bool)
            p = fs[0]["properties"]
            void = all((f["properties"].get("Room_Description") or "").upper() == "VOID" for f in fs)
            self.room_mask[self.lidx[lv]] |= m
            if void:
                self.void_mask[self.lidx[lv]] |= m
            if key[0] == "#anon":
                continue  # unnamed rooms are obstacles only
            self.rooms[key] = dict(
                number=(p.get("Room_Number") or "").strip(),
                desc=" / ".join(sorted({(f["properties"].get("Room_Description") or "").strip()
                                        for f in fs} - {""})),
                level=lv, mask=m, void=void, feats=fs)

        # --- stairs / lifts
        self.stair_mask = np.zeros((L, H, W), bool)
        self.stair_id = np.full((L, H, W), -1, np.int16)
        self.stair_names = []
        by_bld = defaultdict(list)
        for f in self.stair_feats:
            by_bld[f["properties"].get("Building")].append(f)
        for bld, fs in by_bld.items():
            lv_present = {to_int_level(f["properties"]["Level"]) for f in fs}
            if len(lv_present) == 1 and bld in SINGLE_LEVEL_STAIR_BUILDINGS:
                test = SINGLE_LEVEL_STAIR_BUILDINGS[bld]
                lvls_set = {to_int_level(r["properties"]["Level"])
                            for r in self.room_feats if test(r["properties"])}
                target_levels = sorted(lv for lv in lvls_set if lv is not None)
            else:
                target_levels = None
            for f in fs:
                p = f["properties"]
                label = (f"Lift {p['Lift']}" if p.get("Lift") else
                         f"Stairs {str(p.get('Stairs_Number', '?')).strip()}") + f" ({bld})"
                sid = len(self.stair_names)
                self.stair_names.append(label)
                lvls = target_levels or [to_int_level(p["Level"])]
                for lv in lvls:
                    if lv not in self.lidx:
                        continue
                    im, dr = self._new_img()
                    self._draw_poly(dr, f["geometry"])
                    m = np.asarray(im, bool)
                    self.stair_mask[self.lidx[lv]] |= m
                    self.stair_id[self.lidx[lv]][m] = sid

        # --- OSM: solid buildings (no mapped rooms), and indoor bridges/corridors
        centres = [self._room_centre_xy(f) for f in self.room_feats]
        solid = Image.new("L", (W, H), 0)
        sd = ImageDraw.Draw(solid)
        for f in self.map_feats:
            p, g = f["properties"], f.get("geometry")
            if not g or "building" not in p or g["type"] not in ("Polygon", "MultiPolygon"):
                continue
            tmp, td = self._new_img()
            self._draw_poly(td, g)
            tm = np.asarray(tmp, bool)
            if any(0 <= int(r) < H and 0 <= int(c) < W and tm[int(r), int(c)] for c, r in centres):
                continue  # building contains mapped rooms -> interior handled by rooms
            self._draw_poly(sd, g)
        solid = np.asarray(solid, bool)

        bridges = np.zeros((L, H, W), bool)
        bw = max(1, int(round(self.bridge_width / self.res)))
        for f in self.map_feats:
            p, g = f["properties"], f.get("geometry")
            if not g or g["type"] != "LineString":
                continue
            if p.get("highway") == "corridor" or (p.get("indoor") in ("yes", "corridor")):
                lv = to_int_level(p.get("level"))
                if lv in self.lidx:
                    im, dr = self._new_img()
                    dr.line([self.px(*c) for c in g["coordinates"]], fill=255, width=bw)
                    bridges[self.lidx[lv]] |= np.asarray(im, bool)

        # --- outdoor paths: footways (preferred) and service roads/cycleways (moderate)
        pw = max(1, int(round(self.path_width / self.res)))
        footway = np.zeros((H, W), bool)
        minor = np.zeros((H, W), bool)
        self.n_footways = 0
        for f in self.map_feats:
            p, g = f["properties"], f.get("geometry")
            if not g or g["type"] != "LineString" or p.get("indoor") or p.get("level"):
                continue
            hw = p.get("highway")
            if hw in PREFERRED_WAYS:
                target = footway
            elif hw in MINOR_WAYS:
                target = minor
            else:
                continue
            im, dr = self._new_img()
            dr.line([self.px(*c) for c in g["coordinates"]], fill=255, width=pw)
            target |= np.asarray(im, bool)
            self.n_footways += hw in PREFERRED_WAYS

        # --- mapped corridors: map.geojson features tagged room=corridor (closed or open rings)
        corridors = np.zeros((L, H, W), bool)
        self.n_corridors = 0
        for f in self.map_feats:
            p, g = f["properties"], f.get("geometry")
            if not g or p.get("room") != "corridor":
                continue
            lv = to_int_level(p.get("level"))
            if lv not in self.lidx or g["type"] not in ("Polygon", "LineString", "MultiPolygon"):
                continue
            im, dr = self._new_img()
            self._draw_poly(dr, g)          # PIL closes open rings when filling
            corridors[self.lidx[lv]] |= np.asarray(im, bool)
            self.n_corridors += 1

        # --- walkable floor per level
        def disk(radius_m):
            r = max(1, int(round(radius_m / self.res)))
            yy, xx = np.ogrid[-r:r + 1, -r:r + 1]
            return (xx ** 2 + yy ** 2) <= r ** 2

        def closing(mask, d):
            return ndimage.binary_erosion(ndimage.binary_dilation(mask, d), d, border_value=0)

        d_floor, d_air = disk(self.floor_gap), disk(self.air_gap)
        self.floor = np.zeros((L, H, W), bool)      # mapped corridors / outdoors (cost 1)
        self.inferred = np.zeros((L, H, W), bool)   # enclosed but not mapped as corridor (soft cost)
        self.air = np.zeros((L, H, W), bool)        # gaps between enclosed areas (higher cost)
        self.outdoor = np.zeros((L, H, W), bool)    # ground-level open space (grass, plazas, ...)
        self.footway = np.zeros((L, H, W), bool)    # ... that is a footway / path (preferred)
        self.minor = np.zeros((L, H, W), bool)      # ... that is a service road / cycleway
        for lv, k in self.lidx.items():
            blocked = self.room_mask[k] | self.void_mask[k]
            occupied = self.room_mask[k] | self.stair_mask[k] | corridors[k]
            if lv <= 0:
                floor = corridors[k]                              # mapped corridors only
                inferred = air = np.zeros_like(floor)
                open_ground = ~solid & ~blocked & ~corridors[k]
                self.outdoor[k] = open_ground
                self.footway[k] = open_ground & footway
                self.minor[k] = open_ground & minor & ~footway
            else:
                floor = corridors[k] | bridges[k]
                inferred = closing(occupied, d_floor) if occupied.any() else occupied
                air = closing(occupied | bridges[k], d_air) if occupied.any() else occupied
            self.floor[k] = (floor & ~blocked) | self.stair_mask[k]
            self.inferred[k] = inferred & ~self.floor[k] & ~blocked
            self.air[k] = air & ~self.floor[k] & ~self.inferred[k] & ~blocked

    def _room_centre_xy(self, f):
        outer = next(iter(rings_of(f["geometry"])))[0]
        a = np.array([self.px(*p) for p in outer])
        return tuple(a.mean(0))

    # ---- room lookup ------------------------------------------------------ #
    def room_index(self):
        idx = defaultdict(list)
        for key, r in self.rooms.items():
            if r["void"]:
                continue
            idx[norm(r["number"])].append(r)
            for tok in re.split(r"[-,/&]", r["number"]):        # "LC2.11-LC2.13"
                if tok.strip() and norm(tok) != norm(r["number"]):
                    idx[norm(tok)].append(r)
        return idx

    def find_room(self, query):
        q = query.strip()
        if not q:
            raise LookupError("Enter a room number or name.")
        level = None
        if "@" in q:
            q, lv = q.rsplit("@", 1)
            level = to_int_level(lv)
        idx = self.room_index()
        hits = idx.get(norm(q), [])
        if not hits:  # description search
            hits = [r for k, r in self.rooms.items()
                    if not r["void"] and q.lower() in r["desc"].lower()]
        if level is not None:
            hits = [r for r in hits if r["level"] == level]
        uniq = {id(r): r for r in hits}
        hits = list(uniq.values())
        if len(hits) == 1:
            return hits[0]
        if not hits:
            near = difflib.get_close_matches(norm(q), list(idx), n=6, cutoff=0.6)
            msg = f"No room found for '{query}'."
            if near:
                msg += " Did you mean: " + ", ".join(near) + "?"
            raise LookupError(msg)
        opts = "\n".join(f"   {r['number']}@{r['level']}  {r['desc']}" for r in hits[:15])
        raise LookupError(f"'{query}' is ambiguous ({len(hits)} matches); be more specific "
                          f"or use number@level:\n{opts}")

    def search(self, text, limit=40):
        t = text.lower()
        out = [r for r in self.rooms.values() if not r["void"]
               and (t in r["number"].lower() or t in r["desc"].lower())]
        return sorted(out, key=lambda r: (r["level"], r["number"]))[:limit]

    def room_anchor(self, room):
        """Interior cell nearest the room's centroid -> (level_idx, row, col)."""
        k = self.lidx[room["level"]]
        rr, cc = np.nonzero(room["mask"])
        # prefer cells that survive an erosion (away from the wall)
        core = ndimage.binary_erosion(room["mask"], iterations=2)
        if core.any():
            core_pts = np.argwhere(core)
            rr, cc = core_pts[:, 0], core_pts[:, 1]
        r0, c0 = rr.mean(), cc.mean()
        n = np.argmin((rr - r0) ** 2 + (cc - c0) ** 2)
        return k, int(rr[n]), int(cc[n])


# --------------------------------------------------------------------------- #
# Routing
# --------------------------------------------------------------------------- #
class Router:
    OFFS = [(0, 1), (1, 0), (0, -1), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)]

    def __init__(self, campus, stair_cost=6.0, allow_lifts=True, footway_cost=None,
                 outdoor_cost=None):
        self.c = campus
        if footway_cost is not None:
            self.FOOTWAY_COST = footway_cost
        if outdoor_cost is not None:
            self.OUTDOOR_COST = outdoor_cost
        self.stair_cost = stair_cost
        self.allow_lifts = allow_lifts

    OUTDOOR_COST = 2.0   # open ground (grass, plazas) - discouraged vs. paths
    MINOR_COST = 1.3     # service roads / cycleways
    FOOTWAY_COST = 0.7   # footways: favoured for walking between buildings
    INFERRED_COST = 3.0  # per-metre multiplier for enclosed space not mapped as corridor
    AIR_COST = 6.0     # per-metre multiplier for unmapped gaps upstairs
    WALL_COST = 25.0   # per-metre multiplier when forced to cut through rooms

    def _walkable(self, rooms_open, through_rooms):
        c = self.c
        cost = np.full(c.floor.shape, np.inf, np.float32)
        cost[c.air] = self.AIR_COST
        cost[c.inferred] = self.INFERRED_COST
        cost[c.outdoor] = self.OUTDOOR_COST
        cost[c.minor] = self.MINOR_COST
        cost[c.footway] = self.FOOTWAY_COST
        if through_rooms:
            cost[c.room_mask & ~c.void_mask] = self.WALL_COST
        cost[c.floor] = 1.0
        for r in rooms_open:                       # start / destination rooms
            cost[c.lidx[r["level"]]][r["mask"] & ~c.void_mask[c.lidx[r["level"]]]] = 1.0
        return cost

    def _graph(self, cost):
        c = self.c
        L, H, W = cost.shape
        N = L * H * W
        ids = np.arange(N, dtype=np.int32).reshape(L, H, W)
        ok = np.isfinite(cost)
        src, dst, wts = [], [], []
        for di, dj in self.OFFS:
            s_i = slice(max(0, -di), H - max(0, di))
            s_j = slice(max(0, -dj), W - max(0, dj))
            d_i = slice(s_i.start + di, s_i.stop + di)
            d_j = slice(s_j.start + dj, s_j.stop + dj)
            a, b = ok[:, s_i, s_j], ok[:, d_i, d_j]
            m = a & b
            if di and dj:  # no corner cutting
                m &= ok[:, d_i, s_j] & ok[:, s_i, d_j]
            step = c.res * math.hypot(di, dj)
            w = step * 0.5 * (cost[:, s_i, s_j] + cost[:, d_i, d_j])
            src.append(ids[:, s_i, s_j][m])
            dst.append(ids[:, d_i, d_j][m])
            wts.append(w[m])
        # vertical links through stairs / lifts
        for k in range(L - 1):
            both = c.stair_mask[k] & c.stair_mask[k + 1] & ok[k] & ok[k + 1]
            if not self.allow_lifts:
                lift_ids = [i for i, n in enumerate(c.stair_names) if n.startswith("Lift")]
                both &= ~np.isin(c.stair_id[k], lift_ids)
            a, b = ids[k][both], ids[k + 1][both]
            src += [a, b]
            dst += [b, a]
            wts += [np.full(a.shape, self.stair_cost, np.float32)] * 2
        s, d, w = (np.concatenate(x) for x in (src, dst, wts))
        return csr_matrix((w.astype(np.float64), (s, d)), shape=(N, N)), ids

    def route(self, a, b, smooth=True):
        c = self.c
        for through_rooms in (False, True):
            cost = self._walkable([a, b], through_rooms)
            graph, ids = self._graph(cost)
            ka, ia, ja = c.room_anchor(a)
            kb, ib, jb = c.room_anchor(b)
            s, t = int(ids[ka, ia, ja]), int(ids[kb, ib, jb])
            dist, pred = dijkstra(graph, directed=True, indices=s, return_predecessors=True)
            if np.isfinite(dist[t]):
                break
            print("[route] no corridor-only path found; retrying with walls passable "
                  "at a high cost...", file=sys.stderr)
        else:
            return None

        # reconstruct
        path, n = [], t
        while n != s:
            path.append(n)
            n = pred[n]
            if n < 0:
                return None
        path.append(s)
        path.reverse()
        HW = c.H * c.W
        cells = [(p // HW, (p % HW) // c.W, p % c.W) for p in path]
        if smooth:
            cells = self._smooth(cells, cost)
        return self._summarise(cells, a, b, cost)

    # ---- line-of-sight smoothing ------------------------------------------ #
    def _line_cost(self, cost, k, p, q):
        """Cost of the straight line p->q (inf if it touches an obstacle)."""
        n = int(max(abs(q[0] - p[0]), abs(q[1] - p[1])) * 2) + 2
        ii = np.rint(np.linspace(p[0], q[0], n)).astype(int)
        jj = np.rint(np.linspace(p[1], q[1], n)).astype(int)
        i2 = np.clip(ii + 1, 0, self.c.H - 1)
        j2 = np.clip(jj + 1, 0, self.c.W - 1)
        cs = cost[k, ii, jj]
        if not (np.isfinite(cs).all() and np.isfinite(cost[k, ii, j2]).all()
                and np.isfinite(cost[k, i2, jj]).all()):
            return math.inf
        return math.hypot(q[0] - p[0], q[1] - p[1]) * self.c.res * float(cs.mean())

    def _smooth(self, cells, cost):
        """Straighten each same-level stretch, but only where the shortcut is no dearer
        than the grid path it replaces (so footways/corridors keep being followed)."""
        out, seg = [], []
        for cell in cells + [None]:
            if cell is not None and (not seg or seg[-1][0] == cell[0]):
                seg.append(cell)
                continue
            if seg:
                k = seg[0][0]
                pts = [(s[1], s[2]) for s in seg]
                cum = [0.0]
                for u, v in zip(pts, pts[1:]):
                    step = math.hypot(v[0] - u[0], v[1] - u[1]) * self.c.res
                    cum.append(cum[-1] + step * 0.5 * (cost[k, u[0], u[1]] + cost[k, v[0], v[1]]))
                keep, anchor, j = [pts[0]], 0, 1
                while j < len(pts):
                    nxt = j + 1
                    if nxt < len(pts) and \
                            self._line_cost(cost, k, pts[anchor], pts[nxt]) <= (cum[nxt] - cum[anchor]) * 1.01:
                        j += 1
                    else:
                        keep.append(pts[j])
                        anchor = j
                        j += 1
                if keep[-1] != pts[-1]:
                    keep.append(pts[-1])
                out += [(k, i, j2) for i, j2 in keep]
            seg = [cell] if cell is not None else []
        return out

    # ---- turn into something readable ------------------------------------- #
    def _summarise(self, cells, a, b, cost) -> dict[str, Any]:
        c = self.c
        legs: list[dict[str, Any]] = []
        total, air_m, wall_m, off_m = 0.0, 0.0, 0.0, 0.0
        cur: dict[str, Any] = dict(level=c.levels[cells[0][0]], pts=[cells[0]], dist=0.0, via=None)
        for prev, nxt in zip(cells, cells[1:]):
            if prev[0] != nxt[0]:                             # level change
                sid = int(c.stair_id[prev[0], prev[1], prev[2]])
                if sid < 0:
                    sid = int(c.stair_id[nxt[0], nxt[1], nxt[2]])
                cur["end_via"] = c.stair_names[sid] if sid >= 0 else "stairs"
                legs.append(cur)
                total += self.stair_cost
                cur = dict(level=c.levels[nxt[0]], pts=[nxt], dist=0.0, via=cur["end_via"])
                continue
            d = math.hypot(nxt[1] - prev[1], nxt[2] - prev[2]) * c.res
            cur["dist"] += d
            total += d
            cur["pts"].append(nxt)
            # how much of this step runs through unmapped space / walls?
            n = max(2, int(d / c.res) * 2)
            ii = np.rint(np.linspace(prev[1], nxt[1], n)).astype(int)
            jj = np.rint(np.linspace(prev[2], nxt[2], n)).astype(int)
            cs = cost[prev[0], ii, jj]
            air_m += d * float(np.mean(cs == self.AIR_COST))
            off_m += d * float(np.mean(cs == self.INFERRED_COST))
            wall_m += d * float(np.mean(cs == self.WALL_COST))
        legs.append(cur)
        for leg in legs:
            leg["lonlat"] = [c.cell_to_lonlat(leg["level"], p[1], p[2]) for p in leg["pts"]]
        return dict(start=a, end=b, legs=legs, distance=total, seconds=total / WALK_SPEED,
                    air_m=air_m, wall_m=wall_m, off_m=off_m)


# --------------------------------------------------------------------------- #
# Room sensors (noise + air quality) -> colours on the web map
# --------------------------------------------------------------------------- #
# Microcontrollers (or curl) POST readings to /api/sensors; the web page polls
# GET /api/sensors every few seconds and colours each room. Readings are kept in
# memory, so they reset when the server restarts.
#
#   POST /api/sensors   Content-Type: application/json
#       {"room": "LC0.22", "noise": 48, "airQuality": 62}
#       or a list of those objects. Either field can be left out.
#       "room" must be one of SENSOR_ROOMS below. A room with no number in the data is
#       addressed by name and level, e.g. "Student Study Space@1".
#   GET  /api/sensors   -> {"rooms": [...], "rules": {...}}
#
# Set the environment variable NAV_SENSOR_KEY to require an X-Sensor-Key header on
# POSTs (do this if you start the server with --host 0.0.0.0).

# Keep these in step with MapPage.jsx in the React app and database.py in Arduino_Database.
SENSOR_RULES = {
    "noise": {"good": 0},                        # binary: 0 = not loud (good), 1 = loud (bad)
    "airQuality": {"good": 799, "medium": 1199}, # CO2 ppm: < 800 good, 800-1199 medium, >= 1200 bad
}
STALE_AFTER = 15 * 60          # seconds before a reading stops counting
SENSOR_KEY = os.environ.get("NAV_SENSOR_KEY")
SENSOR_ROOMS = [               # the rooms that have a sensor - edit this list to add or remove rooms
    "LC0.22",                  # Student Study Space, level 0 (LCR)
    "Student Study Space@1",   # Student Study Space, level 1 (LCR) - has no room number in the data
    "B-ATRIUM.W",              # Atrium West (Overflow Canteen), level 0 (B block)
]
DEMO_ROOMS = {                 # --demo-sensors: room -> (binary noise 0/1, typical CO2 ppm)
    "LC0.22": (1, 1350),                # loud, poor CO2         -> red
    "Student Study Space@1": (0, 520),  # quiet, good CO2        -> green
    "B-ATRIUM.W": (0, 950),             # quiet, medium CO2      -> amber
}
DB_LOCATION_TO_ROOM = {
    "le cheile ground floor": "LC0.22",
    "le cheile first floor": "Student Study Space@1",
    "overflow canteen": "B-ATRIUM.W",
}


def sensor_level(sensor, value):
    """'good' / 'medium' / 'bad' for one reading (noise has no 'medium')."""
    if value is None:
        return None
    rule = SENSOR_RULES[sensor]
    if value <= rule["good"]:
        return "good"
    if "medium" not in rule:
        return "bad"
    return "medium" if value <= rule["medium"] else "bad"


def overall_level(*levels):
    levels = [lv for lv in levels if lv]
    if not levels:
        return None
    return "bad" if "bad" in levels else "medium" if "medium" in levels else "good"


class SensorStore:
    """Latest noise / air-quality reading for each room in SENSOR_ROOMS. Thread-safe."""
    FIELDS = ("noise", "airQuality")

    def __init__(self, campus):
        self.campus = campus
        self.lock = threading.Lock()
        self.rooms = {}     # key -> {key, number, desc, level, noise: (value, time), airQuality: (...)}
        self.lookup = {}    # normalised name a sensor may send -> key
        for entry in SENSOR_ROOMS:
            info = self._resolve(entry)
            self.rooms[info["key"]] = info
            names = [entry, f"{info['number']}@{info['level']}"]
            if not info.get("unnumbered"):
                names.append(info["number"])
            for name in names:
                self.lookup[norm(name)] = info["key"]

    def _resolve(self, entry):
        """Find the room for a SENSOR_ROOMS entry. The key must match the one the web page builds."""
        try:
            r = self.campus.find_room(entry)
            return {"key": norm(r["number"]) + "@" + str(r["level"]),
                    "number": r["number"], "desc": r["desc"], "level": r["level"]}
        except LookupError:
            pass
        # Rooms with no number in the data ('?'): match by description + level, e.g. "Study Space@1"
        name, _, lv = entry.partition("@")
        level = to_int_level(lv) if lv else None
        if level is not None:
            descs = {(f["properties"].get("Room_Description") or "").strip()
                     for f in self.campus.room_feats
                     if (f["properties"].get("Room_Number") or "?").strip() in ("", "?")
                     and to_int_level(f["properties"].get("Level")) == level
                     and (f["properties"].get("Room_Description") or "").strip().lower()
                     == name.strip().lower()}
            if len(descs) == 1:
                desc = descs.pop()
                return {"key": "DESC:" + norm(desc) + "@" + str(level), "number": desc,
                        "desc": desc, "level": level, "unnumbered": True}
        raise LookupError(f"SENSOR_ROOMS entry '{entry}' does not match a room in the data.")

    def _parse(self, item):
        if not isinstance(item, dict):
            raise ValueError("Each reading must be a JSON object like "
                             "{'room': 'LC0.22', 'noise': 48, 'airQuality': 62}.")
        room_q = item.get("room")
        if not isinstance(room_q, str) or not room_q.strip():
            raise ValueError("Each reading needs a 'room'. Rooms with sensors: " + ", ".join(SENSOR_ROOMS))
        key = self.lookup.get(norm(room_q))
        if key is None:
            raise ValueError(f"Unknown room '{room_q}'. Rooms with sensors: " + ", ".join(SENSOR_ROOMS))
        values = {}
        for f in self.FIELDS:
            v = item.get(f)
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
                raise ValueError(f"'{f}' must be a number of 0 or more.")
            values[f] = v
        if not values:
            raise ValueError("Send at least one of 'noise' or 'airQuality'.")
        return key, values

    def update_many(self, items):
        parsed = [self._parse(it) for it in items]       # validate everything before storing anything
        now = time.time()
        with self.lock:
            for key, values in parsed:
                for f, v in values.items():
                    self.rooms[key][f] = (v, now)
        return [{"room": self.rooms[key]["number"], "level": self.rooms[key]["level"], **values}
                for key, values in parsed]

    def snapshot(self):
        """One row per sensor room (in SENSOR_ROOMS order); readings are None until data arrives."""
        now = time.time()
        rows = []
        with self.lock:
            for rec in self.rooms.values():
                row = {"key": rec["key"], "room": rec["number"], "level": rec["level"],
                       "desc": rec["desc"]}
                for f in self.FIELDS:
                    v, t = rec.get(f, (None, None))
                    age = None if t is None else int(now - t)
                    fresh = v is not None and age is not None and age <= STALE_AFTER
                    row[f] = v if fresh else None
                    row[f + "Level"] = sensor_level(f, v) if fresh else None
                    row[f + "AgeS"] = age
                row["overall"] = overall_level(row["noiseLevel"], row["airQualityLevel"])
                rows.append(row)
        return rows


def start_demo_sensors(store):
    """Feed made-up readings (every 10 s) so the colours can be seen without hardware."""
    def loop():
        while True:
            for room, (noise, air) in DEMO_ROOMS.items():
                try:
                    store.update_many([{"room": room,
                                        "noise": noise,
                                        "airQuality": max(400, round(air + random.uniform(-40, 40)))}])
                except (LookupError, ValueError):
                    pass          # room number not in the data: skip it
            time.sleep(10)
    threading.Thread(target=loop, daemon=True).start()


def start_api_poller(store, api_url, interval=5):
    """Poll the Arduino_Database FastAPI backend (/noise) and push latest readings to SensorStore."""
    import urllib.request

    endpoint = api_url.rstrip("/") + "/noise"

    def loop():
        while True:
            try:
                with urllib.request.urlopen(endpoint, timeout=3) as resp:
                    rows = json.loads(resp.read().decode("utf-8"))
                latest_by_room = {}
                for row in rows:  # /noise returns newest first (ORDER BY id DESC)
                    loc = (row.get("location") or "").strip().lower()
                    room = DB_LOCATION_TO_ROOM.get(loc)
                    if room and room not in latest_by_room:
                        item = {"room": room}
                        if row.get("noise") is not None:
                            item["noise"] = row["noise"]
                        if row.get("co2_ppm") is not None:
                            item["airQuality"] = row["co2_ppm"]
                        if len(item) > 1:
                            latest_by_room[room] = item
                if latest_by_room:
                    store.update_many(list(latest_by_room.values()))
            except Exception:
                pass  # backend not up yet or unreachable; retry on next tick
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True).start()


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
def route_steps(res):
    """Plain-English steps as (kind, level, x, label) tuples; intermediate floors are merged."""
    b, legs, steps = res["end"], res["legs"], []
    for n, leg in enumerate(legs):
        last = n == len(legs) - 1
        passthrough = 0 < n < len(legs) - 1 and leg["dist"] < 1.0   # intermediate floor
        if not passthrough:
            target = b["number"] if last else leg["end_via"]
            steps.append(["walk", leg["level"], leg["dist"], target])
        if not last:
            nxt = legs[n + 1]["level"]
            if passthrough:
                steps[-1][2] = nxt
            else:
                steps.append(["climb", leg["level"], nxt, leg["end_via"]])
    return steps


def step_text(step):
    kind, lv, x, label = step
    if kind == "walk":
        return f"Walk {x:.0f} m on level {lv} to {label}"
    return f"Take {label} {'up' if x > lv else 'down'} from level {lv} to level {x}"


def route_notes(res):
    notes = []
    if res["off_m"] >= 8:
        notes.append(f"~{res['off_m']:.0f} m runs outside the mapped corridors (e.g. stair landings, "
                     f"foyers) - approximate.")
    if res["air_m"] >= 3:
        notes.append(f"~{res['air_m']:.0f} m crosses a gap in the floor-plan data "
                     f"(e.g. an unmapped bridge) - treat that stretch as approximate.")
    if res["wall_m"] >= 3:
        notes.append(f"~{res['wall_m']:.0f} m cuts through other rooms because no corridor route "
                     f"existed in the data (doors aren't mapped).")
    return notes


def describe(res):
    a, b = res["start"], res["end"]
    out = [f"Route: {a['number']} ({a['desc'] or 'room'}, level {a['level']})  ->  "
           f"{b['number']} ({b['desc'] or 'room'}, level {b['level']})",
           f"Distance: {res['distance']:.0f} m   |   Walking time: ~{res['seconds'] / 60:.1f} min", ""]
    out += [f"{n}. {step_text(st)}" for n, st in enumerate(route_steps(res), 1)]
    notes = route_notes(res)
    if notes:
        out += [""] + ["Note: " + n for n in notes]
    return "\n".join(out)


def write_geojson(res, path):
    feats = []
    for leg in res["legs"]:
        feats.append({"type": "Feature",
                      "properties": {"level": leg["level"], "length_m": round(leg["dist"], 1)},
                      "geometry": {"type": "LineString",
                                   "coordinates": [list(p) for p in leg["lonlat"]]}})
    with open(path, "w") as fh:
        json.dump({"type": "FeatureCollection", "features": feats}, fh)
    print(f"[out] wrote {path}")


def plot(campus, res, path):
    import matplotlib  # type: ignore[import-not-found]
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # type: ignore[import-not-found]

    legs = res["legs"]
    lvls = sorted({l["level"] for l in legs})
    allpts = np.array([p for l in legs for p in l["lonlat"]])
    pad = 0.0003
    x0, x1 = allpts[:, 0].min() - pad, allpts[:, 0].max() + pad
    y0, y1 = allpts[:, 1].min() - pad / 1.6, allpts[:, 1].max() + pad / 1.6
    fig, axs = plt.subplots(1, len(lvls), figsize=(7 * len(lvls), 7), squeeze=False)
    for ax, lv in zip(axs[0], lvls):
        for f in campus.map_feats:
            p, g = f["properties"], f.get("geometry")
            if g and p.get("room") == "corridor" and to_int_level(p.get("level")) == lv:
                for ring, _ in rings_of(g):
                    xs, ys = zip(*ring)
                    ax.fill(xs, ys, c="#fde9c8", lw=0)
        if lv <= 0:
            for f in campus.map_feats:
                p, g = f["properties"], f.get("geometry")
                if g and g["type"] == "LineString" and p.get("highway") in PREFERRED_WAYS \
                        and not p.get("level"):
                    xs, ys = zip(*g["coordinates"])
                    ax.plot(xs, ys, c="#2e8b57", lw=2.5, alpha=0.35)
        for f in campus.room_feats:
            if to_int_level(f["properties"]["Level"]) != lv:
                continue
            for ring, _ in rings_of(f["geometry"]):
                xs, ys = zip(*ring)
                ax.plot(xs, ys, c="#9aa", lw=0.5)
        for f in campus.stair_feats:
            if to_int_level(f["properties"]["Level"]) == lv or \
                    f["properties"].get("Building") in SINGLE_LEVEL_STAIR_BUILDINGS:
                for ring, _ in rings_of(f["geometry"]):
                    xs, ys = zip(*ring)
                    ax.fill(xs, ys, c="#f5b7b1", alpha=0.7, lw=0.4)
        for n, l in enumerate(legs):
            if l["level"] == lv:
                xs, ys = zip(*l["lonlat"])
                ax.plot(xs, ys, c="#d62728", lw=2.2)
                if n == 0:
                    ax.plot(xs[0], ys[0], "o", c="green", ms=9, zorder=5)
                if n == len(legs) - 1:
                    ax.plot(xs[-1], ys[-1], "s", c="blue", ms=9, zorder=5)
                if n > 0:      # arrived by stairs
                    ax.plot(xs[0], ys[0], "^", c="orange", ms=8, zorder=5)
                if n < len(legs) - 1:  # leaving by stairs
                    ax.plot(xs[-1], ys[-1], "^", c="orange", ms=8, zorder=5)
        ax.set_xlim(x0, x1)
        ax.set_ylim(y0, y1)
        ax.set_aspect(1 / math.cos(math.radians(51.88)))
        ax.set_title(f"Level {lv}")
        ax.set_xticks([])
        ax.set_yticks([])
    fig.suptitle(f"{res['start']['number']} -> {res['end']['number']}  "
                 f"({res['distance']:.0f} m, ~{res['seconds'] / 60:.1f} min)")
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    print(f"[out] wrote {path}")


# --- interactive Folium map ------------------------------------------------- #
def close_ring(coords):
    """Ensure a coordinate ring is closed (first and last coordinates match)."""
    return coords if coords[0] == coords[-1] else coords + [coords[0]]


def to_polygon(feature):
    """Closed/unclosed LineStrings -> Polygon features so Folium can fill them."""
    g = feature["geometry"]
    if g["type"] in ("Polygon", "MultiPolygon"):
        return feature
    if g["type"] != "LineString":
        return None
    ring = close_ring(g["coordinates"])
    if len(ring) < 4:
        return None
    return {"type": "Feature", "properties": feature["properties"],
            "geometry": {"type": "Polygon", "coordinates": [ring]}}


def room_colour(desc):
    """Colour by room description keyword."""
    d = (desc or "").lower()
    for key, col in [("class", "#e8a33d"), ("toilet", "#7fb3d5"), ("shower", "#7fb3d5"),
                     ("office", "#a58bd1"), ("staff", "#a58bd1"), ("store", "#b0b0b0"),
                     ("study", "#6cc08b"), ("open", "#6cc08b"), ("social", "#6cc08b")]:
        if key in d:
            return col
    return "#d9d9d9"


def write_map(campus, res, path):
    """Interactive HTML map: one radio-button layer per floor, rooms coloured by type,
    with the route drawn on the floors it uses."""
    try:
        import folium  # type: ignore[import-not-found]
    except ImportError:
        raise RuntimeError("Map output needs Folium - install it with:  pip install folium")
    from html import escape

    legs = res["legs"]
    a, b = res["start"], res["end"]
    pts = [(float(lat), float(lon)) for leg in legs for lon, lat in leg["lonlat"]]   # folium: (lat, lon)
    centre = [sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)]

    m = folium.Map(location=centre, zoom_start=20, max_zoom=22, tiles=None)  # type: ignore[arg-type]
    folium.TileLayer("OpenStreetMap", max_native_zoom=19, max_zoom=22, control=False).add_to(m)

    steps = route_steps(res)
    for level in campus.levels:
        fg = folium.FeatureGroup(name=f"Level {level}", overlay=False, show=(level == a["level"]))

        # mapped corridors (faint backdrop)
        for f in campus.map_feats:
            p, g = f["properties"], f.get("geometry")
            if g and p.get("room") == "corridor" and to_int_level(p.get("level")) == level:
                poly = to_polygon({"type": "Feature", "properties": {}, "geometry": g})
                if poly:
                    folium.GeoJson(poly, style_function=lambda _: {
                        "color": "#e6c48f", "weight": 0.5, "fillColor": "#fde9c8",
                        "fillOpacity": 0.6}).add_to(fg)

        # footways (ground floor only)
        if level <= 0:
            for f in campus.map_feats:
                p, g = f["properties"], f.get("geometry")
                if g and g["type"] == "LineString" and p.get("highway") in PREFERRED_WAYS \
                        and not p.get("level"):
                    folium.PolyLine([(c[1], c[0]) for c in g["coordinates"]], color="#2e8b57",
                                    weight=3, opacity=0.5, dash_array="6",
                                    tooltip="Footway").add_to(fg)

        # rooms
        for ft in campus.room_feats:
            p = ft.get("properties") or {}
            if to_int_level(p.get("Level")) != level:
                continue
            if not p.get("Room_Description") and not p.get("Room_Number"):
                continue
            poly = to_polygon(ft)
            if not poly:
                continue
            num = p.get("Room_Number", "")
            num = "" if num in (None, "?") else num
            desc = p.get("Room_Description", "Room")
            colour = room_colour(desc)
            weight = 1.5
            role = None
            for room, label, col in ((a, "START", "#2ca02c"), (b, "DESTINATION", "#1f77b4")):
                if num and norm(num) == norm(room["number"]) and level == room["level"]:
                    colour, weight, role = col, 3, label
            folium.GeoJson(
                poly,
                style_function=lambda _, c=colour, w=weight: {
                    "color": "#444", "weight": w, "fillColor": c, "fillOpacity": 0.75},
                tooltip=f"{desc} {num}".strip(),
                popup=folium.Popup(
                    f"<b>{escape(str(desc))}</b><br>{escape(str(num))}<br>Level {level}"
                    + (f"<br><b>{role}</b>" if role else ""), max_width=200),  # type: ignore[arg-type]
            ).add_to(fg)

        # stairs / lifts on this floor
        for f in campus.stair_feats:
            p = f["properties"]
            on_level = to_int_level(p.get("Level")) == level or \
                p.get("Building") in SINGLE_LEVEL_STAIR_BUILDINGS
            poly = to_polygon(f) if on_level else None
            if poly:
                label = (f"Lift {p['Lift']}" if p.get("Lift") else f"Stairs {p.get('Stairs_Number', '?')}")
                folium.GeoJson(poly, style_function=lambda _: {
                    "color": "#c0504d", "weight": 1, "fillColor": "#f5b7b1", "fillOpacity": 0.8},
                    tooltip=label).add_to(fg)

        # the route itself
        for n, leg in enumerate(legs):
            if leg["level"] != level:
                continue
            line = [(float(lat), float(lon)) for lon, lat in leg["lonlat"]]
            folium.PolyLine(line, color="#d62728", weight=5, opacity=0.9,
                            tooltip=f"Level {level}: {leg['dist']:.0f} m").add_to(fg)
            if n == 0:
                folium.Marker(line[0], tooltip=f"Start: {a['number']}",
                              icon=folium.Icon(color="green", icon="play")).add_to(fg)
            if n == len(legs) - 1:
                folium.Marker(line[-1], tooltip=f"Destination: {b['number']}",
                              icon=folium.Icon(color="red", icon="flag")).add_to(fg)
            if n > 0:
                folium.CircleMarker(line[0], radius=7, color="#e67e22", fill=True,
                                    fill_color="#f5b041", fill_opacity=0.95,
                                    tooltip=f"Arrive from level {legs[n - 1]['level']} via "
                                            f"{escape(str(leg['via']))}").add_to(fg)
            if n < len(legs) - 1:
                nxt = legs[n + 1]["level"]
                folium.CircleMarker(line[-1], radius=7, color="#e67e22", fill=True,
                                    fill_color="#f5b041", fill_opacity=0.95,
                                    tooltip=f"Take {escape(str(leg['end_via']))} "
                                            f"{'up' if nxt > level else 'down'} to level {nxt}"
                                    ).add_to(fg)
        fg.add_to(m)

    folium.LayerControl(collapsed=False).add_to(m)

    # directions panel
    items = "".join(f"<li>{escape(step_text(st))}</li>" for st in steps)
    notes = "".join(f"<p style='margin:4px 0;color:#a05a00'><i>{escape(n)}</i></p>"
                    for n in route_notes(res))
    panel = (
        "<div style='position:fixed;bottom:20px;left:20px;z-index:9999;max-width:320px;"
        "background:white;padding:10px 14px;border-radius:8px;box-shadow:0 1px 6px rgba(0,0,0,.35);"
        "font:13px/1.4 sans-serif'>"
        f"<b>{escape(a['number'])} &rarr; {escape(b['number'])}</b><br>"
        f"{res['distance']:.0f} m &middot; ~{res['seconds'] / 60:.1f} min"
        f"<ol style='padding-left:18px;margin:6px 0'>{items}</ol>{notes}</div>")
    m.get_root().html.add_child(folium.Element(panel))  # type: ignore[attr-defined]

    south, north = min(p[0] for p in pts), max(p[0] for p in pts)
    west, east = min(p[1] for p in pts), max(p[1] for p in pts)
    m.fit_bounds([[south, west], [north, east]], padding=(40, 40))
    m.save(path)
    print(f"[out] wrote {path}")


# --- local web app (python navigator.py --serve) ----------------------------- #
PAGE_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Campus navigator</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
  html, body { height: 100%; margin: 0; font: 14px/1.4 system-ui, sans-serif; }
  #map { position: absolute; inset: 0; }
  #panel { position: absolute; top: 10px; left: 10px; z-index: 1000; width: min(92vw, 340px);
           max-height: calc(100% - 20px); overflow: auto; box-sizing: border-box;
           background: #fff; padding: 12px 14px; border-radius: 10px;
           box-shadow: 0 2px 10px rgba(0,0,0,.35); }
  #panel h3 { margin: 0 0 8px; font-size: 16px; }
  .field { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
  .field .dot { width: 12px; height: 12px; border-radius: 50%; flex: none; }
  .field input { flex: 1; min-width: 0; padding: 7px 8px; border: 1px solid #bbb; border-radius: 6px;
                 font: inherit; }
  .row { display: flex; gap: 6px; margin: 8px 0 4px; }
  button { font: inherit; padding: 7px 12px; border: 1px solid #888; border-radius: 6px;
           background: #f4f4f4; cursor: pointer; }
  button.primary { background: #1f77b4; border-color: #1f77b4; color: #fff; flex: 1; }
  button:disabled { opacity: .6; cursor: default; }
  #status { color: #b00020; white-space: pre-line; margin-top: 6px; }
  #summary { font-weight: 600; margin: 8px 0 2px; }
  #steps { padding-left: 20px; margin: 4px 0; }
  #steps li { cursor: pointer; margin: 3px 0; }
  #steps li:hover { text-decoration: underline; }
  .note { color: #a05a00; font-style: italic; margin: 4px 0; }
  .hint { color: #666; font-size: 12px; margin-top: 6px; }
  #levels { position: absolute; top: 10px; right: 10px; z-index: 1000; display: flex;
            flex-direction: column; background: #fff; border-radius: 8px; overflow: hidden;
            box-shadow: 0 2px 10px rgba(0,0,0,.35); }
  #levels button { border: 0; border-radius: 0; padding: 9px 14px; background: #fff; }
  #levels button.active { background: #1f77b4; color: #fff; }
  .popup-btns { display: flex; gap: 6px; margin-top: 6px; }
  .popup-btns button { padding: 4px 8px; font-size: 12px; }
  #modes { flex-wrap: wrap; }
  #modes button { padding: 5px 9px; font-size: 12px; }
  #modes button.active { background: #1f77b4; border-color: #1f77b4; color: #fff; }
  #legend { font-size: 12px; margin-top: 6px; }
  #legend .chip { display: inline-block; width: 12px; height: 12px; border-radius: 3px;
                  margin: 0 4px 0 8px; vertical-align: -2px; border: 1px solid #555; }
  #legend .chip:first-child { margin-left: 0; }
  #legend .rule { color: #555; margin-top: 3px; }
</style>
</head>
<body>
<div id="map"></div>

<div id="panel">
  <h3>Campus navigator</h3>
  <div class="field"><span class="dot" style="background:#2ca02c"></span>
    <input id="from" list="roomlist" placeholder="From room, e.g. B112" autocomplete="off"></div>
  <div class="field"><span class="dot" style="background:#1f77b4"></span>
    <input id="to" list="roomlist" placeholder="To room, e.g. C239" autocomplete="off"></div>
  <div class="row">
    <button id="go" class="primary">Find route</button>
    <button id="swap" title="Swap start and destination">&#8645;</button>
    <button id="clear" title="Clear">&#10005;</button>
  </div>
  <div id="status"></div>
  <div id="result"></div>
  <div class="hint">Tip: click any room on the map to set it as the start or destination.</div>
  <div class="hint" style="margin-top:12px">Colour rooms by:</div>
  <div id="modes" class="row">
    <button data-mode="overall" class="active">Overall</button>
    <button data-mode="noise">Noise</button>
    <button data-mode="airQuality">Air quality</button>
    <button data-mode="type">Room type</button>
  </div>
  <div id="legend"></div>
  <div id="sensorstatus" class="hint"></div>
</div>
<div id="levels"></div>
<datalist id="roomlist"></datalist>

<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const $ = (id) => document.getElementById(id);
const map = L.map('map', { maxZoom: 22 }).setView([51.88365, -8.5328], 19);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',
  { maxNativeZoom: 19, maxZoom: 22, attribution: '&copy; OpenStreetMap contributors' }).addTo(map);

const groups = {};          // level -> L.featureGroup (static floor plan + route)
let currentLevel = null;
let routeLayers = [];       // [{group, layer}] so the previous route can be removed

// ---- room sensors: colour rooms by noise / air quality ------------------------
const LEVEL_COLOURS = { good: '#22c55e', medium: '#f59e0b', bad: '#ef4444' };
const LEVEL_TEXT = { good: 'Good', medium: 'Medium', bad: 'Bad' };
const norm = (s) => String(s).replace(/[\s_]+/g, '').toUpperCase();
const sensorKey = (p) => (p.n ? norm(p.n) : 'DESC:' + norm(p.d)) + '@' + p.l;
let sensorMode = 'overall';     // overall | noise | airQuality | type
let sensors = {};               // 'LC0.15@0' -> reading from /api/sensors
let sensorRules = null;
const roomLayers = [];          // every room polygon, so it can be restyled when readings change

function readingLevel(r) {
  if (!r) return null;
  return sensorMode === 'noise' ? r.noiseLevel
       : sensorMode === 'airQuality' ? r.airQualityLevel : r.overall;
}

function roomStyle(p) {
  if (sensorMode === 'type') return { color: '#444', weight: 1.5, fillColor: p.c, fillOpacity: 0.75 };
  const r = sensors[sensorKey(p)];
  if (!r) return { color: '#999', weight: 1, fillColor: '#e5e7eb', fillOpacity: 0.35 };   // no sensor here
  const lv = readingLevel(r);
  return { color: '#222', weight: 3, fillColor: lv ? LEVEL_COLOURS[lv] : '#94a3b8', fillOpacity: 0.85 };
}

function restyleRooms() { roomLayers.forEach(({ layer, props }) => layer.setStyle(roomStyle(props))); }

function noiseText(r) { return r.noiseLevel ? (r.noiseLevel === 'good' ? 'Not loud' : 'Loud') : 'No data'; }
function airText(r) {
  return r.airQualityLevel ? r.airQuality + ' ppm (' + LEVEL_TEXT[r.airQualityLevel] + ')' : 'No data';
}
function ageText(r) {
  const ages = [r.noiseAgeS, r.airQualityAgeS].filter((a) => a !== null);
  if (!ages.length) return 'no readings yet';
  const s = Math.min(...ages);
  return s < 60 ? 'just now' : Math.round(s / 60) + ' min ago';
}

function renderLegend() {
  const el = $('legend');
  el.innerHTML = '';
  if (sensorMode === 'type') {
    const typeItems = [
      ['Study / social', '#6cc08b'],
      ['Classrooms / lecture', '#e8a33d'],
      ['Offices / staff', '#a58bd1'],
      ['Toilets', '#7fb3d5'],
      ['Stairs / lifts', '#f5b7b1'],
      ['Other', '#d9d9d9'],
    ];
    const row = document.createElement('div');
    typeItems.forEach(([label, col]) => {
      const chip = document.createElement('span');
      chip.className = 'chip';
      chip.style.background = col;
      row.appendChild(chip);
      row.appendChild(document.createTextNode(label));
    });
    el.appendChild(row);
    return;
  }
  if (!sensorRules) return;
  const row = document.createElement('div');
  (sensorMode === 'noise' ? ['good', 'bad'] : ['good', 'medium', 'bad']).forEach((lv) => {
    const chip = document.createElement('span');
    chip.className = 'chip';
    chip.style.background = LEVEL_COLOURS[lv];
    row.appendChild(chip);
    row.appendChild(document.createTextNode(LEVEL_TEXT[lv]));
  });
  el.appendChild(row);
  const rule = (text) => { const d = document.createElement('div'); d.className = 'rule';
                           d.textContent = text; el.appendChild(d); };
  if (sensorMode !== 'airQuality') rule('Noise: 0 = not loud (good), 1 = loud (bad)');
  if (sensorMode !== 'noise') rule('Air quality: good < ' + (sensorRules.airQuality.good + 1) +
                                   ' ppm, medium up to ' + sensorRules.airQuality.medium + ' ppm, otherwise bad');
  if (sensorMode === 'overall') rule('Overall = the worse of the two');
  rule('Light grey rooms have no sensor. Blue-grey = sensor room with no recent reading.');
}

async function refreshSensors() {
  try {
    const data = await fetch('/api/sensors').then((r) => r.json());
    sensorRules = data.rules;
    sensors = {};
    data.rooms.forEach((r) => { sensors[r.key] = r; });
    restyleRooms();
    renderLegend();
    const live = data.rooms.filter((r) => r.overall).length;
    $('sensorstatus').textContent = live + ' of ' + data.rooms.length + ' sensor rooms reporting';
  } catch (e) {
    $('sensorstatus').textContent = 'Sensor feed unavailable';
  }
}

document.querySelectorAll('#modes button').forEach((b) => {
  b.onclick = () => {
    sensorMode = b.dataset.mode;
    document.querySelectorAll('#modes button').forEach((x) => x.classList.toggle('active', x === b));
    restyleRooms();
    renderLegend();
  };
});

function showLevel(level) {
  if (currentLevel !== null && groups[currentLevel]) map.removeLayer(groups[currentLevel]);
  currentLevel = level;
  groups[level].addTo(map);
  document.querySelectorAll('#levels button').forEach(
    (b) => b.classList.toggle('active', Number(b.dataset.level) === level));
}

function setField(id, value) { $(id).value = value; }

function roomPopup(p) {
  const div = document.createElement('div');
  const title = document.createElement('b');
  title.textContent = p.d || 'Room';
  div.appendChild(title);
  div.appendChild(document.createElement('br'));
  div.appendChild(document.createTextNode((p.n || '') + (p.n ? ' \u00b7 ' : '') + 'Level ' + p.l));
  const reading = sensors[sensorKey(p)];
  if (reading) {
    const box = document.createElement('div');
    box.style.margin = '6px 0 2px';
    [['Noise', noiseText(reading)], ['Air quality', airText(reading)],
     ['Updated', ageText(reading)]].forEach(([k, v]) => {
      const line = document.createElement('div');
      line.textContent = k + ': ' + v;
      box.appendChild(line);
    });
    div.appendChild(box);
  }
  if (p.n) {
    const row = document.createElement('div');
    row.className = 'popup-btns';
    [['Start here', 'from'], ['Go here', 'to']].forEach(([label, field]) => {
      const b = document.createElement('button');
      b.textContent = label;
      b.onclick = () => { setField(field, p.n); map.closePopup();
                          if ($('from').value && $('to').value) findRoute(); };
      row.appendChild(b);
    });
    div.appendChild(row);
  }
  return div;
}

async function loadFloorPlan() {
  const [layers, rooms] = await Promise.all([
    fetch('/api/layers').then((r) => r.json()), fetch('/api/rooms').then((r) => r.json())]);

  $('roomlist').innerHTML = '';
  rooms.forEach((r) => {
    const o = document.createElement('option');
    o.value = r.number;
    o.label = (r.desc || 'Room') + ' \u00b7 level ' + r.level;
    $('roomlist').appendChild(o);
  });

  layers.levels.forEach((lv) => {
    const data = layers.data[lv];
    const g = L.featureGroup();
    L.geoJSON(data.corridors, { interactive: false,
      style: { color: '#e6c48f', weight: 0.5, fillColor: '#fde9c8', fillOpacity: 0.6 } }).addTo(g);
    L.geoJSON(data.rooms, {
      style: (f) => roomStyle(f.properties),
      onEachFeature: (f, layer) => {
        roomLayers.push({ layer, props: f.properties });
        layer.bindTooltip(() => {
          const r = sensors[sensorKey(f.properties)];
          return ((f.properties.d || 'Room') + ' ' + (f.properties.n || '')).trim() +
                 (r ? ' \u00b7 Noise: ' + noiseText(r) + ' \u00b7 Air: ' + airText(r) : '');
        });
        layer.bindPopup(() => roomPopup(f.properties));
      } }).addTo(g);
    L.geoJSON(data.stairs, { style: { color: '#c0504d', weight: 1, fillColor: '#f5b7b1',
      fillOpacity: 0.8 }, onEachFeature: (f, l) => l.bindTooltip(f.properties.n) }).addTo(g);
    if (data.footways) {
      L.geoJSON(data.footways, { interactive: false,
        style: { color: '#2e8b57', weight: 3, opacity: 0.5, dashArray: '6' } }).addTo(g);
    }
    groups[lv] = g;
    const b = document.createElement('button');
    b.textContent = 'Level ' + lv;
    b.dataset.level = lv;
    b.onclick = () => showLevel(lv);
    $('levels').appendChild(b);
  });
  showLevel(layers.levels.includes(0) ? 0 : layers.levels[0]);
}

function clearRoute() {
  routeLayers.forEach(({ group, layer }) => group.removeLayer(layer));
  routeLayers = [];
  $('result').innerHTML = '';
  $('status').textContent = '';
}

function add(level, layer) { layer.addTo(groups[level]); routeLayers.push({ group: groups[level], layer }); }

function drawRoute(r) {
  const all = [];
  r.legs.forEach((leg, i) => {
    all.push(...leg.coords);
    add(leg.level, L.polyline(leg.coords, { color: '#d62728', weight: 5, opacity: 0.9 })
      .bindTooltip('Level ' + leg.level + ': ' + Math.round(leg.dist) + ' m'));
    const dot = (pt, colour, text, radius) => add(leg.level, L.circleMarker(pt,
      { radius, color: '#222', weight: 2, fillColor: colour, fillOpacity: 1 }).bindTooltip(text));
    if (i === 0) dot(leg.coords[0], '#2ca02c', 'Start: ' + r.start.number, 9);
    if (i === r.legs.length - 1) dot(leg.coords[leg.coords.length - 1], '#1f77b4',
                                     'Destination: ' + r.end.number, 9);
    if (i > 0) dot(leg.coords[0], '#f5b041', 'Arrive via ' + leg.via, 7);
    if (i < r.legs.length - 1) dot(leg.coords[leg.coords.length - 1], '#f5b041',
                                   'Take ' + leg.end_via + ' to level ' + r.legs[i + 1].level, 7);
  });
  showLevel(r.start.level);
  map.fitBounds(L.latLngBounds(all), { padding: [60, 60], maxZoom: 21 });
}

function showResult(r) {
  const res = $('result');
  res.innerHTML = '';
  const sum = document.createElement('div');
  sum.id = 'summary';
  sum.textContent = r.start.number + ' \u2192 ' + r.end.number + ' \u00b7 ' + Math.round(r.distance) +
                    ' m \u00b7 ~' + (r.seconds / 60).toFixed(1) + ' min';
  res.appendChild(sum);
  const ol = document.createElement('ol');
  ol.id = 'steps';
  r.steps.forEach((s) => {
    const li = document.createElement('li');
    li.textContent = s.text;
    li.onclick = () => showLevel(s.level);
    ol.appendChild(li);
  });
  res.appendChild(ol);
  r.notes.forEach((n) => {
    const p = document.createElement('div');
    p.className = 'note';
    p.textContent = n;
    res.appendChild(p);
  });
}

async function findRoute() {
  const from = $('from').value.trim(), to = $('to').value.trim();
  if (!from || !to) { $('status').textContent = 'Enter a start and a destination.'; return; }
  clearRoute();
  $('go').disabled = true;
  $('go').textContent = 'Finding route\u2026';
  try {
    const resp = await fetch('/api/route?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to));
    const data = await resp.json();
    if (!resp.ok) { $('status').textContent = data.error || 'No route found.'; return; }
    drawRoute(data);
    showResult(data);
    history.replaceState(null, '', '?from=' + encodeURIComponent(from) + '&to=' + encodeURIComponent(to));
  } catch (e) {
    $('status').textContent = 'Could not reach the server: ' + e;
  } finally {
    $('go').disabled = false;
    $('go').textContent = 'Find route';
  }
}

$('go').onclick = findRoute;
$('swap').onclick = () => { const a = $('from').value; setField('from', $('to').value); setField('to', a);
                            if ($('from').value && $('to').value) findRoute(); };
$('clear').onclick = () => { clearRoute(); setField('from', ''); setField('to', ''); };
['from', 'to'].forEach((id) => $(id).addEventListener('keydown', (e) => { if (e.key === 'Enter') findRoute(); }));

loadFloorPlan().then(() => {
  refreshSensors();
  setInterval(refreshSensors, 5000);
  const q = new URLSearchParams(location.search);
  if (q.get('from') && q.get('to')) { setField('from', q.get('from')); setField('to', q.get('to')); findRoute(); }
});
</script>
</body>
</html>
"""


def _round_geom(geom, nd=7):
    def rr(c):
        return [round(float(v), nd) for v in c] if isinstance(c[0], (int, float)) else [rr(x) for x in c]
    return {"type": geom["type"], "coordinates": rr(geom["coordinates"])}


def build_layers_payload(campus):
    """Floor-plan GeoJSON per level for the web page (rooms, corridors, stairs, footways)."""
    out = {}
    for lv in campus.levels:
        rooms, corridors, stairs, footways = [], [], [], []
        for ft in campus.room_feats:
            p = ft["properties"]
            if to_int_level(p.get("Level")) != lv or not (p.get("Room_Description") or p.get("Room_Number")):
                continue
            poly = to_polygon(ft)
            if not poly:
                continue
            num = p.get("Room_Number")
            num = "" if num in (None, "?") else str(num).strip()
            desc = (p.get("Room_Description") or "Room").strip()
            colour = "#e6b8b7" if desc.upper() == "VOID" else room_colour(desc)
            rooms.append({"type": "Feature", "geometry": _round_geom(poly["geometry"]),
                          "properties": {"n": num, "d": desc, "c": colour, "l": lv}})
        for f in campus.map_feats:
            p, g = f["properties"], f.get("geometry")
            if not g:
                continue
            if p.get("room") == "corridor" and to_int_level(p.get("level")) == lv:
                poly = to_polygon({"type": "Feature", "properties": {}, "geometry": g})
                if poly:
                    corridors.append({"type": "Feature", "properties": {},
                                      "geometry": _round_geom(poly["geometry"])})
            elif lv <= 0 and g["type"] == "LineString" and p.get("highway") in PREFERRED_WAYS \
                    and not p.get("level"):
                footways.append({"type": "Feature", "properties": {}, "geometry": _round_geom(g)})
        for f in campus.stair_feats:
            p = f["properties"]
            if to_int_level(p.get("Level")) == lv or p.get("Building") in SINGLE_LEVEL_STAIR_BUILDINGS:
                poly = to_polygon(f)
                if poly:
                    label = f"Lift {p['Lift']}" if p.get("Lift") else f"Stairs {p.get('Stairs_Number', '?')}"
                    stairs.append({"type": "Feature", "geometry": _round_geom(poly["geometry"]),
                                   "properties": {"n": str(label)}})
        fc = lambda feats: {"type": "FeatureCollection", "features": feats}
        out[str(lv)] = {"rooms": fc(rooms), "corridors": fc(corridors), "stairs": fc(stairs),
                        "footways": fc(footways) if lv <= 0 else None}
    return {"levels": campus.levels, "data": out}


def route_payload(res):
    legs = [{"level": l["level"], "dist": round(l["dist"], 1), "via": l.get("via"),
             "end_via": l.get("end_via"),
             "coords": [[round(float(lat), 7), round(float(lon), 7)] for lon, lat in l["lonlat"]]}
            for l in res["legs"]]
    info = lambda r: {"number": r["number"], "desc": r["desc"], "level": r["level"]}
    return {"start": info(res["start"]), "end": info(res["end"]), "legs": legs,
            "distance": round(res["distance"], 1), "seconds": round(res["seconds"]),
            "steps": [{"text": step_text(st), "level": st[1]} for st in route_steps(res)],
            "notes": route_notes(res)}


def serve(campus, router, host="127.0.0.1", port=5000, open_browser=True, smooth=True,
          demo_sensors=False, api_url=None):
    """Tiny local web app: type or click rooms in the page, get the route back as JSON."""
    import http.server
    import threading
    import urllib.parse

    lock = threading.Lock()
    store = SensorStore(campus)
    if demo_sensors:
        start_demo_sensors(store)
        print("[serve] --demo-sensors: made-up readings for " + ", ".join(DEMO_ROOMS))
    elif api_url:
        start_api_poller(store, api_url)
        print(f"[serve] polling sensor API at {api_url.rstrip('/')}/noise")
    layers_json = json.dumps(build_layers_payload(campus), separators=(",", ":")).encode()
    rooms_json = json.dumps(sorted(
        ({"number": r["number"], "desc": r["desc"], "level": r["level"]}
         for r in campus.rooms.values() if not r["void"] and r["number"] not in ("", "?")),
        key=lambda r: (r["number"], r["level"])), separators=(",", ":")).encode()

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, code, body, ctype="application/json"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Access-Control-Allow-Origin", "*")      # lets the React app read the data
            self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self):
            self._send(204, b"", "text/plain")

        def do_POST(self):
            if urllib.parse.urlparse(self.path).path != "/api/sensors":
                return self._send(404, {"error": "not found"})
            if SENSOR_KEY and not hmac.compare_digest(self.headers.get("X-Sensor-Key", "").encode(),
                                                      SENSOR_KEY.encode()):
                return self._send(401, {"error": "Missing or wrong X-Sensor-Key header."})
            # Requiring JSON also stops other websites posting here from a browser (they would
            # need a CORS preflight, which this server refuses for POST).
            if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                return self._send(415, {"error": "Send the body as Content-Type: application/json."})
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16384:
                    raise ValueError
                payload = json.loads(self.rfile.read(size))
            except ValueError:
                return self._send(400, {"error": "Body must be valid JSON, at most 16 KB."})
            items = payload if isinstance(payload, list) else [payload]
            if len(items) > 200:
                return self._send(400, {"error": "At most 200 readings per request."})
            try:
                updated = store.update_many(items)
            except (LookupError, ValueError) as e:
                return self._send(400, {"error": str(e)})
            self._send(200, {"ok": True, "updated": updated})

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            if u.path == "/":
                return self._send(200, PAGE_HTML, "text/html")
            if u.path == "/api/layers":
                return self._send(200, layers_json)
            if u.path == "/api/rooms":
                return self._send(200, rooms_json)
            if u.path == "/api/sensors":
                return self._send(200, {"rooms": store.snapshot(), "rules": SENSOR_RULES,
                                        "staleAfterS": STALE_AFTER})
            if u.path == "/api/route":
                try:
                    a = campus.find_room(q.get("from", [""])[0])
                    b = campus.find_room(q.get("to", [""])[0])
                except LookupError as e:
                    return self._send(400, {"error": str(e)})
                try:
                    with lock:
                        res = router.route(a, b, smooth=smooth)
                except Exception as e:  # keep the server alive on unexpected errors
                    return self._send(500, {"error": f"Routing failed: {e}"})
                if res is None:
                    return self._send(404, {"error": "No route found between those rooms."})
                return self._send(200, route_payload(res))
            self._send(404, {"error": "not found"})

        def log_message(self, format, *args):   # quiet: only routing output is interesting
            pass

    server = http.server.ThreadingHTTPServer((host, port), Handler)
    shown = "localhost" if host in ("127.0.0.1", "0.0.0.0") else host
    url = f"http://{shown}:{port}/"
    print(f"[serve] Campus navigator running at {url}   (Ctrl+C to stop)")
    if host == "0.0.0.0":
        print("[serve] Listening on all interfaces - other devices on your network can use "
              "http://<this-computer's-IP>:%d/" % port)
    if open_browser:
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[serve] stopped")
    finally:
        server.server_close()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description="Shortest path between two rooms on campus.")
    ap.add_argument("start", nargs="?", help="start room (e.g. B101)")
    ap.add_argument("end", nargs="?", help="destination room (e.g. C230)")
    ap.add_argument("--search", metavar="TEXT", help="list rooms matching a number/description")
    ap.add_argument("--res", type=float, default=0.5, help="grid resolution in metres (default 0.5)")
    ap.add_argument("--floor-gap", type=float, default=2.5,
                    help="upper floors: unmapped space within 2x this of rooms/corridors is walkable at 3x cost (default 2.5 m)")
    ap.add_argument("--air-gap", type=float, default=7.0,
                    help="upper floors: gaps up to 2x this may be crossed at a penalty (default 7 m)")
    ap.add_argument("--stair-cost", type=float, default=6.0, help="metres-equivalent per floor change")
    ap.add_argument("--footway-cost", type=float, default=None,
                    help="cost per metre on footways (default 0.7; lower = stronger preference)")
    ap.add_argument("--outdoor-cost", type=float, default=None,
                    help="cost per metre on open ground (default 2.0)")
    ap.add_argument("--no-lifts", action="store_true", help="don't use lifts")
    ap.add_argument("--no-smooth", action="store_true", help="skip line-of-sight smoothing")
    ap.add_argument("--plot", metavar="PNG", help="save a map image of the route")
    ap.add_argument("--geojson", metavar="FILE", help="save the route as GeoJSON")
    ap.add_argument("--map", metavar="HTML", help="save an interactive Folium map (pip install folium). "
                    "In interactive mode this defaults to route.html")
    ap.add_argument("--serve", action="store_true",
                    help="run the local web app (type or click rooms in the page)")
    ap.add_argument("--port", type=int, default=5000, help="port for --serve (default 5000)")
    ap.add_argument("--host", default="127.0.0.1",
                    help="address for --serve; use 0.0.0.0 to allow phones on your Wi-Fi (default 127.0.0.1)")
    ap.add_argument("--no-open", action="store_true", help="don't open the map in a browser afterwards")
    ap.add_argument("--demo-sensors", action="store_true",
                    help="with --serve: feed made-up noise/air readings into a few rooms so the "
                         "colours can be seen without hardware")
    ap.add_argument("--api-url", default=os.environ.get("SENSOR_API_URL", "http://127.0.0.1:8000"),
                    help="with --serve: Arduino_Database API base URL to poll (default: http://127.0.0.1:8000)")
    args = ap.parse_args()

    campus = Campus(res=args.res, floor_gap=args.floor_gap, air_gap=args.air_gap)

    if args.serve:
        router = Router(campus, stair_cost=args.stair_cost, allow_lifts=not args.no_lifts,
                        footway_cost=args.footway_cost, outdoor_cost=args.outdoor_cost)
        serve(campus, router, host=args.host, port=args.port, open_browser=not args.no_open,
              smooth=not args.no_smooth, demo_sensors=args.demo_sensors, api_url=args.api_url)
        return

    if args.search:
        for r in campus.search(args.search):
            print(f"{r['number']:<14} level {r['level']}  {r['desc']}")
        return

    router = Router(campus, stair_cost=args.stair_cost, allow_lifts=not args.no_lifts,
                    footway_cost=args.footway_cost, outdoor_cost=args.outdoor_cost)

    def one(sq, eq, interactive=False):
        try:
            a, b = campus.find_room(sq), campus.find_room(eq)
        except LookupError as e:
            print(e)
            return
        res = router.route(a, b, smooth=not args.no_smooth)
        if res is None:
            print("No route found between those rooms.")
            return
        print(describe(res))
        if args.plot:
            plot(campus, res, args.plot)
        if args.geojson:
            write_geojson(res, args.geojson)
        map_path = args.map or ("route.html" if interactive else None)
        if map_path:
            try:
                write_map(campus, res, map_path)
                if interactive and not args.no_open:
                    import webbrowser
                    webbrowser.open("file://" + os.path.abspath(map_path))
            except RuntimeError as e:
                print(e)

    if args.start and args.end:
        one(args.start, args.end)
    else:
        print("Interactive mode - blank line to quit. Each route is also saved to route.html "
              "and opened in your browser.\n(Tip: type 'search <text>' to look up rooms.)")
        while True:
            try:
                s = input("\nFrom room: ").strip()
                if not s:
                    break
                if s.lower().startswith("search "):
                    for r in campus.search(s[7:]):
                        print(f"  {r['number']:<14} level {r['level']}  {r['desc']}")
                    continue
                e = input("To room:   ").strip()
                if not e:
                    break
                one(s, e, interactive=True)
            except (KeyboardInterrupt, EOFError):
                break


if __name__ == "__main__":
    main()
