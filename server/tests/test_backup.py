"""Backup e restauração: ida e volta, segredos cifrados, arquivo alterado, validação e reset de fábrica."""
import asyncio
import copy
import json

import pytest

from app import agenda, backup, db, factory, lists, notes

PASSWORD = "senha-do-backup-123"


@pytest.fixture
def filled(clean_db):
    db.update_settings({"assistant_name": "Jorgão", "weather_city": "Santos", "night_volume": 10,
                        "llm_api_key": "sk-segredo-llm", "telegram_token": "123:abc"})
    db.save_device("esp-sala", {"name": "Sala", "volume": 40})
    agenda.create_alarm("07:30", days=[0, 1, 2, 3, 4], label="trabalho")
    compras = next(lst for lst in lists.all_lists() if lst["name"] == "compras")
    lists.add_item_by_id(compras["id"], "café")
    notes.add("senha do wi-fi da vó fica na geladeira")
    return None


def _clear_everything():
    for table in ("settings", "alarms", "events", "devices", "notes", "list_items"):
        db.execute(f"DELETE FROM {table}")


def _summary():
    return {"name": db.get_setting("assistant_name"), "llm": db.get_setting("llm_api_key"),
            "device": db.get_device("esp-sala")["name"], "alarms": len(agenda.list_alarms()),
            "notes": [n["text"] for n in notes.all_notes()],
            "items": [i["text"] for lst in lists.all_lists() for i in lst["items"]]}


def test_roundtrip_with_password_restores_everything(filled):
    before = _summary()
    doc = backup.export_backup(PASSWORD)
    _clear_everything()
    backup.restore(json.loads(json.dumps(doc)), PASSWORD)
    assert _summary() == before
    assert db.get_setting("telegram_token") == "123:abc"


def test_export_without_password_has_no_secrets(filled):
    doc = backup.export_backup()
    text = json.dumps(doc)
    assert "sk-segredo-llm" not in text and "123:abc" not in text
    assert doc["secrets"] is None
    _clear_everything()
    backup.restore(doc)
    assert db.get_setting("assistant_name") == "Jorgão"
    assert db.get_setting("llm_api_key") == ""  # segredo não veio: fica vazio, não inventa


def test_secrets_are_really_encrypted(filled):
    text = json.dumps(backup.export_backup(PASSWORD))
    assert "sk-segredo-llm" not in text and "123:abc" not in text


def test_wrong_password_changes_nothing(filled):
    doc = backup.export_backup(PASSWORD)
    db.update_settings({"assistant_name": "Outro"})
    with pytest.raises(backup.BackupError, match="Senha errada"):
        backup.restore(doc, "senha-errada-123")
    assert db.get_setting("assistant_name") == "Outro"


def test_missing_password_for_encrypted_backup(filled):
    with pytest.raises(backup.BackupError, match="informe a senha"):
        backup.restore(backup.export_backup(PASSWORD))


def test_tampered_plain_part_is_rejected(filled):
    doc = backup.export_backup(PASSWORD)
    evil = copy.deepcopy(doc)
    evil["settings"]["assistant_name"] = "Hackeado"
    with pytest.raises(backup.BackupError, match="alterado"):
        backup.restore(evil, PASSWORD)
    evil = copy.deepcopy(doc)
    evil["notes"].append({"text": "nota plantada", "created_at": None})
    with pytest.raises(backup.BackupError, match="alterado"):
        backup.restore(evil, PASSWORD)


def test_uploaded_file_cannot_smuggle_plain_secrets(filled):
    doc = backup.export_backup(PASSWORD)
    doc["secrets_local"] = {"llm_api_key": "sk-do-atacante"}
    with pytest.raises(backup.BackupError):
        backup.restore(doc, PASSWORD)
    assert db.get_setting("llm_api_key") == "sk-segredo-llm"


def test_short_backup_password_refused(filled):
    with pytest.raises(backup.BackupError, match="pelo menos"):
        backup.export_backup("123")


