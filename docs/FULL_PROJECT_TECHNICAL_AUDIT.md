# ZverTBot — полный технический аудит проекта

**Базовая ревизия:** `main`, commit `1e3b3035d9becb80441eb82eb86f15890d028a86`, версия приложения `2.1.0`.
**Ветка документа:** `refactor/dead-code-architecture-audit`.
**Назначение:** архитектурный, эксплуатационный, security и dead-code аудит репозитория; это доклад и план работ, а не разрешение на массовое удаление или переписывание.

## 1. Объём обследования

На базовом commit дерево репозитория содержит:

- 423 отслеживаемых файла;
- 369 Python-файлов: 185 файлов production-кода и 184 файла в `tests/`;
- 95 файлов в `services/`, 34 в `handlers/`, 21 в `core/`;
- 27 файлов deploy/installer/systemd;
- 3 GitHub Actions workflow.

Проверены дерево проекта и распределение модулей, entrypoint и startup, callback registry/dispatcher/access, навигация, основные VPN и cascade service layers, конфигурационные транзакции и журналы восстановления, хранилища, мониторинг, тестовые аудиты, CI/release, deploy packaging, systemd templates и документация. Отдельно проверены самые крупные модули и потенциальные точки привилегированного выполнения.

**Граница достоверности:** это repository-wide статический аудит структуры и критичных контуров, но не динамический аудит работающего VPS и не доказательство отсутствия каждого неиспользуемого символа во всех 185 production-файлах. В частности, отсутствие прямого Python-вызова не трактуется как dead code, пока не проверены callback strings, import side effects, CLI, systemd, installer и внешние compatibility imports. Подтверждённые находки отделены от кандидатов.

## 2. Краткий вывод

Проект уже имеет зрелые инженерные элементы: транзакционное применение Xray-конфигурации с backup/rollback, блокировки файлового хранилища, durable journals для критичных операций, централизованный callback registry, hash-locked dependencies, CI с полной тестовой прогонкой и проверку содержимого deploy-архива.

Основная проблема сейчас не в отсутствии архитектуры, а в её неравномерности: критичные сервисные контуры уже хорошо защищены, но Telegram handlers и некоторые service modules остаются слишком крупными и смешивают разные уровни ответственности. Самые важные риски — привилегии systemd и write-permissions в CI для pull request. Самый большой архитектурный выигрыш даст последовательное разделение cascade, client lifecycle и monitoring без изменения публичных callback/service entry points.

## 3. Приоритетные находки

### P1 — CI job выдаёт write-доступ во время обработки pull request

**Файлы:** `.github/workflows/ci.yml`, job `dependency-lock`.

Job явно запрашивает `permissions: contents: write`, выполняется в общем CI workflow и checkout-ит код PR. Внутри запускаются `pip-compile` и pip dry-run по зависимостям, которые задаются файлами репозитория. Условие, ограничивающее автоматический push только веткой `deps/pin-and-split-python-dependencies`, ограничивает лишь последний шаг; оно не ограничивает выданные job права и выполнение предыдущих шагов.

Это лишняя поверхность риска: PR workflow исполняет изменяемый код и dependency metadata, одновременно имея write-capable GitHub token/checkout credentials. Для CI обычного PR write-доступ не нужен.

**Рекомендация:**
1. Оставить все jobs, выполняющиеся на `pull_request`, с `contents: read`.
2. Разделить проверку lock-файлов и запись lock-файлов в Git.
3. Автоматическую запись выполнять отдельным доверенным процессом с узким условием и минимальным набором команд; не запускать в job с write token произвольные build hooks/dependency resolution из PR.
4. Проверить, что checkout не сохраняет write-capable credentials в рабочем окружении PR job.

**Приоритет:** исправить до дальнейшего расширения автоматизации CI. Не менять permissions вслепую: сначала сохранить текущий механизм генерации lock-файлов и проверить все сценарии PR/push.

### P1 — Telegram bot и VPS monitor работают от root

**Файлы:** `deploy/botinstaller/systemd/core/zvertbot.service`, `deploy/botinstaller/systemd/core/zvertbot-vps-monitor.service`.

