"""改框返工（REWORK.md）端到端回归：旧缝夹号/新版定点派单、解释级占位、
补标保护、实位共同成立、409 现况回显、重开按单号查回与网页办理。"""

import json
from threading import Thread

from bench.http import serve_workshop
from tests.http_fixture import WorkshopCase, capture

NAMES = 'abcduv'
COLUMN_SLOT = {0: 'left', 3: 'right', 6: 'fixed'}


def fixture_cells():
    old_cells = [
        {'name': name, 'row': i % 2, 'column': (i // 2) * 3, 'tile': '青',
         'marker': 'mark-' + name}
        for i, name in enumerate(NAMES)
    ]
    new_cells = [dict(cell, name='n' + cell['name'], marker=None) for cell in old_cells]
    return old_cells, new_cells


def fixture_candidates(flipped=False):
    cases = [('straight', NAMES), ('swap', 'cdabuv')]
    if flipped:
        cases.append(('swap-reversed', 'dcabuv'))
    return [
        {'name': label, 'mapping': {source: 'n' + target for source, target in zip(NAMES, order)}}
        for label, order in cases
    ]


class ReworkCase(WorkshopCase):
    rework_policy = 'clip'

    def start(self):
        self.server = serve_workshop(self.database, port=0, rework_policy=self.rework_policy)
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.02})
        self.thread.start()

    def seed_fixture(self, flipped=False, board=None):
        board = board or ('返工样板·夹向未定' if flipped else '返工样板·两列互换')
        old_cells, new_cells = fixture_cells()
        old = self.publish(board, old_cells)['id']
        new = self.publish(board, new_cells)['id']
        review = self.register(old, new, fixture_candidates(flipped))
        fit = review['fit']['id']

        def seam_map(edition):
            data = self.request('GET', '/editions', {'edition': edition})
            mapped = {}
            for seam in data['seams']:
                mapped[COLUMN_SLOT[seam['endpoints'][0][1]]] = seam['id']
            return mapped

        return {
            'board': board, 'fit': fit, 'source': old, 'target': new,
            'old_seams': seam_map(old), 'new_seams': seam_map(new),
            'compatible': [item['name'] for item in review['compatible']],
        }

    def assign(self, fit, seam, clip=None, *, status=201, policy=None):
        fields = {'fit': fit, 'seam': seam}
        if clip is not None:
            fields['clip'] = clip
        if policy is not None:
            fields['policy'] = policy
        data = self.request('POST', '/rework/assign', fields, status=status)
        return data

    def start_order(self, order, actual=None, *, status=200, policy=None):
        fields = {'order': order}
        if actual is not None:
            fields['actual'] = actual
        if policy is not None:
            fields['policy'] = policy
        return self.request('POST', '/rework/start', fields, status=status)

    def finish_order(self, order, actual, *, status=200, policy=None):
        fields = {'order': order, 'actual': actual}
        if policy is not None:
            fields['policy'] = policy
        return self.request('POST', '/rework/finish', fields, status=status)

    def get_fit(self, fit, *, policy=None, browser=False):
        query = {'fit': fit}
        if policy is not None:
            query['policy'] = policy
        return self.request('GET', '/rework', query, browser=browser)

    def get_order(self, order, *, browser=False):
        return self.request('GET', '/rework', {'order': order}, browser=browser)


