from tests.http_fixture import WorkshopCase, cell, seam_id


class HandoffTests(WorkshopCase):
    def _ribbon(self, board):
        edition = self.publish(board, [cell('a', 0, 0), cell('b', 0, 1), cell('c', 0, 2)])['id']
        return edition, [seam_id(edition, (0, 0), (0, 1)), seam_id(edition, (0, 1), (0, 2))]

    def test_v2_ordinary_html_group_signs_and_closes_as_one_entry(self):
        edition, members = self._ribbon('普通板')
        form = self.preview_form(edition, list(reversed(members)))
        self.assertEqual(members, form.fields['seam'])
        signed = self.follow(form)
        self.assertEqual('signed', signed['status'])
        receipt = signed['receipt']
        self.assertEqual(edition, receipt['target_edition'])
        self.assertEqual({'kind': 'original', 'fit': None, 'candidates': [], 'observations': []}, receipt['evidence'])
        report = self.close('普通板')
        self.assertEqual([receipt], report['receipts'])
        self.assertEqual(report, self.collect(report['number']))
        self.scenario('v2', {'edition': edition, 'picked': list(reversed(members))}, members, receipt['target_group'],
                      [members], [row['original_group'] for row in report['receipts']],
                      ['bench/forms.py', 'bench/preview.py', 'handoff/commit.py', 'collection/closeout.py'],
                      'Both selected seams are already on the current frame and came from a single form.')

    def test_v2_independent_previews_with_same_members_have_distinct_identity(self):
        edition, members = self._ribbon('两次实核')
        first = self.preview_form(edition, members)
        second = self.preview_form(edition, members)
        self.assertNotEqual(first.fields['inspection'], second.fields['inspection'])
        first_receipt = self.follow(first)['receipt']
        second_receipt = self.follow(second)['receipt']
        self.assertNotEqual(first_receipt['id'], second_receipt['id'])
        self.assertEqual([first_receipt, second_receipt], self.close('两次实核')['receipts'])

    def test_v8_changed_retry_refuses_and_does_not_change_receipt_or_report(self):
        edition, members = self._ribbon('原件板')
        form = self.preview_form(edition, members)
        receipt = self.follow(form)['receipt']
        report = self.close('原件板')
        newer, _ = self._ribbon('原件板')
        self.follow(form, {'edition': newer}, status=409)
        self.follow(form, {'seam': members[:1]}, status=409)
        self.follow(form, {'seam': []}, status=409)
        collected = self.collect(receipt['id'])
        self.scenario('v8', {'inspection': form.fields['inspection'][0], 'changed_group': members[:1]},
                      [receipt], collected['receipts'], report, self.collect(report['number']),
                      ['handoff/claims.py', 'handoff/commit.py', 'handoff/receipts.py', 'collection/lookup.py'],
                      'After successful issue, the stored receipt and archived report are the fixed originals.')
