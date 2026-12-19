/* Run the original Python catalogue API in a dedicated browser worker. */
importScripts('./runtime/pyodide.js');

let pyodide, dispatch;
const dataPath = '/catalog/data/catalog.sqlite3';
function openStorage() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('mkia-catalog-preview-v1', 1);
    request.onupgradeneeded = () => request.result.createObjectStore('catalog');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}
function readSnapshot(db) {
  return new Promise((resolve, reject) => {
    const request = db.transaction('catalog').objectStore('catalog').get('sqlite');
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}
function saveSnapshot(db) {
  const snapshot = pyodide.FS.readFile(dataPath);
  return new Promise((resolve, reject) => {
    const tx = db.transaction('catalog', 'readwrite');
    tx.objectStore('catalog').put(snapshot, 'sqlite');
    tx.oncomplete = resolve;
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error || new Error('Сохранение прервано'));
  });
}
async function loadAsset(name) {
  const response = await fetch(new URL(name, self.location.href));
  if (!response.ok) throw new Error('Не удалось загрузить ' + name);
  return new Uint8Array(await response.arrayBuffer());
}
async function initialize() {
  // Lock the database for the life of this worker so two tabs cannot overwrite it.
  if (navigator.locks) {
    await new Promise((resolve, reject) => {
      navigator.locks.request('mkia-catalog-preview', {ifAvailable:true}, async lock => {
        if (!lock) { reject(new Error('Каталог уже открыт в другой вкладке. Закройте её и обновите страницу.')); return; }
        resolve();
        await new Promise(() => {});
      }).catch(reject);
    });
  }
  const db = await openStorage();
  const saved = await readSnapshot(db);
  pyodide = await loadPyodide({indexURL: new URL('./runtime/',self.location.href).href});
  await pyodide.loadPackage('sqlite3');
  pyodide.FS.mkdirTree('/catalog/data');
  const files = await Promise.all(['server.py','ESKD.csv','browser_api.py'].map(loadAsset));
  ['server.py','ESKD.csv','browser_api.py'].forEach((name,index)=>pyodide.FS.writeFile('/catalog/'+name,files[index]));
  if (saved) pyodide.FS.writeFile(dataPath,new Uint8Array(saved));
  // MEMFS snapshots use a regular rollback journal, so the main DB file is complete after each transaction.
  pyodide.runPython("import sys; sys.path.insert(0, '/catalog'); import browser_api");
  dispatch = pyodide.globals.get('browser_api').request;
  if (!saved) await saveSnapshot(db);
  return db;
}
const ready = initialize();
let tail = Promise.resolve();
self.onmessage = ({data}) => {
  tail = tail.then(async () => {
    try {
      const db = await ready;
      const result = dispatch(data.path, data.method, data.headers, new Uint8Array(data.body));
      let response;
      try {
        const [status, headers, body] = result.toJs();
        response = {id:data.id,status,headers,body:body.buffer};
      } finally { result.destroy(); }
      if (data.method !== 'GET' && response.status < 400) {
        try { await saveSnapshot(db); }
        catch (error) {
          // Restore the last committed snapshot if browser storage is full or unavailable.
          const saved = await readSnapshot(db);
          if (saved) pyodide.FS.writeFile(dataPath,new Uint8Array(saved));
          throw new Error('Не удалось сохранить данные в браузере: '+error.message);
        }
      }
      self.postMessage(response,[response.body]);
    } catch (error) {
      self.postMessage({id:data.id,error:error.message});
    }
  });
};
