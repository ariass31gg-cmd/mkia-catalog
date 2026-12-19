import argparse
import csv
import hashlib
import json
import mimetypes
import re
import sqlite3
import tempfile
import unicodedata
import webbrowser
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit
from cgi import FieldStorage

ROOT = Path(__file__).resolve().parent
COMPANY = 'МКИА'
MAX_UPLOAD = 200 * 1024 * 1024
CODE_IN_NAME = re.compile(r'МКИА\.(\d{6})\.(\d{3,})(?:-([A-ZА-ЯЁ0-9.]+))?', re.I)
SCHEMA = '''
CREATE TABLE IF NOT EXISTS categories (
 code TEXT PRIMARY KEY, parent TEXT, level INTEGER NOT NULL, name TEXT NOT NULL,
 alternatives TEXT, status TEXT, source_lines TEXT
);
CREATE INDEX IF NOT EXISTS category_parent ON categories(parent, code);
CREATE TABLE IF NOT EXISTS project_groups (
 id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES project_groups(id), name TEXT NOT NULL COLLATE NOCASE
);
CREATE UNIQUE INDEX IF NOT EXISTS project_group_name ON project_groups(ifnull(parent_id,0),name);
CREATE TABLE IF NOT EXISTS projects (
 id INTEGER PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE, description TEXT NOT NULL,
 created_at TEXT NOT NULL, group_id INTEGER REFERENCES project_groups(id)
);
CREATE TABLE IF NOT EXISTS folders (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 parent_id INTEGER REFERENCES folders(id), name TEXT NOT NULL COLLATE NOCASE
);
CREATE UNIQUE INDEX IF NOT EXISTS folder_name ON folders(project_id, ifnull(parent_id, 0), name);
CREATE TABLE IF NOT EXISTS items (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
 folder_id INTEGER REFERENCES folders(id), name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('detail','assembly','complex','kit')),
 category TEXT NOT NULL REFERENCES categories(code), serial INTEGER NOT NULL CHECK(serial > 0),
 execution TEXT NOT NULL DEFAULT '', material TEXT NOT NULL DEFAULT '', mark TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL, UNIQUE(category, serial)
);
CREATE TABLE IF NOT EXISTS versions (
 id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES items(id),
 doc_kind TEXT NOT NULL, extension TEXT NOT NULL, version INTEGER NOT NULL,
 original_name TEXT NOT NULL, filename TEXT NOT NULL, document_date TEXT NOT NULL,
 changes TEXT NOT NULL, author TEXT NOT NULL, uploaded_at TEXT NOT NULL,
 size INTEGER NOT NULL, content BLOB NOT NULL,
 UNIQUE(item_id, doc_kind, extension, version)
);
CREATE INDEX IF NOT EXISTS versions_item ON versions(item_id, doc_kind, extension, version);
CREATE TABLE IF NOT EXISTS version_sequences (
 item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
 doc_kind TEXT NOT NULL, extension TEXT NOT NULL, last_version INTEGER NOT NULL,
 PRIMARY KEY(item_id, doc_kind, extension)
);
CREATE TABLE IF NOT EXISTS retired_codes (
 category TEXT NOT NULL, serial INTEGER NOT NULL, name TEXT NOT NULL,
 designation TEXT NOT NULL, retired_at TEXT NOT NULL, PRIMARY KEY(category, serial)
);
CREATE TABLE IF NOT EXISTS document_groups (
 item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
 doc_kind TEXT NOT NULL, extension TEXT NOT NULL, custom_base TEXT NOT NULL DEFAULT '',
 current_mode TEXT NOT NULL DEFAULT 'auto' CHECK(current_mode IN ('auto','manual','none')),
 current_id INTEGER, PRIMARY KEY(item_id,doc_kind,extension)
);
CREATE TABLE IF NOT EXISTS attachments (
 id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id), folder_id INTEGER REFERENCES folders(id),
 filename TEXT NOT NULL, extension TEXT NOT NULL, original_name TEXT NOT NULL, author TEXT NOT NULL,
 description TEXT NOT NULL, uploaded_at TEXT NOT NULL, size INTEGER NOT NULL, content BLOB NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS attachment_root_name ON attachments(project_id,filename COLLATE NOCASE) WHERE folder_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS attachment_folder_name ON attachments(project_id,folder_id,filename COLLATE NOCASE) WHERE folder_id IS NOT NULL;
'''
DOCS = {'drawing': ('ЧД', 'Чертёж детали', 'pdf'), 'assembly': ('СБ', 'Сборочный чертёж', 'pdf'),
        'model': ('Модель', '3D-модель', 'stl'), 'spec': ('СП', 'Спецификация', 'pdf'),
        'schematic': ('Э3', 'Электрическая схема', 'pdf'), 'other': ('Документ', 'Другой документ', 'pdf')}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def connect():
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    db.execute('PRAGMA busy_timeout=30000')
    db.create_function('fold', 1, lambda s: str(s or '').casefold())
    return db


def initialize():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute('PRAGMA journal_mode=DELETE')
        db.executescript(SCHEMA)
        db.execute('DROP INDEX IF EXISTS attachment_name')
        if not any(row['name'] == 'mark' for row in db.execute('PRAGMA table_info(items)')):
            db.execute("ALTER TABLE items ADD COLUMN mark TEXT NOT NULL DEFAULT ''")
        if not any(row['name']=='group_id' for row in db.execute('PRAGMA table_info(projects)')):
            db.execute('ALTER TABLE projects ADD COLUMN group_id INTEGER REFERENCES project_groups(id)')
        db.execute('''INSERT INTO version_sequences(item_id,doc_kind,extension,last_version)
            SELECT item_id,doc_kind,extension,max(version) FROM versions GROUP BY item_id,doc_kind,extension
            ON CONFLICT(item_id,doc_kind,extension) DO UPDATE SET last_version=max(last_version,excluded.last_version)''')
        db.execute('''INSERT OR IGNORE INTO document_groups(item_id,doc_kind,extension)
            SELECT item_id,doc_kind,extension FROM version_sequences''')
        if not db.execute('SELECT 1 FROM categories LIMIT 1').fetchone():
            with (ROOT / 'ESKD.csv').open(encoding='utf-8-sig', newline='') as stream:
                rows = csv.reader(stream)
                next(rows)
                db.executemany('INSERT INTO categories VALUES (?,?,?,?,?,?,?)', rows)


def values(row):
    return dict(row) if row is not None else None


def designation(item):
    number = f'{COMPANY}.{item["category"]}.{item["serial"]:03d}'
    return number + (f'-{item["execution"]}' if item['execution'] else '')


def item_obj(row):
    result = dict(row)
    result['designation'] = designation(row)
    return result


class Problem(Exception):
    def __init__(self, message, status=400, **extra):
        self.payload = {'error': message, **extra}
        self.status = status