Оба unit задают `User=root`. Это даёт процессу бота и отдельному monitor runner полный root-контекст. Для управления VPN, systemd и firewall root-права сейчас объяснимы, но Telegram bot — постоянно доступная внешняя точка входа. Ошибка в handler, зависимость или компрометация процесса в таком режиме имеет максимальный радиус воздействия.

**Рекомендация:** целевая архитектура — непривилегированный пользователь приложения плюс узкий привилегированный слой для конкретных операций: allowlisted helper-команды, отдельные systemd units/oneshot helpers или тщательно ограниченный polkit/sudoers. Не выдавать приложению общий sudo. Разделять bot и монитор по минимально необходимым правам. Это отдельная миграция с проверкой всех файлов, каталогов, сокетов, systemd-команд и VPN-интеграций; простая замена `User=root` на `User=zvertbot` сломает часть функций.

**Приоритет:** высокий security backlog; делать отдельным проектом с тестовым VPS и rollback.

### P2 — Версия документации отстаёт от приложения

**Файлы:** `config/config.py`, `README.md`, `docs/DEPLOY.md`.

Фактическая версия приложения — `2.1.0`. README badge показывает `2.0.4`, а руководство по развёртыванию озаглавлено `ZverTBot 2.0.0`. Это подтверждённый documentation drift: пользователь может ориентироваться на неверную версию инструкции.

**Рекомендация:** убрать вручную поддерживаемые version badges либо автоматически проверять их в CI; обновить заголовок DEPLOY guide и явно пометить версию/дату актуализации. Добавить тест/CI check, который сверяет единственные version sources с README/docs.

### P2 — Смешение service и Telegram presentation в клиентском контуре

**Файл:** `services/client_service.py`.

Модуль заявлен как service/business logic, но импортирует `telebot.types`, `core.navigation` и содержит функции, связанные с представлением/доставкой клиентских данных. Это связывает жизненный цикл клиентов и Telegram UI. Такой модуль сложнее тестировать независимо от Telegram, переиспользовать из CLI/других интерфейсов и менять без побочных эффектов.

**Рекомендация:** разделить постепенно:
- domain/application service: операции add/delete/rename, протокольные изменения, metadata/history;
- delivery/presentation adapter: Telegram document/message/keyboard generation;
- protocol adapters: Xray, AWG, Hysteria, NaiveProxy.

Существующие публичные функции оставить фасадом на время миграции. Не переносить всё одним большим PR.

### P2 — Слишком крупные модули концентрируют несколько зон ответственности

Подтверждённые крупные файлы по текущей структуре:

| Файл | Размер по строкам | Что разделять |
|---|---:|---|
| `handlers/admin/cascade.py` | ~2 492 | node management, chain/outbound management, client routing, connection flows, Telegram presentation |
| `handlers/admin/cascade_wizard.py` | ~1 760 | wizard state/lifecycle, input validation, presentation, operation orchestration |
| `services/vps_monitor.py` | ~1 031 | subsystem probes, health classification, aggregation |
| `handlers/admin/management.py` | ~1 015 | service control, logs, backups, reports, cleanup, AI diagnosis |
| `services/vpn_server_setup.py` | ~1 004 | Xray provisioning, AWG provisioning, shared preflight/command primitives |
| `services/client_service.py` | ~984 | protocol lifecycle, metadata/history, Telegram delivery |
| `services/xray/config_manager.py` | ~784 | parsing, validation/readiness, config transformations and persistence |
| `services/stats.py` | ~616 | data aggregation/adaptation vs Telegram-formatted output |

Размер сам по себе не доказывает плохое качество. Риск — в высокой связанности и сложности безопасного изменения. Разделять по ответственности и зависимостям, а не по произвольному числу строк.

### P2 — Callback audit имеет два разных уровня строгости

**Файлы:** `core/callback_checker.py`, `main.py`, `tests/test_callback_keyboard_audit.py`, `tests/test_callback_orphans.py`, `tests/test_callback_registry_coverage.py`.

Положительное: есть централизованный exact/prefix registry, проверка уникальности маршрутов, приоритет более специфичных prefix, тесты keyboard callback coverage и AST-аудит callback_data.

