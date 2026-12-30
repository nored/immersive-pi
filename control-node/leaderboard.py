"""Everyone who ever finished a game, kept for good in one small file per game."""
import json
import os
from pathlib import Path
import tempfile
import time

PLACES, NAME_LENGTH = 8, 8


def _read(path):
    out = []
    for e in json.loads(path.read_text()):
        entry = {'name': str(e['name'])[:NAME_LENGTH], 'score': int(e['score']), 'sector': int(e['sector']),
                 'crew': int(e['crew']), 'day': str(e['day'])}
        if e.get('cup'):
            entry['cup'] = str(e['cup'])
        laps = {str(k): float(v) for k, v in e.get('laps', {}).items()}
        if e.get('lap') is not None:                     # from the days of a single course
            laps['HEATHER FARM'] = float(e['lap'])
        if laps:
            entry['laps'] = laps
        out.append(entry)
    return out


class Leaderboard:
    """One list for each question asked. Nothing is ever deleted.

    by is 'score' for the points of every entry, ('cup', name) for the points
    of one cup, or ('lap', name) for the fastest laps on one course.
    """
    def __init__(self, path=None, today=lambda: time.strftime('%Y-%m-%d')):
        self.path, self.today = Path(path) if path else None, today
        self.entries, self.changed = [], False
        if not self.path:
            return
        self.backup = self.path.with_suffix('.backup')
        for source in (self.path, self.backup):
            try:
                self.entries = _read(source)
                return
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError) as exc:
                print(f'[game] {source.name} unreadable, kept as damaged: {exc}')
                try:
                    os.replace(source, source.with_name(f'{source.name}.damaged-{time.time_ns()}'))
                except OSError:
                    pass

    @staticmethod
    def value(entry, by='score'):
        """What counts in this list, or None when the entry does not belong to it."""
        if by == 'score':
            return entry['score']
        kind, name = by
        if kind == 'lap':
            return entry.get('laps', {}).get(name)
        return entry['score'] if entry.get('cup') == name else None

    def best(self, by='score', places=PLACES):
        way = 1 if by[0] == 'lap' else -1
        return sorted((e for e in self.entries if self.value(e, by) is not None), key=lambda e: way * self.value(e, by))[:places]

    def rank(self, value, by='score'):
        """Place of all time this result would get, or None without a result."""
        if not value:
            return None
        others = [v for v in (self.value(e, by) for e in self.entries) if v is not None]
        return sum(v <= value if by[0] == 'lap' else v >= value for v in others) + 1

    def rows(self, by='score', mine=()):
        """The best eight as (place, entry); somebody further down who just played gets the last line."""
        order = self.best(by, None)
        rows = [(i + 1, e) for i, e in enumerate(order[:PLACES])]
        below = [(i + 1, e) for i, e in enumerate(order) if i >= PLACES and any(e is m for m in mine)]
        return rows[:PLACES - 1] + below[:1] if below else rows

    def add(self, name, score, sector, crew, cup=None, laps=None):
        entry = {'name': name.strip()[:NAME_LENGTH] or 'CREW', 'score': score, 'sector': sector, 'crew': crew, 'day': self.today()}
        if cup:
            entry['cup'] = cup
        if laps:
            entry['laps'] = {name: round(lap, 3) for name, lap in laps.items()}
        self.entries.append(entry)
        self.changed = True
        return entry

    def save(self):
        self.changed = False
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.entries)
        for target in (self.backup, self.path):              # one complete copy exists at every moment
            with tempfile.NamedTemporaryFile('w', dir=self.path.parent, delete=False) as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            os.replace(f.name, target)
