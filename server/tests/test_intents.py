"""Regressão: comandos de voz em português (o que o Jorge entende sem IA)."""
import asyncio
from datetime import datetime, timedelta

import pytest

from app import agenda, cronometro, db, intents, lists, notes


def parse(text):
    return asyncio.run(intents.parse(text, None))


# ---------------------------------------------------------------- números por extenso

@pytest.mark.parametrize("text,expected", [
    ("sete e meia", "7 e meia"),
    ("vinte e cinco minutos", "25 minutos"),
    ("quinze", "15"),
    ("uma hora", "1 hora"),
    ("cinquenta e nove", "59"),
])
def test_words_to_digits(text, expected):
    assert intents.words_to_digits(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("as 7", (7, 0)), ("7:30", (7, 30)), ("7h15", (7, 15)), ("7 e meia", (7, 30)),
    ("7 horas e 45 minutos", (7, 45)), ("meio dia", (12, 0)), ("meia noite", (0, 0)),
    ("as 3 da tarde", (15, 0)), ("as 9 da noite", (21, 0)), ("as 12 da noite", (0, 0)),
    ("as 6 da manha", (6, 0)), ("sem horario", None), ("as 25", None),
])
def test_find_time(text, expected):
    assert intents.find_time(text) == expected


@pytest.mark.parametrize("text,seconds", [
    ("10 minutos", 600), ("1 hora e meia", 5400), ("meia hora", 1800), ("30 segundos", 30),
    ("2 horas e 15 minutos", 8100), ("nada", 0),
])
def test_find_duration(text, seconds):
    assert intents.find_duration(text) == seconds


# ---------------------------------------------------------------- hora, data, parar

def test_time_and_date(clean_db):
    assert parse("que horas são").reply.startswith("São ")
    assert parse("que dia é hoje").reply.startswith("Hoje é ")


@pytest.mark.parametrize("text", ["para", "pare", "cancela", "obrigado", "esquece"])
def test_stop_words(clean_db, text):
    r = parse(text)
    assert r.reply == "" and r.actions == {"stop": True}


# ---------------------------------------------------------------- alarmes e timers

def test_alarm_wake_me(clean_db):
    r = parse("me acorda às sete e meia")
    assert "alarme" in r.reply and "7 e 30" in r.reply
    alarm = agenda.list_alarms()[0]
    assert alarm["time"] == "07:30" and alarm["days"] == [] and alarm["enabled"]


def test_alarm_weekdays(clean_db):
    r = parse("alarme às seis da manhã nos dias de semana")
    assert "dias de semana" in r.reply
    assert agenda.list_alarms()[0]["days"] == [0, 1, 2, 3, 4]


def test_alarm_every_day_and_tomorrow(clean_db):
    parse("alarme às 6 todos os dias")
    assert agenda.list_alarms()[0]["days"] == list(range(7))
    r = parse("alarme amanhã às 7")
    assert "amanhã" in r.reply


def test_alarm_specific_weekday_is_one_shot(clean_db):
    parse("alarme na sexta às nove da noite")
    alarm = agenda.list_alarms()[0]
    assert alarm["days"] == [] and datetime.fromisoformat(alarm["next_fire"]).weekday() == 4
    assert alarm["time"] == "21:00"


def test_timer_and_reminder_with_label(clean_db):
    assert "5 minutos" in parse("timer de cinco minutos").reply
    r = parse("me lembra de tirar o bolo do forno em vinte minutos")
    assert "tirar o bolo do forno" in r.reply
    timers = [a for a in agenda.list_alarms() if a["kind"] == "timer"]
    assert len(timers) == 2 and any(t["label"] == "tirar o bolo do forno" for t in timers)


def test_list_and_cancel_alarms(clean_db):
    parse("alarme às 7")
    parse("alarme às 8")
    assert "2 alarmes" in parse("quais alarmes eu tenho").reply
    assert "desativei o alarme das 7" in parse("cancela o alarme das sete").reply.replace(" horas", "")
    parse("cancela todos os alarmes")
    assert agenda.list_alarms(only_enabled=True) == []


def test_cancel_with_no_alarms(clean_db):
    assert "não tem" in parse("cancela o alarme").reply


# ---------------------------------------------------------------- cronômetro

def test_stopwatch_flow(clean_db):
    assert parse("inicia o cronômetro").reply == "Cronômetro iniciado."
    assert "já está rodando" in parse("inicia o cronômetro").reply
    assert "Cronômetro parado em" in parse("para o cronômetro").reply
    assert parse("zera o cronômetro").reply == "Cronômetro zerado."
    assert cronometro.elapsed() == 0


def test_stopwatch_with_duration_is_timer(clean_db):
    assert "Timer de 10 minutos" in parse("cronômetro de dez minutos").reply


def test_spoken_duration():
    assert cronometro.spoken(65) == "1 minuto e 5 segundos"
    assert cronometro.spoken(3600 + 120 + 1) == "1 hora, 2 minutos e 1 segundo"
    assert cronometro.spoken(0) == "0 segundos"


# ---------------------------------------------------------------- volume

@pytest.mark.parametrize("text,actions", [
    ("volume cinquenta", {"volume": 50}), ("volume 150", {"volume": 100}),
    ("aumenta o volume", {"volume_delta": 15}), ("abaixa o volume", {"volume_delta": -15}),
])
def test_volume(clean_db, text, actions):
    assert parse(text).actions == actions


