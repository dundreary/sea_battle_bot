import unittest

from client_ip import resolve_client_ip


class ClientIpTests(unittest.TestCase):
    def test_untrusted_peer_cannot_choose_forwarded_address(self):
        self.assertEqual(resolve_client_ip('203.0.113.10', '198.51.100.2'), '203.0.113.10')

    def test_trusted_proxy_chain_ignores_forged_prefix(self):
        self.assertEqual(
            resolve_client_ip('10.0.0.2', '198.51.100.99, 203.0.113.10', ('10.0.0.0/8',)),
            '203.0.113.10',
        )

    def test_trusted_multi_proxy_chain_walks_to_client(self):
        self.assertEqual(
            resolve_client_ip('10.0.0.2', '203.0.113.10, 10.0.0.1', ('10.0.0.0/8',)),
            '203.0.113.10',
        )


if __name__ == '__main__':
    unittest.main()
