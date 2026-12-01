import argparse
import json
import os
from contextlib import closing
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlencode, urlsplit

from artwork.bootstrap import SAMPLE_DIRECTORY, initialize_samples
from artwork.catalog import list_board_editions, list_boards, publish_board, read_board, save_board_draft
from artwork.editions import read_edition
from artwork.seams import canonical_endpoints, index_seams_by_endpoints
from bench.drafts import resume_draft
from bench.forms import (
    field, hidden, link, page, parse_inspection_form, render_grid, render_inspection_preview,
    render_members, render_pending_form, render_worksheet, text,
)
from bench.preview import build_continuation_view, open_worksheet, preview_inspection
from bench.rework_pages import (
    render_order_detail, render_rework_conflict_page, render_rework_page,
)
from collection.archive import list_board_reports
from collection.closeout import close_board
from collection.lookup import collect_by_number
from handoff.claims import read_claim
from handoff.commit import SubmissionResult, submit_inspection
from handoff.receipts import read_receipt
from rework import orders as rework_orders
from remount.observations import append_observation
from remount.registration import find_fit_for_source, read_fit, register_fit
from remount.review import review_fit
from workshop_db import MissingRecord, WorkshopError, connect, initialize_storage, pack, write_transaction


@dataclass(frozen=True, slots=True)
class WorkshopResponse:
    status: int
    content_type: str
    body: bytes


class BadRequest(WorkshopError):
    status = 400


def _json_field(fields, name):
    raw = field(fields, name)
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, ValueError, RecursionError) as error:
        raise WorkshopError(f'{name} 须为有效 JSON 数组。') from error
    if not isinstance(value, list):
        raise WorkshopError(f'{name} 须为有效 JSON 数组。')
    return value


def _response(status, payload, html, wants_json):
    if wants_json:
        return WorkshopResponse(status, 'application/json; charset=utf-8', pack(payload).encode('utf-8'))
    return WorkshopResponse(status, 'text/html; charset=utf-8', html.encode('utf-8'))


def _error(error, wants_json):
    payload = {'error': str(error)}
    extra = getattr(error, 'payload', None)
    if isinstance(extra, dict):
        payload.update(extra)
    return _response(error.status, payload, page('办理提示', f'<p>{text(error)}</p>'), wants_json)


def _policy_from_values(values, server_default):
    raw = values[0] if values else None
    return rework_orders.resolve_policy(raw, server_default)


def _policy_from_query(query, server_default):
    return _policy_from_values(query.get('policy', []), server_default)


def _policy_from_fields(fields, server_default):
    return _policy_from_values(fields.get('policy', []), server_default)


def _home(db):
    boards = list_boards(db)
    board_links = ''.join(f'<li>{link(board, "/boards", board=board)}</li>' for board in boards)
    return {'boards': boards}, page('校样与交件', f'''
<section><h2>拼板</h2><ul>{board_links}</ul>
<form method="post" action="/boards/draft"><label>板号 <input name="board" required></label>
<label>格位 JSON <textarea name="cells" required spellcheck="false"
placeholder='[{{"name":"a","row":0,"column":0,"tile":"青"}}]'></textarea></label>
<button type="submit">保存格图草稿</button></form></section>
<section><h2>登记改框</h2><form method="post" action="/remount">
<label>旧版 <input name="source" required></label><label>新版 <input name="target" required></label>
<label>整板候选 JSON <textarea name="candidates" required spellcheck="false"></textarea></label>
<button type="submit">登记</button></form></section>
<section><h2>按号读取</h2><form method="get" action="/collect">
<label>签收号或交件号 <input name="number" required></label><button type="submit">取件</button></form>
<form method="get" action="/remount"><label>改框号 <input name="fit" required></label>
<button type="submit">审阅改框</button></form>
<form method="get" action="/rework"><label>返工页改框号 <input name="fit" required></label>
<button type="submit">进入改框返工页</button></form>
<form method="get" action="/rework"><label>按返工单号查看 <input name="order" required></label>
<button type="submit">查返工单</button></form>
<form method="get" action="/inspection"><label>实核号 <input name="inspection" required></label>
<button type="submit">打开办理页</button></form></section>''')


