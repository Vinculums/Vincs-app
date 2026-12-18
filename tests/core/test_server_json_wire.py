import json
import threading
import unittest
import urllib.request
from http.server import HTTPServer

from api.server import _Handler
from api.graph_loading import encode_result


class JsonWireTests(unittest.TestCase):
    def test_unicode_nested_values_and_byte_length_over_http(self):
        self._assert_json_wire(serialized=False)

    def test_serialized_graph_bytes_use_the_same_http_contract(self):
        self._assert_json_wire(serialized=True)

    def _assert_json_wire(self, serialized):
        payload = {'executed': True, 'nodes': [{'id': 'concept:synthetic',
                   'label': '합성 ✓', 'props': {'text': 'line\nquote "',
                   'list': [False, None, 0, -0.0, 1.25]}}],
                   'edges': [{'evidence': '합성 근거'}]}

        class Handler(_Handler):
            def do_GET(self):
                self._send(200, encode_result((200, payload))[1] if serialized else payload)

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                req = urllib.request.Request(
                    f'http://127.0.0.1:{server.server_port}/graph',
                    headers={'Origin': 'tauri://localhost'},
                )
                with urllib.request.urlopen(req) as response:
                    body = response.read()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(int(response.headers['Content-Length']), len(body))
                    self.assertEqual(response.headers['Content-Type'], 'application/json; charset=utf-8')
                    self.assertEqual(response.headers['Access-Control-Allow-Origin'], 'tauri://localhost')
                    self.assertEqual(json.loads(body), payload)
                    self.assertTrue(body.endswith(b'\n'))
                    self.assertIn('합성'.encode('utf-8'), body)
            finally:
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    unittest.main()
