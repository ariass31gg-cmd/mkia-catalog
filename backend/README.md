# Латена · локальный стенд Django и PostgreSQL

Сервер использует CPython 3.14, Django 5.2.20, psycopg 3.3.11 и PostgreSQL 17.12.
Версии пакетов закреплены в [requirements.txt](requirements.txt), образ — по
дайджесту в [compose.yaml](compose.yaml). Прототип в корне по-прежнему
запускается отдельно на Python 3.12. В [catalog](catalog/models.py) есть модели
справочника, групп проектов, проектов и папок. [Чтение снимка SQLite](legacy_import/README.md)
работает отдельно. Импорт в PostgreSQL и HTTP-маршруты ещё предстоит реализовать.

## Первый запуск

Нужны uv и запущенный Docker с Compose v2 или новее в режиме Linux-контейнеров.
В новом окне PowerShell из каталога `backend/` один раз подготовьте окружение.

```powershell
uv venv --python 3.14 .venv
uv pip install -r requirements.txt
uv pip check
```

## Запуск чистого стенда

Все команды ниже выполняйте в одном окне PowerShell из `backend/`.
[.env.example](.env.example) показывает состав переменных. Django читает
окружение процесса, файл автоматически не загружает. Для каждого нового
стенда сгенерируйте отдельные секреты. Проверьте, что имя проекта
`latena-a1` и порт свободны. Для второго стенда задайте другое значение
`$env:COMPOSE_PROJECT_NAME` и другой свободный `DB_PORT`.

```powershell
$env:Path = "$PWD\.venv\Scripts;$env:Path"
$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '55432'
$env:DB_NAME = 'latena_a1'
$env:DB_USER = 'latena'
$env:DB_PASSWORD = python -c "import secrets; print(secrets.token_hex(32))"
$env:DJANGO_SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
$env:POSTGRES_PASSWORD = python -c "import secrets; print(secrets.token_hex(32))"
docker compose config -q
docker compose ps -a
```

Если список контейнеров пуст, запустите базу и проверьте состояние `healthy`.

```powershell
docker compose up -d --wait --wait-timeout 70
docker compose ps
```

Порт опубликован только на 127.0.0.1. [init.sql](init.sql) создаёт базу
`latena_a1` и её владельца `latena`. Эти два имени фиксированы для стенда.
Роль имеет NOSUPERUSER и CREATEDB для создания временной `test_latena_a1`
командой Django. POSTGRES_PASSWORD нужен только контейнеру для инициализации.
Используйте исключительно синтетические данные. Остановка контейнера
освобождает tmpfs со всеми данными стенда.

## Проверка

```powershell
python manage.py check
python manage.py migrate --noinput
python manage.py migrate --check
python manage.py migrate --noinput
python manage.py makemigrations --check --dry-run
python manage.py test
```

На чистом стенде A2 первый запуск применяет две миграции `contenttypes` и две
миграции `catalog`, второй сообщает `No migrations to apply`. На этапе A2/B2
общая команда обнаруживает 19 тестов, включая 8 проверок чтения снимка.
Тесты каталога проверяют в том числе корневые имена, принадлежность папки
проекту и одновременные попытки создать цикл. Команда для отдельного запуска
тестов источника приведена в [инструкции B2](legacy_import/README.md).

На заведомо закрытом локальном порту ожидаются OperationalError и ненулевой
код выхода. После восстановления порта все тесты должны пройти снова.

```powershell
$port = $env:DB_PORT
try {
    $env:DB_PORT = '1'
    python manage.py test
    $LASTEXITCODE
} finally {
    $env:DB_PORT = $port
}
python manage.py test -v 2
```

Для завершения выполните `docker compose down` в том же окне и закройте
его, чтобы сбросить переменные. Для новой сессии повторите запуск чистого
стенда и миграции.