def _board_view(db, board):
    record = read_board(db, board)
    if record is None:
        raise MissingRecord('找不到该拼板。')
    editions = list_board_editions(db, board)
    reports = list_board_reports(db, board)
    worksheet_links = ''.join(f'<li>{link(item, "/worksheet", edition=item)}</li>' for item in editions)
    report_links = ''.join(f'<li>{link(item, "/collect", number=item)}</li>' for item in reports)
    cells = pack([asdict(cell) for cell in record.draft.cells])
    board_field = hidden('board', board)
    body = f'''
<section><h2>格图草稿</h2>{render_grid(record.draft.cells)}
<form method="post" action="/boards/draft">{board_field}
<label>格位 JSON <textarea name="cells" required spellcheck="false">{text(cells)}</textarea></label>
<button type="submit">保存修正</button></form>
<form method="post" action="/publish">{board_field}<button type="submit">发布校样</button></form></section>
<section><h2>固定校样</h2><ul>{worksheet_links}</ul></section>
<section><h2>交件单</h2><ul>{report_links}</ul>
<form method="post" action="/close">{board_field}<button type="submit">按板结清</button></form></section>'''
    return {**asdict(record), 'editions': editions, 'reports': reports}, page(f'拼板 {board}', body)


def _edition_page(edition):
    body = render_grid(edition.cells) + render_members(tuple(seam.id for seam in edition.seams))
    body += link('打开实核工作页', '/worksheet', edition=edition.id)
    return page(f'固定版 {edition.id}', body)


def _fit_page(review, rework_view=None):
    fit = review.fit
    old = link(fit.source, '/worksheet', edition=fit.source)
    new = link(fit.target, '/worksheet', edition=fit.target)
    rework_link = link('进入改框返工页（按旧缝夹号 / 新版定点派工）', '/rework', fit=fit.id)
    body = f'<p>旧校样 {old} → 新校样 {new} · {rework_link}</p><h2>整板候选</h2>'
    if rework_view is not None and rework_view.get('orders'):
        active = set(rework_view.get('live_compatible') or [])
        active_note = '（已按返工轮已受理实位收窄；补标相容候选另见 JSON 的 observation_compatible）'
    else:
        active = {candidate.name for candidate in review.compatible}
        active_note = ''
    for candidate in fit.candidates:
        state = '相容' if candidate.name in active else '已排除'
        pairs = ''.join(f'<li>{text(a)} → {text(b)}</li>' for a, b in candidate.mapping.items())
        body += f'<details><summary>{text(candidate.name)} · {state}</summary><ul>{pairs}</ul></details>'
    body += f'<p class="hint">{active_note}</p>'
    if review.conflict:
        body += '<p class="status">实物证据冲突，当前没有相容候选。</p>'
    if rework_view is not None and rework_view.get('round_conflict') and not review.conflict:
        body += '<p class="status">返工轮的在办占位或已受理实位当前没有共同相容解释，请到返工页查看冲突现况。</p>'
    observations = ''.join(
        f'<li>{text(item.id)} · {text(item.marker)} → {text(item.target_cell)}</li>'
        for item in review.observations
    )
    body += f'''<h2>实物发现</h2><ul>{observations}</ul>
<form method="post" action="/observation">{hidden('fit', fit.id)}
<label>旧片标记 <input name="marker" required></label>
<label>新版格位 <input name="destination" required></label>
<button type="submit">记录实物发现</button></form>'''
    return page(f'改框 {fit.id}', body)


def _receipt_body(receipt):
    evidence = receipt.evidence
    source = link(receipt.source_edition, '/worksheet', edition=receipt.source_edition)
    target = link(receipt.target_edition, '/worksheet', edition=receipt.target_edition)
    original = render_members(receipt.original_group)
    destination = render_members(receipt.target_group)
    body = f'<p>实核 {text(receipt.inspection)} · {source} → {target}</p>'
    body += f'<h3>原组</h3>{original}<h3>目标组</h3>{destination}'
    if evidence.fit is None:
        return body + '<p>签收依据为该固定校样。</p>'
    fit = link(evidence.fit, '/remount', fit=evidence.fit)
    candidates = '、'.join(text(name) for name in evidence.candidates)
    observations = ''.join(
        f'<li>{text(item.id)} · {text(item.marker)} → {text(item.target_cell)}</li>'
        for item in evidence.observations
    )
    body += f'<p>改框 {fit} · 签收时相容候选 {candidates}</p>'
    return body + (f'<ul>{observations}</ul>' if observations else '<p>签收时无补录实物发现。</p>')


