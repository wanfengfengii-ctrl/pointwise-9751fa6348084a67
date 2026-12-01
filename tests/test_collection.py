from tests.http_fixture import WorkshopCase, cell, seam_id


class CollectionTests(WorkshopCase):
    def test_v7_reopen_reordered_retry_and_later_receipt_keep_original_report(self):
        self.collect('R1', status=404)
        self.collect('C1', status=404)
        self.close('未登记', status=404)
        board = '结清板'
        edition = self.publish(board, [cell('a', 0, 0), cell('b', 0, 1), cell('c', 0, 2)])['id']
        self.close(board, status=409)
        members = [seam_id(edition, (0, 0), (0, 1)), seam_id(edition, (0, 1), (0, 2))]
        form = self.preview_form(edition, members)
        receipt = self.follow(form)['receipt']
        old_report = self.close(board)
        self.assertEqual([receipt], old_report['receipts'])
        self.reopen()
        replay = self.follow(form, {'seam': members[::-1]})['receipt']
        self.assertEqual(receipt, replay)
        self.assertEqual([receipt], self.close(board)['receipts'])
        late_form = self.preview_form(edition, members[:1])
        late = self.follow(late_form)['receipt']
        self.assertNotEqual(receipt['id'], late['id'])
        new_report = self.close(board)
        self.assertEqual([receipt, late], new_report['receipts'])
        self.reopen()
        self.assertEqual([receipt], self.collect(receipt['id'])['receipts'])
        self.assertEqual([late], self.collect(late['id'])['receipts'])
        self.assertEqual(new_report, self.collect(new_report['number']))
        self.scenario('v7', {'first': receipt['id'], 'late': late['id'], 'old_report': old_report['number']},
                      receipt, replay, old_report, self.collect(old_report['number']),
                      ['handoff/claims.py', 'handoff/receipts.py', 'collection/archive.py', 'collection/lookup.py'],
                      'Reversal preserves the same two members. The old report was closed before the late receipt existed.')
