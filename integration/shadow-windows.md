# Проверка теневого режима Compass в Windows

Теневой классификатор вызывает Qwen2.5 7B через отдельный процесс Ollama. Он повторяет `prompt_only` из бенчмарка, включая пустой массив примеров, JSON-схему, seed и параметры генерации. Прежние `POST /triage` и `GET /health` сохраняют свой контракт. Новый `POST /v1/shadow/triage` доступен при заданном `SHADOW_OLLAMA_URL` и возвращает оценку, состояние, модель и версию промпта. В штатном режиме без этой переменной он возвращает 404.

Наблюдатель читает таблицы `rag_reviews` и `messages` сайта через SQLite в режиме read-only и сохраняет оценку в отдельную БД по идентификаторам сообщения и обращения. Ответы модели, задержки и ошибки доступны для сравнения. Тексты остаются в БД сайта и передаются только настроенным локальным сервисам. Очередь, приоритет и уведомления используют существующий код MVP. Запускайте один наблюдатель на пару файлов. Держите API на loopback и используйте синтетические обращения для проверки.

## Нативная Ollama

Понадобятся Python 3.12 и установленная Ollama. Репозитории `compass-rag` и `compass-mvp` лежат рядом. Для каждого блока откройте отдельный терминал PowerShell в VS Code. Сначала переключите RAG на ветку PR.

```powershell
git fetch origin refs/heads/agent-e/shadow-qwen7b
git switch --detach FETCH_HEAD
```

В первом терминале оставьте запущенной стандартную Ollama на порту 11434. Если приложение Ollama уже работает в трее, используйте этот процесс. Иначе выполните `ollama serve`. Из другого терминала скачайте базовую модель.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11434'
ollama pull qwen2.5:3b
```

Во втором терминале запустите отдельную Ollama для теневой модели.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11435'
ollama serve
```

В третьем терминале из корня RAG скачайте и сверите модель, затем запустите API.

```powershell
$env:OLLAMA_HOST = '127.0.0.1:11435'
ollama pull qwen2.5:7b
$tag = (Invoke-RestMethod 'http://127.0.0.1:11435/api/tags').models |
    Where-Object { $_.name -eq 'qwen2.5:7b' }
$tag | Select-Object name, digest
$tag.digest -eq '845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e'

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
$env:OLLAMA_URL = 'http://127.0.0.1:11434'
$env:SHADOW_OLLAMA_URL = 'http://127.0.0.1:11435'
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000 --no-access-log
```

`True` при сверке digest означает, что веса совпали с закрытым прогоном. Если получено `False`, зафиксируйте фактический digest при сравнении. Разные процессы Ollama разделяют очереди инференса. На одном ПК они всё равно используют общие ресурсы GPU и RAM. Сравните задержку базовой модели при выключенном и включённом shadow.

