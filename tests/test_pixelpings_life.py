import unittest
from unittest import mock

import numpy as np

import pixelpings_life as life


class LifeSimulationTests(unittest.TestCase):
    def test_blinker_has_period_two_with_fixed_edges(self):
        grid = np.zeros((5, 5), dtype=bool)
        grid[2, 1:4] = True
        result = life.analyze(grid, wrap=False, gens=4)
        self.assertEqual(result["period"], 2)

    def test_blinker_wrap_step(self):
        grid = np.zeros((5, 5), dtype=bool)
        grid[2, 1:4] = True
        sim = life.Life(grid, wrap=True)
        first = sim.step().copy()
        second = sim.step().copy()
        np.testing.assert_array_equal(second, grid)
        self.assertEqual(int(first.sum()), 3)

    def test_new_and_existing_oscillator_presets_have_expected_periods(self):
        expected = {
            "kok-galaxy": 8,
            "tumbler": 14,
            "queen-bee-shuttle": 30,
            "gosper-gun": 60,
        }
        for name, period in expected.items():
            with self.subTest(pattern=name):
                grid, wrap, _, _ = life.build_preset(name, 40, 60, 1, 0.3)
                self.assertEqual(life.analyze(grid, wrap, period * 2)["period"],
                                 period)

    def test_glider_fleet_keeps_seam_clear_in_120_by_54_grid(self):
        grid, wrap, _, _ = life.build_preset("glider-fleet", 27, 60, 1, 0.3)
        self.assertTrue(wrap)
        self.assertEqual(int(grid.sum()), 75)  # 15 non-interacting gliders
        sim = life.Life(grid, wrap=True)
        for _ in range(12):
            sim.step()
            self.assertEqual(int(sim.grid.sum()), 75)


class PatternInputTests(unittest.TestCase):
    def test_headerless_rle_is_detected(self):
        with mock.patch("builtins.open", mock.mock_open(read_data="2o$2o$bo!")):
            grid = life.load_pattern_file("headerless.rle")
        self.assertEqual(grid.shape, (3, 2))
        self.assertEqual(int(grid.sum()), 5)

    def test_ascii_hash_in_first_column_is_a_live_cell(self):
        grid = life.parse_ascii_pattern("#..\n.##")
        self.assertEqual(grid.shape, (2, 3))
        self.assertEqual(int(grid.sum()), 3)
        self.assertTrue(grid[0, 0])


class AddressAndGeometryTests(unittest.TestCase):
    def test_pixel_address_keeps_decimal_coordinates(self):
        addr = life.pixel_addr("2001:678:ed0:1225", 960, 540, (220, 0, 103))
        self.assertEqual(addr, "2001:678:ed0:1225:960:540:dc00:6700")

    def test_cell_mapping_is_centered_inside_rectangle(self):
        geom = life.Geometry(10, 20, 11, 9, 3)
        self.assertEqual((geom.cols, geom.rows), (3, 3))
        self.assertEqual((geom.offx, geom.offy), (11, 20))
        self.assertEqual(geom.pixels(0, 0), [(11, 20), (12, 20), (13, 20),
                                             (11, 21), (12, 21), (13, 21),
                                             (11, 22), (12, 22), (13, 22)])


class SourceDiscoveryTests(unittest.TestCase):
    def test_proc_discovery_accepts_global_128_and_skips_tentative(self):
        proc = (
            "2a03400000247af00000000000000002 02 80 00 00   eth0\n"
            "2a03400000247af00000000000000003 02 80 00 40   eth0\n"
            "fe800000000000000000000000000001 02 40 20 80   eth0\n"
        )
        with mock.patch("builtins.open", mock.mock_open(read_data=proc)):
            found = life._sources_from_proc()
        self.assertEqual([(src.addr, src.iface) for src in found],
                         [("2a03:4000:24:7af0::2", "eth0")])

    def test_ip_fallback_extracts_interface_and_deprecated_flag(self):
        output = (
            "2: eth0 inet6 2a03:4000:24:7af::2/128 scope global "
            "valid_lft forever preferred_lft forever\n"
            "3: wlan0 inet6 2001:db8::1/64 scope global deprecated "
            "valid_lft forever preferred_lft 0sec\n"
        )
        result = mock.Mock(stdout=output)
        with mock.patch.object(life.shutil, "which", return_value="/sbin/ip"), \
                mock.patch.object(life.subprocess, "run", return_value=result):
            found = life._sources_from_ip()
        self.assertEqual([src.iface for src in found], ["eth0", "wlan0"])
        self.assertTrue(found[1].deprecated)


class SenderFailoverTests(unittest.TestCase):
    class FakeLink:
        def __init__(self, addr, fail=False, healthy=True):
            self.src = life.Source(addr, "test0", "2001:db8::")
            self.fail = fail
            self.healthy = healthy
            self.received = []

        def send(self, x, y, rgb):
            self.received.append((x, y))
            if self.fail:
                raise OSError("simulated send failure")

        def close(self):
            pass

    def test_failed_link_requeues_pixels_to_healthy_peer(self):
        failing = self.FakeLink("2001:db8::1", fail=True)
        healthy = self.FakeLink("2001:db8::2")
        pixels = [(x, 0, (1, 2, 3)) for x in range(100)]
        with mock.patch("builtins.print"):
            sent, _ = life.SenderPool([failing, healthy]).send(pixels)
        self.assertEqual(sent, len(pixels))
        self.assertEqual(len(set(healthy.received)), len(pixels))


if __name__ == "__main__":
    unittest.main()
