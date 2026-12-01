import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

import main as nav


class ResultMixin:
    def route_result(self):
        start = {"number": "A101", "desc": "Office", "level": 0}
        end = {"number": "B202", "desc": "Lab", "level": 2}
        legs = [
            {"level": 0, "dist": 10.0, "via": None, "end_via": "Stairs 1",
             "lonlat": [(-8.53, 51.88), (-8.529, 51.881)]},
            {"level": 1, "dist": 0.5, "via": "Stairs 1", "end_via": "Lift 1",
             "lonlat": [(-8.529, 51.881)]},
            {"level": 2, "dist": 20.0, "via": "Lift 1", "end_via": None,
             "lonlat": [(-8.529, 51.881), (-8.528, 51.882)]},
        ]
        return {
            "start": start, "end": end, "legs": legs, "distance": 30.5,
            "seconds": 23.46, "off_m": 10.0, "air_m": 4.0, "wall_m": 3.5,
        }


class HelperTests(unittest.TestCase):
    def test_find_data_dir_uses_environment(self):
        with patch.dict(os.environ, {"NAV_DATA_DIR": r"C:\nav-data"}):
            self.assertEqual(nav._find_data_dir(), r"C:\nav-data")

    def test_load_features_and_level_helpers(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "features.geojson")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"features": [{"type": "Feature"}]}, fh)
            self.assertEqual(nav.load_features(path), [{"type": "Feature"}])
        self.assertEqual(nav.norm(" B- 1_01 "), "B-101")
        self.assertEqual(nav.to_int_level(" 2 "), 2)
        self.assertIsNone(nav.to_int_level("first"))

    def test_projector_and_rings_of(self):
        p = nav.Projector(-8.53, 51.88)
        x, y = p.fwd(-8.53, 51.88)
        self.assertEqual((x, y), (0.0, 0.0))
        lon, lat = p.inv(0.0, 0.0)
        self.assertAlmostEqual(lon, -8.53)
        self.assertAlmostEqual(lat, 51.88)

        polygon = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [0, 0]],
                                                      [[0.1, 0.1], [0.2, 0.1], [0.1, 0.1]]]}
        self.assertEqual(list(nav.rings_of(polygon))[0][1],
                         [[[0.1, 0.1], [0.2, 0.1], [0.1, 0.1]]])

        line = {"type": "LineString", "coordinates": [[0, 0], [1, 1]]}
        self.assertEqual(list(nav.rings_of(line)), [([[0, 0], [1, 1]], [])])


