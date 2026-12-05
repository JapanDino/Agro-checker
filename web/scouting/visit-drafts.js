'use strict';

globalThis.ScoutingVisitDrafts = (() => {
  let database;
  const syncTag = 'agropulse-field-visits';
  const syncMessage = 'scouting-visit-sync';

  function open() {
    database ??= new Promise((resolve, reject) => {
      const request = indexedDB.open('agropulse-field', 1);
      request.onupgradeneeded = () => {
        request.result.createObjectStore('drafts', {keyPath: 'taskId'});
        request.result.createObjectStore('workspace');
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
      request.onblocked = () => reject(Error('Закройте другие вкладки AgroPulse и попробуйте снова.'));
    }).catch(error => {
      database = undefined;
      throw error;
    });
    return database;
  }

  async function transaction(name, mode, operation) {
    const db = await open();
    return new Promise((resolve, reject) => {
      const tx = db.transaction(name, mode);
      let result;
      tx.oncomplete = () => resolve(result);
      tx.onabort = () => reject(tx.error || Error('Не удалось сохранить данные на устройстве'));
      operation(tx.objectStore(name), value => { result = value; });
    });
  }

  function read(name, operation) {
    return transaction(name, 'readonly', (store, done) => {
      const request = operation(store);
      request.onsuccess = () => done(request.result);
    });
  }

  // Check and update in one transaction so two tabs cannot enqueue competing
  // versions of the same observation. A queued snapshot is immutable.
  function change(taskId, update) {
    return transaction('drafts', 'readwrite', (store, done) => {
      const request = store.get(taskId);
      request.onsuccess = () => done(update(store, request.result));
    });
  }

  function photo(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve({filename: file.name, data_base64: reader.result.split(',')[1]});
      reader.onerror = () => reject(Error('Не удалось прочитать фото.'));
      reader.readAsDataURL(file);
    });
  }

  async function journal(path, options) {
    const response = await fetch(path, {...options, cache: 'no-store', signal: AbortSignal.timeout(30_000)});
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      throw Object.assign(Error(data?.error || 'Журнал пока недоступен.'), {status: response.status});
    }
    return data;
  }

  async function deliver(draft, state) {
    const matches = visit => visit.payload?.request_id === draft.request && visit.payload.task_id === draft.taskId;
    if (state.visits.some(matches)) return;
    const fields = draft.fields;
    const raw = {
      request_id: draft.request, task_id: draft.taskId, actor: fields.actor,
      observed_at: fields.time.length === 16 ? fields.time + ':00+03:00' : fields.time + '+03:00',
      notes: fields.notes, outcome: fields.outcome, follow_up: fields['follow-up'],
      photos: await Promise.all(draft.files.map(photo)), real_visit_confirmed: draft.confirmed,
    };
    if (draft.observedLocation) raw.observed_location = draft.observedLocation;
    if (draft.moistureCheck) raw.moisture_check = draft.moistureCheck;
    const visit = await journal('/api/scouting/visits', {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Field-Token': state.token},
      body: JSON.stringify(raw),
    });
    if (!matches(visit)) throw Error('Журнал не подтвердил сохранение осмотра.');
    if (!state.visits.some(matches)) state.visits.push(visit);
  }

  function needsCorrection(error) {
    return [400, 413, 422].includes(error.status);
  }

  return {
    syncTag, syncMessage, deliver, needsCorrection,
    getJournal: () => journal('/api/scouting/state'),
    list: () => read('drafts', store => store.getAll()),
    get: taskId => read('drafts', store => store.get(taskId)),
    workspace: () => read('workspace', store => store.get('current')),
    saveWorkspace: state => {
      const {items, periods, snapshot_at, default_period, tasks, farm_fields} = state;
      const visitStatuses = state.visitStatuses ?? state.visits.map(({payload,recorded_at_utc}) => {
        const {task_id, request_id, observed_at_utc, outcome} = payload;
        return {task_id, request_id, observed_at_utc, outcome, recorded_at_utc, measured:!!payload.moisture_check};
      });
      return transaction('workspace', 'readwrite', store => {
        const request = store.get('current');
        request.onsuccess = () => {
          // A page and the background worker can receive journal snapshots in
          // either order. An older snapshot must not hide a completed visit.
          const taskIds = new Set(tasks.map(task => task.id));
          const known = new Map((request.result?.visitStatuses ?? [])
            .filter(visit => taskIds.has(visit.task_id)).map(visit => [visit.request_id, visit]));
          for (const visit of visitStatuses) known.set(visit.request_id,visit);
          store.put({items, periods, snapshot_at, default_period, tasks, farm_fields,
            visitStatuses:[...known.values()], visits:[], plans:[]}, 'current');
        };
      });
    },
    save(draft, expectedRevision) {
      return change(draft.taskId, (store, current) => {
        if (current?.queued || current?.revision !== expectedRevision) return false;
        store.put(draft);
        return true;
      });
    },
    acknowledge(draft) {
      return change(draft.taskId, (store, current) => {
        if (current?.revision !== draft.revision || !current.queued) return false;
        store.delete(draft.taskId);
        return true;
      });
    },
    reject(draft, error) {
      return change(draft.taskId, (store, current) => {
        if (current?.revision !== draft.revision || !current.queued) return false;
        store.put({...current, queued:false, error});
        return true;
      });
    }
  };
})();
