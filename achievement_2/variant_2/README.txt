Ачивка 2. Сервис прибавления единицы

client.py → webserver.py → application.py → PostgreSQL.
Прокси передаёт HTTP-запрос приложению. Приложение проверяет число,
а repository.py читает и записывает историю в PostgreSQL.

Запуск

Нужны Python 3.12+ и PostgreSQL. Из этой папки выполните:

  python3 -m venv .venv
  source .venv/bin/activate
  python3 -m pip install -r requirements.txt
  python3 run_local.py --pg-bin /path/to/postgresql/bin

Если postgres, initdb и pg_ctl доступны через PATH, --pg-bin можно опустить.
Порты по умолчанию — 8080 для прокси, 8081 для приложения и 54329 для базы.
Их можно поменять через --web-port, --app-port и --db-port. Данные лежат
в .runtime/data, путь меняется через --runtime. Ctrl-C останавливает
все три сервиса, история сохраняется.

В другом терминале попробуйте:

  python3 client.py 5
  python3 client.py 5
  python3 client.py 4
  python3 client.py 6

На пустой базе коды ответов будут 200, 409, 409, 200. Первый и последний
запросы вернут 6 и 7. Ошибки видны в терминале, где запущен run_local.py.

Что принимает сервер

POST /increment с Content-Type: application/json и телом {"number": 5}.
Успешный ответ — {"result":6}. Request id есть только в строке лога stdout.

  409 DUPLICATE_NUMBER          число уже поступало
  409 PREDECESSOR_OF_PROCESSED  число n + 1 уже обработано
  400 INVALID_INPUT             неверный запрос или число вне диапазона
  503 DATABASE_UNAVAILABLE      база или транзакция недоступна
  502 UPSTREAM_UNAVAILABLE      прокси не может обратиться к приложению

Диапазон — целые числа от 0 до N. По умолчанию N = 1000000, его можно
поменять через --max-number. Верхняя граница для N — 9223372036854775806.
Повтор ранее отклонённого числа тоже считается повтором. Для второй
ошибки учитываются только успешно обработанные числа. Так, после 5
число 4 отклоняется, но 3 можно обработать.

Одно соединение с базой

Все запросы приложения идут через одно общее соединение с PostgreSQL
и выполняются по очереди: под нагрузкой база видит одного клиента,
а не сотню. Проверка /health открывает отдельное короткое соединение,
чтобы очередь запросов не задерживала проверку готовности пода.

Лимит открытых файлов

В контейнере процессу по умолчанию доступно 1024 открытых файла,
а прокси держит два на каждый запрос. Поэтому оба сервера при
запуске поднимают свой мягкий лимит до 65536.

Kubernetes

Манифесты лежат в k8s/: deployment (прокси, приложение и PostgreSQL
в одном поде), service и ingress. Образ собран из этого Dockerfile
и опубликован в Docker Hub: docker.io/p4v31b/achievement-2:latest.
Сервис развёрнут в namespace student-02 и опубликован на порту 80 узла:

  curl -sS -X POST http://172.16.2.41/increment \
    -H 'Content-Type: application/json' -d '{"number":5}'

Нагрузочная проверка (2 процесса, 10000 запросов): 37 секунд,
9912 ответов 200 и 88 ответов 409 PREDECESSOR_OF_PROCESSED,
без дублей и отказов соединения. Те же 10000 запросов, отправленные
10 или 20 процессами сразу (до 2000 одновременных соединений),
проходят так же.

Тесты

  python3 test_integration.py --pg-bin /path/to/postgresql/bin
  python3 test_launcher.py --pg-bin /path/to/postgresql/bin

Проверки запускают отдельные кластеры PostgreSQL. Итоги лежат в
test_results.json и launch_results.json. Подробности работы с историей
и блокировкой — в report.md и report.pdf. Диаграммы — components.puml
и sequence.puml, рядом есть версии в SVG и PNG.