def _collected_page(result):
    board = link(result.board, '/boards', board=result.board)
    body = f'<p>拼板 {board}</p>'
    for receipt in result.receipts:
        receipt_link = link(receipt.id, '/collect', number=receipt.id)
        body += f'<section><h2>{receipt_link}</h2>{_receipt_body(receipt)}</section>'
    kind = '交件单' if result.kind == 'report' else '签收回执'
    return page(f'{kind} {result.number}', body)


def _render_submission(db, result):
    if result.receipt is not None:
        receipt = result.receipt
        read_back = link('按号领取', '/collect', number=receipt.id)
        body = _receipt_body(receipt) + f'<p>{read_back}</p>'
        return page(f'已签收 {receipt.id}', body)
    view = build_continuation_view(db, result.draft, result.status, result.target_groups, result.message)
    return render_pending_form(view)


def _open_inspection(db, inspection):
    draft = resume_draft(db, inspection)
    claim = read_claim(db, inspection)
    if claim is None:
        view = build_continuation_view(db, draft, 'preview')
        return asdict(view), render_inspection_preview(view)
    receipt = read_receipt(db, claim.receipt) if claim.receipt else None
    result = SubmissionResult(claim.status, draft, claim.target_groups, receipt, claim.message)
    return asdict(result), _render_submission(db, result)


def _rework_get(db, query, default_policy):
    policy = _policy_from_query(query, default_policy)
    order_raw = field(query, 'order', required=False)
    fit_raw = field(query, 'fit', required=False)
    if order_raw:
        order = rework_orders.read_order(db, order_raw)
        if order is None:
            raise MissingRecord('找不到返工单。')
        view = rework_orders.build_rework_view(db, order.fit, policy)
        order_dict = next((item for item in view['orders'] if item['id'] == order.id), None)
        if order_dict is None:  # 防御：单号存在但视图未列出
            view = rework_orders.build_rework_view(db, order.fit, policy)
            order_dict = next(item for item in view['orders'] if item['id'] == order.id)
        source = read_edition(db, view['source'])
        target = read_edition(db, view['target'])
        html = render_order_detail(view, order_dict, source, target)
        return {**view, 'order': order_dict}, html
    if fit_raw:
        fit = read_fit(db, fit_raw)
        if fit is None:
            raise MissingRecord('找不到改框记录。')
        view = rework_orders.build_rework_view(db, fit.id, policy)
        source = read_edition(db, view['source'])
        target = read_edition(db, view['target'])
        html = render_rework_page(view, source, target)
        return view, html
    raise WorkshopError('请提供 fit 改框号或 order 返工单号。')


def _get_route(db, path, query, rework_policy='clip'):
    if path == '/':
        return _home(db)
    if path == '/boards':
        return _board_view(db, field(query, 'board'))
    if path == '/worksheet':
        edition_id = field(query, 'edition')
        view = open_worksheet(db, edition_id, field(query, 'inspection', required=False))
        banner = ''
        fit = find_fit_for_source(db, edition_id)
        if fit is not None:
            banner = (
                f'<p class="status">该旧校样已登记改框 {link(fit.id, "/remount", fit=fit.id)}；'
                f'{link("进入改框返工页（按旧缝夹号 / 新版定点派工）", "/rework", fit=fit.id)}</p>'
            )
        return asdict(view), render_worksheet(view, banner=banner)
    if path in ('/editions', '/seam'):
        edition = open_worksheet(db, field(query, 'edition')).edition
        if path == '/editions':
            return asdict(edition), _edition_page(edition)
        cells = {cell.name: cell.coordinate for cell in edition.cells}
        first, second = field(query, 'a'), field(query, 'b')
        seam = None
        if first in cells and second in cells:
            endpoints = canonical_endpoints(cells[first], cells[second])
            seam = index_seams_by_endpoints(edition.seams).get(endpoints)
        if seam is None:
            raise MissingRecord('两格之间没有该版接缝。')
        return asdict(seam), page('接缝', render_members((seam.id,)))
    if path == '/remount':
        fit = read_fit(db, field(query, 'fit'))
        if fit is None:
            raise MissingRecord('找不到改框记录。')
        review = review_fit(db, fit)
        policy = _policy_from_query(query, rework_policy)
        orders = rework_orders.list_orders(db, fit_number=fit.id)
        if not orders:
            return asdict(review), _fit_page(review)
        rework_view = rework_orders.build_rework_view(db, fit.id, policy, review=review, orders=orders)
        payload = asdict(review)
        live_names = set(rework_view.get('live_compatible') or [])
        payload['compatible'] = [
            candidate for candidate in payload['compatible']
            if candidate['name'] in live_names
        ]
        payload['rework'] = rework_view
        return payload, _fit_page(review, rework_view=rework_view)
    if path == '/rework':
        return _rework_get(db, query, rework_policy)
    if path == '/inspection':
        return _open_inspection(db, field(query, 'inspection'))
    if path == '/collect':
        result = collect_by_number(db, field(query, 'number'))
        return asdict(result), _collected_page(result)
    raise MissingRecord('找不到该工作页。')


