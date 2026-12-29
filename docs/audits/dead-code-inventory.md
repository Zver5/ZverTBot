# Инвентаризация dead code

Дата актуализации: 2026-12-30  
Инструмент исходного сканирования: Vulture 2.16, `--min-confidence 60`.

## Исходный результат

Первичный полный запуск Vulture на commit `ccbb01c849b536a3e8e049e3b475785a65acfaa2` дал:

- 367 статических предупреждений;
- 327 предупреждений в `tests/` (около 89%);
- 40 предупреждений в рабочем коде.

Это исторический baseline, а не актуальное число после исправлений. Предупреждение Vulture не является доказательством dead code: анализ не видит pytest fixture injection, framework callbacks, некоторые публичные exports и использование атрибутов стандартной библиотекой.

Исходный машинный отчёт: artifact `zvertbot-vulture-inventory` в [GitHub Actions run 52606869030](https://github.com/Zver5/ZverTBot/actions/runs/52606869030).

Повторный запуск после всех исправлений, на head этого PR (run [52626765462](https://github.com/Zver5/ZverTBot/actions/runs/52626765462)), показал:

- 335 предупреждений всего;
- 312 предупреждений в тестах;
- 23 предупреждения в рабочем коде.

Снижение с 367 до 335 предупреждений — результат удаления подтверждённых мёртвых helpers и старых exports. Все 23 оставшихся предупреждения в рабочем коде вручную классифицированы как намеренные exports, framework callbacks или настройки стандартной библиотеки; перечень приведён ниже. Остаток в тестах в основном связан с pytest fixtures и mock/framework hooks, а не с неиспользуемыми production функциями.

## Выполненные исправления

Каждая группа изменений была вынесена в отдельную ветку и PR. Все перечисленные PR слиты в `main` после успешных CI/Dead code audit checks.

| PR | Результат |
|---|---|
| #96 | Удалён неиспользуемый `FLOAT_RE` из `services/network/mtr.py`. |
| #97 | Удалён `XRAY_LOG_PATTERN`; актуальный парсер использует `services.xray.access_log`. |
| #98 | Удалён неиспользуемый wrapper `_create_backup()` из cascade applier. |
| #99 | Удалён неиспользуемый `_safe_absolute_path()`; проверка путей уже реализована в валидаторе NaiveProxy. |
| #102 | Удалён `discover_docker_ports()` из passport checker. |
| #103 | Удалён `_cascade_rule_details()`: единственным упоминанием было определение, callback/registration ссылок не найдено. |
| #104 | Удалён неиспользуемый `_save_awg_candidate()`; рабочие AWG операции сохранены. |
| #105 | Удалена неиспользуемая цепочка `has_missing_vpn_config()` / `get_missing_config_protocols()`. |
| #106 | `shutdown_background_tasks()` не удаляли: это нужный lifecycle hook. Он теперь вызывается из `main.py` при завершении бота, включая аварийный путь через вложенный `finally`. |
| #107 | Удалены два неиспользуемых `systemctl show` запроса для backup service/timer из `scripts/check_passport.py`; их результаты не использовались и не отображались. |
| #108 | Удалены четыре неиспользуемые callback-константы и устаревшая запись в callback audit map; актуальный `NAV_CLIENT_BACK_CALLBACK` сохранён. Также удалён superseded test helper `_build_parameter_values()`. |
| #109 | Удалён неиспользуемый `tests/factories.py` и helper `_open_map()`; параметры тестовых stubs/context managers, требуемые сигнатурами, помечены underscore. |
| #110 | Удалён неиспользуемый `XRAY_TRAFFIC_LOG`; активный `XRAY_ACCESS_LOG` не затронут. |
| #111 | Удалён неиспользуемый `remove_naiveproxy_port()`: вызовов, импортов, тестов и документированного package API не найдено. |
| #112 | Удалён неиспользуемый `remove_hysteria_port()` по тем же основаниям. |

## Оставшиеся ожидаемые предупреждения

Следующие элементы намеренно сохранены. Их нельзя удалять только по Vulture output.

### Совместимые конфигурационные exports

- `VPS_STATS_SCRIPT`, `STATS_HTTP_SCRIPT`, `XRAY_TRAFFIC_SCRIPT`, `GEOIP_COLLECT_SCRIPT` — экспортируются через центральный `config.config`; этот модуль явно документирует себя как совместимую точку импорта путей.
- `TMP_DIR` и `AUTH_LOG` — экспортируются через `config`; у них возможны внешние потребители вне Python-кода репозитория.
- `CHEBURCHECK_API_TOKEN` — документированная настройка, экспортируемая через `config`; probe service намеренно читает переменную окружения при запуске проверки.
- `XRAY_TRAFFIC_LOG` — не был частью экспортируемого API и не имел потребителей; удалён в PR #110.

### Framework и стандартная библиотека

- `core/stats_middleware.py`: `update_sensitive`, `update_types`, `post_process_message` — методы middleware-контракта pyTelegramBotAPI.
- `hass/stats/stats-http.py`: `Handler.do_GET` и `log_message` — callbacks `http.server`; `ThreadingTCPServer.daemon_threads` читается `socketserver.ThreadingMixIn`. Неиспользуемый параметр `log_message` нужен для совместимой сигнатуры override.
- `services/ssh_keys.py`: `shlex.shlex.whitespace_split` и `commenters` — настройки lexer, используемые реализацией `shlex`.

### Тестовый код

Большая часть предупреждений в `tests/` — это:
- pytest fixtures, которые внедряются по имени или имеют `autouse=True`;
- параметры fixtures, выполняющих подготовку состояния;
- `mock.side_effect`, используемый библиотекой `unittest.mock`;
- методы `HTMLParser` и контекстных менеджеров, вызываемые framework/base class.

Такие элементы сохранены. Подтверждённые неиспользуемые test helpers были удалены в PR #108 и #109.

## Итог и дальнейший контроль

По исходному списку все подтверждённые локальные dead-code кандидаты в рабочем коде разобраны. Остались ожидаемые статические предупреждения о совместимых exports и framework hooks; они задокументированы выше.

Vulture остаётся диагностическим инструментом, а не автоматическим удалителем. Новые предупреждения следует проверять по тому же правилу: поиск ссылок и динамических вызовов, анализ истории/внешнего API, затем отдельное изменение и полный CI. Не добавлять массовое автоудаление и не считать нулевой Vulture output самоцелью.
