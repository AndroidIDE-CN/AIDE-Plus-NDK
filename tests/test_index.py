import unittest

from packager.index import version_key


class IndexTests(unittest.TestCase):
    def test_semver_order_places_stable_after_previews(self):
        beta = version_key('31.0.16996043-beta1')
        rc = version_key('31.0.16996043-rc1')
        stable = version_key('31.0.16996043')
        self.assertLess(beta, rc)
        self.assertLess(rc, stable)
        self.assertLess(stable, version_key('31.0.16996044-beta1'))

    def test_rejects_malformed_ndk_revision(self):
        with self.assertRaisesRegex(ValueError, 'invalid NDK version'):
            version_key('29.0.14206865-custom')


if __name__ == '__main__':
    unittest.main()