def _rework_conflict_tuple(db, error, fit_number, policy, single_order=None):
    view = {}
    if fit_number:
        try:
            view = rework_orders.build_rework_view(db, fit_number, policy)
        except WorkshopError:
            view = {'fit': fit_number, 'policy': policy, 'orders': []}
    payload = {'error': str(error), 'reason': str(error), **view}
    if single_order:
        target_order = next((item for item in view.get('orders', []) if item['id'] == single_order), None)
        if target_order is None:
            loaded = rework_orders.read_order(db, single_order)
            if loaded is not None and view.get('orders'):
                target_order = next((item for item in view['orders'] if item['id'] == loaded.id), None)
        if target_order is not None:
            payload['order'] = target_order
    source = read_edition(db, view['source']) if view.get('source') else None
    target = read_edition(db, view['target']) if view.get('target') else None
    if source is not None and target is not None:
        html = render_rework_conflict_page(error, view, source, target)
    else:
        html = page('办理冲突', f'<p class="status">{text(error)}</p>')
    return 409, payload, html


def _rework_post(db, path, fields, default_policy):
    policy = _policy_from_fields(fields, default_policy)
    try:
        if path == '/rework/assign':
            fit_number = field(fields, 'fit')
            seam = field(fields, 'seam')
            clip_values = fields.get('clip', [])
            clip = clip_values[0] if clip_values else None
            order, view = rework_orders.assign_rework_order(
                db, fit_number, seam, clip, policy)
            status = 201
            notice = f'派单成功：{order.id} 已领（{order.status}）。'
        elif path == '/rework/start':
            order_id = field(fields, 'order')
            actual_values = fields.get('actual', [])
            actual = actual_values[0] if actual_values else None
            if actual is not None and not actual.strip():
                actual = None
            order, view = rework_orders.start_rework_order(
                db, order_id, actual, policy)
            status = 200
            notice = f'{order.id} 已开工（{order.status}）。'
        elif path == '/rework/finish':
            order_id = field(fields, 'order')
            actual = field(fields, 'actual')
            order, view = rework_orders.finish_rework_order(
                db, order_id, actual, policy)
            status = 200
            notice = f'{order.id} 已完工，实做缝固定为 {order.finish_actual}。'
        else:
            raise MissingRecord('找不到该返工办理入口。')
    except rework_orders.ReworkConflict as error:
        fit_number = error.fit or (fields.get('fit', [None])[0] if 'fit' in fields else None)
        single_order = None
        if path in ('/rework/start', '/rework/finish'):
            order_values = fields.get('order', [])
            single_order = order_values[0] if order_values else None
        return _rework_conflict_tuple(db, error, fit_number, policy, single_order=single_order)
    order_dict = next(item for item in view['orders'] if item['id'] == order.id)
    source = read_edition(db, view['source'])
    target = read_edition(db, view['target'])
    html = render_rework_page(view, source, target, notice=notice, focus=order.id)
    payload = {**view, 'order': order_dict}
    return status, payload, html