class ClipPolicyScenarioTests(ReworkCase):
    rework_policy = 'clip'

    def test_drill_two_clip_orders_then_fixed_left_conflict_and_observation_guard(self):
        sample = self.seed_fixture()
        fit = sample['fit']
        old_left, old_right = sample['old_seams']['left'], sample['old_seams']['right']
        new_left, new_right, new_fixed = (
            sample['new_seams']['left'], sample['new_seams']['right'], sample['new_seams']['fixed'])
        self.assertEqual(['straight', 'swap'], sample['compatible'])

        first = self.assign(fit, old_left, '夹-甲')
        w1 = first['order']['id']
        self.assertEqual('W1', w1)
        self.assertEqual(fit, first['fit'])
        self.assertEqual('clip', first['policy'])
        self.assertEqual('clip', first['order']['kind'])
        self.assertEqual(old_left, first['order']['seam'])
        self.assertEqual('夹-甲', first['order']['clip'])
        self.assertEqual('reserved', first['order']['status'])
        self.assertEqual(sorted([new_left, new_right]), first['order']['possible'])

        second = self.assign(fit, old_right, '夹-乙')
        w2 = second['order']['id']
        self.assertEqual('W2', w2)
        self.assertEqual('reserved', second['order']['status'])
        self.assertEqual(sorted([new_left, new_right]), second['order']['possible'])
        self.assertEqual(2, len(self.get_fit(fit)['orders']))

        # 另派新版左缝：在 straight 解释下与甲的旧左缝落位共缝 → 409，不建单。
        conflict = self.assign(fit, new_left, status=409)
        self.assertIn('冲突', conflict['error'])
        self.assertEqual(fit, conflict['fit'])
        self.assertEqual([w1, w2], [item['id'] for item in conflict['orders']])
        self.assertEqual(2, len(self.get_fit(fit)['orders']))
        # 拒绝原因回显冲突解释、共缝与单号；现况仍为两张在办单。
        self.assertIn('straight', conflict['error'])
        self.assertIn(new_left, conflict['error'])
        self.assertIn(w1, conflict['error'])

        # 固定列标记 mark-u → nu 对所有候选都相容，无关收敛，照常追加 201。
        observed = self.observe(fit, 'mark-u', 'nu')
        self.assertEqual('O1', observed['observation']['id'])
        self.assertEqual(['straight', 'swap'], [c['name'] for c in observed['compatible']])
        self.assertEqual(['O1'], [item['id'] for item in self.get_fit(fit)['observations']])

        # 甲凭夹开工且未报位。
        started = self.start_order(w1)
        self.assertEqual('started', started['order']['status'])
        self.assertIsNone(started['order']['start_actual'])

        # 补记 mark-a → na 只留 straight，排掉甲在 swap 下的右缝可能 → 409 且补标回滚。
        guard = self.observe(fit, 'mark-a', 'na', status=409)
        self.assertIn(w1, guard['error'])
        self.assertIn(new_right, guard['error'])
        self.assertEqual([w1, w2], [item['id'] for item in guard['orders']])
        fit_view = self.get_fit(fit)
        self.assertEqual(['O1'], [item['id'] for item in fit_view['observations']])
        w1_view = self.get_order(w1)['order']
        self.assertEqual('started', w1_view['status'])
        self.assertIsNone(w1_view['start_actual'])

        # 浏览器访问冲突补标同样得到 409 现况页，保留占位。
        html = self.request('POST', '/observation',
                            {'fit': fit, 'marker': 'mark-a', 'destination': 'na'},
                            browser=True, status=409)
        self.assertIn('办理冲突', html)
        self.assertIn(w1, html)
        self.assertIn(new_right, html)

        # 凭夹流程：甲完工报右缝（swap 落点），乙再报右缝冲突，乙报左缝完工。
        done1 = self.finish_order(w1, new_right)
        self.assertEqual('finished', done1['order']['status'])
        self.assertEqual(new_right, done1['order']['actual'])
        self.assertEqual(['swap'], done1['order']['basis']['interpretations'])
        self.assertEqual('夹-甲', done1['order']['basis']['dispatch']['clip'])

        clash = self.finish_order(w2, new_right, status=409)
        self.assertIn(new_right, clash['error'])
        self.assertEqual(clash['error'], clash['reason'])
        self.assertEqual(w2, clash['order']['id'])
        self.assertEqual('reserved', self.get_order(w2)['order']['status'])
        self.assertEqual('finished', self.get_order(w1)['order']['status'])

        done2 = self.finish_order(w2, new_left)
        self.assertEqual('finished', done2['order']['status'])
        self.assertEqual(new_left, done2['order']['actual'])
        self.assertEqual(['swap'], done2['order']['basis']['interpretations'])

        # 原改框审阅也反映已受理实位：相容解释收窄为 swap。
        review = self.request('GET', '/remount', {'fit': fit})
        self.assertEqual(['swap'], [item['name'] for item in review['compatible']])
        self.assertEqual(['swap'], review['rework']['live_compatible'])

        # 重开后按两张单的原号查回原夹、实做缝与实位依据。
        self.reopen()
        again1 = self.get_order(w1)['order']
        again2 = self.get_order(w2)['order']
        self.assertEqual('clip', again1['kind'])
        self.assertEqual('夹-甲', again1['clip'])
        self.assertEqual(old_left, again1['seam'])
        self.assertEqual(new_right, again1['actual'])
        self.assertEqual(['swap'], again1['basis']['interpretations'])
        self.assertEqual('夹-乙', again2['clip'])
        self.assertEqual(old_right, again2['seam'])
        self.assertEqual(new_left, again2['actual'])
        self.assertEqual(['swap'], again2['basis']['interpretations'])
        reopened_fit = self.get_fit(fit)
        self.assertEqual(['W1', 'W2'], [item['id'] for item in reopened_fit['orders']])

    def test_html_forms_drive_assign_start_finish_and_render_status(self):
        sample = self.seed_fixture()
        fit = sample['fit']
        old_fixed = sample['old_seams']['fixed']
        new_fixed = sample['new_seams']['fixed']
        page_html = self.request('GET', '/rework', {'fit': fit}, browser=True)
        self.assertIn('id="rework-assign"', page_html)
        self.assertIn('optgroup label="旧版缝', page_html)
        self.assertIn('optgroup label="新版缝', page_html)
        self.assertIn('凭夹开工后报实位', page_html)
        self.assertIn(old_fixed, page_html)
        self.assertIn(new_fixed, page_html)

        form = capture(page_html, 'rework-assign')
        assigned_html = self.follow(form, {'seam': old_fixed, 'clip': '夹-丙'},
                                    browser=True, status=201)
        self.assertIn('派单成功：W1', assigned_html)
        self.assertIn('夹-丙', assigned_html)
        self.assertIn('id="rework-start-W1"', assigned_html)
        self.assertIn('id="rework-finish-W1"', assigned_html)

        start_form = capture(assigned_html, 'rework-start-W1')
        started_html = self.follow(start_form, browser=True, status=200)
        self.assertIn('W1 已开工', started_html)

        finish_form = capture(started_html, 'rework-finish-W1')
        finished_html = self.follow(finish_form, {'actual': new_fixed},
                                    browser=True, status=200)
        self.assertIn('W1 已完工', finished_html)
        self.assertIn(new_fixed, finished_html)
        self.assertIn('实位依据', finished_html)

        detail = self.get_order('W1', browser=True)
        self.assertIn('返工单 W1', detail)
        self.assertIn(new_fixed, detail)

    def test_html_unified_form_dispatches_new_seam_with_blank_clip(self):
        sample = self.seed_fixture()
        page_html = self.request('GET', '/rework', {'fit': sample['fit']}, browser=True)
        form = capture(page_html, 'rework-assign')
        html = self.follow(form, {'seam': sample['new_seams']['left']},
                           browser=True, status=201)
        self.assertIn('派单成功：W1', html)
        self.assertIn('定点', html)
        order = self.get_order('W1')['order']
        self.assertEqual('fixed', order['kind'])
        self.assertIsNone(order['clip'])
        self.assertEqual(sample['new_seams']['left'], order['seam'])


