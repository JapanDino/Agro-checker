"""Replay the field-20 walkthrough using a separate, persistent local exercise journal."""
from datetime import date, datetime, timedelta, timezone

from . import field20_journal, field20_morning, field_risk
from .field_store import FieldStore, stamp


DAY = date(2027, 5, 17)
OPEN = datetime(2027, 5, 17, 9, 1, tzinfo=field_risk.MSK)
VISIT = OPEN.replace(hour=10, minute=25)
FID = field_risk.FIELD20_ID
JOURNAL = 'training-field20-2027-05-17'


def _context():
    # Simplified working map of the 86.2 ha parcel. Keep the exercise usable without the private import.
    ring = [[37.956927, 45.083906], [37.956705, 45.080322], [37.956618, 45.083892],
            [37.943957, 45.083648], [37.944010, 45.080216], [37.971620, 45.080436],
            [37.971595, 45.084088], [37.956927, 45.083906]]
    parcel = {'field': '20', 'area_ha': 86.2, 'crop': 'Озимая пшеница'}
    feature = {'type': 'Feature', 'properties': {'id': FID, 'field': '20', 'area_ha': 86.2},
               'geometry': {'type': 'Polygon', 'coordinates': [ring]}}
    return parcel, feature


def _sensor_series():
    rows = []
    start = OPEN.replace(day=7, hour=0, minute=0)
    for hour in range(10 * 24):
        sample = start + timedelta(hours=hour)
        wet = sample.day == 9 and sample.hour < 8
        rows.append([sample.astimezone(timezone.utc).isoformat(), int(wet), 19, 96 if wet else 68, 0])
    return {'fid': FID, 'node_name': 'Западный узел (учебный)', 'latitude': 45.082,
            'longitude': 37.95, 'rows': rows, 'source': 'training_scenario'}


def _training_store(farm_store):
    store = FieldStore(farm_store.directory / JOURNAL)
    with store.connect() as connection:
        connection.execute('BEGIN IMMEDIATE')
        seeded = connection.execute('SELECT 1 FROM events WHERE kind=? AND profile_id=? LIMIT 1',
                                    (field_risk.SERIES, field_risk.STREAM)).fetchone()
        if not seeded:
            records = {'fields': [{'id': FID, 'sowing_date': '2026-10-14', 'crop': 'озимая пшеница',
                                   'phases': [{'date': '2027-05-07', 'phase': 'выход в трубку'}]}],
                       'treatments': [{'id': FID, 'date': '2027-05-16', 'kind': field_risk.NO_FUNGICIDE,
                                       'product': ''}], 'foci': [], 'source': 'training_scenario'}
            # Seed the evidence together. Tasks and inspections always come from the user.
            imported_at = OPEN.replace(hour=8, minute=30).astimezone(timezone.utc)
            store.append(field_risk.RECORDS, field_risk.STREAM, records, imported_at, connection)
            store.append(field_risk.SERIES, field_risk.STREAM, _sensor_series(), imported_at, connection)
    return store


def _check_day(day):
    if day not in (DAY, DAY.isoformat()):
        raise ValueError('Учебное утро поля №20 доступно на 17 мая 2027 года')


def morning(farm_store, day=None):
    _check_day(DAY if day is None else day)
    store = _training_store(farm_store)
    card = field20_morning.morning(None, store, DAY, OPEN, training_context=_context())
    return {**card, 'card_version': field20_journal.card_version(card),
            'history': field20_journal.history(store), 'suggested_observed_at': VISIT.isoformat()}


def prepare(farm_store, raw):
    _check_day(raw.get('date') if isinstance(raw, dict) else None)
    return field20_journal.prepare(None, _training_store(farm_store), raw, OPEN.astimezone(timezone.utc),
                                   training_context=_context())


def save_visit(farm_store, raw):
    observed = stamp(raw.get('observed_at') if isinstance(raw, dict) else None)
    if observed.astimezone(field_risk.MSK).date() != DAY or observed < OPEN:
        raise ValueError('Укажите время учебного осмотра 17 мая 2027 года с 09:01 МСК')
    recorded_at = max(observed, VISIT).astimezone(timezone.utc)
    return field20_journal.save_visit(_training_store(farm_store), raw, recorded_at, training=True)
