import unittest

from dual_nro_builder import make_source


def sample_config(**extra):
    value = {
        "plugin_name": "Test Armor",
        "normal": {
            "path": r"player\mod\m\pl002\m_helm002",
            "bones": 19,
            "vertices": 100,
            "indices": 300,
            "vertex_bytes": 2800,
        },
        "active": {
            "path": r"player\mod\m\pl002\m_arm002",
            "bones": 9,
            "vertices": 80,
            "indices": 240,
            "vertex_bytes": 2240,
        },
    }
    value.update(extra)
    return value


class NroBuilderTests(unittest.TestCase):
    def test_alpha_mode_remains_the_cli_default(self):
        source = make_source(sample_config())

        self.assertIn("static const bool zero_geometry_mode = false;", source)
        self.assertIn("*alpha = 0.0f;", source)

    def test_zero_geometry_mode_temporarily_clears_and_restores_counts(self):
        source = make_source(sample_config(hide_mode="zero_geometry"))
        helper = source[
            source.index("static uintptr_t draw_without_geometry"):
            source.index("static uintptr_t draw(")
        ]

        self.assertIn("static const bool zero_geometry_mode = true;", source)
        self.assertIn("*vertices = 0;", helper)
        self.assertIn("*indices = 0;", helper)
        self.assertIn("*vertices = saved_vertices;", helper)
        self.assertIn("*indices = saved_indices;", helper)
        self.assertIn("*alpha = 0.0f;", helper)
        self.assertIn("*alpha = saved_alpha;", helper)

    def test_invalid_hide_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "hide_mode"):
            make_source(sample_config(hide_mode="delete"))


if __name__ == "__main__":
    unittest.main()
