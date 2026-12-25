"""Admin UI for Xray balancers."""
import html
import secrets
from copy import deepcopy
from telebot import types
from core.access import is_admin
from core.callback_response import CallbackResponse
from services.xray import config_manager
from services.xray.balancer_manager import add_balancer, update_balancer, remove_balancer
from utils.admin_drafts import draft_owner_id, get_owned_draft
from utils.ttl_dict import TTLDict

LIST="xray:balancers"; ADD="xray:balancer:add"; ADD_OK="xray:balancer:add:confirm"
EDIT="xray:balancer:edit:"; EDIT_OK="xray:balancer:edit:confirm"
DELETE="xray:balancer:delete:"; DELETE_OK="xray:balancer:delete_confirm:"
CANCEL="xray:balancer:cancel"
_DRAFTS=TTLDict(ttl=900); _TOKENS={}


def _token(cid, tag):
    token=secrets.token_hex(4); _TOKENS.setdefault(cid,{})[token]=tag; return token


def _cancel_kb():
    kb=types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("❌ Отмена",callback_data=CANCEL))
    return kb


def show_balancers(bot,cid,call,data=None,notice=None):
    if not is_admin(cid): return CallbackResponse("Недостаточно прав",show_alert=True)
    try:
        config=config_manager.load_xray_config(); routing=config.get("routing",{})
        items=routing.get("balancers",[]) if isinstance(routing,dict) else []
        if not isinstance(items,list): raise ValueError("routing.balancers должен быть списком")
    except Exception as error:
        return CallbackResponse(f"Ошибка чтения: {html.escape(str(error))}",show_alert=True)
    _TOKENS[cid]={}; lines=["⚖️ <b>Балансировщики Xray</b>","",
        "Selector выбирает outbound по совпадению префикса."]
    if notice: lines.extend(["",html.escape(notice)])
    kb=types.InlineKeyboardMarkup(row_width=1)
    for i,item in enumerate(items):
        if not isinstance(item,dict) or not isinstance(item.get("tag"),str):
            lines.append(f"⚠️ Некорректная запись #{i+1}"); continue
        tag=item["tag"]; selectors=item.get("selector",[])
        lines.append(f"• <code>{html.escape(tag)}</code> — {html.escape(', '.join(map(str,selectors)))}")
        token=_token(cid,tag)
        kb.add(types.InlineKeyboardButton(f"⚖️ {tag[:32]}",callback_data=f"xray:balancer:view:{token}"))
    kb.add(types.InlineKeyboardButton("➕ Добавить",callback_data=ADD))
    kb.add(types.InlineKeyboardButton("⬅️ К ресурсам Xray",callback_data="xray:resources"))
    bot.edit_message_text("\n".join(lines),cid,call.message.message_id,parse_mode="HTML",reply_markup=kb)
    return CallbackResponse()


def show_balancer(bot,cid,call,data):
    if not is_admin(cid): return CallbackResponse("Недостаточно прав",show_alert=True)
    tag=_TOKENS.get(cid,{}).get(data.removeprefix("xray:balancer:view:"))
    if not tag: return CallbackResponse("Список устарел. Откройте балансировщики заново.",show_alert=True)
    config=config_manager.load_xray_config(); routing=config.get("routing",{})
    items=routing.get("balancers",[]) if isinstance(routing,dict) else []
    matches=[x for x in items if isinstance(x,dict) and x.get("tag")==tag]
    if len(matches)!=1: return CallbackResponse("Балансировщик не найден или tag неоднозначен.",show_alert=True)
    item=matches[0]; rules=routing.get("rules",[])
    refs=[i+1 for i,r in enumerate(rules) if isinstance(r,dict) and r.get("balancerTag")==tag]
    msg=("⚖️ <b>Балансировщик</b>\n\n"
         f"Tag: <code>{html.escape(tag)}</code>\n"
         f"Selector: <code>{html.escape(', '.join(item.get('selector',[])))}</code>\n"
         f"Fallback: <code>{html.escape(str(item.get('fallbackTag') or 'не задан'))}</code>\n"
         f"Используется в routing rules: {len(refs)}")
    kb=types.InlineKeyboardMarkup(row_width=2)
    kb.add(types.InlineKeyboardButton("✏️ Изменить",callback_data=EDIT+_token(cid,tag)),
           types.InlineKeyboardButton("🗑 Удалить",callback_data=DELETE+_token(cid,tag)))
    kb.add(types.InlineKeyboardButton("⬅️ К списку",callback_data=LIST))
    bot.edit_message_text(msg,cid,call.message.message_id,parse_mode="HTML",reply_markup=kb)
    return CallbackResponse()


def _begin(bot,cid,call,op,tag=None):
    config=config_manager.load_xray_config()
    _DRAFTS[cid]={"owner_id":draft_owner_id(call,cid),"operation":op,"tag":tag,"config":deepcopy(config)}
    if op=="add":
        prompt=("Отправьте: <code>tag; selector1, selector2; fallbackTag</code>\n"
                "Пример: <code>pool-eu; eu-, finland-; direct</code>. Без fallback — -.")
    else:
        routing=config.get("routing",{}); item=next(x for x in routing.get("balancers",[]) if isinstance(x,dict) and x.get("tag")==tag)
        prompt=(f"Изменение <code>{html.escape(tag)}</code>. Отправьте: "
                "<code>tag; selector1, selector2; fallbackTag</code>. "
                f"Сейчас selector: <code>{html.escape(', '.join(item.get('selector',[])))}</code>; "
                f"fallback: <code>{html.escape(str(item.get('fallbackTag') or '-'))}</code>. Tag менять нельзя.")
    bot.send_message(cid,prompt,parse_mode="HTML",reply_markup=_cancel_kb())
    bot.register_next_step_handler_by_chat_id(cid,lambda m:_receive(bot,m))
    return CallbackResponse()


