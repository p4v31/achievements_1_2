# Ачивки 1 и 2, вариант 2

## Ачивка 1. Таймеры на ATmega8

Два таймера отправляют через USART строки ping и pong. Через тот же порт можно поменять интервалы и строки или перезапустить таймеры.

Исходник, прошивка, отчёт и проверка — в `achievement_1/variant_2/`, описание команд и запуска — в `achievement_1/variant_2/README.txt`.

## Ачивка 2. Сервис прибавления единицы

Клиент отправляет число, сервер прибавляет к нему единицу. История запросов хранится в PostgreSQL. Повтор числа и случай, когда уже обработано следующее число, дают ошибку 409.

Всё лежит в `achievement_2/variant_2/`:

| Файлы | Что это |
|---|---|
| `application.py`, `repository.py`, `webserver.py` | сервис: прокси, приложение, работа с PostgreSQL |
| `Dockerfile`, `.dockerignore` | сборка образа |
| `k8s/deployment.yaml`, `k8s/service.yaml`, `k8s/ingress.yaml` | развёртывание в Kubernetes |
| `components.puml`, `sequence.puml` и версии SVG, PNG | диаграммы компонентов и последовательности |
| `test_integration.py`, `test_launcher.py`, `run_local.py` | тесты и локальный запуск |
| `README.txt`, `report.md`, `report.pdf` | описание и отчёт |

Образ: `docker.io/p4v31b/achievement-2:latest` в Docker Hub.

Сервис развёрнут в кластере в namespace `student-02` и доступен на порту 80 узла:

```sh
curl -sS -X POST http://172.16.2.41/increment -H 'Content-Type: application/json' -d '{"number":5}'
# {"result":6}
```

Нагрузочная проверка: 2 процесса, 10000 одновременных запросов за 37 секунд — 9912 ответов 200 и 88 ответов 409 PREDECESSOR_OF_PROCESSED, без дублей и отказов соединения. Те же 10000 запросов от 10 и 20 процессов проходят так же.
