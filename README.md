# ZverTBot

> Telegram-бот для управления VPN-инфраструктурой и мониторинга VPS.

![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Tests](https://img.shields.io/badge/tests-pytest-blue)

ZverTBot объединяет управление VPN-клиентами и серверными сервисами в одном Telegram-интерфейсе. Поддерживаемые VPN-решения: **Xray / VLESS**, **AmneziaWG** и **Hysteria 2**.

## Возможности

![ZverTBot](docs/images/bot.png)

- Создание, удаление и обслуживание VPN-клиентов; QR-коды и привязка клиентов к Telegram-пользователям.
- Настройка серверных VPN-компонентов и проверка готовности их конфигураций.
- Управление системными сервисами, просмотр логов и состояния VPS.
- Сетевая диагностика, Fail2ban, проверка IP reputation.
- Статистика и резервное копирование.
- Анализ логов с помощью LLM.

![System management](docs/images/system.png)

## Home Assistant

![Home Assistant dashboard](docs/images/dashboard.png)

Отдельная интеграция Home Assistant получает подготовленный VPS Status и отображает состояние VPS, сервисов и VPN-инфраструктуры. Интеграция поддерживается в отдельном репозитории: [ZverTBot-ha](https://github.com/Zver5/ZverTBot-ha).

Настройка подключения, установка и диагностика описаны в [документации Home Assistant](docs/HASS.md).

## Установка

Требования: Linux VPS на Ubuntu 24.04, Python 3.12+ и systemd. Для работы Telegram-интерфейса нужен токен бота от [@BotFather](https://t.me/BotFather).

**Рекомендуемый способ — готовый релиз:**

1. Откройте [последний релиз](https://github.com/Zver5/ZverTBot/releases/latest).
2. Скачайте `install.sh` и архив `ZverTBot-deploy-<версия>.tar.gz`.
3. Поместите оба файла в один каталог на VPS и выполните:

```bash
chmod +x install.sh
sudo ./install.sh
```

VPN-компоненты устанавливаются по необходимости:

```bash
sudo ./install.sh -xray -awg -hysteria
```

Полный список параметров установщика, сборка архива, конфигурация и перенос VPS описаны в [DEPLOY.md](docs/DEPLOY.md).

Для разработки и сборки из исходного кода:

```bash
git clone https://github.com/Zver5/ZverTBot.git
cd ZverTBot
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```

Заполните необходимые параметры в `.env`. Сборка установочного пакета выполняется командой `./deploy/build.sh`.

## Разработка и проверки

Тесты:

```bash
.venv/bin/python -m pytest -q
```

Статический анализ:

```bash
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

## Конфигурация и безопасность

- Параметры окружения задаются в `.env`; шаблон находится в `.env.example`.
- Не добавляйте в Git токены, API-ключи, приватные SSH-ключи, runtime-данные и рабочие конфигурации серверов.
- Установка VPN-программы не заменяет настройку серверной конфигурации и проверку её готовности.

## Поддержать проект

[ЮMoney](https://yoomoney.ru/quickpay/fundraise/button?billNumber=1K06JT2C922.260831) · [PayPal](https://paypal.me/zver78)

## Лицензия

[MIT](LICENSE).

Автор: **Zver5**.