В четвёртом терминале проверьте здоровое состояние, базовый ответ и теневой ответ. Для холодного измерения выполните это до первого запроса к теневой модели после отдельного перезапуска Ollama.

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/health'
$common = @{ Method = 'Post'; ContentType = 'application/json; charset=utf-8' }
$baseline = 'http://127.0.0.1:8000/triage'
$shadow = 'http://127.0.0.1:8000/v1/shadow/triage'
Invoke-RestMethod @common -Uri $baseline -Body '{"message":"I am not safe right now"}'
Invoke-RestMethod @common -Uri $baseline -Body '{"message":"What time does the chat open?"}'
$body = [Text.Encoding]::UTF8.GetBytes('{"message":"Во сколько открывается чат?"}')
$elapsed = Measure-Command { $answer = Invoke-RestMethod @common -Uri $shadow -Body $body }
$answer
[math]::Round($elapsed.TotalMilliseconds)
$env:OLLAMA_HOST = '127.0.0.1:11435'
ollama ps
Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version
Get-CimInstance Win32_ComputerSystem | Select-Object Model, TotalPhysicalMemory
```

Для синтетического запроса ожидается `status=ok` и `model=qwen2.5:7b`. В `ollama ps` проверьте столбец PROCESSOR. На ПК с NVIDIA объём памяти и GPU также покажет `nvidia-smi`.

Следующий блок запускает десять запросов в отдельных фоновых задачах с общей точкой старта и выводит распределение состояний и задержки.

```powershell
$startAt = [DateTime]::UtcNow.AddSeconds(20).ToString('o')
$jobs = 1..10 | ForEach-Object {
    Start-Job -ArgumentList $shadow, $startAt -ScriptBlock {
        param($url, $startAt)
        $deadline = [DateTimeOffset]::Parse($startAt)
        while ([DateTimeOffset]::UtcNow -lt $deadline) { Start-Sleep -Milliseconds 50 }
        $clock = [Diagnostics.Stopwatch]::StartNew()
        try {
            $answer = Invoke-RestMethod -Uri $url -Method Post -TimeoutSec 130 `
                -ContentType 'application/json' -Body '{"message":"What time does the chat open?"}'
            $state = $answer.status
        } catch {
            $state = 'http_error'
        }
        [pscustomobject]@{ Status = $state; Milliseconds = $clock.ElapsedMilliseconds }
    }
}
$rows = $jobs | Receive-Job -Wait
$jobs | Remove-Job
$rows
$rows | Group-Object Status | Select-Object Name, Count
```

При одновременных запросах часть ответов может иметь `model_busy`. Это ожидаемо при одном слоте модели. Для повторной проверки без интернета перезапустите оба локальных процесса Ollama и API и повторите запросы без команд установки и загрузки весов.

## Подключение MVP

Запустите сайт с существующим `integration/compass-mvp.patch` согласно [README](../README.md#подключение-сайта). Если патч уже применён, запускайте сайт с имеющимися файлами. Перед тестом убедитесь, что бэкенд сайта обращается к базовому `/triage` и создал SQLite БД. Из корня RAG запустите наблюдатель в отдельном терминале.

```powershell
$resultDir = Join-Path $env:LOCALAPPDATA 'Compass-shadow'
New-Item -ItemType Directory -Force -Path $resultDir | Out-Null
py -3.12 .\shadow_observer.py --mvp-db ..\compass-mvp\data\compass.sqlite3 `
    --results-db (Join-Path $resultDir 'shadow-local.sqlite3')
```

Если у сайта задан `COMPASS_DB`, передайте тот же путь в `--mvp-db`. При первом старте наблюдатель сохраняет максимальный существующий ID из `rag_reviews` как начальную границу. После перезапуска с той же БД он берёт по ID готовые реплики выше этой границы и пропускает завершённые. Новая реплика может обработаться, пока более ранняя ждёт повтора. При обновлении схемы существующие результаты и граница сохраняются. У старых результатов число попыток может быть неизвестно.

Состояние в `shadow_jobs` хранит число завершившихся учитываемых попыток, последнюю ошибку и `next_retry_at` в секундах Unix. `model_busy` откладывает запрос на секунду без расхода попытки. Таймауты, временная недоступность и HTTP 5xx допускают до трёх попыток всего с паузами 1 и 3 секунды. Последняя неудача сохраняется в `shadow_reviews` как `retry_exhausted` без уровня, причину показывает `last_error`. `insufficient_context` завершает обработку с `null`.

При отключённом маршруте (HTTP 404) или `misconfigured` наблюдатель пишет причину паузы в журнал и проверяет восстановление раз в секунду. Если процесс остановился во время запроса, результат которого ещё не сохранён, запрос может повториться. Завершённые оценки сохраняются один раз. После сброса, замены или восстановления SQLite сайта используйте новый файл результатов. Восстановление с записью в тот же файл может сохранить его идентификатор.

Подождите сообщения `Shadow observer ready`. Отправьте две синтетические реплики в одном чате. Проверьте, что в SQLite есть обе ID и что результат первой сохранился за первой репликой, даже если вторая пришла раньше оценки. Сравните с базовой оценкой следующей командой из корня RAG. При переопределённом `COMPASS_DB` замените путь в примере.

```powershell
@'
import os
from pathlib import Path
import sqlite3

results = Path(os.environ["LOCALAPPDATA"], "Compass-shadow", "shadow-local.sqlite3").as_uri() + "?mode=ro"
mvp = Path("../compass-mvp/data/compass.sqlite3").resolve().as_uri() + "?mode=ro"
with sqlite3.connect(results, uri=True) as db:
    db.execute("ATTACH DATABASE ? AS live", (mvp,))
    for row in db.execute("""
        SELECT s.message_id, s.ticket_id, r.state, r.level,
               s.status, s.urgency_level, s.duration_ms, j.attempt_count, j.last_error
        FROM shadow_reviews s
        LEFT JOIN shadow_jobs j USING (message_id, ticket_id)
        LEFT JOIN live.rag_reviews r USING (message_id, ticket_id)
        ORDER BY s.message_id
    """):
        print(row)
'@ | py -3.12 -
```

В очереди волонтёра по-прежнему отображается только базовая подсказка о последней реплике. Теневой уровень 4 сам не меняет приоритет и не отправляет уведомление. На видеозаписи или в протоколе проверки зафиксируйте фактические статусы и время.

Проверки восстановления с подменой ответов запускаются командой `python -m unittest discover -s tests -v` из корня RAG. Для проверки с MVP используйте отдельную БД и открытые синтетические реплики. Проверьте, что при таймауте ранней реплики более поздняя может завершиться первой, а при перезапуске с той же БД сохраняются исходные ID и прежние результаты.

## Docker Compose и откат

Compose запускает обе Ollama в отдельных контейнерах и томах. Доступ к API опубликован по loopback. Этот профиль использует CPU по умолчанию. Для проверки GPU на Windows используйте нативный вариант выше.

```powershell
$env:SHADOW_OLLAMA_URL = 'http://shadow-ollama:11434'
docker compose --profile shadow up --build -d
docker compose --profile shadow ps
# После перехода shadow-ollama в healthy
docker compose --profile shadow exec shadow-ollama ollama pull qwen2.5:7b
docker compose logs pull-model
docker compose --profile shadow exec shadow-ollama ollama list
```

После первой загрузки и остановки через `docker compose --profile shadow stop` используйте `docker compose --profile shadow start ollama shadow-ollama rag` для повторного старта без скачивания. Остановите наблюдатель клавишами Ctrl+C, затем очистите настройку shadow и перезапустите RAG. Команда для Compose

```powershell
Remove-Item Env:SHADOW_OLLAMA_URL -ErrorAction SilentlyContinue
docker compose up -d --no-deps --force-recreate rag
docker compose --profile shadow stop shadow-ollama
```

При нативном запуске выполните `Remove-Item Env:SHADOW_OLLAMA_URL -ErrorAction SilentlyContinue` в терминале API и перезапустите Uvicorn той же командой. Убедитесь, что `/v1/shadow/triage` возвращает 404, а `/health` и `/triage` продолжают работать.
