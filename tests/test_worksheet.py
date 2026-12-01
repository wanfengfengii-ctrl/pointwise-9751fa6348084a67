import json
from contextlib import closing

from artwork.bootstrap import SAMPLE_DIRECTORY, initialize_samples
from tests.http_fixture import WorkshopCase, capture, cell, seam_id
from workshop_db import connect


class WorksheetTests(WorkshopCase):
    def test_v1_occupied_orthogonal_neighbors_and_reverse_lookup(self):
        cells = [cell('a', 0, 0), cell('b', 0, 1), cell('space', 0, 2, None), cell('diagonal', 1, -1)]
        edition = self.publish('发布板', cells)
        expected = seam_id(edition['id'], (0, 0), (0, 1))
        sheet = self.request('GET', '/worksheet', {'edition': edition['id']}, browser=True)
        form = capture(sheet, 'preview')
        forward = self.request('GET', '/seam', {'edition': edition['id'], 'a': 'a', 'b': 'b'})
        reverse = self.request('GET', '/seam', {'edition': edition['id'], 'a': 'b', 'b': 'a'})
        self.assertEqual(forward, reverse)
        self.assertEqual([0, 0], reverse['endpoints'][0])
        self.assertEqual([0, 1], reverse['endpoints'][1])
        self.request('GET', '/seam', {'edition': edition['id'], 'a': 'b', 'b': 'space'}, status=404)
        self.request('GET', '/worksheet', {'edition': 'E9999'}, status=404)
        self.scenario('v1', cells, [expected], [seam['id'] for seam in edition['seams']],
                      [expected], form.options['seam'],
                      ['artwork/grid.py', 'artwork/seams.py', 'artwork/editions.py', 'bench/forms.py'],
                      'Only a and b both contain tiles and differ by one orthogonal grid step.')

    def test_v1_invalid_grid_keeps_prior_draft_and_edition(self):
        original = [cell('a', -2, 0), cell('b', -1, 0)]
        edition = self.publish('原板', original)
        for invalid in ([cell('a', 0, 0), cell('b', 0, 0)], [cell('a', True, 0)]):
            with self.subTest(invalid=invalid):
                self.request('POST', '/publish', {'board': '原板', 'cells': json.dumps(invalid)}, status=422)
                self.request('POST', '/boards/draft', {'board': '原板', 'cells': json.dumps(invalid)}, status=422)
        board = self.request('GET', '/boards', {'board': '原板'})
        self.assertEqual(original, board['draft']['cells'])
        self.assertEqual([edition['id']], board['editions'])
        self.assertEqual(edition, self.request('GET', '/editions', {'edition': edition['id']}))

    def test_v1_sample_reinitialization_adds_missing_and_keeps_field_edits(self):
        initial = self.folder / 'initial'
        initial.mkdir()
        (initial / 'ribbon.json').write_bytes((SAMPLE_DIRECTORY / 'ribbon.json').read_bytes())
        with closing(connect(self.database)) as db:
            installed = initialize_samples(db, initial)
        self.assertEqual(['彩带'], [item.board for item in installed])
        original = self.request('GET', '/editions', {'edition': installed[0].id})
        edit = [cell('left', 0, 0), cell('middle', 0, 4), cell('space', 0, 1, None)]
        self.request('POST', '/boards/draft', {'board': '彩带', 'cells': json.dumps(edit)}, status=201)
        self.reopen()
        with closing(connect(self.database)) as db:
            new_samples = initialize_samples(db)
            self.assertEqual({'青格', '四对'}, {item.board for item in new_samples})
            self.assertEqual((), initialize_samples(db))
        updated = self.publish('彩带')
        self.assertEqual([], updated['seams'])
        self.assertEqual(edit[1], next(item for item in updated['cells'] if item['name'] == 'middle'))
        self.assertEqual(original, self.request('GET', '/editions', {'edition': original['id']}))
        self.assertEqual({'彩带', '青格', '四对'}, set(self.request('GET', '/')['boards']))
        self.assertEqual(4, len(self.request('GET', '/editions', {'edition': new_samples[0].id})['seams']))

    def test_v3_foreign_seam_with_identical_endpoints_does_not_edit_draft(self):
        old_cells = [cell('a', 0, 0), cell('b', 0, 1)]
        source = self.publish('同板', old_cells)['id']
        original = seam_id(source, (0, 0), (0, 1))
        saved = self.preview_form(source, [original])
        target = self.publish('同板', old_cells + [cell('c', 0, 2)])['id']
        foreign = seam_id(target, (0, 0), (0, 1))
        editor_html = self.request('GET', '/worksheet', {
            'edition': source, 'inspection': saved.fields['inspection'],
        }, browser=True)
        editor = capture(editor_html, 'preview')
        self.follow(editor, {'seam': [foreign]}, status=422, browser=True)
        replay = self.request('GET', '/inspection', {'inspection': saved.fields['inspection']}, browser=True)
        retained = capture(replay, 'submit')
        self.assertEqual(saved.fields, retained.fields)
        signed = self.follow(saved)
        self.scenario('v3', {'source': source, 'foreign': foreign}, [original], retained.fields['seam'],
                      [original], signed['receipt']['original_group'],
                      ['bench/selection.py', 'bench/preview.py', 'bench/drafts.py', 'handoff/claims.py'],
                      'The coincident endpoints belong to two fixed editions with different seam IDs.')

    def test_preview_cannot_be_rewritten_by_stale_form_after_submission(self):
        edition = self.publish('编辑板', [cell('a', 0, 0), cell('b', 0, 1), cell('c', 0, 2)])['id']
        left = seam_id(edition, (0, 0), (0, 1))
        right = seam_id(edition, (0, 1), (0, 2))
        first = self.preview_form(edition, [left])
        editor = capture(self.request('GET', '/worksheet', {
            'edition': edition, 'inspection': first.fields['inspection'],
        }, browser=True), 'preview')
        self.assertEqual([left], editor.fields['seam'])
        changed = capture(self.follow(editor, {'seam': [right]}, browser=True), 'submit')
        self.follow(first, status=409)
        self.assertEqual([right], self.follow(changed)['receipt']['original_group'])
        self.follow(editor, {'seam': [left]}, status=409)