def field(data, key, required=False, limit=500):
    val = str(data.get(key, '') or '').strip()
    if required and not val:
        raise Problem(f'Заполните поле «{key}».')
    if len(val) > limit:
        raise Problem(f'Слишком длинное значение поля «{key}».')
    return val


def positive(value, name='номер'):
    if not re.fullmatch(r'\d{1,9}', str(value or '')) or int(value) < 1:
        raise Problem(f'Некорректный {name}.')
    return int(value)


def project_folder(db, data):
    project = positive(data.get('project_id'), 'проект')
    if not db.execute('SELECT 1 FROM projects WHERE id=?', (project,)).fetchone():
        raise Problem('Проект не найден.', 404)
    folder = positive(data['folder_id'], 'папка') if data.get('folder_id') else None
    if folder and not db.execute('SELECT 1 FROM folders WHERE id=? AND project_id=?', (folder, project)).fetchone():
        raise Problem('Папка не принадлежит проекту.')
    return project, folder


def get_item(db, item_id):
    row = db.execute('''SELECT i.*, c.name AS category_name, c.status AS category_status,
        p.name AS project_name FROM items i JOIN categories c ON i.category=c.code
        JOIN projects p ON p.id=i.project_id WHERE i.id=?''', (item_id,)).fetchone()
    if not row:
        raise Problem('Изделие не найдено.', 404)
    return item_obj(row)


def category_path(db, code):
    return [values(db.execute('SELECT * FROM categories WHERE code=?', (code[:n],)).fetchone())
            for n in range(2, len(code) + 1)]


def version_meta(db, item_id):
    rows = db.execute('''SELECT v.id,v.item_id,v.doc_kind,v.extension,v.version,v.original_name,v.filename,
       v.document_date,v.changes,v.author,v.uploaded_at,v.size,coalesce(g.custom_base,'') AS custom_base,
       coalesce(g.current_mode,'auto') AS current_mode,g.current_id
       FROM versions v LEFT JOIN document_groups g ON (v.item_id,v.doc_kind,v.extension)=(g.item_id,g.doc_kind,g.extension)
       WHERE v.item_id=? ORDER BY v.doc_kind,v.extension,v.version DESC''', (item_id,)).fetchall()
    result = []
    seen = set()
    for row in rows:
        record = dict(row)
        group = (row['doc_kind'], row['extension'])
        record['latest'] = group not in seen
        record['current'] = (record['latest'] if row['current_mode']=='auto' else row['current_mode']=='manual' and row['current_id']==row['id'])
        seen.add(group)
        result.append(record)
    return result


def next_serial(db, category):
    return db.execute('''SELECT coalesce(max(serial),0)+1 FROM (
        SELECT serial FROM items WHERE category=? UNION ALL SELECT serial FROM retired_codes WHERE category=?)''',
        (category,category)).fetchone()[0]


def code_conflict(db, category, serial, exclude=None):
    sql = 'SELECT * FROM items WHERE category=? AND serial=?'
    args = [category, serial]
    if exclude:
        sql += ' AND id<>?'
        args.append(exclude)
    result = db.execute(sql, args).fetchone()
    if result:
        return item_obj(result)
    retired = db.execute('SELECT * FROM retired_codes WHERE category=? AND serial=?',(category,serial)).fetchone()
    return {**dict(retired),'retired':True,'id':None} if retired else None


def retire_code(db, item):
    db.execute('INSERT OR IGNORE INTO retired_codes VALUES(?,?,?,?,?)',
               (item['category'],item['serial'],item['name'],designation(item),now()))


def allocate_version(db,item_id,doc_kind,extension):
    return db.execute('''INSERT INTO version_sequences(item_id,doc_kind,extension,last_version) VALUES(?,?,?,1)
        ON CONFLICT(item_id,doc_kind,extension) DO UPDATE SET last_version=last_version+1 RETURNING last_version''',
        (item_id,doc_kind,extension)).fetchone()[0]


def standard_base(item,doc_kind):
    prefix = item['mark'] + ' ' if item['mark'] else ''
    return f'{prefix}{designation(item)}_{DOCS[doc_kind][0]}'


def ensure_group(db,item_id,doc_kind,extension):
    db.execute('INSERT OR IGNORE INTO document_groups(item_id,doc_kind,extension) VALUES(?,?,?)',(item_id,doc_kind,extension))
    return db.execute('SELECT * FROM document_groups WHERE item_id=? AND doc_kind=? AND extension=?',(item_id,doc_kind,extension)).fetchone()


def file_name(db,item,doc_kind,extension,version):
    group=ensure_group(db,item['id'],doc_kind,extension)
    return f'{group["custom_base"] or standard_base(item,doc_kind)}_v{version:02d}.{extension}'


def clean_base(name,extension,optional=False,strip_version=True):
    name=str(name or '').strip()
    if name.lower().endswith('.'+extension):
        name=name[:-(len(extension)+1)]
    if strip_version:name=re.sub(r'_v\d+$','',name,flags=re.I).strip()
    if not name and optional:return ''
    if not name or len(name)>200 or re.search(r'[<>:"/\\|?*\x00-\x1f]',name) or name.endswith(('.', ' ')):
        raise Problem('Введите допустимое имя файла длиной до 200 символов.')
    return name


def rename_document(db,item,doc_kind,extension,custom):
    ensure_group(db,item['id'],doc_kind,extension)
    base=custom or standard_base(item,doc_kind)
    for row in db.execute('SELECT doc_kind,custom_base FROM document_groups WHERE item_id=? AND extension=? AND doc_kind<>?',(item['id'],extension,doc_kind)):
        other=row['custom_base'] or standard_base(item,row['doc_kind'])
        if base.casefold()==other.casefold():
            raise Problem('В этом изделии уже есть документ с таким именем.',409)
    db.execute('UPDATE document_groups SET custom_base=? WHERE item_id=? AND doc_kind=? AND extension=?',(custom,item['id'],doc_kind,extension))
    for row in db.execute('SELECT id,version FROM versions WHERE item_id=? AND doc_kind=? AND extension=?',(item['id'],doc_kind,extension)).fetchall():
        db.execute('UPDATE versions SET filename=? WHERE id=?',(f'{base}_v{row["version"]:02d}.{extension}',row['id']))


def remove_current(db,version):
    db.execute('''UPDATE document_groups SET current_mode='none',current_id=NULL
        WHERE item_id=? AND doc_kind=? AND extension=? AND current_mode='manual' AND current_id=?''',
        (version['item_id'],version['doc_kind'],version['extension'],version['id']))


def project_group(db,value):
    group=positive(value,'папка проектов') if value else None
    if group and not db.execute('SELECT 1 FROM project_groups WHERE id=?',(group,)).fetchone():
        raise Problem('Папка проектов не найдена.',404)
    return group