def start_add(bot,cid,call,data):
    if not is_admin(cid): return CallbackResponse("Недостаточно прав",show_alert=True)
    return _begin(bot,cid,call,"add")


def start_edit(bot,cid,call,data):
    if not is_admin(cid): return CallbackResponse("Недостаточно прав",show_alert=True)
    tag=_TOKENS.get(cid,{}).get(data.removeprefix(EDIT))
    if not tag: return CallbackResponse("Список устарел.",show_alert=True)
    return _begin(bot,cid,call,"edit",tag)


def _receive(bot,message):
    cid=message.chat.id
    if not is_admin(cid): return
    draft=get_owned_draft(_DRAFTS,cid,message)
    if not draft: return
    try:
        parts=[x.strip() for x in (message.text or "").split(";")]
        if len(parts)!=3: raise ValueError("Нужно три части через точку с запятой")
        tag=draft["tag"] or parts[0]
        if draft["tag"] and parts[0]!=tag: raise ValueError("Tag менять нельзя")
        selector=[x.strip() for x in parts[1].split(",") if x.strip()]
        item={"tag":tag,"selector":selector}
        if parts[2] and parts[2]!="-": item["fallbackTag"]=parts[2]
        draft["replacement"]=item
        kb=types.InlineKeyboardMarkup(row_width=2)
        kb.add(types.InlineKeyboardButton("✅ Применить",callback_data=ADD_OK if draft["operation"]=="add" else EDIT_OK),
               types.InlineKeyboardButton("❌ Отмена",callback_data=CANCEL))
        bot.send_message(cid,
            "🔎 <b>Предпросмотр</b>\n"
            f"Операция: {draft['operation']}\nTag: <code>{html.escape(tag)}</code>\n"
            f"Selector: <code>{html.escape(', '.join(selector))}</code>\n"
            f"Fallback: <code>{html.escape(item.get('fallbackTag') or 'не задан')}</code>\n"
            "Candidate будет проверен Xray до применения.",
            parse_mode="HTML",reply_markup=kb)
    except Exception as error:
        bot.send_message(cid,f"❌ {html.escape(str(error))}. Повторите ввод:",reply_markup=_cancel_kb())
        bot.register_next_step_handler_by_chat_id(cid,lambda m:_receive(bot,m))


def confirm_change(bot,cid,call,data):
    if not is_admin(cid): return CallbackResponse("Недостаточно прав",show_alert=True)
    draft=get_owned_draft(_DRAFTS,cid,call)
    if not draft or "replacement" not in draft: return CallbackResponse("Предпросмотр устарел.",show_alert=True)
    try:
        if draft["operation"]=="add": result=add_balancer(draft["replacement"],expected_config=draft["config"])
        else: result=update_balancer(draft["tag"],draft["replacement"],expected_config=draft["config"])
    except Exception as error: return CallbackResponse(f"Не применено: {html.escape(str(error))}",show_alert=True)
    _DRAFTS.pop(cid,None); bot.clear_step_handler_by_chat_id(cid)
    return show_balancers(bot,cid,call,notice=f"{result['operation']}: {result['tag']}; backup: {result['backup'] or 'не потребовался'}")


def request_delete(bot,cid,call,data):
    if not is_admin(cid): return CallbackResponse("Недостаточно прав",show_alert=True)
    token=data.removeprefix(DELETE); tag=_TOKENS.get(cid,{}).get(token)
    if not tag: return CallbackResponse("Список устарел.",show_alert=True)
    config=config_manager.load_xray_config(); routing=config.get("routing",{})
    refs=[i+1 for i,r in enumerate(routing.get("rules",[])) if isinstance(r,dict) and r.get("balancerTag")==tag]
    if refs: return CallbackResponse("Удаление заблокировано: используется в rules "+", ".join(map(str,refs)),show_alert=True)
    _DRAFTS[cid]={"owner_id":draft_owner_id(call,cid),"operation":"remove","tag":tag,"config":deepcopy(config)}
    kb=types.InlineKeyboardMarkup(row_width=2)
    kb.add(types.InlineKeyboardButton("🗑 Подтвердить",callback_data=DELETE_OK+token),
           types.InlineKeyboardButton("❌ Отмена",callback_data=LIST))
    bot.edit_message_text(f"Удалить <code>{html.escape(tag)}</code>? Конфигурация будет проверена повторно.",cid,call.message.message_id,parse_mode="HTML",reply_markup=kb)
    return CallbackResponse()


def confirm_delete(bot,cid,call,data):
    if not is_admin(cid): return CallbackResponse("Недостаточно прав",show_alert=True)
    draft=get_owned_draft(_DRAFTS,cid,call)
    if not draft or draft.get("operation")!="remove": return CallbackResponse("Предпросмотр удаления устарел.",show_alert=True)
    try: result=remove_balancer(draft["tag"],expected_config=draft["config"])
    except Exception as error: return CallbackResponse(f"Не удалён: {html.escape(str(error))}",show_alert=True)
    _DRAFTS.pop(cid,None)
    return show_balancers(bot,cid,call,notice=f"Удалён {result['tag']}; backup: {result['backup'] or 'не потребовался'}")


def cancel(bot,cid,call,data):
    if not is_admin(cid): return CallbackResponse("Недостаточно прав",show_alert=True)
    if get_owned_draft(_DRAFTS,cid,call) is None: return CallbackResponse("Сессия устарела или чужая.",show_alert=True)
    _DRAFTS.pop(cid,None); bot.clear_step_handler_by_chat_id(cid)
    return show_balancers(bot,cid,call,notice="Операция отменена.")