def _post_route(db, path, fields, wants_json=False, rework_policy='clip'):
    if path == '/boards/draft':
        board = field(fields, 'board')
        save_board_draft(db, board, _json_field(fields, 'cells'))
        payload, html = _board_view(db, board)
        return 201, payload, html
    if path == '/publish':
        cells = _json_field(fields, 'cells') if 'cells' in fields else None
        edition = publish_board(db, field(fields, 'board'), cells)
        return 201, asdict(edition), _edition_page(edition)
    if path == '/worksheet/preview':
        form = parse_inspection_form(fields)
        view = preview_inspection(db, form.edition, form.members, form.inspection)
        return 200, asdict(view), render_inspection_preview(view)
    if path == '/remount':
        with write_transaction(db):
            fit = register_fit(db, field(fields, 'source'), field(fields, 'target'), _json_field(fields, 'candidates'))
            review = review_fit(db, fit)
        return 201, asdict(review), _fit_page(review)
    if path == '/observation':
        policy = _policy_from_fields(fields, rework_policy)
        fit_number = field(fields, 'fit')
        marker = field(fields, 'marker')
        destination = field(fields, 'destination')
        try:
            with write_transaction(db):
                fit = read_fit(db, fit_number)
                if fit is None:
                    raise MissingRecord('找不到改框记录。')
                before = review_fit(db, fit)
                item = append_observation(db, fit_number, marker, destination)
                review = review_fit(db, read_fit(db, item.fit))
                orders = rework_orders.list_orders(db, fit_number=fit.id)
                if not orders:
                    rework_view = None
                else:
                    rework_orders.check_observation_round(
                        db, fit_number, before, review, policy,
                        marker=marker, destination=destination,
                    )
                    rework_view = rework_orders.build_rework_view(
                        db, fit_number, policy, review=review, orders=orders)
        except rework_orders.ReworkConflict as error:
            return _rework_conflict_tuple(db, error, fit_number, policy)
        if rework_view is None:
            return 201, {'observation': asdict(item), **asdict(review)}, _fit_page(review)
        payload = {'observation': asdict(item), **asdict(review), 'rework': rework_view}
        return 201, payload, _fit_page(review, rework_view=rework_view)
    if path in ('/rework/assign', '/rework/start', '/rework/finish'):
        return _rework_post(db, path, fields, rework_policy)
    if path == '/submit':
        form = parse_inspection_form(fields, submitting=True)
        result = submit_inspection(db, form.inspection, form.edition, form.members)
        status = 409 if result.status == 'refused' else 200
        return status, asdict(result), _render_submission(db, result)
    if path == '/close':
        report = close_board(db, field(fields, 'board'))
        result = collect_by_number(db, report.id)
        return 201, asdict(result), _collected_page(result)
    raise MissingRecord('找不到该办理入口。')


def dispatch_workshop_request(db, method, target, body=b'', *, wants_json=False, rework_policy=None):
    try:
        effective_policy = rework_orders.resolve_policy(
            rework_policy or os.environ.get('WORKSHOP_REWORK_POLICY', 'clip'))
        try:
            url = urlsplit(target)
            query = parse_qs(url.query, keep_blank_values=True, errors='strict')
            fields = parse_qs(body.decode('utf-8'), keep_blank_values=True, errors='strict') if method == 'POST' else {}
        except (UnicodeError, ValueError) as error:
            raise BadRequest('请求地址或表单编码无效。') from error
        if method == 'GET':
            payload, html = _get_route(db, url.path, query, effective_policy)
            return _response(200, payload, html, wants_json)
        if method == 'POST':
            status, payload, html = _post_route(db, url.path, fields, wants_json, effective_policy)
            return _response(status, payload, html, wants_json)
        raise BadRequest('请使用 GET 或 POST。')
    except WorkshopError as error:
        return _error(error, wants_json)


class WorkshopRequestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch()

    def _dispatch(self):
        wants_json = 'application/json' in self.headers.get('Accept', '').lower()
        if self.command == 'POST':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if length < 0:
                    raise ValueError
            except ValueError:
                self._send(_error(BadRequest('无效的表单长度。'), wants_json))
                return
            if length > 1_048_576:
                self._send(_response(413, {'error': '表单超过 1 MiB。'}, page('办理提示', '<p>表单超过 1 MiB。</p>'), wants_json))
                return
            if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                self._send(_response(415, {'error': '请提交普通表单。'}, page('办理提示', '<p>请提交普通表单。</p>'), wants_json))
                return
            body = self.rfile.read(length)
        else:
            body = b''
        with closing(connect(self.server.db_path)) as db:
            response = dispatch_workshop_request(
                db, self.command, self.path, body, wants_json=wants_json,
                rework_policy=getattr(self.server, 'rework_policy', 'clip'),
            )
        self._send(response)

    def _send(self, response):
        self.send_response(response.status)
        self.send_header('Content-Type', response.content_type)
        self.send_header('Content-Length', str(len(response.body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(response.body)

    def log_message(self, format, *args):
        # The local workbench has no access log. Unexpected handler failures use the server's error path.
        return


def serve_workshop(db_path, host='127.0.0.1', port=8000, rework_policy=None):
    initialize_storage(db_path)
    if rework_policy is None:
        rework_policy = os.environ.get('WORKSHOP_REWORK_POLICY', 'clip')
    rework_policy = rework_orders.resolve_policy(rework_policy)
    server = ThreadingHTTPServer((host, port), WorkshopRequestHandler)
    server.db_path = db_path
    server.rework_policy = rework_policy
    return server


def _demo():
    def request(db, path, fields=None):
        method = 'GET' if fields is None else 'POST'
        body = b'' if fields is None else urlencode(fields, doseq=True).encode('utf-8')
        response = dispatch_workshop_request(db, method, path, body, wants_json=True)
        data = json.loads(response.body)
        if response.status >= 400:
            raise RuntimeError(f'{path} returned {response.status}: {data}')
        return data

    def inspection(db, edition, seams):
        data = request(db, '/worksheet/preview', {'edition': edition, 'seam': seams})['draft']
        return {'inspection': data['id'], 'edition': data['edition'], 'seam': data['seams']}

    with TemporaryDirectory() as folder:
        path = Path(folder) / 'demo.sqlite3'
        initialize_storage(path)
        with closing(connect(path)) as db:
            initialize_samples(db)
            old = list_board_editions(db, '青格')[0]
            new = request(db, '/publish', {'board': '青格'})['id']
            candidates = [
                {'name': '原列', 'mapping': dict(zip('abcd', 'abcd'))},
                {'name': '换列', 'mapping': dict(zip('abcd', 'badc'))},
            ]
            fit = request(db, '/remount', {'source': old, 'target': new, 'candidates': pack(candidates)})['fit']['id']
            sheet = request(db, '/worksheet?edition=' + old)
            vertical = [seam['id'] for seam in sheet['edition']['seams'] if seam['endpoints'][0][1] == seam['endpoints'][1][1]]
            group = request(db, '/submit', inspection(db, old, vertical))
            single = inspection(db, old, vertical[:1])
            pending = request(db, '/submit', single)
            review = request(db, '/observation', {'fit': fit, 'marker': '月牙', 'destination': 'a'})
            signed = request(db, '/submit', single)
            report = request(db, '/close', {'board': '青格'})
        with closing(connect(path)) as db:
            collected = request(db, '/collect?number=' + report['number'])
        print(json.dumps({
            'worksheet': sheet['edition']['id'], 'group': group, 'pending': pending,
            'compatible_after_observation': [item['name'] for item in review['compatible']],
            'signed_after_observation': signed, 'collected_after_reopen': collected,
        }, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description='方片工坊校样与交件')
    subparsers = parser.add_subparsers(dest='command', required=True)
    init = subparsers.add_parser('init')
    init.add_argument('database')
    init.add_argument('--samples', type=Path, default=SAMPLE_DIRECTORY)
    serve = subparsers.add_parser('serve')
    serve.add_argument('database')
    serve.add_argument('--port', type=int, default=8000)
    serve.add_argument('--rework-policy', choices=rework_orders.POLICIES, default=None,
                       help='返工台开工规则：clip（凭夹开工后报实位，默认）或 located（先核位再开工）')
    subparsers.add_parser('demo')
    args = parser.parse_args()
    try:
        if args.command == 'init':
            initialize_storage(args.database)
            with closing(connect(args.database)) as db:
                editions = initialize_samples(db, args.samples)
            print(pack({'installed': [{'board': edition.board, 'edition': edition.id} for edition in editions]}))
        elif args.command == 'serve':
            with serve_workshop(args.database, port=args.port,
                                rework_policy=getattr(args, 'rework_policy', None)) as server:
                print(f'http://127.0.0.1:{server.server_port}/', flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    return
        else:
            _demo()
    except WorkshopError as error:
        parser.exit(1, f'{error}\n')


if __name__ == '__main__':
    main()