def get_attachment(db,id_):
    row=db.execute('SELECT id,project_id,folder_id,filename,extension,original_name,author,description,uploaded_at,size FROM attachments WHERE id=?',(id_,)).fetchone()
    if not row:raise Problem('Файл не найден.',404)
    return dict(row)


FOLDER_TREE = '''WITH RECURSIVE tree(id) AS (
    SELECT ? UNION SELECT f.id FROM folders f JOIN tree t ON f.parent_id=t.id
)'''
PROJECT_GROUP_TREE = '''WITH RECURSIVE tree(id) AS (
    SELECT ? UNION SELECT g.id FROM project_groups g JOIN tree t ON g.parent_id=t.id
)'''


def get_folder(db,folder_id):
    row=db.execute('SELECT * FROM folders WHERE id=?',(folder_id,)).fetchone()
    if not row:
        raise Problem('Папка не найдена.',404)
    return dict(row)


def get_version(db,version_id):
    row=db.execute('SELECT id,item_id,doc_kind,extension,version,filename FROM versions WHERE id=?',(version_id,)).fetchone()
    if not row:
        raise Problem('Файл не найден.',404)
    return dict(row)


def deletion_impact(db,kind,id_):
    if kind=='project-groups':
        group=db.execute('SELECT name FROM project_groups WHERE id=?',(id_,)).fetchone()
        if not group:raise Problem('Папка проектов не найдена.',404)
        counts=db.execute(PROJECT_GROUP_TREE+''', contained_projects(id) AS (
            SELECT id FROM projects WHERE group_id IN (SELECT id FROM tree)
        ) SELECT (SELECT count(*) FROM tree), (SELECT count(*) FROM contained_projects),
          (SELECT count(*) FROM folders WHERE project_id IN (SELECT id FROM contained_projects)),
          (SELECT count(*) FROM items WHERE project_id IN (SELECT id FROM contained_projects)),
          (SELECT count(*) FROM versions v JOIN items i ON i.id=v.item_id WHERE i.project_id IN (SELECT id FROM contained_projects))+
          (SELECT count(*) FROM attachments WHERE project_id IN (SELECT id FROM contained_projects))''',(id_,)).fetchone()
        return {'name':group['name'],'projects':counts[1],'project_groups':counts[0],
                'project_folders':counts[2],'folders':counts[0]+counts[2],'items':counts[3],'files':counts[4]}
    if kind=='attachments':
        return {'name':get_attachment(db,id_)['filename'],'folders':0,'items':0,'files':1}
    if kind=='projects':
        project=db.execute('SELECT name FROM projects WHERE id=?',(id_,)).fetchone()
        if not project:raise Problem('Проект не найден.',404)
        counts=db.execute('''SELECT (SELECT count(*) FROM folders WHERE project_id=?),
          (SELECT count(*) FROM items WHERE project_id=?),
          (SELECT count(*) FROM versions v JOIN items i ON i.id=v.item_id WHERE i.project_id=?)+
          (SELECT count(*) FROM attachments WHERE project_id=?)''',(id_,id_,id_,id_)).fetchone()
        return {'name':project['name'],'folders':counts[0],'items':counts[1],'files':counts[2]}
    if kind=='files':
        file=get_version(db,id_)
        return {'name':file['filename'],'folders':0,'items':0,'files':1}
    if kind=='items':
        item=get_item(db,id_)
        return {'name':item['name'],'folders':0,'items':1,'files':db.execute('SELECT count(*) FROM versions WHERE item_id=?',(id_,)).fetchone()[0]}
    folder=get_folder(db,id_)
    counts=db.execute(FOLDER_TREE+''' SELECT (SELECT count(*) FROM tree),
      (SELECT count(*) FROM items WHERE folder_id IN (SELECT id FROM tree)),
      (SELECT count(*) FROM versions WHERE item_id IN (SELECT id FROM items WHERE folder_id IN (SELECT id FROM tree)))+
      (SELECT count(*) FROM attachments WHERE folder_id IN (SELECT id FROM tree))''',(id_,)).fetchone()
    return {'name':folder['name'],'folders':counts[0],'items':counts[1],'files':counts[2]}


def delete_project_contents(db,project_id):
    for item in db.execute('SELECT * FROM items WHERE project_id=?',(project_id,)).fetchall():
        retire_code(db,item)
    db.execute('DELETE FROM versions WHERE item_id IN (SELECT id FROM items WHERE project_id=?)',(project_id,))
    db.execute('DELETE FROM attachments WHERE project_id=?',(project_id,))
    db.execute('DELETE FROM items WHERE project_id=?',(project_id,))
    db.execute('DELETE FROM folders WHERE project_id=?',(project_id,))
    db.execute('DELETE FROM projects WHERE id=?',(project_id,))


BATCH_TYPES = ('project-groups','projects','folders','items','files','attachments')
BATCH_DESTINATIONS = {'project-groups':'group','projects':'group','folders':'folder','items':'folder','attachments':'folder','files':'item'}


def batch_topology(db):
    parents={}
    records={}
    for kind,sql in (
        ('project-groups','SELECT id,parent_id,name FROM project_groups'),
        ('projects','SELECT id,group_id,name FROM projects'),
        ('folders','SELECT id,project_id,parent_id,name FROM folders'),
        ('items','SELECT id,project_id,folder_id,name FROM items'),
        ('attachments','SELECT id,project_id,folder_id,filename AS name FROM attachments'),
        ('files','SELECT id,item_id,doc_kind,extension,version,filename AS name FROM versions')):
        for row in db.execute(sql):
            key=(kind,row['id']);records[key]=dict(row)
            if kind=='project-groups':parent=(kind,row['parent_id']) if row['parent_id'] else None
            elif kind=='projects':parent=('project-groups',row['group_id']) if row['group_id'] else None
            elif kind=='folders':parent=('folders',row['parent_id']) if row['parent_id'] else ('projects',row['project_id'])
            elif kind in ('items','attachments'):parent=('folders',row['folder_id']) if row['folder_id'] else ('projects',row['project_id'])
            else:parent=('items',row['item_id'])
            parents[key]=parent
    return parents,records


