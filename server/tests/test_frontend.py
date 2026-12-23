"""Painel no navegador (Chromium sem janela): login, troca de senha, XSS, logout, página de Bluetooth.

Precisa de: pip install -r requirements-dev.txt  e  python -m playwright install chromium
Sem isso, estes testes são pulados (os outros continuam valendo).
"""
import threading
import time

import pytest

from app import db, env, notes
from tests.conftest import free_port

pytestmark = pytest.mark.frontend
playwright_api = pytest.importorskip("playwright.sync_api", reason="Playwright não instalado")

NEW_PASSWORD = "senha-do-painel-1"


@pytest.fixture(scope="module")
def browser():
    try:
        with playwright_api.sync_playwright() as p:
            b = p.chromium.launch()
            yield b
            b.close()
    except Exception as exc:  # Chromium não baixado
        pytest.skip(f"Chromium do Playwright indisponível ({exc.__class__.__name__}). "
                    "Rode: python -m playwright install chromium")


@pytest.fixture
def server(clean_db):
    import uvicorn
    from app.main import app
    port = free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, lifespan="off", log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=5)


@pytest.fixture
def page(browser, server):
    context = browser.new_context()
    pg = context.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.errors = errors
    yield pg
    context.close()


def login(page, base, password="alexaclone"):
    page.goto(base + "/", wait_until="networkidle")
    page.wait_for_selector("#login:not(.hidden)")
    page.fill("#login-user", "admin")
    page.fill("#login-pass", password)
    page.click("#login-form button")


def first_access(page, base):
    login(page, base)
    page.wait_for_selector("#first-login:not(.hidden)")
    page.fill("#first-new", NEW_PASSWORD)
    page.fill("#first-confirm", NEW_PASSWORD)
    page.click("#first-form button")
    page.wait_for_selector("#app:not(.hidden)")


def test_login_page_and_wrong_password(page, server):
    login(page, server, "errada")
    page.wait_for_selector("#login-error:has-text('incorretos')")
    assert page.is_visible("#login") and not page.is_visible("#app")


def test_first_access_forces_new_password(page, server):
    login(page, server)
    page.wait_for_selector("#first-login:not(.hidden)")
    page.fill("#first-new", "senha-um-123")
    page.fill("#first-confirm", "senha-dois-456")
    page.click("#first-form button")
    page.wait_for_selector("#first-error:has-text('não são iguais')")
    page.fill("#first-confirm", "senha-um-123")
    page.click("#first-form button")
    page.wait_for_selector("#app:not(.hidden)")
    assert page.errors == []


def test_session_survives_reload_and_logout_clears_it(page, server):
    first_access(page, server)
    page.reload()
    page.wait_for_selector("#app:not(.hidden)")
    page.click(".tab[data-tab='settings']")
    page.click("#logout")
    page.wait_for_selector("#login:not(.hidden)")
    assert page.evaluate("localStorage.getItem('token')") is None


def test_no_xss_from_stored_data(page, server):
    payload = '<img src=x onerror="window.__xss=1">'
    notes.add(payload)
    db.add_history("teste", None, payload, payload)
    first_access(page, server)
    page.wait_for_timeout(500)
    page.click(".tab[data-tab='lists']")
    page.wait_for_selector("#notes .list-item")
    assert payload in page.inner_text("#notes")             # aparece como texto
    assert page.evaluate("window.__xss") is None            # e não executa
    assert page.query_selector("#notes img") is None
    assert page.query_selector("#chat img") is None


def test_secrets_masked_in_settings_form(page, server):
    db.update_settings({"llm_api_key": "sk-nao-pode-aparecer"})
    first_access(page, server)
    page.click(".tab[data-tab='settings']")
    page.wait_for_function("document.querySelector('input[name=llm_api_key]').value !== ''")
    assert "sk-nao-pode-aparecer" not in page.content()
    assert page.input_value("input[name=llm_api_key]") == db.MASK


def test_all_tabs_render_without_errors(page, server):
    first_access(page, server)
    for tab in ("assistant", "alarms", "events", "lists", "devices", "settings"):
        page.click(f".tab[data-tab='{tab}']")
        page.wait_for_selector(f"#tab-{tab}.active")
    page.wait_for_timeout(500)
    assert page.errors == []


def test_settings_save(page, server):
    first_access(page, server)
    page.click(".tab[data-tab='settings']")
    page.wait_for_function("document.querySelector('input[name=weather_city]').value === 'Campinas'")
    page.fill("input[name=weather_city]", "Recife")
    page.click("#settings-form button[type=submit]")
    page.wait_for_selector("#toast.show:has-text('salvos')")
    assert db.get_setting("weather_city") == "Recife"


def test_late_settings_response_keeps_user_edits(page, server):
    """Resposta atrasada de /api/settings não pode apagar o que a pessoa já digitou."""
    first_access(page, server)
    page.click(".tab[data-tab='settings']")
    page.wait_for_function("document.querySelector('input[name=weather_city]').value === 'Campinas'")
    page.wait_for_load_state("networkidle")
    held = []
    page.route("**/api/settings", lambda route: held.append(route))
    with page.expect_request("**/api/settings"):
        page.click(".tab[data-tab='settings']")
    page.fill("input[name=weather_city]", "Recife")
    with page.expect_response("**/api/settings"):
        held[0].continue_()
    page.wait_for_timeout(200)
    assert page.input_value("input[name=weather_city]") == "Recife"


def test_bluetooth_page_removes_token_from_address_bar(page, server):
    page.goto(f"{server}/configurar.html#host=192.168.0.10&port=8000&tls_port=8444&token={env.DEVICE_TOKEN}")
    assert page.input_value("#token") == env.DEVICE_TOKEN
    assert env.DEVICE_TOKEN not in page.url  # some da barra e do histórico
    # Chromium de teste não tem Bluetooth: a página avisa em vez de quebrar
    assert page.is_visible("#unsupported") and page.errors == []


def test_backup_download_and_restore_in_panel(page, server, tmp_path):
    db.update_settings({"weather_city": "Natal"})
    first_access(page, server)
    page.click(".tab[data-tab='settings']")
    page.fill("#backup-pass", "senha-do-backup-1")
    with page.expect_download() as info:
        page.click("#backup-export")
    path = tmp_path / "backup.json"
    info.value.save_as(path)
    assert "Natal" in path.read_text(encoding="utf-8")
    db.update_settings({"weather_city": "Recife"})
    page.on("dialog", lambda d: d.accept())
    page.set_input_files("#backup-file", str(path))
    page.wait_for_selector("#backup-out:has-text('Restaurado')")
    assert db.get_setting("weather_city") == "Natal"
    assert page.errors == []


def test_device_health_shown_with_warnings(page, server):
    import asyncio
    from app import devices
    from tests.conftest import make_device

    async def connect():
        dev, _ = make_device("esp-saude")
        await dev.on_message({"type": "health", "heap": 20_000, "rssi": -85, "uptime": 7200,
                              "last_error": "<b>falhou</b>"})
    worker = threading.Thread(target=lambda: asyncio.run(connect()))  # o Playwright já usa um loop nesta thread
    worker.start()
    worker.join()
    try:
        first_access(page, server)
        page.click(".tab[data-tab='devices']")
        page.wait_for_selector(".device .health")
        text = page.inner_text(".device .health")
        assert "20 KB" in text and "fraco" in text and "2h" in text
        assert "pouca memória livre" in text and "<b>falhou</b>" in text  # erro aparece como texto
        assert page.query_selector(".device .health b") is None
    finally:
        devices.DEVICES.pop("esp-saude", None)