class LocatedPolicyScenarioTests(ReworkCase):
    rework_policy = 'located'

    def test_located_workbench_verifies_right_seam_at_start_and_keeps_placeholders(self):
        sample = self.seed_fixture()
        fit = sample['fit']
        old_left, old_right = sample['old_seams']['left'], sample['old_seams']['right']
        new_left, new_right = sample['new_seams']['left'], sample['new_seams']['right']

        view = self.get_fit(fit)
        self.assertEqual('located', view['policy'])

        w1 = self.assign(fit, old_left, '夹-甲')['order']['id']
        w2 = self.assign(fit, old_right, '夹-乙')['order']['id']
        self.assertEqual('located', self.get_fit(fit)['policy'])

        # 甲以现场读得的新版右缝核位开工。
        started = self.start_order(w1, new_right)
        order1 = started['order']
        self.assertEqual('started', order1['status'])
        self.assertEqual(new_right, order1['start_actual'])
        self.assertEqual([new_right], order1['possible'])
        # 甲的实位把整轮解释收窄到 swap，乙的当前可能落缝只剩左缝。
        self.assertEqual([new_left], self.get_order(w2)['order']['possible'])
        self.assertFalse(order1['start_requirements']['actual_required_at_start'])

        # 甲核回实做右缝并完工；已受理实位本轮持续有效。
        done1 = self.finish_order(w1, new_right)
        self.assertEqual('finished', done1['order']['status'])
        self.assertEqual(new_right, done1['order']['actual'])
        self.assertEqual(['swap'], done1['order']['basis']['interpretations'])

        # 乙先开工（未另报位），随后报做右缝 → 409，原单仍在办。
        self.start_order(w2)
        clash = self.finish_order(w2, new_right, status=409)
        self.assertIn('共同成立', clash['error'])
        self.assertEqual(clash['error'], clash['reason'])
        self.assertEqual(w2, clash['order']['id'])
        self.assertEqual([w1, w2], [item['id'] for item in clash['orders']])
        self.assertEqual('started', self.get_order(w2)['order']['status'])
        self.assertIsNone(self.get_order(w2)['order']['finish_actual'])

        # 乙实做左缝可完工。
        done2 = self.finish_order(w2, new_left)
        self.assertEqual('finished', done2['order']['status'])
        self.assertEqual(new_left, done2['order']['actual'])
        self.assertEqual(['swap'], done2['order']['basis']['interpretations'])

        # 重开后按原单号查回原夹、实做缝和实位依据。
        self.reopen()
        again1 = self.get_order(w1)['order']
        again2 = self.get_order(w2)['order']
        self.assertEqual('夹-甲', again1['clip'])
        self.assertEqual(new_right, again1['actual'])
        self.assertEqual(new_right, again1['start_actual'])
        self.assertEqual(['swap'], again1['basis']['interpretations'])
        self.assertEqual('夹-乙', again2['clip'])
        self.assertEqual(new_left, again2['actual'])
        self.assertIn({'order': w1, 'phase': 'start', 'seam': new_right},
                      again1['basis']['accepted_actuals'])

        # 夹向未定样板：只辨明整道右缝时，普通换列与缝端倒向均留在审阅中。
        flipped = self.seed_fixture(flipped=True)
        f2 = flipped['fit']
        f2_old_left = flipped['old_seams']['left']
        f2_new_right = flipped['new_seams']['right']
        f2_w1 = self.assign(f2, f2_old_left, '夹-丁')['order']['id']
        self.start_order(f2_w1, f2_new_right)
        review = self.request('GET', '/remount', {'fit': f2})
        self.assertEqual(['swap', 'swap-reversed'], [item['name'] for item in review['compatible']])
        self.assertEqual(['swap', 'swap-reversed'], review['rework']['live_compatible'])
        finished = self.finish_order(f2_w1, f2_new_right)
        self.assertEqual(['swap', 'swap-reversed'],
                         finished['order']['basis']['interpretations'])
        # 再用格级补标 mark-a → nd 区分端向，只留 swap-reversed，补标照办。
        observation = self.observe(f2, 'mark-a', 'nd')
        self.assertEqual(['swap-reversed'], [c['name'] for c in observation['compatible']])
        review2 = self.request('GET', '/remount', {'fit': f2})
        self.assertEqual(['swap-reversed'], [item['name'] for item in review2['compatible']])


