# ZverTBot

> Telegram-бот для управления VPN-инфраструктурой и мониторинга VPS.

![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Tests](https://img.shields.io/badge/tests-pytest-blue)

**ZverTBot** предоставляет единый Telegram-интерфейс для управления VPN-клиентами и серверными сервисами на базе **Xray / VLESS**, **AmneziaWG** и **Hysteria 2**.

Проект объединяет управление VPN-клиентами, привязку Telegram-пользователей, мониторинг сервисов, сетевую диагностику, статистику, резервное копирование и анализ логов.

Отдельный интеграционный контур обеспечивает передачу данных в **Home Assistant** для мониторинга инфраструктуры и отображения состояния VPS на dashboard.

## Возможности

### VPN и управление клиентами
![zvertbot](docs/images/bot.png)

- **Xray / VLESS**
- **AmneziaWG**
- **Hysteria 2** — TLS с IP-сертификатом Let's Encrypt, Salamander и случайным UDP-портом
- создание и удаление VPN-клиентов
- управление клиентскими конфигурациями
- мастер создания и перенастройки серверных VPN-конфигураций
- автоматическая загрузка действующих параметров Xray / VLESS и AmneziaWG при перенастройке
- автоматическое получение и продление короткоживущего IP-сертификата для Hysteria 2
- для VLESS Reality используются текущие порт, SNI, Reality dest и Flow из активного конфига
- защита от неоднозначной перенастройки VLESS: несколько inbound или разные Flow клиентов приводят к отказу вместо подстановки неверных значений
- генерация QR-кодов
- привязка VPN-клиентов к Telegram-пользователям
- просмотр информации и статистики по клиентам


### Мониторинг и диагностика

- контроль состояния системных сервисов
- мониторинг Xray, AmneziaWG и Hysteria 2
- просмотр логов сервисов
- диагностика сетевых соединений
- сетевые инструменты
- проверка IP reputation
- управление и мониторинг Fail2ban
- LLM-анализ логов и диагностика проблем
- просмотр процессов и системного состояния VPS

### Системное управление
![system](docs/images/system.png)

- управление поддерживаемыми системными сервисами
- перезапуск сервисов
- очистка дискового пространства
- резервное копирование
- просмотр системной статистики

### Home Assistant
![system](docs/images/dashboard.png)

- канонический VPS Status через `/vps-status.json`
- мониторинг CPU, RAM, дисков и системных сервисов
- мониторинг Xray, AmneziaWG и Hysteria 2
- состояние VPN-клиентов и сетевых подключений
- накопительный трафик Xray, AmneziaWG и Hysteria 2
- GeoIP-информация по подключениям
- backup и Fail2Ban
- получение данных через существующий локальный SSH-туннель
- Direct SSH с контролируемым backoff при ошибках
- единый Coordinator в Custom Integration без отдельных SSH-запросов от каждой сущности
- отдельная Custom Integration в репозитории `ZverTBot-ha`
- подробная инструкция находится в `docs/HASS.md`.

Интеграция не требует открытия внешнего HTTP-порта VPS для Home Assistant.

### Качество проекта

- централизованный callback router
- централизованная архитектура навигации
- разделение handlers / services / runtime state
- автоматические тесты на базе `pytest`
- статический анализ кода с помощью Ruff

## Архитектура

ZverTBot разделён на несколько уровней ответственности.

Telegram-интерфейс и контур мониторинга Home Assistant являются независимыми потребителями состояния серверной инфраструктуры.

```text
                              ZverTBot
                                 │
                 ┌───────────────┴───────────────┐
                 │                               │
                 ▼                               ▼
        Telegram Interface               Home Assistant
                 │                       Monitoring Layer
                 ▼                               │
        Callback Router                 ┌────────┼────────┐
                 │                      │        │        │
        ┌────────┼────────┐             ▼        ▼        ▼
        ▼        ▼        ▼           VPS      VPN     Network
      Admin   Client   Features         │        │        │
        │        │        │             └────────┼────────┘
        └────────┼────────┘                      │
                 ▼                               ▼
              Services                      Collectors
                 │                               │
        ┌────────┼────────┐                      ▼
        ▼        ▼        ▼                 JSON State
      Xray      AWG   Hysteria  System            │
        │        │        │                     ▼
        └────────┼────────┘                 stats-http
                 │                               │
                 ▼                               ▼
           Runtime State                Home Assistant Dashboard
```
## Основные принципы

- единый callback router
- централизованная навигация
- screen ID отделены от Telegram callback
- navigation history управляется централизованно
- handlers отвечают за Telegram-сценарии
- services содержат основную бизнес-логику
- runtime state отделён от исходного кода
- конфигурация вынесена в отдельный слой
- безопасные Telegram helper-функции используются для критичных Telegram-операций

## Требования

Проект рассчитан на Linux VPS.

### Минимальная проверенная конфигурация VPS

- ОС: Ubuntu 24.04
- Виртуализация: KVM
- Процессор: 1 vCPU (AMD Ryzen 9 3900, до 4.3 GHz на хосте)
- Оперативная память: 1 ГиБ
- Дисковое пространство: 10 ГиБ
- Накопитель: NVMe

Это конфигурация VPS, на которой проверялась работа ZverTBot. Фактические требования зависят от количества VPN-клиентов, нагрузки и включённых дополнительных сервисов.

### Программные требования

- Python 3.12+
- systemd
- Telegram Bot API
- Xray / VLESS — при использовании
- AmneziaWG — при использовании
- Hysteria 2 — при использовании (Certbot 5.4+ для IP-сертификатов)

Дополнительные сервисы и интеграции включаются по необходимости.

## Установка

Создайте Telegram-бота через [@BotFather](https://t.me/BotFather).

### Быстрая установка на VPS из готового релиза

Это рекомендуемый способ установки на новый VPS. Сборка уже подготовлена — клонировать репозиторий и устанавливать Python-зависимости вручную не требуется.

1. Откройте [последний релиз ZverTBot](https://github.com/Zver5/ZverTBot/releases/latest).
2. Скачайте из Assets два файла: `install.sh` и архив `ZverTBot-deploy-<версия>.tar.gz`.
3. Поместите оба файла в один каталог на VPS.
4. Запустите установщик:

    chmod +x install.sh
    sudo ./install.sh

Установщик проверит систему, установит зависимости, создаст окружение, настроит systemd и запустит основные службы ZverTBot.

Дополнительные компоненты устанавливаются только по запросу:

    sudo ./install.sh -xray
    sudo ./install.sh -awg
    sudo ./install.sh -hysteria

Можно передать несколько параметров одновременно:

    sudo ./install.sh -xray -awg
    sudo ./install.sh -xray -awg -hysteria

Для полной установки всех компонентов и дополнительных настроек:

    sudo ./install.sh -all

Ключ включает Xray, AmneziaWG, Hysteria 2, часовой пояс `Europe/Moscow`
и оформление терминала root по варианту `-bashrc2`.
Отдельные параметры по-прежнему можно применять независимо.


Для установки часового пояса Europe/Moscow добавьте ключ `-tm`:

    sudo ./install.sh -tm
    sudo ./install.sh -xray -tm
    sudo ./install.sh -awg -tm
    sudo ./install.sh -hysteria -tm
    sudo ./install.sh -xray -awg -hysteria -tm

Без ключа `-tm` текущий часовой пояс сервера не изменяется.

Для настройки приглашения терминала пользователя root используйте один из ключей:

    sudo ./install.sh -bashrc1
    sudo ./install.sh -bashrc2

Ключи взаимоисключающие. Без них файл `/root/.bashrc` не изменяется.

Перед запуском убедитесь, что оба скачанных файла находятся рядом с `install.sh`: установщик самостоятельно найдёт и распакует deploy-архив.

### Установка из исходного кода

Этот вариант подходит для разработки, тестирования и самостоятельной сборки.

Клонируйте репозиторий:

    git clone https://github.com/Zver5/ZverTBot.git
    cd ZverTBot

Создайте виртуальное окружение и установите зависимости:

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt

Создайте файл конфигурации:

    cp .env.example .env

Заполните параметры окружения, необходимые для конкретного сервера. Секреты и параметры VPS хранятся только в `.env`.

Чтобы собрать установочный пакет из текущего исходного кода, выполните:

    ./deploy/build.sh

Готовые файлы появятся в `deploy/output/`:
- `install.sh` — установщик;
- `ZverTBot-deploy-<версия>.tar.gz` — deploy-архив.

Для установки собранного пакета используйте инструкцию выше: поместите оба файла рядом и запустите `sudo ./install.sh`.

Подробное описание сборки, установки и переноса находится в [docs/DEPLOY.md](docs/DEPLOY.md).

### ☕ Поддержать проект

Если ZverTBot оказался полезен и вы хотите поддержать дальнейшую разработку:

[💙 Поддержать через ЮMoney](https://yoomoney.ru/quickpay/fundraise/button?billNumber=1K06JT2C922.260831)

[💳 Поддержать через PayPal](https://paypal.me/zver78)

## Конфигурация

Секреты и серверные параметры хранятся в `.env` и не должны добавляться в Git.

Шаблон конфигурации:

    .env.example

Дополнительные параметры и их назначение описаны в `.env.example`.

Основной конфигурационный слой:

    config/
    ├── config.py
    ├── paths.py
    ├── secrets.py
    └── __init__.py

## Структура проекта

    ZverTBot/
    ├── config/        # конфигурация
    ├── core/          # router, navigation, state
    ├── data/          # хранилища и статические данные
    ├── deploy/        # installer и systemd
    ├── docs/          # документация
    ├── handlers/      # Telegram handlers
    ├── hass/          # Home Assistant
    ├── services/      # бизнес-логика
    ├── ui/            # клавиатуры и screens
    ├── utils/         # helpers
    ├── scripts/       # вспомогательные scripts
    ├── tests/         # тесты
    ├── main.py
    ├── requirements.txt
    ├── .env.example
    ├── .gitignore
    └── LICENSE

## Тестирование

Полный набор автоматических тестов:

    .venv/bin/python -m pytest -q

Статический анализ:

    .venv/bin/python -m ruff check .

## Безопасность

Не добавляйте в Git:

- `.env`
- Telegram bot tokens
- API keys
- SSH private keys
- runtime state
- production JSON-файлы
- GeoIP database files

## Статус

Проект находится в активной разработке.

Проект предназначен прежде всего для управления собственной VPS/VPN-инфраструктурой, но открыт для изучения, модификации и самостоятельного развёртывания.

## Лицензия

ZverTBot распространяется под лицензией **MIT**.

Полный текст находится в `LICENSE`.

## Автор

**Zver5**