def batch_plan(db,data):
    selection=data.get('selection')
    if not isinstance(selection,list) or not 1<=len(selection)<=5000:
        raise Problem('Выберите от одного до 5 000 объектов.')
    selected=set()
    for entry in selection:
        if not isinstance(entry,dict) or entry.get('type') not in BATCH_TYPES:
            raise Problem('Некорректный тип выбранного объекта.')
        selected.add((entry['type'],positive(entry.get('id'),'объект')))
    parents,records=batch_topology(db)
    if not selected.issubset(records):
        raise Problem('Некоторые выбранные объекты больше недоступны. Обновите выделение.',409)

    def ancestors(key):
        seen={key};parent=parents.get(key)
        while parent is not None and parent not in seen:
            yield parent
            seen.add(parent);parent=parents.get(parent)

    roots={key for key in selected if not any(parent in selected for parent in ancestors(key))}
    affected={key for key in records if key in roots or any(parent in roots for parent in ancestors(key))}
    counts={kind:sum(key[0]==kind for key in affected) for kind in BATCH_TYPES}
    root_counts={kind:sum(key[0]==kind for key in roots) for kind in BATCH_TYPES}
    token=hashlib.sha256(json.dumps([sorted(selected),sorted(roots),sorted(affected)],separators=(',',':')).encode()).hexdigest()
    summary={'selected':len(selected),'root_count':len(roots),'total':len(affected),'projects':counts['projects'],
             'project_groups':counts['project-groups'],'project_folders':counts['folders'],
             'folders':counts['project-groups']+counts['folders'],'items':counts['items'],
             'files':counts['files']+counts['attachments'],'token':token,'root_counts':root_counts,
             'destinations':sorted({BATCH_DESTINATIONS[key[0]] for key in roots}),
             'blocked':{kind:[key[1] for key in sorted(affected) if key[0]==kind] for kind in ('project-groups','projects','folders','items')}}
    return summary,roots,affected,records


def category_valid(db, code):
    if not re.fullmatch(r'\d{6}', code) or not db.execute('SELECT 1 FROM categories WHERE code=? AND level=5', (code,)).fetchone():
        raise Problem('Выберите существующий шестизначный код ЕСКД.')


def normalize_file_name(filename):
    return unicodedata.normalize('NFC', str(filename)).replace('\\', '/').rsplit('/', 1)[-1]


def match_designation(filename):
    name = normalize_file_name(filename)
    name = re.sub(r'\.(?=[a-z0-9_-]*[a-z])[a-z0-9_-]{1,16}$', '', name, flags=re.I)
    return CODE_IN_NAME.search(name)