class FixedPointAndValidationTests(ReworkCase):
    rework_policy = 'clip'

    def test_fixed_dispatch_collisions_and_input_statuses(self):
        sample = self.seed_fixture()
        fit = sample['fit']
        new_left, new_right = sample['new_seams']['left'], sample['new_seams']['right']
        old_left = sample['old_seams']['left']

        fixed = self.assign(fit, new_left)
        w1 = fixed['order']['id']
        self.assertEqual('fixed', fixed['order']['kind'])
        self.assertIsNone(fixed['order']['clip'])
        self.assertEqual([new_left], fixed['order']['possible'])

        # 同一定点缝再派一单：任何解释下都共缝 → 409。
        self.assign(fit, new_left, status=409)
        # 旧左夹单在 straight 下落左缝，与定点 W1 冲突 → 409。
        self.assign(fit, old_left, '夹-冲突', status=409)
        # 旧右夹单在 swap 下落左缝，同样与定点冲突（存在解释共缝）→ 409。
        old_right = sample['old_seams']['right']
        self.assign(fit, old_right, '夹-冲突二', status=409)
        # 新版右缝定点不冲突（与 W1 左缝不同）→ 201。
        w2 = self.assign(fit, new_right)['order']['id']
        self.assertEqual('W2', w2)

        # 输入与未知记录的状态码。
        self.request('GET', '/rework', {'fit': 'F9999'}, status=404)
        self.request('GET', '/rework', {'order': 'W9999'}, status=404)
        self.request('POST', '/rework/assign', {'fit': fit, 'seam': old_left}, status=422)
        self.request('POST', '/rework/assign',
                     {'fit': fit, 'seam': 'E1:9,9~10,9', 'clip': 'x'}, status=422)
        self.request('POST', '/rework/assign', {'fit': 'F9999', 'seam': new_left}, status=404)
        self.request('POST', '/rework/start', {'order': 'W9999'}, status=404)
        self.request('POST', '/rework/finish', {'order': w1}, status=422)
        self.request('POST', '/rework/finish',
                     {'order': w1, 'actual': old_left}, status=422)
        self.request('POST', '/rework/finish',
                     {'order': w1, 'actual': 'E2:9,9~10,9'}, status=422)

        # 定点单按定点缝开工、完工顺利。
        self.start_order(w1)
        done = self.finish_order(w1, new_left)
        self.assertEqual('finished', done['order']['status'])
        self.assertEqual(new_left, done['order']['actual'])
        self.assertEqual(['straight', 'swap'], done['order']['basis']['interpretations'])

    def test_replay_finished_order_same_actual_is_idempotent(self):
        sample = self.seed_fixture()
        fit = sample['fit']
        new_left = sample['new_seams']['left']
        w1 = self.assign(fit, new_left)['order']['id']
        self.finish_order(w1, new_left)
        replay = self.finish_order(w1, new_left)
        self.assertEqual('finished', replay['order']['status'])
        self.assertEqual(new_left, replay['order']['actual'])
        changed = self.finish_order(w1, sample['new_seams']['right'], status=409)
        self.assertIn('已完工', changed['error'])

    def test_observation_conflict_without_rework_orders_keeps_legacy_behavior(self):
        sample = self.seed_fixture()
        fit = sample['fit']
        first = self.observe(fit, 'mark-a', 'na')
        self.assertEqual('O1', first['observation']['id'])
        # 与既有 v6 回归一致：互相矛盾的补标在没有返工单时仍受理为冲突证据。
        conflict = self.observe(fit, 'mark-c', 'nd')
        self.assertTrue(conflict['conflict'])
        self.assertEqual([], conflict['compatible'])
        self.assertEqual(['O1', 'O2'], [item['id'] for item in conflict['observations']])
        # 此时派返工单因无相容解释返回 409。
        self.assign(fit, sample['old_seams']['left'], '夹-甲', status=409)


class JsonShapeTests(ReworkCase):
    rework_policy = 'clip'

    def test_json_contract_keys_and_policy_echo(self):
        sample = self.seed_fixture()
        fit = sample['fit']
        data = self.get_fit(fit)
        for key in ('fit', 'policy', 'orders', 'compatible', 'live_compatible', 'observations'):
            self.assertIn(key, data)
        self.assertEqual(fit, data['fit'])
        order = self.assign(fit, sample['old_seams']['left'], 'J1', policy='located')['order']
        for key in ('id', 'seam', 'status', 'clip', 'possible', 'start_condition',
                    'start_requirements', 'can_start', 'can_finish'):
            self.assertIn(key, order)
        self.assertEqual('located', order['policy'])  # 派单时采用的规则固定在单上
        single = self.get_order(order['id'])
        self.assertEqual(order['id'], single['order']['id'])
        self.assertEqual(fit, single['fit'])
        self.assertIn('orders', single)
