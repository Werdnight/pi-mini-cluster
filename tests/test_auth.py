import hashlib
import os
import unittest

from mini_cluster import auth


class TokenFormat(unittest.TestCase):
    def test_format(self):
        token = auth.make_token()
        self.assertTrue(token.startswith('mc_'))
        self.assertEqual(len(token), 46)
        self.assertEqual(len(token) - 3, 43)
        self.assertNotIn('=', token)
        self.assertNotIn('+', token)
        self.assertNotIn('/', token)

    def test_tokens_are_unique(self):
        self.assertNotEqual(auth.make_token(), auth.make_token())

    def test_hash_is_sha256(self):
        digest = auth.token_hash('mc_abc')
        self.assertEqual(len(digest), 32)
        self.assertEqual(digest, hashlib.sha256(b'mc_abc').digest())


class AdminPassword(unittest.TestCase):
    def test_exact_match_only(self):
        os.environ['ADMIN_PASSWORD'] = 'secret'
        self.addCleanup(os.environ.pop, 'ADMIN_PASSWORD', None)
        self.assertTrue(auth.admin_ok('secret'))
        self.assertFalse(auth.admin_ok('Secret'))
        self.assertFalse(auth.admin_ok('secret '))
        self.assertFalse(auth.admin_ok(''))

    def test_empty_password_is_never_ok(self):
        os.environ['ADMIN_PASSWORD'] = ''
        self.addCleanup(os.environ.pop, 'ADMIN_PASSWORD', None)
        self.assertFalse(auth.admin_ok(''))


if __name__ == '__main__':
    unittest.main()
