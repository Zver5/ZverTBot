"""TeleBot callback dispatcher implementation."""

import time

from core.callback_response import CallbackResponse


def register_callback_dispatcher(
    bot,
    *,
    resolve_callback,
    authorize_callback,
    record_stat_action,
    logger,
    safe_answer_callback,
):
    """Register the single callback dispatcher with injectable dependencies."""

    @bot.callback_query_handler(func=lambda call: True)
    def callback_handler(call):
        result = None
        started_at = time.perf_counter()

        try:
            data = call.data
            cid = call.message.chat.id
            logger.debug("callback.received | chat_id=%s | data=%s", cid, data)
            route = resolve_callback(data)

            if route is None:
                logger.debug("callback.unmatched | chat_id=%s | data=%s", cid, data)
                return

            logger.debug(
                "callback.routed | chat_id=%s | data=%s | pattern=%s | access=%s",
                cid, data, route.pattern, route.access.value,
            )
            authorized = authorize_callback(
                cid,
                route,
                data,
                getattr(getattr(call, "from_user", None), "id", None),
                bot,
            )

            if not authorized:
                logger.warning(
                    "callback.denied | chat_id=%s | data=%s | pattern=%s | access=%s",
                    cid, data, route.pattern, route.access.value,
                )
                result = CallbackResponse("❌ Недостаточно прав.")
                return

            result = route.handler(bot, cid, call, data)
            if result is not False:
                try:
                    record_stat_action(route.pattern)
                except Exception:
                    logger.exception(
                        "stats.callback.record_failed | pattern=%s", route.pattern,
                    )

            logger.debug(
                (
                    "callback.completed | chat_id=%s | data=%s | pattern=%s | "
                    "result=%r | elapsed_ms=%.1f"
                ),
                cid, data, route.pattern, result,
                (time.perf_counter() - started_at) * 1000,
            )
            if result is False:
                return False

        except Exception:
            logger.exception(
                "callback.failed | callback_id=%s | data=%r | elapsed_ms=%.1f",
                getattr(call, "id", None), getattr(call, "data", None),
                (time.perf_counter() - started_at) * 1000,
            )
            return False

        finally:
            response = locals().get("result")
            if isinstance(response, CallbackResponse):
                safe_answer_callback(
                    bot, getattr(call, "id", None), response.text, response.show_alert,
                )
            else:
                safe_answer_callback(bot, getattr(call, "id", None))

    return callback_handler
