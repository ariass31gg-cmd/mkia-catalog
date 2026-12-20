# Карта HTTP API прототипа

[Описание прототипа](prototype.md) · [Сервер](../server.py) · [Клиент](../static/app.js) · [План проверок](pr-01.md)

Срез `c1f1f80312ed`. В таблицах указаны пути после `/api`. Всего 45 операций — 17 GET, 18 POST, 4 PATCH и 6 DELETE. Статические файлы и варианты строки запроса исключены. Это описание существующего контракта до миграции.

- GET принимает параметры запроса. Для остальных методов используется JSON-объект размером от 1 байта до 1 МиБ включительно, кроме двух загрузок через multipart/form-data. Нарушение ограничения JSON даёт 400. Обязательные поля перечислены без скобок, необязательные — в квадратных скобках. В пути `{id}` обозначает идентификатор объекта.
- Успешный POST возвращает 201, в том числе для расчёта состава. Остальные успешные JSON-ответы возвращают 200. Среди типовых ошибок — 400 при неверном вводе, 404 при отсутствии объекта, 409 при конфликте, 413 при недопустимой длине multipart-запроса. Тело ошибки обычно содержит поле `error`.
- Последняя колонка указывает вызывающий код и номер **планируемой** проверки PR 01. Автоматическое покрытие пока не подтверждено ни для одного маршрута.

## Чтение каталога

| Метод и путь | Ввод | Результат | Клиент и задача |
| --- | --- | --- | --- |
| `GET /state` | — | Проекты, группы, папки, вложения, изделия, category_count | refresh · 04 |
| `GET /categories` | [parent, q] | Список дочерних категорий или поиск по коду и названию | setupPicker · 05 |
| `GET /category-path` | [code] | Путь по префиксам кода. Без кода пустой список, для отсутствующих префиксов возвращается null | setupPicker · 05 |
| `GET /suggest` | category, [serial, exclude] | next, available, existing. Номер не резервируется | itemDialog · 05 |
| `GET /find-number` | [name] | Без имени или совпадения recognized=false. При совпадении category, serial, execution, existing | itemDialog · 05 |
| `GET /search` | [q] | Найденные изделия, при пустом запросе пустой список | renderSearch · 05 |
| `GET /items/{id}` | ID изделия | item, versions, sequences, groups | detail · 07 |

## Создание и редактирование

| Метод и путь | Ввод | Результат | Клиент и задача |
| --- | --- | --- | --- |
| `POST /project-groups` | name, [parent_id] | Создание группы, id | projectGroupDialog · 06 |
| `PATCH /project-groups/{id}` | name | Новое имя группы, id | projectGroupDialog · 06 |
| `POST /projects` | name, [description, group_id] | Создание проекта, id | projectDialog · 06 |
| `PATCH /projects/{id}` | name, [description] | Имя и описание, id | projectDialog · 06 |
| `POST /folders` | project_id, name, [folder_id] | Создание вложенной папки, id | folderDialog · 06 |
| `PATCH /folders/{id}` | name | Новое имя папки, id | folderDialog · 06 |
| `POST /items` | Поля изделия, [serial] | Созданная карточка. При занятом номере 409 | itemDialog · 05 |
| `PATCH /items/{id}` | Поля изделия, serial | Обновлённая карточка. Конфликт обозначения даёт 409 | itemDialog · 05 |

Поля изделия — `name`, `category`, `kind`, `project_id` и необязательные `folder_id`, `execution`, `material`, `mark`, `description`. Вид изделия — `detail`, `assembly`, `complex` или `kit`. Для PATCH передавайте полное состояние формы. Пока есть хотя бы одна версия, нельзя менять код, номер, исполнение, вид и префикс. Прежняя пара кода и номера при её изменении выбывает из оборота.

### Проверки полей и конфликты