Но orphan-аудит в `test_callback_orphans.py` явно диагностический: оба теста заканчиваются `assert True`, даже если найдены orphan exact/prefix routes. В `test_callback_registry_coverage.py` есть `test_callback_count`, который также содержит только `assert True`. Это не регрессионные проверки и создаёт впечатление более строгого контроля, чем фактически есть.

В runtime `main.py` вызывает `check_callbacks()`, но не проверяет возвращаемое значение. Поэтому эта проверка пишет warning, но сама по себе не блокирует запуск. При этом отдельный AST keyboard audit в pytest действительно может завершить CI ошибкой при нераспознанном callback_data.

**Рекомендация:**
1. Удалить пустой `test_callback_count` либо заменить реальной проверкой количества/контракта.
2. Перевести orphan diagnostics в отдельный отчёт с явным allowlist/классификацией legacy маршрутов.
3. Для новых callback требовать строгого покрытия в CI; существующие orphan-кандидаты не удалять автоматически.
4. Уточнить в логах, является ли runtime callback scan предупреждением или обязательным health gate.

### P2 — Регистрация обработчиков зависит от импортных побочных эффектов

**Файлы:** `main.py`, `core/handler_loader.py`, `core/callback_routes/*.py`, `handlers/navigation_registry.py`.

`HANDLER_MODULES` в loader содержит только `handlers.commands` и `handlers.admin.tickets`. Значительная часть остальных handlers попадает в память через импорты из callback route declarations и navigation registry. Это работает, но bootstrap приложения распределён между несколькими импортными графами; добавление нового handler требует понимать не только loader, но и callback registry/navigation imports.

**Рекомендация:** сделать явную композицию startup: отдельные функции регистрации command handlers, callback routes и navigation screens. Сохранить текущие route declarations и стабильные entry points; не пытаться заменить их новым framework.

### P2 — Callback constants распределены между двумя модулями

**Файлы:** `core/navigation.py`, `core/callback_prefixes.py`.

В `core/navigation.py` одновременно находятся большой набор callback constants и реализация screen registry/navigation stack. Часть динамических префиксов вынесена в `core/callback_prefixes.py`. Такое разделение не обязательно ошибочно, но источник истины для callback protocol распределён по двум модулям.

**Рекомендация:** постепенно выделить callback vocabulary/namespace по feature areas, сохраняя импортные фасады. Сначала добавить contract test, который подтверждает уникальность и согласованность значений; затем переносить группы констант без массового rename.

### P3 — Устаревающее глобальное исключение Ruff

**Файлы:** `ruff.toml`, compatibility adapters в `services/cascade/`.

В конфигурации Ruff глобально игнорируется `F403` (wildcard imports). В базовом `main` такие импорты находились в двух cascade compatibility adapters; PR #47 заменяет их явными экспортами. После принятия этого изменения глобальное исключение можно убрать, чтобы новые wildcard imports снова обнаруживались lint-проверкой. Перед удалением suppression нужно прогнать Ruff на всей ветке, чтобы не маскировать иные намеренные случаи.

### P3 — Кандидаты на dead code, но не подтверждённые удаления

| Кандидат | Что обнаружено | Решение |
|---|---|---|
| `services/vps_status_cli.py` | Внутренний потребитель — его тест; installer/systemd/docs references не обнаружены. CLI запускается как `python -m services.vps_status_cli`. | Оставить и документировать как operator CLI либо удалить вместе с тестом после решения, что CLI не поддерживается. |
| `services/cascade/routing_policy.py` и `routing_policy_applier.py` | Внутренних call sites не обнаружено; модули объявляют backward compatibility. | Не удалять до проверки внешних импортов/периода deprecation. В PR #47 wildcard exports заменены явными. |
| Orphan callback routes | Тест печатает кандидатов, но не классифицирует и не падает. Динамические callback могут не находиться простым поиском. | Только ручная классификация по route, UI, внешним старым сообщениям и callback history. |
| `scripts/check_passport.py` | Это не dead code: `handlers/features/passport_check.py` запускает его как subprocess и выдаёт полный отчёт администратору. | Сохранить. Проверять его контракт совместно с handler, timeout, report-path validation и коды возврата; не удалять как неиспользуемый. |

Ни один из этих пунктов не является основанием для безусловного удаления.

## 4. Сильные стороны, которые нужно сохранить

