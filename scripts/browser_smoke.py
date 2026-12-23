"""Run against a disposable seeded local StockFlow (creates/ships an order)."""
import os
from uuid import uuid4
from playwright.sync_api import sync_playwright,expect
url=os.environ["STOCKFLOW_TEST_URL"]
pw=os.environ["STOCKFLOW_DEMO_PASSWORD"]
number="BROWSER-"+uuid4().hex[:8]
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH"),headless=True,args=["--no-sandbox"])
    page=browser.new_page(viewport={"width":1280,"height":800})
    errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
    def login(user):
        page.get_by_label("Логин").fill(user);page.get_by_label("Пароль").fill(pw)
        page.get_by_role("button",name="Войти",exact=True).click()
        expect(page.get_by_role("button",name="Документы",exact=True)).to_be_visible(timeout=12000)
        expect(page.locator("#content h3").first).to_have_text("Документы")
    page.goto(url)
    login("dispatcher")
    f=page.locator("#content form").first
    f.get_by_label("Тип",exact=True).select_option("ORDER")
    f.get_by_label("Номер").fill(number)
    f.get_by_label("Кол-во").fill("7")
    f.get_by_role("button",name="Создать",exact=True).click()
    expect(page.get_by_role("heading",name=number)).to_be_visible()
    page.get_by_role("button",name="Зарезервировать",exact=True).click()
    expect(page.locator("#content .grid-2 > section").last.get_by_text("Зарезервировано",exact=True).first).to_be_visible()
    if os.environ.get("STOCKFLOW_SCREENSHOT_DIR"):page.screenshot(path=os.path.join(os.environ["STOCKFLOW_SCREENSHOT_DIR"],"stockflow-desktop.png"),full_page=True)
    page.get_by_role("button",name="Выйти",exact=True).click();login("keeper-a")
    page.get_by_role("button",name=number,exact=True).click()
    expect(page.get_by_role("heading",name=number)).to_be_visible()
    page.get_by_label("Операция").select_option("pick")
    page.get_by_role("button",name="Комплектовать",exact=True).click()
    expect(page.locator("#content .grid-2 > section").last.get_by_text("OUT",exact=True)).to_be_visible()
    page.get_by_label("Операция").select_option("ship")
    page.get_by_role("button",name="Отгрузить",exact=True).click()
    expect(page.locator("#content .grid-2 > section").last.get_by_text("Завершено",exact=True).first).to_be_visible()
    page.set_viewport_size({"width":390,"height":844})
    page.get_by_role("button",name="Остатки",exact=True).click()
    expect(page.get_by_role("heading",name="Остатки по ячейкам")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"),"mobile overflow"
    if os.environ.get("STOCKFLOW_SCREENSHOT_DIR"):page.screenshot(path=os.path.join(os.environ["STOCKFLOW_SCREENSHOT_DIR"],"stockflow-mobile.png"),full_page=True)
    assert not errors,errors
    browser.close();print("Browser: login, document creation, reservation, picking, shipment and mobile width OK")
