from tests.http_fixture import WorkshopCase, capture, cell, seam_id, square


class RemountTests(WorkshopCase):
    def _columns(self, board='原列与换列'):
        source = self.publish(board, square())['id']
        target = self.publish(board, square('n') + [cell('empty', 5, 5, None)])['id']
        return source, target

    def _swap_candidates(self):
        return [
            {'name': '02-swap', 'mapping': dict(zip('abcd', ('nb', 'na', 'nd', 'nc')))},
            {'name': '01-straight', 'mapping': dict(zip('abcd', ('na', 'nb', 'nc', 'nd')))},
        ]

    def _vertical(self, edition):
        return [seam_id(edition, (0, column), (1, column)) for column in (0, 1)]

    def _swapped_board(self, board='原列与换列'):
        source, target = self._columns(board)
        review = self.register(source, target, self._swap_candidates())
        return source, target, review['fit']['id']

    def test_v4_joint_group_survives_form_and_member_exchange(self):
        source, target = self._columns()
        members = self._vertical(source)
        sheet = capture(self.request('GET', '/worksheet', {'edition': source}, browser=True), 'preview')
        self.register(source, target, self._swap_candidates())
        preview = self.follow(sheet, {'seam': members[::-1]}, browser=True)
        form = capture(preview, 'submit')
        self.assertEqual([source], form.fields['edition'])
        self.assertEqual(members, form.fields['seam'])
        signed_page = self.follow(form, browser=True)
        self.assertIn('已签收', signed_page)
        result = self.follow(form)
        receipt = result['receipt']
        self.assertEqual(members, receipt['original_group'])
        self.assertEqual(target, receipt['target_edition'])
        self.assertEqual(form.fields['inspection'][0], receipt['inspection'])
        self.assertEqual(['01-straight', '02-swap'], receipt['evidence']['candidates'])
        self.assertEqual([], receipt['evidence']['observations'])
        self.scenario('v4', {'source_group': members, 'candidates': self._swap_candidates()}, self._vertical(target),
                      receipt['target_group'], [receipt], self.close('原列与换列')['receipts'],
                      ['bench/forms.py', 'remount/projection.py', 'handoff/eligibility.py', 'handoff/commit.py'],
                      'Both whole-board correspondences place the pair on the two vertical seams, in opposite order.')

    def test_v4_invalid_fit_inputs_do_not_register_a_partial_mapping(self):
        source, target = self._columns()
        other = self.publish('另板', square('n'))['id']
        good = self._swap_candidates()
        invalid = [
            [], [good[0], good[0]], [{'name': 'partial', 'mapping': {'a': 'na'}}],
            [{'name': 'non-bijective', 'mapping': dict.fromkeys('abcd', 'na')}],
            [{'name': 'empty', 'mapping': dict(zip('abcd', ('na', 'nb', 'nc', 'empty')))}],
        ]
        for candidates in invalid:
            with self.subTest(candidates=candidates):
                self.register(source, target, candidates, 422)
        self.register(source, other, good, 422)
        self.register(source, source, good, 422)
        self.register('E99999', target, good, 422)
        review = self.register(source, target, good)
        self.assertEqual('F1', review['fit']['id'])
        self.register(source, target, good, 422)
        self.assertEqual(review, self.request('GET', '/remount', {'fit': 'F1'}))

    def test_v5_pending_single_reuses_html_form_with_new_observation(self):
        source, target, fit = self._swapped_board()
        old = self._vertical(source)[:1]
        first_form = self.preview_form(source, old)
        pending = self.follow(first_form)
        page = self.follow(first_form, browser=True)
        retry = capture(page, 'submit')
        self.assertIn('待核', page)
        self.assertNotIn('已签收', page)
        self.assertEqual(first_form.fields, retry.fields)
        self.assertEqual('pending', pending['status'])
        self.assertIsNone(pending['receipt'])
        observation = self.observe(fit, 'mark-a', 'na')['observation']
        signed = self.follow(retry)['receipt']
        self.assertEqual(old, signed['original_group'])
        self.assertEqual(['01-straight'], signed['evidence']['candidates'])
        self.assertEqual([observation], signed['evidence']['observations'])
        left, right = self._vertical(target)
        self.scenario('v5', {'form': first_form.fields, 'observation': observation},
                      [[left], [right]], pending['target_groups'], [left], signed['target_group'],
                      ['bench/forms.py', 'remount/review.py', 'handoff/eligibility.py', 'handoff/commit.py'],
                      'The straight and exchanged columns put the left seam in two places until mark-a is found at na.')

    def test_v5_separate_inspections_are_independent_and_pending_is_excluded(self):
        source, target, _ = self._swapped_board()
        old_left, old_right = self._vertical(source)
        left = self.preview_form(source, [old_left])
        right = self.preview_form(source, [old_right])
        self.assertNotEqual(left.fields['inspection'], right.fields['inspection'])
        for form in (left, right):
            pending = self.follow(form)
            self.assertEqual('pending', pending['status'])
            self.assertIsNone(pending['receipt'])
            page = self.request('GET', '/inspection', {'inspection': form.fields['inspection']}, browser=True)
            self.assertEqual(form.fields, capture(page, 'submit').fields)
        self.close('原列与换列', status=409)
        self.collect('C1', status=404)
        self.collect('R1', status=404)
        grouped = self.preview_form(source, [old_left, old_right])
        signed = self.follow(grouped)['receipt']
        self.assertEqual(self._vertical(target), signed['target_group'])
        report = self.close('原列与换列')
        self.assertEqual([signed], report['receipts'])
        self.assertEqual(report, self.collect(report['number']))
        self.close('未知板', status=404)

    def test_v5_paired_outcomes_keep_correlation_with_equal_seam_marginals(self):
        def pair_grid(prefix):
            return [cell(prefix + str(pair) + str(end), 0, pair * 3 + end)
                    for pair in range(4) for end in (0, 1)]

        def candidate(name, destinations):
            return {'name': name, 'mapping': {
                f'{pair}{end}': f'n{destinations[pair]}{end}' for pair in range(4) for end in (0, 1)
            }}

        outcomes = []
        permutations = [((0, 1, 2, 3), (2, 3, 0, 1)), ((0, 3, 1, 2), (2, 1, 0, 3))]
        for index, (first, second) in enumerate(permutations):
            board = f'四对-{index}'
            source = self.publish(board, pair_grid(''))['id']
            target = self.publish(board, pair_grid('n'))['id']
            self.register(source, target, [candidate('first', first), candidate('second', second)])
            originals = [seam_id(source, (0, 0), (0, 1)), seam_id(source, (0, 3), (0, 4))]
            targets = [seam_id(target, (0, start), (0, start + 1)) for start in (0, 3, 6, 9)]
            form = self.preview_form(source, originals)
            result = self.follow(form)
            self.assertEqual('pending', result['status'])
            html = self.follow(form, browser=True)
            self.assertEqual(form.fields, capture(html, 'submit').fields)
            expected = [[targets[0], targets[1]], [targets[2], targets[3]]] if index == 0 else [
                [targets[0], targets[3]], [targets[1], targets[2]],
            ]
            self.assertEqual(expected, result['target_groups'])
            self.assertIn('id="target-groups"', html)
            display = html.split('<ul id="target-groups">', 1)[1].split('<form', 1)[0]
            code = lambda token: f'<li><code>{token}</code></li>'
            for group in expected:
                self.assertIn('<li><ul>' + ''.join(code(token) for token in group) + '</ul></li>', display)
            actual_pairs = [[targets.index(member) + 1 for member in group] for group in result['target_groups']]
            outcomes.append(actual_pairs)
        self.scenario('v5.paired_outcomes', permutations, [[[1, 2], [3, 4]], [[1, 4], [2, 3]]], outcomes,
                      [[[1, 2], [3, 4]], [[1, 4], [2, 3]]], outcomes,
                      ['remount/correspondence.py', 'remount/projection.py', 'handoff/eligibility.py', 'bench/forms.py'],
                      'The first two entries in each explicitly recorded permutation specify the paired destinations.')

    def test_v5_missing_landing_is_not_silently_dropped(self):
        source, target = self._columns('缺缝板')
        straight = self._swap_candidates()[1]
        diagonal = {'name': '02-diagonal', 'mapping': dict(zip('abcd', ('na', 'nb', 'nd', 'nc')))}
        fit = self.register(source, target, [straight, diagonal])['fit']['id']
        form = self.preview_form(source, self._vertical(source)[:1])
        pending = self.follow(form)
        self.assertEqual('pending', pending['status'])
        self.assertEqual([self._vertical(target)[:1]], pending['target_groups'])
        self.assertIsNone(pending['receipt'])
        self.observe(fit, 'mark-c', 'nc')
        self.assertEqual(self._vertical(target)[:1], self.follow(form)['receipt']['target_group'])
        source, target = self._columns('全缺缝板')
        self.register(source, target, [diagonal])
        refused = self.follow(self.preview_form(source, self._vertical(source)[:1]), status=409)
        self.assertEqual('refused', refused['status'])
        self.assertEqual([], refused['target_groups'])
        self.assertIsNone(refused['receipt'])

    def test_v6_accumulated_conflict_refuses_saved_page_and_freezes_receipt(self):
        source, _, fit = self._swapped_board()
        original = self._vertical(source)[:1]
        old = self.preview_form(source, original)
        pending_html = self.follow(old, browser=True)
        stale = capture(pending_html, 'submit')
        first = self.observe(fit, 'mark-a', 'na')
        first_item = first['observation']
        self.observe(fit, 'missing', 'na', status=422)
        self.observe(fit, 'mark-a', 'empty', status=422)
        still_first = self.request('GET', '/remount', {'fit': fit})
        self.assertEqual([first_item], still_first['observations'])
        signed_form = self.preview_form(source, original)
        frozen = self.follow(signed_form)['receipt']
        report = self.close('原列与换列')
        conflict = self.observe(fit, 'mark-c', 'nd')
        self.assertTrue(conflict['conflict'])
        self.assertEqual([], conflict['compatible'])
        self.assertEqual([first_item, conflict['observation']], conflict['observations'])
        refused = self.follow(stale, status=409)
        self.assertEqual(original, refused['draft']['seams'])
        refused_page = self.follow(stale, status=409, browser=True)
        self.assertEqual(stale.fields, capture(refused_page, 'submit').fields)
        fresh = self.preview_form(source, original)
        self.assertEqual('refused', self.follow(fresh, status=409)['status'])
        self.reopen()
        self.assertEqual(frozen, self.follow(signed_form)['receipt'])
        self.assertEqual([first_item], self.collect(frozen['id'])['receipts'][0]['evidence']['observations'])
        self.assertEqual(report, self.collect(report['number']))
        self.scenario('v6', {'observations': conflict['observations'], 'stale': stale.fields},
                      ['refused', None], [refused['status'], refused['receipt']],
                      [frozen], self.collect(report['number'])['receipts'],
                      ['remount/observations.py', 'remount/review.py', 'handoff/commit.py', 'collection/lookup.py'],
                      'The first mark requires straight columns and the second requires swapped columns. The earlier receipt used the first mark only.')