1. **Xray config transaction** — `services/xray/config_transaction.py`: stale-config guard, backup, write, service-state verification, listener checks, commit callback и rollback. Это правильная точка контроля для изменений Xray.
2. **Хранилище** — `data/storage.py`: sidecar flock locks, atomic replace, fsync файла и директории, сохранение повреждённого JSON перед ошибкой.
3. **Журналы критичных операций** — `services/client_delete_journal.py` и `services/cascade/recovery_journal.py`: durable phases/recovery вместо надежды на успешное завершение длинной последовательности операций.
4. **Callback registry** — exact/prefix separation, duplicate pattern rejection, specificity ordering, access policy separation.
5. **Security tests/deploy validation** — архив проверяется на секреты, runtime files и dev artifacts; Caddy build проверяется в CI.
6. **Dependencies** — requirements declarations отделены от hash-locked lock files; CI проверяет воспроизводимость.
7. **VPN protocol boundaries** — Xray, AWG, Hysteria и NaiveProxy уже имеют отдельные service subpackages; дальнейшее разделение должно усиливать эту границу, а не создавать общий универсальный модуль с множеством условных веток.

## 5. Рекомендуемый план исправлений

### Этап 1 — Безопасность и контроль качества
1. Убрать write permissions из обычного PR CI и вынести lock-file write automation в доверенный контур.
2. Подготовить отдельный проект privilege separation для bot/monitor systemd units.
3. Исправить version drift README/docs.
4. Убрать no-op tests и сделать orphan callback отчёт осмысленным.

### Этап 2 — Cascade architecture
1. Составить карту функций, callback entry points, state stores и service dependencies двух cascade handlers.
2. Отделить Telegram presentation от use-case orchestration.
3. Оставить существующие callback handlers как тонкие adapters.
4. Переносить по одному use case, с characterization/regression tests на каждый сценарий.

### Этап 3 — Client lifecycle
1. Выделить protocol operations из `services/client_service.py`.
2. Отделить Telegram delivery/formatting.
3. Сохранить единый orchestrator для cross-protocol invariants (username uniqueness, metadata, journaled delete).
4. Проверить параллельные операции, rollback и повторное восстановление после crash.

### Этап 4 — Monitoring и management
1. Разделить probes по subsystem и оставить единый aggregator.
2. Убрать Telegram message formatting из monitor state/probe logic.
3. Разделить admin management handler на service control, backup, logs, stats и diagnostics adapters.

### Этап 5 — Dead-code cleanup
1. Получить список orphan exact/prefix routes из отдельного отчёта.
2. Классифицировать каждый маршрут: active, legacy-message compatibility, external, genuinely unused.
3. Удалять только подтверждённые кандидаты отдельными маленькими PR с тестом replacement path.
4. После явных exports в cascade adapters удалить глобальный F403 suppression, если полный Ruff прогон остаётся чистым; остальные suppressions проверять отдельно.

## 6. Что не следует делать

- Не удалять модуль из-за нулевого числа обычных Python imports: callback и systemd entry points могут быть динамическими.
- Не переписывать cascade целиком одним PR.
- Не менять одновременно callback payloads, handlers и keyboard UI.
- Не объединять четыре VPN protocol implementations в один большой service.
- Не переводить systemd на непривилегированного пользователя без карты файловых прав и привилегированных операций.
- Не ослаблять транзакции, журналы восстановления и atomic storage ради сокращения кода.
- Не считать зелёный pytest доказательством безопасности runtime privileges или CI token permissions.

## 7. Статус проверок и границы текущего результата

На базовом `main` зафиксирована версия `2.1.0`. Для ветки аудита PR #47 GitHub Actions run `52360734964` завершился успешно: Ruff, compileall, полный pytest (**3108 passed**), dependency lock verification, deployment package integrity и NaiveProxy Caddy validation.

PR #47 остаётся открытым и не слитым. Его кодовые изменения ограничены явными exports в cascade compatibility adapters и тестами на эти exports. Доклад не меняет `main`, релиз и VPS.

**Итог:** проект не нуждается в тотальной переписи. Нужны два security hardening проекта и последовательное разделение нескольких перегруженных модулей при сохранении текущих стабильных интерфейсов. Удаление кода должно идти после доказательства, а не до него.