# ---------------------------------------------------------------- clima

def test_weather_default_city(clean_db):
    r = parse("previsão do tempo")
    assert "Campinas" in r.reply and "24 graus" in r.reply


def test_weather_city_and_day(clean_db):
    r = parse("como está o tempo em São Paulo amanhã")
    assert "Amanhã em São Paulo" in r.reply and "70%" in r.reply


def test_weather_weekend_city_not_confused(clean_db):
    r = parse("previsão para o fim de semana em Ribeirão Preto")
    assert "Ribeirão Preto" in r.reply


def test_weather_unknown_city(clean_db):
    assert "Não encontrei a cidade" in parse("previsão do tempo em cidade inexistente").reply


# ---------------------------------------------------------------- listas e notas

def test_lists_add_show_remove(clean_db):
    assert "leite, ovos e pão" in parse("adiciona leite, ovos e pão na lista de compras").reply
    assert "Isso já está" in parse("adiciona leite na lista de compras").reply
    assert "leite" in parse("o que tem na lista de compras").reply
    assert "Tirei ovos" in parse("tira ovos da lista de compras").reply
    assert "Tirei leite" in parse("já comprei leite").reply
    assert [i["text"] for i in lists.items("compras")] == ["pão"]


def test_lists_shortcuts(clean_db):
    parse("acabou o café")
    parse("preciso comprar detergente")
    assert {i["text"] for i in lists.items("compras")} == {"café", "detergente"}
    parse("anota estudar para a prova")
    parse("anota que preciso pagar a luz")
    assert len(lists.items("afazeres")) == 2


def test_custom_list(clean_db):
    assert "viagem" in parse("cria uma lista chamada viagem").reply
    parse("adiciona protetor solar na lista de viagem")
    assert lists.items("viagem")[0]["text"] == "protetor solar"
    assert "viagem" in parse("quais listas eu tenho").reply


def test_notes_remember_and_forget(clean_db):
    assert parse("lembra que a vaga do carro é a 32").reply == "Ok, vou lembrar disso."
    assert "vaga do carro é a 32" in parse("o que você lembra sobre o carro").reply
    assert parse("esquece a nota sobre o carro").reply == "Pronto, esqueci."
    assert notes.all_notes() == []


# ---------------------------------------------------------------- música, anúncio, resumo

@pytest.mark.parametrize("text,cmd", [
    ("toca Racionais", {"cmd": "play", "query": "racionais"}),
    ("para a música", {"cmd": "stop"}),
    ("pausa", {"cmd": "pause"}),
    ("continua", {"cmd": "resume"}),
    ("próxima", {"cmd": "next"}),
    ("o que está tocando", {"cmd": "now"}),
])
def test_music_commands(clean_db, text, cmd):
    assert parse(text).actions["music"] == cmd


def test_music_sleep_timer(clean_db):
    assert parse("desliga a música em 30 minutos").actions["music"] == {"cmd": "sleep", "seconds": 1800}
    play = parse("toca jazz por 20 minutos").actions["music"]
    assert play["query"] == "jazz" and play["sleep"] == 1200


def test_coloca_without_music_word_is_not_music(clean_db):
    r = parse("coloca um alarme às 7")
    assert "music" not in r.actions and "alarme" in r.reply


def test_announce(clean_db):
    assert parse("avisa todo mundo que o jantar está pronto").actions == {"announce": "O jantar está pronto"}


def test_briefing_triggers(clean_db):
    assert parse("bom dia").actions == {"briefing": True}
    assert parse("como está meu dia").actions == {"briefing": True}


def test_agenda_today_empty(clean_db):
    assert "não tem nenhum compromisso" in parse("o que tenho na agenda hoje").reply


def test_unknown_goes_to_ai(clean_db):
    assert parse("quem descobriu o Brasil") is None


# ---------------------------------------------------------------- agenda (regras)

def test_compute_next_recurring_skips_days():
    monday = datetime(2030, 1, 7, 10, 0, tzinfo=db.tz())  # segunda
    nxt = agenda.compute_next("07:00", [5, 6], monday)    # só fim de semana
    assert nxt.weekday() == 5 and nxt.hour == 7


def test_compute_next_same_day_later():
    now = datetime(2030, 1, 7, 6, 0, tzinfo=db.tz())
    assert agenda.compute_next("07:00", [], now) == now.replace(hour=7)


def test_alarm_schedule_for_esp32(clean_db):
    agenda.create_alarm("07:00", list(range(7)), "todo dia")
    agenda.create_timer(60, "bolo")
    items = agenda.alarm_schedule(hours=48)
    assert len(items) >= 3 and items == sorted(items, key=lambda x: x["at"])
    assert all(set(i) == {"id", "at", "kind", "device_id"} for i in items)


def test_timer_fires_and_is_removed(clean_db):
    timer = agenda.create_timer(1, "teste")
    due = agenda.due_alarms(db.now() + timedelta(seconds=2))
    assert [a["id"] for a in due] == [timer["id"]]
    agenda.mark_fired(due[0], db.now())
    assert agenda.list_alarms() == []


def test_invalid_alarm_rejected(clean_db):
    with pytest.raises(ValueError):
        agenda.create_alarm("25:00")
    with pytest.raises(ValueError):
        agenda.create_timer(0)