class CampusTests(unittest.TestCase):
    def make_campus(self):
        campus = nav.Campus.__new__(nav.Campus)
        campus.res = 0.5
        campus.x0 = 100.0
        campus.y0 = 200.0
        campus.proj = nav.Projector(-8.53, 51.88)
        return campus

    def test_px_and_cell_to_lonlat(self):
        campus = self.make_campus()
        x, y = campus.px(-8.53, 51.88)
        self.assertEqual((x, y), (-200.0, -400.0))
        lon, lat = campus.cell_to_lonlat(0, 0, 0)
        self.assertEqual(len((lon, lat)), 2)

    def test_new_img_and_draw_poly(self):
        campus = self.make_campus()
        campus.W = 10
        campus.H = 10
        im, draw = campus._new_img()
        self.assertEqual(im.size, (10, 10))
        geom = {"type": "Polygon",
                "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]]}
        campus.px = Mock(side_effect=lambda lon, lat: (lon * 10, lat * 10))
        campus._draw_poly(draw, geom)
        self.assertTrue(np.asarray(im).any())

    def test_room_lookup_search_and_anchor(self):
        campus = self.make_campus()
        campus.lidx = {0: 0, 1: 1}
        campus.rooms = {
            (nav.norm("A101"), 0): {"number": "A101", "desc": "Lecture Hall",
                                    "level": 0, "mask": np.zeros((5, 5), bool),
                                    "void": False},
            (nav.norm("B202"), 1): {"number": "B202", "desc": "Computer Lab",
                                    "level": 1, "mask": np.zeros((5, 5), bool),
                                    "void": False},
        }
        campus.rooms[(nav.norm("A101"), 0)]["mask"][2, 2] = True
        campus.rooms[(nav.norm("B202"), 1)]["mask"][1:4, 1:4] = True

        self.assertIs(campus.find_room(" A 101 "), campus.rooms[(nav.norm("A101"), 0)])
        self.assertEqual(campus.find_room("computer lab"),
                         campus.rooms[(nav.norm("B202"), 1)])
        self.assertIn(campus.find_room("B202@1"), campus.search("lab"))
        with self.assertRaises(LookupError):
            campus.find_room("")

        k, i, j = campus.room_anchor(campus.rooms[(nav.norm("A101"), 0)])
        self.assertEqual((k, i, j), (0, 2, 2))

    def test_room_index(self):
        campus = self.make_campus()
        campus.rooms = {
            ("LC211LC213", 0): {"number": "LC2.11-LC2.13", "desc": "", "level": 0,
                                "mask": np.ones((2, 2), bool), "void": False},
            ("VOID", 0): {"number": "V1", "desc": "VOID", "level": 0,
                          "mask": np.ones((2, 2), bool), "void": True},
        }
        idx = campus.room_index()
        self.assertIn("LC2.11", idx)
        self.assertIn("LC2.13", idx)
        self.assertNotIn("VOID", idx)


class RouterTests(unittest.TestCase):
    def make_router(self):
        campus = Mock()
        campus.res = 1.0
        campus.H = 3
        campus.W = 3
        campus.lidx = {0: 0}
        campus.levels = [0]
        campus.stair_names = ["Stairs 1"]
        campus.stair_id = np.full((1, 3, 3), -1, np.int16)
        campus.floor = np.ones((1, 3, 3), bool)
        campus.inferred = np.zeros((1, 3, 3), bool)
        campus.air = np.zeros((1, 3, 3), bool)
        campus.outdoor = np.zeros((1, 3, 3), bool)
        campus.minor = np.zeros((1, 3, 3), bool)
        campus.footway = np.zeros((1, 3, 3), bool)
        campus.room_mask = np.zeros((1, 3, 3), bool)
        campus.void_mask = np.zeros((1, 3, 3), bool)
        campus.stair_mask = np.zeros((1, 3, 3), bool)
        campus.WALK_SPEED = 1.3
        campus.cell_to_lonlat = lambda lv, i, j: (-8.53 + j / 10000, 51.88 + i / 10000)
        campus.room_anchor = lambda room: (0, room["row"], room["col"])
        return nav.Router(campus)

    def test_walkable_and_graph(self):
        router = self.make_router()
        cost = router._walkable([], False)
        self.assertEqual(cost.shape, router.c.floor.shape)
        self.assertTrue(np.isfinite(cost).all())
        graph, ids = router._graph(cost)
        self.assertEqual(graph.shape, (9, 9))
        self.assertEqual(ids.shape, (1, 3, 3))

    def test_line_cost_and_smooth(self):
        router = self.make_router()
        cost = np.ones((1, 3, 3), np.float32)
        self.assertGreater(router._line_cost(cost, 0, (0, 0), (2, 2)), 0)
        blocked = cost.copy()
        blocked[0, 1, 1] = np.inf
        self.assertEqual(router._line_cost(blocked, 0, (0, 0), (2, 2)), np.inf)
        cells = [(0, 0, 0), (0, 0, 1), (0, 0, 2), (0, 1, 2)]
        smoothed = router._smooth(cells, cost)
        self.assertGreaterEqual(len(smoothed), 2)

    def test_summarise(self):
        router = self.make_router()
        cost = np.ones((1, 3, 3), np.float32)
        a = {"number": "A101", "level": 0}
        b = {"number": "B202", "level": 0}
        result = router._summarise([(0, 0, 0), (0, 0, 1), (0, 1, 1)], a, b, cost)
        self.assertEqual(result["legs"][0]["level"], 0)
        self.assertGreater(result["distance"], 0)
        self.assertAlmostEqual(result["seconds"], result["distance"] / nav.WALK_SPEED)

    def test_route_returns_result_or_none(self):
        router = self.make_router()
        a = {"number": "A", "level": 0, "row": 0, "col": 0,
             "mask": np.ones((3, 3), bool)}
        b = {"number": "B", "level": 0, "row": 1, "col": 1,
             "mask": np.ones((3, 3), bool)}
        result = router.route(a, b, smooth=False)
        self.assertIsInstance(result, dict)


class OutputTests(ResultMixin, unittest.TestCase):
    def test_route_steps_walk_and_climb(self):
        res = self.route_result()
        steps = nav.route_steps(res)
        self.assertEqual(steps[0][0], "walk")
        self.assertTrue(any(step[0] == "climb" for step in steps))

    def test_step_text(self):
        self.assertIn("Walk", nav.step_text(["walk", 0, 12.2, "A101"]))
        self.assertIn("up", nav.step_text(["climb", 0, 1, "Stairs 1"]))
        self.assertIn("down", nav.step_text(["climb", 2, 1, "Stairs 1"]))

    def test_route_notes_describe_and_payload(self):
        res = self.route_result()
        self.assertGreaterEqual(len(nav.route_notes(res)), 3)
        description = nav.describe(res)
        self.assertIn("Route: A101", description)
        self.assertIn("Note:", description)
        payload = nav.route_payload(res)
        self.assertEqual(payload["start"]["number"], "A101")
        self.assertEqual(payload["distance"], 30.5)

    def test_write_geojson(self):
        res = self.route_result()
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "route.geojson")
            nav.write_geojson(res, path)
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        self.assertEqual(data["type"], "FeatureCollection")
        self.assertEqual(len(data["features"]), 3)

    def test_close_ring_to_polygon_and_room_colour(self):
        open_ring = [[0, 0], [1, 0], [1, 1]]
        self.assertEqual(nav.close_ring(open_ring)[-1], open_ring[0])
        feature = {"geometry": {"type": "LineString",
                                "coordinates": [[0, 0], [1, 0], [1, 1], [0, 0]],
                                "properties": {}},
                   "properties": {}}
        polygon = nav.to_polygon(feature)
        assert polygon is not None
        self.assertEqual(polygon["geometry"]["type"], "Polygon")
        self.assertIsNone(nav.to_polygon({"geometry": {"type": "Point", "coordinates": [0, 0]},
                                           "properties": {}}))
        self.assertEqual(nav.room_colour("Computer Classroom"), "#e8a33d")
        self.assertEqual(nav.room_colour("Social study area"), "#6cc08b")
        self.assertEqual(nav.room_colour("Corridor"), "#d9d9d9")

    def test_round_geom_build_payload_and_route_payload(self):
        geom = {"type": "Polygon",
                "coordinates": [[[1.23456789, 2.34567891], [3.45678912, 4.56789123]]]}
        rounded = nav._round_geom(geom)
        self.assertEqual(rounded["coordinates"][0][0], [1.2345679, 2.3456789])

        campus = Mock()
        campus.levels = [0]
        campus.room_feats = [{
            "properties": {"Level": 0, "Room_Number": "A101", "Room_Description": "Office"},
            "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
        }]
        campus.map_feats = []
        campus.stair_feats = []
        payload = nav.build_layers_payload(campus)
        self.assertEqual(payload["levels"], [0])
        self.assertEqual(payload["data"]["0"]["rooms"]["features"][0]["properties"]["n"], "A101")


