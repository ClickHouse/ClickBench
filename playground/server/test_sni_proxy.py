"""Exercise both proxy listeners without contacting an upstream server."""
import asyncio
import socket
import ssl
import unittest
from unittest.mock import AsyncMock, Mock, patch

from . import sni_proxy as proxy


HOST = 'bucket.s3.amazonaws.com'


def client_hello():
    outgoing = ssl.MemoryBIO()
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).wrap_bio(
        ssl.MemoryBIO(), outgoing, server_hostname=HOST)
    try:
        client.do_handshake()
    except ssl.SSLWantReadError:
        return outgoing.read()
    raise AssertionError('expected a TLS ClientHello')


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        proxy._DNS_CACHE.clear()
        self.addCleanup(proxy._DNS_CACHE.clear)

    def test_allowlist(self):
        for host in ('S3.AMAZONAWS.COM', HOST, 'a.b.s3.us-east-1.amazonaws.com',
                     's3.dualstack.eu-west-1.amazonaws.com'):
            self.assertTrue(proxy._allowed(host, proxy.DEFAULT_ALLOW), host)
        for host in ('example.org', HOST + '.example.org', '.s3.amazonaws.com',
                     'a..' + HOST, '-a.' + HOST, 'a-.' + HOST, 'a' * 64 + '.' + HOST,
                     'abc.' * 60 + HOST, 'a b.' + HOST, 'a\\b.' + HOST, HOST + '\n'):
            self.assertFalse(proxy._allowed(host, proxy.DEFAULT_ALLOW), host)

    def test_http_host(self):
        self.assertEqual(proxy._parse_http_host(
            b'GET / HTTP/1.1\r\nhOSt:\tbucket.s3.amazonaws.com:80 \r\n\r\n'), HOST)
        self.assertIsNone(proxy._parse_http_host(b'GET / HTTP/1.1\r\nHost: ' + HOST.encode()))
        self.assertIsNone(proxy._parse_http_host(b'POST / HTTP/1.1\r\n\r\nHost: ' + HOST.encode()))

    async def assert_blocked(self, data, https):
        reader = asyncio.StreamReader()
        reader.feed_data(data)
        reader.feed_eof()
        writer = Mock()
        with patch.object(proxy, '_open_upstream') as upstream:
            await proxy._handle(reader, writer, https=https, allow=proxy.DEFAULT_ALLOW,
                                upstream_port=443 if https else 80)
            upstream.assert_not_called()
            writer.close.assert_called_once()

    async def test_invalid_http_hosts(self):
        for value in (b'bucket\x00.s3.amazonaws.com', b'buck\xffet.s3.amazonaws.com',
                      b'bucket.s3.amazonaws.com:invalid', b'one\r\nHost: ' + HOST.encode(),
                      HOST.encode() + b'\r\nHost: two', HOST.encode() + b'\r\n more'):
            with self.subTest(value=value):
                await self.assert_blocked(b'GET / HTTP/1.1\r\nHost: ' + value + b'\r\n\r\n', False)

    async def test_sni(self):
        hello = client_hello()
        self.assertEqual(proxy._parse_sni(hello), HOST)
        for char in (b'\x00', b'\xff', b' ', b'\\'):
            with self.subTest(char=char):
                await self.assert_blocked(hello.replace(b'bucket', b'buck' + char + b't'), True)

    async def test_untrusted_dns_results(self):
        loop = asyncio.get_running_loop()
        for addresses in ([], ['127.0.0.1'], ['169.254.1.1'], ['10.0.0.1'], ['100.64.0.1'],
                          ['0.0.0.0'], ['192.0.0.8'], ['224.0.0.1'], ['240.0.0.1'], ['1.1.1.1', '192.168.0.1']):
            infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 0)) for ip in addresses]
            with self.subTest(addresses=addresses), patch.object(loop, 'getaddrinfo', return_value=infos), \
                    patch.object(asyncio, 'open_connection') as connect:
                with self.assertRaises(OSError):
                    await proxy._open_upstream(HOST, 443)
                connect.assert_not_called()
                self.assertNotIn(HOST, proxy._DNS_CACHE)

    async def test_numeric_dial_and_cached_ports(self):
        loop = asyncio.get_running_loop()
        infos = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 0)) for ip in ('1.1.1.1', '8.8.8.8')]
        connect = AsyncMock(side_effect=[OSError(), 'http', 'https'])
        with patch.object(loop, 'getaddrinfo', return_value=infos) as resolve, \
                patch.object(asyncio, 'open_connection', connect):
            self.assertEqual(await proxy._open_upstream(HOST, 80), 'http')
            self.assertEqual(await proxy._open_upstream(HOST, 443), 'https')
            resolve.assert_awaited_once_with(HOST + '.', None, family=socket.AF_INET,
                                             type=socket.SOCK_STREAM)
            self.assertEqual([c.args for c in connect.await_args_list],
                             [('1.1.1.1', 80), ('8.8.8.8', 80), ('1.1.1.1', 443)])
            for call in connect.await_args_list:
                self.assertEqual(call.kwargs['flags'], socket.AI_NUMERICHOST)
