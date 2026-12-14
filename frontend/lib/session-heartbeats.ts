export type PendingHeartbeat = {
  id: string;
  session_id: string;
};

const DATABASE_NAME = "crm-session-activity";
const STORE_NAME = "pending-heartbeats";
const DATABASE_VERSION = 1;

function writeTransaction(database: IDBDatabase): IDBTransaction {
  try {
    return database.transaction(STORE_NAME, "readwrite", {
      durability: "strict",
    });
  } catch {
    return database.transaction(STORE_NAME, "readwrite");
  }
}

function openDatabase(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (!("indexedDB" in globalThis)) {
      reject(new Error("Durable heartbeat storage is unavailable"));
      return;
    }
    const request = indexedDB.open(DATABASE_NAME, DATABASE_VERSION);
    request.onupgradeneeded = () => {
      const database = request.result;
      if (!database.objectStoreNames.contains(STORE_NAME)) {
        const store = database.createObjectStore(STORE_NAME, { keyPath: "id" });
        store.createIndex("session_id", "session_id", { unique: false });
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () =>
      reject(request.error || new Error("Could not open heartbeat storage"));
    request.onblocked = () =>
      reject(new Error("Heartbeat storage upgrade is blocked"));
  });
}

export async function listPendingHeartbeats(
  sessionId: string,
): Promise<PendingHeartbeat[]> {
  const database = await openDatabase();
  return new Promise((resolve, reject) => {
    const transaction = database.transaction(STORE_NAME, "readonly");
    const request = transaction
      .objectStore(STORE_NAME)
      .index("session_id")
      .getAll(sessionId);
    let rows: PendingHeartbeat[] = [];
    request.onsuccess = () => {
      rows = request.result as PendingHeartbeat[];
    };
    request.onerror = () =>
      reject(request.error || new Error("Could not read heartbeat queue"));
    transaction.oncomplete = () => {
      database.close();
      resolve(rows);
    };
    transaction.onerror = () => {
      database.close();
      reject(transaction.error || new Error("Could not read heartbeat queue"));
    };
    transaction.onabort = () => {
      database.close();
      reject(
        transaction.error || new Error("Heartbeat queue read was interrupted"),
      );
    };
  });
}

export async function enqueueHeartbeat(
  sessionId: string,
): Promise<PendingHeartbeat> {
  const database = await openDatabase();
  const heartbeat = { id: crypto.randomUUID(), session_id: sessionId };
  return new Promise((resolve, reject) => {
    const transaction = writeTransaction(database);
    transaction.objectStore(STORE_NAME).put(heartbeat);
    transaction.oncomplete = () => {
      database.close();
      resolve(heartbeat);
    };
    transaction.onerror = () => {
      database.close();
      reject(transaction.error || new Error("Could not persist heartbeat"));
    };
    transaction.onabort = () => {
      database.close();
      reject(
        transaction.error || new Error("Heartbeat persistence was interrupted"),
      );
    };
  });
}

export async function removeHeartbeat(heartbeatId: string): Promise<void> {
  const database = await openDatabase();
  return new Promise((resolve, reject) => {
    const transaction = writeTransaction(database);
    transaction.objectStore(STORE_NAME).delete(heartbeatId);
    transaction.oncomplete = () => {
      database.close();
      resolve();
    };
    transaction.onerror = () => {
      database.close();
      reject(transaction.error || new Error("Could not acknowledge heartbeat"));
    };
    transaction.onabort = () => {
      database.close();
      reject(
        transaction.error ||
          new Error("Heartbeat acknowledgment was interrupted"),
      );
    };
  });
}
