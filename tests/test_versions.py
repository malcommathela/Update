import unittest

from update.versions import bump_kind, channel_of, compare_versions, normalize_version, satisfies, sort_versions


class VersionTests(unittest.TestCase):
    def test_semver_precedence_and_numeric_segments(self) -> None:
        self.assertLess(compare_versions("1.9.0", "1.10.0"), 0)
        self.assertLess(compare_versions("1.0.0-alpha", "1.0.0"), 0)
        self.assertLess(compare_versions("1.0.0-alpha", "1.0.0-alpha.1"), 0)
        self.assertLess(compare_versions("1.0.0-alpha.1", "1.0.0-alpha.beta"), 0)
        self.assertLess(compare_versions("1.0.0-beta.2", "1.0.0-beta.11"), 0)
        self.assertLess(compare_versions("1.0.0-rc.1", "1.0.0"), 0)
        self.assertEqual(compare_versions("v1.2.3+build", "1.2.3"), 0)

    def test_non_semver_numeric_tokens_not_lexical(self) -> None:
        self.assertGreater(compare_versions("r12", "r9"), 0)
        self.assertGreater(compare_versions("2024.10", "2024.9"), 0)
        self.assertEqual(sort_versions(["r9", "r12", "r10"], reverse=False), ["r9", "r10", "r12"])

    def test_normalize_preserves_prerelease_drops_v_and_build(self) -> None:
        self.assertEqual(normalize_version("v1.2.3+build.5"), "1.2.3")
        self.assertEqual(normalize_version("1.2.3-rc.1+build"), "1.2.3-rc.1")
        self.assertEqual(channel_of("2.0.0-beta.1"), "prerelease")
        self.assertEqual(channel_of("2.0.0"), "stable")

    def test_bump_kind(self) -> None:
        self.assertEqual(bump_kind("1.2.3", "1.2.4"), "patch")
        self.assertEqual(bump_kind("1.2.3", "1.3.0"), "minor")
        self.assertEqual(bump_kind("1.2.3", "2.0.0"), "major")
        self.assertEqual(bump_kind("1.2.3", "1.2.3"), "none")
        self.assertEqual(bump_kind("r9", "r10"), "unknown")

    def test_satisfies_ranges(self) -> None:
        self.assertTrue(satisfies("1.9.0", "^1.2.3"))
        self.assertFalse(satisfies("2.0.0", "^1.2.3"))
        self.assertTrue(satisfies("0.2.9", "^0.2.3"))
        self.assertFalse(satisfies("0.3.0", "^0.2.3"))
        self.assertTrue(satisfies("1.2.9", "~1.2.3"))
        self.assertFalse(satisfies("1.3.0", "~1.2.3"))
        self.assertTrue(satisfies("1.5.0", ">=1.0.0, <2.0.0"))
        self.assertTrue(satisfies("3.0.0", ">=3.0.0 || =2.0.0"))
        self.assertTrue(satisfies("1.2.3", "1.2.3"))
        self.assertIsNone(satisfies(None, "^1.0.0"))


if __name__ == "__main__":
    unittest.main()
