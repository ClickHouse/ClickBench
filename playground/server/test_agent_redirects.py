"""Exercise host-to-guest HTTP calls without booting a VM."""
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from .main import App


class AgentRedirectTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, PLAYGROUND_STATE_DIR=tmp.name,
                        PLAYGROUND_REPO_DIR=tmp.name):
            self.app = App()
        self.vm = SimpleNamespace(pid=os.getpid(), system=SimpleNamespace(name="test"))
        self.vmm = self.app.vmm
        self.vmm.ensure_ready_for_query = AsyncMock(return_value=self.vm)
        self.vmm.kick = AsyncMock()

        self.requests = []
        self.status = 307

        async def respond(request):
            self.requests.append((request.method, request.path))
            if request.path == "/destination":
                return web.Response(text="redirect followed")
            if 300 <= self.status < 400:
                return web.Response(status=self.status, headers={
                    "Location": str(server.make_url("/destination")),
                })
            return web.Response(status=self.status, body=b"result")

        agent = web.Application()
        agent.router.add_route("*", "/{path}", respond)
        server = TestServer(agent)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        self.vmm.agent_url = Mock(return_value=str(server.make_url("/")).rstrip("/"))

    async def test_query_redirect(self):
        for code in (301, 302, 303, 307, 308):
            with self.subTest(code=code):
                self.requests.clear()
                self.vmm.kick.reset_mock()
                self.status = code
                _, headers, status = await self.app._dispatch_query("test", b"SELECT 1")
                self.assertEqual(self.requests, [("POST", "/query")])
                self.assertEqual(status, 502)
                self.assertIn("X-Error", headers)
                self.vmm.kick.assert_awaited_once()

    async def test_query_result(self):
        self.status = 200
        body, _, status = await self.app._dispatch_query("test", b"SELECT 1")
        self.assertEqual((body, status), (b"result", 200))
        self.vmm.kick.assert_not_awaited()

    async def test_query_error(self):
        self.status = 409
        body, _, status = await self.app._dispatch_query("test", b"SELECT 1")
        self.assertEqual((body, status), (b"result", 409))
        self.assertEqual(self.requests, [("POST", "/query")])
        self.vmm.kick.assert_awaited_once()

    async def test_lifecycle_redirects(self):
        self.assertFalse(await self.vmm._agent_healthy(self.vm))
        with self.assertRaisesRegex(RuntimeError, "agent unreachable"):
            await self.vmm._wait_for_agent(self.vm, timeout=0.1)
        with self.assertLogs("vm_manager", level="WARNING"):
            await self.vmm._wait_for_daemon_ready(self.vm, timeout=0.1)
        with self.assertRaisesRegex(RuntimeError, "provision failed: 307"):
            await self.vmm._call_agent_provision(self.vm)
        with self.assertLogs("vm_manager", level="WARNING"):
            await self.vmm._sync_guest(self.vm)
        self.assertEqual(self.requests, [
            ("GET", "/health"), ("GET", "/health"), ("GET", "/ready"),
            ("POST", "/provision"), ("POST", "/sync"),
        ])