- Поиск категорий по `q` имеет приоритет над `parent` и возвращает до 100 совпадений. Поиск изделий ограничен 500 результатами. Вложения клиент фильтрует отдельно по данным `/state`.
- Для предложения номера и регистрации нужен существующий шестизначный код уровня 5. Неверный код даёт 400. В `/suggest` поле `next` содержит строку минимум из трёх цифр, а `available` относится к проверяемому номеру. Для выбывшего номера в `existing` указаны `retired=true` и `id=null`.
- При занятом обозначении создание изделия возвращает 409 с `existing` и `next`, редактирование возвращает 409 с `existing`. При отсутствии запрошенного изделия сервер возвращает 404.
- Предел имени группы, проекта или папки — 140 символов, изделия — 180. Пропущенное описание при редактировании проекта заменяется пустой строкой. Конфликт уникальных имён даёт 409. Отсутствующий проект даёт 404, папка вне переданного проекта — 400.

## Файлы и версии

| Метод и путь | Ввод | Результат | Клиент и задача |
| --- | --- | --- | --- |
| `POST /items/{id}/versions` | Multipart — file, doc_kind, document_date, [author, changes, custom_base, custom_confirm] | Новая версия, id, filename, version. Со второй загрузки нужны changes | uploadDialog · 07 |
| `POST /attachments` | Multipart — file, name, project_id, [folder_id, author, description] | Созданное вложение и метаданные | attachmentDialog · 08 |
| `POST /attachments/{id}/rename` | name, [author, description] | Обновлённое вложение | attachmentDialog · 08 |
| `POST /files/{id}/rename` | confirm=true, [custom_base] | Изменение базы имени группы, id. Пустое имя восстанавливает стандартное | renameFileDialog · 07 |
| `POST /files/{id}/current` | mode | Смена режима группы, id. В manual закрепляется указанная версия | current-auto и data-current-file · 07 |
| `GET /download/{id}` | ID версии | Скачивание оригинала | versionActions · 08 |
| `GET /preview/{id}` | ID версии, [Range] | Просмотр PDF или STL | viewer.js · 08 |
| `GET /attachment-download/{id}` | ID вложения | Скачивание оригинала | attachmentActions · 08 |
| `GET /attachment-preview/{id}` | ID вложения, [Range] | Просмотр PDF или STL | preview-attachment · 08 |

Режимы — `auto`, `manual`, `none`. Для новой версии дата вводится в формате ГГГГ-ММ-ДД. Вид документа берётся из `DOCS` в сервере. При передаче `custom_base` во время загрузки необходимо `custom_confirm=yes`. При переименовании вложения пропущенные `author` и `description` очищаются. Неверный режим, отсутствие обязательного описания изменений или подтверждения переименования дают 400. Конфликт имён даёт 409.

Обе загрузки требуют положительного `Content-Length` строго меньше 201 МиБ. Нарушение этого условия даёт 413. После разбора формы пустой файл, файл больше 200 МиБ или недопустимое расширение дают 400. При загрузке версии проверяются начальные байты PDF и признаки формата STL. Для обычного вложения такие проверки отсутствуют.

При чтении сервер формирует `Content-Disposition` с именем, `Content-Length`, `Content-Type` и `X-Content-Type-Options`. Для скачивания используется attachment, для просмотра — inline. Просмотр поддерживает диапазон байтов с ответом 206 и `Content-Range`. Для просмотра сервер объявляет `Accept-Ranges: bytes`. Недопустимый диапазон даёт 416 с `Content-Range: bytes */<размер>` и пустым телом. Скачивание игнорирует Range. Неподдерживаемый формат просмотра даёт 415, отсутствующий файл — 404. При успехе PDF получает `application/pdf`, остальные файлы — `application/octet-stream`. Имя передаётся в `filename*` в кодировке UTF-8, заголовок `X-Content-Type-Options` имеет значение `nosniff`.

## Перемещение

| Метод и путь | Ввод | Результат | Клиент и задача |
| --- | --- | --- | --- |
| `POST /project-groups/{id}/move` | [parent_id] | Группа и новый родитель | moveDialog · 06 |
| `POST /projects/{id}/move` | [group_id] | Проект и новая группа | moveDialog · 06 |
| `POST /folders/{id}/move` | project_id, [folder_id] | Изменённая папка. Проект меняется у потомков | moveDialog · 06 |
| `POST /items/{id}/move` | project_id, [folder_id] | Карточка по новому месту | moveDialog · 06 |
| `POST /files/{id}/move` | item_id | Новая привязка, имя и номер версии | moveDialog · 09 |
| `POST /attachments/{id}/move` | project_id, [folder_id] | Изменённое вложение | moveDialog · 06 |

