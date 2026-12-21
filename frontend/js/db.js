/* IndexedDB persistence for sessions (browser-side, no server storage). */
const DB_NAME = "curation-studio";
const DB_VERSION = 2;
const TABLES = ["sessions"];

function openDB() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = (e) => {
      const db = e.target.result;
      for (const t of TABLES) {
        if (!db.objectStoreNames.contains(t)) db.createObjectStore(t, { keyPath: "id" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function idbPut(store, record) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, "readwrite");
    tx.objectStore(store).put(record);
    tx.oncomplete = () => resolve(true);
    tx.onerror = () => reject(tx.error);
  });
}

async function idbGet(store, id) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, "readonly");
    const req = tx.objectStore(store).get(id);
    req.onsuccess = () => resolve(req.result || null);
    req.onerror = () => reject(req.error);
  });
}

async function idbAll(store) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, "readonly");
    const req = tx.objectStore(store).getAll();
    req.onsuccess = () => resolve(req.result || []);
    req.onerror = () => reject(req.error);
  });
}

async function idbDelete(store, id) {
  const db = await openDB();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, "readwrite");
    tx.objectStore(store).delete(id);
    tx.oncomplete = () => resolve(true);
    tx.onerror = () => reject(tx.error);
  });
}

/* --- session helpers ---------------------------------------------------- */

const Sessions = {
  async list() {
    const all = await idbAll("sessions");
    return all.sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0));
  },
  get: (id) => idbGet("sessions", id),
  async save(session) {
    const record = { ...session, updated_at: Date.now() };
    await idbPut("sessions", record);
    return record;
  },
  remove: (id) => idbDelete("sessions", id),
  newRecord(name) {
    return {
      id: `s_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      name: name || "Untitled session",
      dataset_id: null,
      dataset_name: null,
      rules_text: "",
      run_id: null,
      workflow: null,
      stage: "idle",
      created_at: Date.now(),
      updated_at: Date.now(),
    };
  },
};