class Handler(BaseHTTPRequestHandler):
    server_version = 'MKIA-Catalog/1.0'

    def log_message(self, fmt, *args):
        print(f'{self.address_string()} {fmt % args}', flush=True)

    def send_json(self, data, status=200):
        content = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(content)

    def json_body(self):
        size = int(self.headers.get('Content-Length', 0))
        if not 0 < size <= 1024 * 1024:
            raise Problem('Недопустимый размер запроса.')
        try:
            data = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeError):
            raise Problem('Некорректный JSON.')
        if not isinstance(data, dict):
            raise Problem('Некорректные данные.')
        return data

    def do_GET(self):
        self.dispatch('GET')

    def do_POST(self):
        self.dispatch('POST')

    def do_PATCH(self):
        self.dispatch('PATCH')

    def do_DELETE(self):
        self.dispatch('DELETE')

    def dispatch(self, method):
        try:
            url = urlsplit(self.path)
            path, query = unquote(url.path), parse_qs(url.query)
            q = lambda key, default='': query.get(key, [default])[0]
            if not path.startswith('/api/'):
                if method != 'GET':
                    raise Problem('Метод не поддерживается.', 405)
                return self.static(path)
            with connect() as db:
                if method == 'GET':
                    result = self.read(db, path, q)
                elif method == 'POST' and re.fullmatch(r'/api/items/\d+/versions', path):
                    result = self.upload(db, int(path.split('/')[3]))
                elif method == 'POST' and path=='/api/attachments':
                    result=self.upload_attachment(db)
                elif method == 'POST' and path in ('/api/batch/impact','/api/batch/move','/api/batch/delete'):
                    result=self.batch_action(db,path.rsplit('/',1)[-1],self.json_body())
                elif method == 'POST' and re.fullmatch(r'/api/(folders|items|files|projects|attachments|project-groups)/\d+/move',path):
                    parts=path.split('/')
                    result=self.move_object(db,parts[2],int(parts[3]),self.json_body())
                elif method == 'DELETE' and re.fullmatch(r'/api/(folders|items|files|projects|attachments|project-groups)/\d+',path):
                    parts=path.split('/')
                    result=self.delete_object(db,parts[2],int(parts[3]),self.json_body())
                elif method in ('POST', 'PATCH'):
                    result = self.write(db, method, path, self.json_body())
                else:
                    raise Problem('Метод не поддерживается.', 405)
            if result is not None:
                self.send_json(result, 201 if method == 'POST' else 200)
        except Problem as error:
            self.send_json(error.payload, error.status)
        except sqlite3.IntegrityError:
            self.send_json({'error': 'Такое обозначение или имя уже существует. Обновите список и повторите.'}, 409)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            print(repr(error), flush=True)
            self.send_json({'error': 'Ошибка сервера. Подробности в журнале.'}, 500)

    def static(self, path):
        allowed = {'/': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css', '/viewer.js': 'viewer.js',
                   '/latena-logo.svg': 'latena-logo.svg'}
        if path in allowed:
            file = ROOT / 'static' / allowed[path]
        elif path.startswith('/vendor/'):
            vendor = (ROOT / 'static' / 'vendor').resolve()
            file = (ROOT / 'static' / path.lstrip('/')).resolve()
            if not file.is_relative_to(vendor) or not file.is_file():
                raise Problem('Файл не найден.', 404)
        else:
            raise Problem('Страница не найдена.', 404)
        content = file.read_bytes()
        self.send_response(200)
        mime = 'text/javascript' if file.suffix in ('.js', '.mjs') else mimetypes.guess_type(file)[0] or 'application/octet-stream'
        self.send_header('Content-Type', mime + ('; charset=utf-8' if mime.startswith('text/') else ''))
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'public, max-age=86400' if path.startswith('/vendor/') else 'no-store')
        self.end_headers()
        self.wfile.write(content)

    def read(self, db, path, q):
        if path == '/api/state':
            projects = [dict(r) for r in db.execute('SELECT * FROM projects ORDER BY id')]
            project_groups=[dict(r) for r in db.execute('SELECT * FROM project_groups ORDER BY name,id')]
            folders = [dict(r) for r in db.execute('SELECT * FROM folders ORDER BY name')]
            attachments=[dict(r) for r in db.execute('SELECT id,project_id,folder_id,filename,extension,original_name,author,description,uploaded_at,size FROM attachments ORDER BY filename')]
            rows = db.execute('''SELECT i.*, p.name AS project_name, c.name AS category_name,
                (SELECT count(*) FROM versions v WHERE v.item_id=i.id) AS version_count,
                (SELECT group_concat(DISTINCT extension) FROM versions v WHERE v.item_id=i.id) AS formats
                FROM items i JOIN projects p ON i.project_id=p.id JOIN categories c ON i.category=c.code
                ORDER BY i.name''').fetchall()
            return {'projects': projects, 'project_groups':project_groups,'folders': folders, 'attachments':attachments,'items': [item_obj(r) for r in rows],
                    'category_count': db.execute('SELECT count(*) FROM categories').fetchone()[0]}
        if path == '/api/categories':
            parent = q('parent')
            search = q('q').strip().casefold()
            if search:
                if search.isdigit():
                    rows = db.execute('SELECT * FROM categories WHERE code LIKE ? ORDER BY length(code),code LIMIT 100', (search + '%',))
                else:
                    rows = db.execute('SELECT * FROM categories WHERE instr(fold(name),?) OR instr(fold(alternatives),?) ORDER BY length(code),code LIMIT 100', (search, search))
            else:
                rows = db.execute('SELECT * FROM categories WHERE parent=? ORDER BY code', (parent,))
            return [dict(row) for row in rows]
        if path == '/api/category-path':
            return category_path(db, q('code'))
        if path == '/api/suggest':
            category = q('category')
            category_valid(db, category)
            proposed = next_serial(db, category)
            typed = positive(q('serial'), 'регистрационный номер') if q('serial') else proposed
            existing = code_conflict(db, category, typed, int(q('exclude')) if q('exclude').isdigit() else None)
            return {'next': f'{proposed:03d}', 'available': existing is None, 'existing': existing}
        if path == '/api/find-number':
            match = match_designation(q('name'))
            if not match:
                return {'recognized': False}
            category, serial, execution = match.groups()
            return {'recognized': True, 'category': category, 'serial': serial,
                    'execution': execution or '', 'existing': code_conflict(db, category, int(serial))}
        if path == '/api/search':
            term = q('q').strip().casefold()
            if not term:
                return []
            rows = db.execute('''SELECT DISTINCT i.*, p.name AS project_name, c.name AS category_name,
                (SELECT count(*) FROM versions v WHERE v.item_id=i.id) AS version_count,
                (SELECT group_concat(DISTINCT extension) FROM versions v WHERE v.item_id=i.id) AS formats
                FROM items i JOIN projects p ON i.project_id=p.id JOIN categories c ON i.category=c.code
                LEFT JOIN versions v ON v.item_id=i.id
                WHERE instr(fold(i.name || ' ' || i.mark || ' ' || i.material || ' ' || i.description || ' ' || p.name || ' ' ||
                   'МКИА.' || i.category || '.' || printf('%03d',i.serial) || CASE WHEN i.execution<>'' THEN '-'||i.execution ELSE '' END),?)
                   OR instr(fold(v.original_name),?) OR instr(fold(v.filename),?) OR instr(fold(v.changes),?)
                ORDER BY i.name LIMIT 500''', (term, term, term, term)).fetchall()
            return [item_obj(r) for r in rows]
        if re.fullmatch(r'/api/items/\d+', path):
            item_id = int(path.rsplit('/', 1)[-1])
            sequences=[dict(row) for row in db.execute('SELECT doc_kind,extension,last_version FROM version_sequences WHERE item_id=?',(item_id,))]
            groups=[dict(row) for row in db.execute('SELECT doc_kind,extension,custom_base,current_mode,current_id FROM document_groups WHERE item_id=?',(item_id,))]
            return {'item': get_item(db, item_id), 'versions': version_meta(db, item_id),'sequences':sequences,'groups':groups}
        if re.fullmatch(r'/api/delete-impact/(folders|items|files|projects|attachments|project-groups)/\d+',path):
            parts=path.split('/')
            return deletion_impact(db,parts[3],int(parts[4]))
        if re.fullmatch(r'/api/(download|preview|attachment-download|attachment-preview)/\d+', path):
            action=path.split('/')[2]
            preview=action.endswith('preview')
            table='attachments' if action.startswith('attachment-') else 'versions'
            file_id = int(path.rsplit('/', 1)[-1])
            row = db.execute(f'SELECT filename,size,extension FROM {table} WHERE id=?', (file_id,)).fetchone()
            if not row:
                raise Problem('Файл не найден.', 404)
            if preview and row['extension'] not in ('pdf', 'stl'):
                raise Problem('Предпросмотр этого формата недоступен.', 415)
            start, end = 0, row['size'] - 1
            ranged = False
            if preview and self.headers.get('Range'):
                match = re.fullmatch(r'bytes=(\d*)-(\d*)', self.headers['Range'])
                if match and (match.group(1) or match.group(2)):
                    left, right = match.groups()
                    if left:
                        start = int(left)
                        end = min(int(right), end) if right else end
                    else:
                        start = max(0, row['size'] - int(right))
                    ranged = True
                if not ranged or not 0 <= start <= end < row['size']:
                    self.send_response(416)
                    self.send_header('Content-Range', f'bytes */{row["size"]}')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return None
            self.send_response(206 if ranged else 200)
            self.send_header('Content-Type', 'application/pdf' if row['extension'] == 'pdf' else 'application/octet-stream')
            disposition = 'inline' if preview else 'attachment'
            self.send_header('Content-Disposition', disposition + "; filename*=UTF-8''" + quote(row['filename']))
            if preview:
                self.send_header('Accept-Ranges', 'bytes')
            if ranged:
                self.send_header('Content-Range', f'bytes {start}-{end}/{row["size"]}')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Length', str(end-start+1))
            self.end_headers()
            with db.blobopen(table, 'content', file_id, readonly=True) as blob:
                blob.seek(start)
                remaining = end - start + 1
                while remaining and (chunk := blob.read(min(remaining, 1024*1024))):
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            return None
        raise Problem('Запрос не найден.', 404)

    def write(self, db, method, path, data):
        if path=='/api/project-groups' and method=='POST':
            parent=project_group(db,data.get('parent_id'))
            cur=db.execute('INSERT INTO project_groups(parent_id,name) VALUES(?,?)',(parent,field(data,'name',True,140)))
            return {'id':cur.lastrowid}
        if re.fullmatch(r'/api/project-groups/\d+',path) and method=='PATCH':
            id_=int(path.rsplit('/',1)[-1]);project_group(db,id_)
            db.execute('UPDATE project_groups SET name=? WHERE id=?',(field(data,'name',True,140),id_))
            return {'id':id_}
        if path == '/api/projects' and method == 'POST':
            name, description = field(data, 'name', True, 140), field(data, 'description', limit=3000)
            group=project_group(db,data.get('group_id'))
            cur = db.execute('INSERT INTO projects(name,description,created_at,group_id) VALUES(?,?,?,?)', (name, description, now(),group))
            return {'id': cur.lastrowid}
        if re.fullmatch(r'/api/files/\d+/(rename|current)',path) and method=='POST':
            db.execute('BEGIN IMMEDIATE')
            id_=int(path.split('/')[3]);version=get_version(db,id_);item=get_item(db,version['item_id'])
            kind,ext=version['doc_kind'],version['extension'];ensure_group(db,item['id'],kind,ext)
            if path.endswith('/rename'):
                custom=clean_base(data.get('custom_base'),ext,optional=True)
                if data.get('confirm') is not True:raise Problem('Подтвердите изменение имени.')
                rename_document(db,item,kind,ext,custom)
            else:
                mode=data.get('mode')
                if mode not in ('auto','manual','none'):raise Problem('Выберите режим текущей версии.')
                db.execute('UPDATE document_groups SET current_mode=?,current_id=? WHERE item_id=? AND doc_kind=? AND extension=?',(mode,id_ if mode=='manual' else None,item['id'],kind,ext))
            return {'id':id_}
        if re.fullmatch(r'/api/attachments/\d+/rename',path) and method=='POST':
            id_=int(path.split('/')[3]);a=get_attachment(db,id_)
            name=clean_base(data.get('name'),a['extension'],strip_version=False)+'.'+a['extension']
            db.execute('UPDATE attachments SET filename=?,author=?,description=? WHERE id=?',(name,field(data,'author',limit=100),field(data,'description',limit=3000),id_))
            return get_attachment(db,id_)
        if re.fullmatch(r'/api/projects/\d+', path) and method == 'PATCH':
            id_ = int(path.rsplit('/', 1)[-1])
            cur = db.execute('UPDATE projects SET name=?,description=? WHERE id=?', (field(data,'name',True,140),field(data,'description',limit=3000), id_))
            if not cur.rowcount:
                raise Problem('Проект не найден.',404)
            return {'id':id_}
        if path == '/api/folders' and method == 'POST':
            project, parent = project_folder(db, data)
            cur = db.execute('INSERT INTO folders(project_id,parent_id,name) VALUES(?,?,?)', (project,parent,field(data,'name',True,140)))
            return {'id':cur.lastrowid}
        if re.fullmatch(r'/api/folders/\d+', path) and method == 'PATCH':
            id_ = int(path.rsplit('/',1)[-1])
            cur = db.execute('UPDATE folders SET name=? WHERE id=?', (field(data,'name',True,140),id_))
            if not cur.rowcount:
                raise Problem('Папка не найдена.',404)
            return {'id':id_}
        if path == '/api/items' and method == 'POST':
            db.execute('BEGIN IMMEDIATE')
            project, folder = project_folder(db, data)
            name = field(data,'name',True,180)
            category = field(data,'category',True,6)
            category_valid(db, category)
            serial = positive(data.get('serial'), 'регистрационный номер') if data.get('serial') else next_serial(db,category)
            existing = code_conflict(db,category,serial)
            if existing:
                raise Problem('Регистрационный номер уже занят.',409,existing=existing,next=f'{next_serial(db,category):03d}')
            kind = field(data,'kind',True,20)
            if kind not in ('detail','assembly','complex','kit'):
                raise Problem('Выберите вид изделия.')
            execution = field(data,'execution',limit=20)
            if execution and not re.fullmatch(r'[A-Za-zА-Яа-яЁё0-9.]+', execution):
                raise Problem('Исполнение может содержать буквы, цифры и точку.')
            mark = field(data,'mark',limit=100)
            if re.search(r'[<>:"/\\|?*\x00-\x1f]', mark):
                raise Problem('Тип изделия содержит недопустимые для имени файла символы.')
            cur = db.execute('''INSERT INTO items(project_id,folder_id,name,kind,category,serial,execution,material,mark,description,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)''',(project,folder,name,kind,category,serial,execution,field(data,'material',limit=100),mark,field(data,'description',limit=3000),now()))
            return get_item(db,cur.lastrowid)
        if re.fullmatch(r'/api/items/\d+',path) and method == 'PATCH':
            id_ = int(path.rsplit('/',1)[-1])
            db.execute('BEGIN IMMEDIATE')
            current = get_item(db,id_)
            category = field(data,'category',True,6)
            category_valid(db,category)
            serial = positive(data.get('serial'),'регистрационный номер')
            execution = field(data,'execution',limit=20)
            if execution and not re.fullmatch(r'[A-Za-zА-Яа-яЁё0-9.]+',execution):
                raise Problem('Некорректное исполнение.')
            existing = code_conflict(db,category,serial,id_)
            if existing:
                raise Problem('Регистрационный номер уже занят.',409,existing=existing)
            kind = field(data,'kind',True,20)
            if kind not in ('detail','assembly','complex','kit'):
                raise Problem('Выберите вид изделия.')
            project,folder = project_folder(db,data)
            mark = field(data,'mark',limit=100)
            if re.search(r'[<>:"/\\|?*\x00-\x1f]', mark):
                raise Problem('Тип изделия содержит недопустимые для имени файла символы.')
            changed_id = (category,serial,execution,kind,mark) != (current['category'],current['serial'],current['execution'],current['kind'],current['mark'])
            if changed_id and db.execute('SELECT 1 FROM versions WHERE item_id=? LIMIT 1',(id_,)).fetchone():
                raise Problem('У изделия уже есть документы. Создайте новое изделие для нового обозначения или вида.')
            if (category,serial)!=(current['category'],current['serial']):
                retire_code(db,current)
            db.execute('UPDATE items SET name=?,kind=?,category=?,serial=?,execution=?,material=?,mark=?,description=?,project_id=?,folder_id=? WHERE id=?',
                       (field(data,'name',True,180),kind,category,serial,execution,field(data,'material',limit=100),mark,field(data,'description',limit=3000),project,folder,id_))
            return get_item(db,id_)
        raise Problem('Запрос не найден.',404)

    def move_object(self, db, kind, id_, data):
        if not db.in_transaction:db.execute('BEGIN IMMEDIATE')
        if kind=='project-groups':
            group=db.execute('SELECT * FROM project_groups WHERE id=?',(id_,)).fetchone()
            if not group:raise Problem('Папка проектов не найдена.',404)
            parent=project_group(db,data.get('parent_id'))
            if parent==group['parent_id']:
                raise Problem('Папка уже находится в этом месте.')
            if parent and db.execute(PROJECT_GROUP_TREE+' SELECT 1 FROM tree WHERE id=?',(id_,parent)).fetchone():
                raise Problem('Папку нельзя переместить в себя или во вложенную папку.')
            if db.execute('SELECT 1 FROM project_groups WHERE ifnull(parent_id,0)=? AND fold(name)=fold(?) AND id<>?',(parent or 0,group['name'],id_)).fetchone():
                raise Problem('В месте назначения уже есть папка проектов с таким названием.',409)
            db.execute('UPDATE project_groups SET parent_id=? WHERE id=?',(parent,id_))
            return {'id':id_,'parent_id':parent}
        if kind=='projects':
            group=project_group(db,data.get('group_id'))
            cur=db.execute('UPDATE projects SET group_id=? WHERE id=?',(group,id_))
            if not cur.rowcount:raise Problem('Проект не найден.',404)
            return {'id':id_,'group_id':group}
        if kind=='files':
            source=get_version(db,id_)
            target=get_item(db,positive(data.get('item_id'),'изделие'))
            if target['id']==source['item_id']:
                raise Problem('Файл уже находится в этом изделии.')
            version=allocate_version(db,target['id'],source['doc_kind'],source['extension'])
            filename=file_name(db,target,source['doc_kind'],source['extension'],version)
            if db.execute('SELECT 1 FROM versions WHERE item_id=? AND fold(filename)=fold(?)',(target['id'],filename)).fetchone():raise Problem('В месте назначения уже есть файл с таким именем.',409)
            remove_current(db,source)
            db.execute('UPDATE versions SET item_id=?,version=?,filename=? WHERE id=?',
                       (target['id'],version,filename,id_))
            return {'id':id_,'item_id':target['id'],'project_id':target['project_id'],'folder_id':target['folder_id'],'filename':filename,'version':version}
        project,parent=project_folder(db,data)
        if kind=='attachments':
            a=get_attachment(db,id_)
            if (a['project_id'],a['folder_id'])==(project,parent):raise Problem('Файл уже находится в этой папке.')
            db.execute('UPDATE attachments SET project_id=?,folder_id=? WHERE id=?',(project,parent,id_))
            return get_attachment(db,id_)
        if kind=='items':
            item=get_item(db,id_)
            if (item['project_id'],item['folder_id'])==(project,parent):
                raise Problem('Изделие уже находится в этой папке.')
            db.execute('UPDATE items SET project_id=?,folder_id=? WHERE id=?',(project,parent,id_))
            return get_item(db,id_)
        folder=get_folder(db,id_)
        if (folder['project_id'],folder['parent_id'])==(project,parent):
            raise Problem('Папка уже находится в этом месте.')
        if parent and db.execute(FOLDER_TREE+' SELECT 1 FROM tree WHERE id=?',(id_,parent)).fetchone():
            raise Problem('Папку нельзя переместить в себя или во вложенную папку.')
        if db.execute('SELECT 1 FROM folders WHERE project_id=? AND ifnull(parent_id,0)=? AND fold(name)=fold(?) AND id<>?',
                      (project,parent or 0,folder['name'],id_)).fetchone():
            raise Problem('В месте назначения уже есть папка с этим названием.',409)
        db.execute('UPDATE folders SET project_id=?,parent_id=? WHERE id=?',(project,parent,id_))
        db.execute(FOLDER_TREE+' UPDATE folders SET project_id=? WHERE id IN (SELECT id FROM tree) AND id<>?',(id_,project,id_))
        db.execute(FOLDER_TREE+' UPDATE items SET project_id=? WHERE folder_id IN (SELECT id FROM tree)',(id_,project))
        db.execute(FOLDER_TREE+' UPDATE attachments SET project_id=? WHERE folder_id IN (SELECT id FROM tree)',(id_,project))
        return get_folder(db,id_)

    def delete_object(self,db,kind,id_,data):
        if data.get('confirm') is not True:
            raise Problem('Для удаления требуется подтверждение.')
        if not db.in_transaction:db.execute('BEGIN IMMEDIATE')
        impact=deletion_impact(db,kind,id_)
        expected_keys=('folders','items','files','projects','project_groups','project_folders') if kind=='project-groups' else ('folders','items','files')
        if data.get('expected')!={key:impact[key] for key in expected_keys}:
            raise Problem('Содержимое изменилось. Откройте подтверждение повторно.',409)
        if kind=='project-groups':
            projects=db.execute(PROJECT_GROUP_TREE+' SELECT id FROM projects WHERE group_id IN (SELECT id FROM tree)',(id_,)).fetchall()
            for project in projects:delete_project_contents(db,project['id'])
            db.execute(PROJECT_GROUP_TREE+' DELETE FROM project_groups WHERE id IN (SELECT id FROM tree)',(id_,))
        elif kind=='attachments':
            db.execute('DELETE FROM attachments WHERE id=?',(id_,))
        elif kind=='projects':
            delete_project_contents(db,id_)
        elif kind=='files':
            remove_current(db,get_version(db,id_))
            db.execute('DELETE FROM versions WHERE id=?',(id_,))
        elif kind=='items':
            item=get_item(db,id_)
            retire_code(db,item)
            db.execute('DELETE FROM versions WHERE item_id=?',(id_,))
            db.execute('DELETE FROM items WHERE id=?',(id_,))
        else:
            retired=db.execute(FOLDER_TREE+' SELECT * FROM items WHERE folder_id IN (SELECT id FROM tree)',(id_,)).fetchall()
            for item in retired:
                retire_code(db,item)
            db.execute(FOLDER_TREE+' DELETE FROM versions WHERE item_id IN (SELECT id FROM items WHERE folder_id IN (SELECT id FROM tree))',(id_,))
            db.execute(FOLDER_TREE+' DELETE FROM attachments WHERE folder_id IN (SELECT id FROM tree)',(id_,))
            db.execute(FOLDER_TREE+' DELETE FROM items WHERE folder_id IN (SELECT id FROM tree)',(id_,))
            db.execute(FOLDER_TREE+' DELETE FROM folders WHERE id IN (SELECT id FROM tree)',(id_,))
        return {'deleted':impact}

    def batch_action(self,db,action,data):
        db.execute('BEGIN' if action=='impact' else 'BEGIN IMMEDIATE')
        summary,roots,affected,records=batch_plan(db,data)
        if action=='impact':return summary
        if data.get('token')!=summary['token']:
            raise Problem('Состав выделения изменился. Откройте окно действия повторно.',409)
        if action=='delete':
            if data.get('confirm') is not True:raise Problem('Для удаления требуется подтверждение.')
            for kind,id_ in sorted(roots):
                impact=deletion_impact(db,kind,id_)
                keys=('folders','items','files','projects','project_groups','project_folders') if kind=='project-groups' else ('folders','items','files')
                self.delete_object(db,kind,id_,{'confirm':True,'expected':{key:impact[key] for key in keys}})
            return {'deleted':summary}

        targets=data.get('targets')
        if not isinstance(targets,dict):raise Problem('Выберите место назначения.')
        destinations={}
        for destination in summary['destinations']:
            target=targets.get(destination)
            if not isinstance(target,dict):raise Problem('Выберите место назначения для всех типов объектов.')
            if destination=='group':
                group=project_group(db,target.get('group_id'))
                if group and ('project-groups',group) in affected:raise Problem('Папка назначения входит в выделение.')
                destinations[destination]={'group_id':group,'parent_id':group}
            elif destination=='folder':
                project,folder=project_folder(db,target)
                if ('projects',project) in affected or folder and ('folders',folder) in affected:
                    raise Problem('Проект или папка назначения входит в выделение.')
                destinations[destination]={'project_id':project,'folder_id':folder}
            else:
                item_id=positive(target.get('item_id'),'изделие')
                get_item(db,item_id)
                if ('items',item_id) in affected:raise Problem('Изделие назначения входит в выделение.')
                destinations[destination]={'item_id':item_id}

        moved=skipped=0
        def move_order(key):
            kind,id_=key;row=records[key]
            return (kind,row['item_id'],row['doc_kind'],row['extension'],row['version']) if kind=='files' else (kind,id_)
        for kind,id_ in sorted(roots,key=move_order):
            row=records[kind,id_];target=destinations[BATCH_DESTINATIONS[kind]]
            if kind=='project-groups':same=row['parent_id']==target['parent_id']
            elif kind=='projects':same=row['group_id']==target['group_id']
            elif kind=='files':same=row['item_id']==target['item_id']
            else:same=(row['project_id'],row['parent_id'] if kind=='folders' else row['folder_id'])==(target['project_id'],target['folder_id'])
            if same:skipped+=1;continue
            self.move_object(db,kind,id_,target);moved+=1
        return {'moved':moved,'skipped':skipped,'selected':summary['selected'],'root_count':summary['root_count']}

    def upload_attachment(self,db):
        size=int(self.headers.get('Content-Length',0))
        if not 0<size<MAX_UPLOAD+1024*1024:raise Problem('Максимальный размер файла — 200 МБ.',413)
        form=FieldStorage(fp=self.rfile,headers=self.headers,environ={'REQUEST_METHOD':'POST','CONTENT_TYPE':self.headers.get('Content-Type',''),'CONTENT_LENGTH':str(size)})
        if 'file' not in form or isinstance(form['file'],list) or not form['file'].filename:raise Problem('Выберите файл.')
        upload=form['file'];original=normalize_file_name(upload.filename);extension=Path(original).suffix[1:].lower()
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,15}',extension):raise Problem('У файла должно быть расширение.')
        name=clean_base(form.getfirst('name',''),extension,strip_version=False)+'.'+extension
        author=field({'author':form.getfirst('author','')},'author',limit=100)
        description=field({'description':form.getfirst('description','')},'description',limit=3000)
        file=upload.file;file.seek(0,2);byte_count=file.tell();file.seek(0)
        if not 0<byte_count<=MAX_UPLOAD:raise Problem('Файл пуст или превышает 200 МБ.')
        db.execute('BEGIN IMMEDIATE')
        project,folder=project_folder(db,{'project_id':form.getfirst('project_id',''),'folder_id':form.getfirst('folder_id','')})
        cur=db.execute('''INSERT INTO attachments(project_id,folder_id,filename,extension,original_name,author,description,uploaded_at,size,content)
            VALUES(?,?,?,?,?,?,?,?,?,zeroblob(?))''',(project,folder,name,extension,original,author,description,now(),byte_count,byte_count))
        with db.blobopen('attachments','content',cur.lastrowid) as blob:
            while chunk:=file.read(1024*1024):blob.write(chunk)
        return get_attachment(db,cur.lastrowid)

    def upload(self, db, item_id):
        size = int(self.headers.get('Content-Length',0))
        if not 0 < size < MAX_UPLOAD + 1024 * 1024:
            raise Problem('Максимальный размер файла — 200 МБ.',413)
        form = FieldStorage(fp=self.rfile,headers=self.headers,environ={'REQUEST_METHOD':'POST','CONTENT_TYPE':self.headers.get('Content-Type',''),'CONTENT_LENGTH':str(size)})
        if 'file' not in form or isinstance(form['file'],list) or not form['file'].filename:
            raise Problem('Выберите файл.')
        upload = form['file']
        original = normalize_file_name(upload.filename)
        extension = Path(original).suffix[1:].lower()
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,15}', extension):
            raise Problem('У файла должно быть расширение из букв или цифр (до 16 символов).')
        doc_kind = form.getfirst('doc_kind','')
        if doc_kind not in DOCS:
            raise Problem('Выберите вид документа.')
        try:
            document_date = date.fromisoformat(form.getfirst('document_date','')).isoformat()
        except ValueError:
            raise Problem('Укажите дату создания чертежа или модели.')
        author = field({'author':form.getfirst('author','')},'author',limit=100)
        changes = field({'changes':form.getfirst('changes','')},'changes',limit=3000)
        file = upload.file
        file.seek(0,2)
        byte_count = file.tell()
        file.seek(0)
        if not 0 < byte_count <= MAX_UPLOAD:
            raise Problem('Файл пуст или превышает 200 МБ.')
        if extension == 'pdf' and file.read(5) != b'%PDF-':
            raise Problem('Файл не распознаётся как PDF.')
        file.seek(0)
        if extension == 'stl':
            header = file.read(84)
            binary = len(header) == 84 and 84 + 50 * int.from_bytes(header[80:84],'little') == byte_count
            if not binary and not header.lstrip().lower().startswith(b'solid'):
                raise Problem('Файл не распознаётся как STL.')
            file.seek(0)
        db.execute('BEGIN IMMEDIATE')
        item = get_item(db,item_id)
        match = CODE_IN_NAME.search(original[:-(len(extension)+1)])
        if match and not ('custom_base' in form and form.getfirst('custom_confirm','')=='yes') and (match.group(1) != item['category'] or int(match.group(2)) != item['serial'] or (match.group(3) and match.group(3).casefold() != item['execution'].casefold())):
            raise Problem('В имени файла указано обозначение другого изделия. Проверьте принадлежность файла.',409)
        if 'custom_base' in form:
            if form.getfirst('custom_confirm','')!='yes':raise Problem('Подтвердите изменение предложенного имени.')
            rename_document(db,item,doc_kind,extension,clean_base(form.getfirst('custom_base',''),extension))
        version = allocate_version(db,item_id,doc_kind,extension)
        if version > 1 and not changes:
            raise Problem('Опишите, что изменилось по сравнению с предыдущей версией.')
        filename = file_name(db,item,doc_kind,extension,version)
        if db.execute('SELECT 1 FROM versions WHERE item_id=? AND fold(filename)=fold(?)',(item_id,filename)).fetchone():raise Problem('Имя файла уже используется другим документом.',409)
        cur = db.execute('''INSERT INTO versions(item_id,doc_kind,extension,version,original_name,filename,document_date,changes,author,uploaded_at,size,content)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,zeroblob(?))''',(item_id,doc_kind,extension,version,original,filename,document_date,changes,author,now(),byte_count,byte_count))
        with db.blobopen('versions','content',cur.lastrowid) as blob:
            while chunk := file.read(1024*1024):
                blob.write(chunk)
        return {'id':cur.lastrowid,'filename':filename,'version':version}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Локальный каталог МКИА')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--db',type=Path,default=ROOT / 'data' / 'catalog.sqlite3')
    parser.add_argument('--open', action='store_true', help='Открыть каталог в браузере')
    args = parser.parse_args()
    DB_PATH = args.db.resolve()
    upload_temp = DB_PATH.parent / 'temp'
    upload_temp.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(upload_temp)
    initialize()
    address = f'http://127.0.0.1:{args.port}'
    server = ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    print(f'Каталог МКИА: {address}',flush=True)
    if args.open:
        webbrowser.open(address)
    server.serve_forever()
