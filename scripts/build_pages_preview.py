from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'docs'
OUT.mkdir(exist_ok=True)
for path in (ROOT / 'static').iterdir():
    if path.is_dir():
        shutil.copytree(path, OUT / path.name, dirs_exist_ok=True)
    else:
        shutil.copy2(path, OUT / path.name)

def update(name, transform):
    path = OUT / name
    path.write_text(transform(path.read_text(encoding='utf-8')), encoding='utf-8')

update('index.html', lambda text: text.replace('href="/','href="./').replace('src="/','src="./').replace(':"/vendor/',':"./vendor/').replace('Локальная база','Демо · данные в браузере').replace('<script src="./app.js"></script>','<script src="./bridge.js"></script>\n  <script src="./app.js"></script>'))
update('app.js',lambda text: text.replace("import('/viewer.js')","import('./viewer.js')"))
update('viewer.js',lambda text: text.replace("'/vendor/","'./vendor/").replace('const task=pdfjs.getDocument({url,','const response=await fetch(url,{signal:session.controller.signal});\n  if(!response.ok)throw new Error("Не удалось загрузить PDF");\n  const task=pdfjs.getDocument({data:new Uint8Array(await response.arrayBuffer()),'))
for path in (ROOT / 'preview').iterdir():
    shutil.copy2(path, OUT / path.name)
shutil.copy2(ROOT / 'ESKD.csv', OUT / 'ESKD.csv')
# Browser snapshots need a fully checkpointed database after each operation.
(OUT / 'server.py').write_text((ROOT / 'server.py').read_text(encoding='utf-8').replace('PRAGMA journal_mode=WAL','PRAGMA journal_mode=DELETE'), encoding='utf-8')
(OUT / '.nojekyll').touch()