class OptionalOutputTests(ResultMixin, unittest.TestCase):
    @unittest.skipIf(not os.path.exists(os.path.join(nav.HERE, "mapfiles")),
                     "No mapfiles directory")
    def test_plot(self):
        try:
            import matplotlib  # type: ignore[import-not-found]
        except ImportError:
            self.skipTest("matplotlib is not installed")
        campus = Mock()
        campus.map_feats = []
        campus.room_feats = []
        campus.stair_feats = []
        res = self.route_result()
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "route.png")
            nav.plot(campus, res, path)
            self.assertTrue(os.path.exists(path))

    def test_write_map_requires_folium_or_writes_html(self):
        campus = Mock()
        campus.levels = [0]
        campus.map_feats = []
        campus.room_feats = []
        campus.stair_feats = []
        res = self.route_result()
        try:
            import folium  # type: ignore[import-not-found]
        except ImportError:
            with self.assertRaises(RuntimeError):
                nav.write_map(campus, res, "unused.html")
            return
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "route.html")
            nav.write_map(campus, res, path)
            self.assertTrue(os.path.exists(path))


class ServerAndCliTests(unittest.TestCase):
    def test_serve_starts_closes_and_handles_routes(self):
        campus = Mock()
        campus.levels = [0]
        campus.rooms = {}
        campus.room_feats = []
        campus.map_feats = []
        campus.stair_feats = []
        campus.find_room = Mock(side_effect=[{"number": "A101"}, {"number": "B202"}])
        router = Mock()
        router.route = Mock(return_value=None)
        server = Mock()
        server.serve_forever = Mock()
        server.server_close = Mock()

        import http.server
        with patch.object(http.server, "ThreadingHTTPServer",
                          return_value=server), patch.object(nav, "SensorStore"), patch("webbrowser.open"):
            nav.serve(campus, router, open_browser=False)
        server.serve_forever.assert_called_once()
        server.server_close.assert_called_once()

    def test_main_search_mode(self):
        campus = Mock()
        campus.search = Mock(return_value=[{"number": "A101", "desc": "Office", "level": 0}])
        with patch.object(nav, "Campus", return_value=campus), \
             patch("sys.argv", ["Navigator6.py", "--search", "office"]):
            nav.main()
        campus.search.assert_called_once_with("office")

    def test_main_route_mode(self):
        campus = Mock()
        a = {"number": "A101", "desc": "Office", "level": 0}
        b = {"number": "B202", "desc": "Lab", "level": 1}
        campus.find_room = Mock(side_effect=[a, b])
        router = Mock()
        router.route = Mock(return_value=None)
        with patch.object(nav, "Campus", return_value=campus), \
             patch.object(nav, "Router", return_value=router), \
             patch("sys.argv", ["Navigator6.py", "A101", "B202"]):
            nav.main()
        router.route.assert_called_once()


if __name__ == "__main__":
    unittest.main()
