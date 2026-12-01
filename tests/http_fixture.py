import json
import unittest
from dataclasses import dataclass
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlencode

from bench.http import serve_workshop


@dataclass
class CapturedForm:
    action: str
    method: str
    fields: dict[str, list[str]]
    options: dict[str, list[str]]


class _Forms(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = {}
        self.current = None

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == 'form' and 'id' in values:
            self.current = CapturedForm(values['action'], values.get('method', 'get').upper(), {}, {})
            self.forms[values['id']] = self.current
        elif tag == 'input' and self.current is not None and 'name' in values and 'disabled' not in values:
            name, value = values['name'], values.get('value', '')
            if values.get('type') == 'checkbox':
                self.current.options.setdefault(name, []).append(value)
                if 'checked' not in values:
                    return
            self.current.fields.setdefault(name, []).append(value)

    def handle_endtag(self, tag):
        if tag == 'form':
            self.current = None


def capture(html, form_id):
    parser = _Forms()
    parser.feed(html)
    parser.close()
    return parser.forms[form_id]


def cell(name, row, column, tile='青', marker=None):
    return {'name': name, 'row': row, 'column': column, 'tile': tile, 'marker': marker}


def square(prefix=''):
    return [cell(prefix + name, row, column, marker='mark-' + name) for name, row, column in (
        ('a', 0, 0), ('b', 0, 1), ('c', 1, 0), ('d', 1, 1),
    )]


def seam_id(edition, start, end):
    return f'{edition}:{start[0]},{start[1]}~{end[0]},{end[1]}'


class WorkshopCase(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.database = self.folder / 'workshop.sqlite3'
        self.server = None
        self.addCleanup(self.stop)
        self.start()

    def start(self):
        self.server = serve_workshop(self.database, port=0)
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02})
        self.thread.start()

    def stop(self):
        if self.server is not None:
            self.server.shutdown()
            self.thread.join()
            self.server.server_close()
            self.server = None

    def reopen(self):
        self.stop()
        self.start()

    def request(self, method, path, fields=None, *, status=200, browser=False):
        encoded = urlencode(fields or {}, doseq=True)
        headers = {'Accept': 'text/html' if browser else 'application/json'}
        body = None
        if method == 'GET' and encoded:
            path += '?' + encoded
        if method == 'POST':
            body = encoded.encode('utf-8')
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        client = HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        try:
            client.request(method, path, body, headers)
            response = client.getresponse()
            result = response.read().decode('utf-8')
            self.assertEqual(status, response.status, f'{method} {path}: {result}')
            self.assertIn('text/html' if browser else 'application/json', response.getheader('Content-Type'))
        finally:
            client.close()
        return result if browser else json.loads(result)

    def follow(self, form, fields=None, **options):
        return self.request(form.method, form.action, {**form.fields, **(fields or {})}, **options)

    def publish(self, board, cells=None):
        fields = {'board': board}
        if cells is not None:
            fields['cells'] = json.dumps(cells)
        return self.request('POST', '/publish', fields, status=201)

    def preview_form(self, edition, members):
        sheet = self.request('GET', '/worksheet', {'edition': edition}, browser=True)
        preview = capture(sheet, 'preview')
        for member in members:
            self.assertIn(member, preview.options['seam'])
        html = self.follow(preview, {'seam': members}, browser=True)
        return capture(html, 'submit')

    def register(self, source, target, candidates, status=201):
        fields = {'source': source, 'target': target, 'candidates': json.dumps(candidates)}
        return self.request('POST', '/remount', fields, status=status)

    def observe(self, fit, marker, destination, *, status=201):
        return self.request('POST', '/observation', {'fit': fit, 'marker': marker, 'destination': destination}, status=status)

    def collect(self, number, status=200):
        return self.request('GET', '/collect', {'number': number}, status=status)

    def close(self, board, status=201):
        return self.request('POST', '/close', {'board': board}, status=status)

    def scenario(self, case_id, inputs, expected, actual, downstream_expected, downstream_actual, paths, oracle):
        self.assertEqual(expected, actual)
        self.assertEqual(downstream_expected, downstream_actual)
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': case_id, 'input': inputs, 'expected': expected, 'actual': actual,
            'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
            'code_paths': paths, 'oracle': oracle,
        }, ensure_ascii=False, separators=(',', ':')), flush=True)