@pytest.mark.parametrize("change, message", [
    (lambda d: d.update(format="outra-coisa"), "não é um backup"),
    (lambda d: d.update(version=99), "Versão"),
    (lambda d: d["settings"].update(night_volume="alto"), "Ajuste inválido"),
    (lambda d: d["settings"].update(web_search=1), "Ajuste inválido"),
    (lambda d: d["alarms"].append({"time": "25:99", "days": []}), "Horário"),
    (lambda d: d["alarms"].append({"time": "07:00", "days": [9]}), "Dias"),
    (lambda d: d["devices"].update({"../../etc": {}}), "Aparelho"),
    (lambda d: d["events"].append({"title": "x", "start": "ontem"}), "Data inválida"),
    (lambda d: d["notes"].append({"text": "x" * 6000}), "notes.text"),
    (lambda d: d.update(lists=[{"name": "compras"}, {"name": "COMPRAS"}]), "repetido"),
])
def test_invalid_backup_rejected_before_writing(filled, change, message):
    doc = backup.export_backup()
    change(doc)
    before = _summary()
    with pytest.raises(backup.BackupError, match=message):
        backup.restore(doc)
    assert _summary() == before  # nada foi gravado


def test_unknown_settings_ignored(filled):
    doc = backup.export_backup()
    doc["settings"]["ajuste_do_futuro"] = 1
    doc["settings"]["llm_api_key"] = "sk-fora-da-parte-cifrada"
    backup.restore(doc)
    assert "ajuste_do_futuro" not in db.get_settings()
    assert db.get_setting("llm_api_key") == ""


def test_database_error_rolls_back(filled, monkeypatch):
    doc = backup.export_backup()
    before = _summary()
    original = backup._next_fire

    def boom(*args):
        original(*args)
        raise RuntimeError("disco cheio")
    monkeypatch.setattr(backup, "_next_fire", boom)
    with pytest.raises(RuntimeError):
        backup.restore(doc)
    assert _summary() == before


def test_one_time_alarm_in_the_past_comes_back_disabled(clean_db):
    doc = backup.export_backup()
    doc["alarms"] = [{"label": "antigo", "time": "06:00", "days": [], "enabled": True,
                      "next_fire": "2020-01-01T06:00:00-03:00", "device_id": None}]
    backup.restore(doc)
    alarm = agenda.list_alarms()[0]
    assert alarm["enabled"] in (0, False)  # não dispara na hora da restauração


def test_default_lists_always_exist(clean_db):
    doc = backup.export_backup()
    doc["lists"] = [{"name": "mercado", "items": []}]
    backup.restore(doc)
    assert {"compras", "afazeres", "mercado"} <= {lst["name"] for lst in lists.all_lists()}


def test_factory_reset_keeps_a_local_backup(filled):
    asyncio.run(factory.factory_reset())
    assert db.get_setting("assistant_name") == "Jorge"
    local = backup.list_local()
    assert local and local[0]["name"].startswith("antes-do-reset-")
    backup.restore_local(local[0]["name"])
    assert db.get_setting("assistant_name") == "Jorgão"
    assert db.get_setting("llm_api_key") == "sk-segredo-llm"  # backup local guarda os segredos


def test_local_backup_name_cannot_escape_folder(clean_db):
    for bad in ["../assistente.db", "..%2F..%2F.env", "antes-do-reset-20260101-000000.json/../../x", "a.json"]:
        with pytest.raises(backup.BackupError):
            backup.restore_local(bad)


def test_only_last_backups_are_kept(clean_db, monkeypatch):
    for i in range(backup.KEEP_LOCAL + 3):
        backup.save_local(f"teste{i}")
        stamp = backup.BACKUP_DIR / backup.list_local()[0]["name"]
        import os
        os.utime(stamp, (1_700_000_000 + i, 1_700_000_000 + i))
    assert len(list(backup.BACKUP_DIR.glob("*.json"))) <= backup.KEEP_LOCAL


# ---------------------------------------------------------------- API

def test_backup_api_requires_login(client):
    assert client.post("/api/backup/export", json={}).status_code == 401
    assert client.post("/api/backup/restore", json={}).status_code == 401
    assert client.get("/api/backup/local").status_code == 401


def test_backup_api_roundtrip(client, auth_headers, filled):
    r = client.post("/api/backup/export", json={"password": PASSWORD}, headers=auth_headers)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    doc = r.json()
    db.update_settings({"assistant_name": "Mudou"})
    bad = client.post("/api/backup/restore", json={"backup": doc, "password": "errada-errada"}, headers=auth_headers)
    assert bad.status_code == 400 and "Senha errada" in bad.json()["detail"]
    ok = client.post("/api/backup/restore", json={"backup": doc, "password": PASSWORD}, headers=auth_headers)
    assert ok.status_code == 200 and ok.json()["restored"]["secrets"] == 2
    assert db.get_setting("assistant_name") == "Jorgão"


def test_backup_api_rejects_huge_upload(client, auth_headers):
    r = client.post("/api/backup/restore", content=b"x" * (backup.MAX_ITEMS * 2000), headers=auth_headers)
    assert r.status_code == 413