Перенос группы или папки в себя либо своего потомка даёт 400. При конфликте имён в месте назначения сервер возвращает 409. Перенос версии в то же изделие даёт 400. При успешном переносе версии меняются привязка, имя и номер, ID и содержимое сохраняются. Ручное закрепление перенесённой версии в источнике снимается с переходом в `none`.

## Оценка и удаление

| Метод и путь | Ввод | Результат | Клиент и задача |
| --- | --- | --- | --- |
| `GET /delete-impact/project-groups/{id}` | ID объекта | Имя и расширенные счётчики | deleteDialog · 10 |
| `DELETE /project-groups/{id}` | confirm=true, expected | Удаление, deleted. Устаревший расчёт даёт 409 | deleteDialog · 10 |
| `GET /delete-impact/projects/{id}` | ID объекта | Имя и счётчики | deleteDialog · 10 |
| `DELETE /projects/{id}` | confirm=true, expected | Удаление, deleted. Устаревший расчёт даёт 409 | deleteDialog · 10 |
| `GET /delete-impact/folders/{id}` | ID объекта | Имя и счётчики | deleteDialog · 10 |
| `DELETE /folders/{id}` | confirm=true, expected | Удаление, deleted. Устаревший расчёт даёт 409 | deleteDialog · 10 |
| `GET /delete-impact/items/{id}` | ID объекта | Имя и счётчики | deleteDialog · 10 |
| `DELETE /items/{id}` | confirm=true, expected | Удаление, deleted. Устаревший расчёт даёт 409 | deleteDialog · 10 |
| `GET /delete-impact/files/{id}` | ID объекта | Имя и счётчики | deleteDialog · 10 |
| `DELETE /files/{id}` | confirm=true, expected | Удаление, deleted. Устаревший расчёт даёт 409 | deleteDialog · 10 |
| `GET /delete-impact/attachments/{id}` | ID объекта | Имя и счётчики | deleteDialog · 10 |
| `DELETE /attachments/{id}` | confirm=true, expected | Удаление, deleted. Устаревший расчёт даёт 409 | deleteDialog · 10 |

В `expected` передаются `folders`, `items`, `files` из предварительного ответа. Для `project-groups` добавляются `projects`, `project_groups`, `project_folders`. Имя объекта в `expected` не включается. Без `confirm=true` сервер возвращает 400. Сравниваются только счётчики. Изменение состава при тех же количествах таким сравнением не обнаруживается.

## Пакетные действия

| Метод и путь | Ввод | Результат | Клиент и задача |
| --- | --- | --- | --- |
| `POST /batch/impact` | selection | Состав, корни, назначения, ограничения и token | batchImpact · 10 |
| `POST /batch/move` | selection, token, targets | Перенос, moved, skipped, selected, root_count | batchMoveDialog · 10 |
| `POST /batch/delete` | selection, token, confirm=true | Удаление, deleted со сводкой | batchDeleteDialog · 10 |

В `selection` передаётся от 1 до 5000 пар типа и идентификатора. Для `targets` применяются ключи `group` с полем `group_id`, `folder` с `project_id` и при необходимости `folder_id`, `item` с `item_id`. Сервер сравнивает наборы пар типа и ID для выделения, корней и затронутых объектов. Изменение этих наборов даёт 409. Имена, назначения и ревизии объектов в токен не входят. Ошибки выбора назначения или отсутствие подтверждения удаления дают 400. Значения `moved` и `skipped` учитывают корни, а не всех потомков.

Пример синтетического тела для `POST /api/batch/impact`

```json
{"selection": [{"type": "folders", "id": 4}, {"type": "items", "id": 8}]}
```

Если изделие уже входит в выбранную папку, корень операции один. Этот запрос не удаляет объекты.
