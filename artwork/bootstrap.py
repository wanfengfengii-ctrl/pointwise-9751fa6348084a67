import json
from dataclasses import asdict
from pathlib import Path

from artwork.catalog import read_board, save_board_draft
from artwork.editions import publish_edition
from artwork.grid import GridInputError, is_label, parse_grid
from workshop_db import Conflict, write_transaction


SAMPLE_DIRECTORY = Path(__file__).resolve().parents[1] / 'samples'


def read_sample_layouts(directory=SAMPLE_DIRECTORY):
    layouts = []
    keys = set()
    boards = set()
    for path in sorted(Path(directory).glob('*.json')):
        try:
            spec = json.loads(path.read_text(encoding='utf-8'))
            key = spec['key']
            draft = parse_grid(spec['board'], spec['cells'])
        except (OSError, UnicodeError, KeyError, TypeError, ValueError) as error:
            raise GridInputError(f'样例 {path.name} 无法读取或格图无效。') from error
        if not is_label(key) or key in keys or draft.board in boards:
            raise GridInputError('样例键及板号须各自有效且唯一。')
        layouts.append((key, draft))
        keys.add(key)
        boards.add(draft.board)
    return tuple(layouts)


def initialize_samples(db, directory=SAMPLE_DIRECTORY):
    layouts = read_sample_layouts(directory)
    installed = []
    with write_transaction(db):
        for key, draft in layouts:
            if db.execute('SELECT 1 FROM boards WHERE sample_key = ?', (key,)).fetchone():
                continue
            if read_board(db, draft.board) is not None:
                raise Conflict(f'样例板号 {draft.board} 已被现场格图使用。')
            record = save_board_draft(
                db, draft.board, [asdict(cell) for cell in draft.cells], sample_key=key
            )
            installed.append(publish_edition(db, record.draft))
    return tuple(installed)
