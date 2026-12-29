"""Run only against a private demonstration instance with local mode enabled."""

import shutil
from getpass import getpass
from pathlib import Path

from playwright.sync_api import sync_playwright


def smoke(host, password, out):
    errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=shutil.which("chromium"), headless=True
        )
        page = browser.new_page(viewport={"width": 1360, "height": 860})
        page.set_default_timeout(5000)
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.goto(host)
        page.locator(".starter").wait_for()
        page.screenshot(path=str(out / "chat.png"))

        def click(sel):
            page.locator(sel).last.click()
            page.locator("#send:enabled").wait_for()

        def say(text):
            page.locator("#text").fill(text)
            page.locator("#text").press("Enter")
            page.locator("#send:enabled").wait_for()

        click('[data-do="menu"]')
        page.locator("#search").fill("MK007")
        page.locator("#catalog .dish").nth(1).wait_for(state="detached")
        page.locator("#catalog .dish").first.wait_for()
        click("#catalog .add")
        click('[data-cmd="/yes"]')
        assert "3" in page.locator(".total").inner_text()
        click(".foot .primary")
        for val in ["delivery", "suburb"]:
            click('[data-cmd="/' + val + '"]')
        say("Нур-Сити, ул. Вымышленная 77")
        for val in ["soon", "cash", "skip"]:
            click('[data-cmd="/' + val + '"]')
        page.screenshot(path=str(out / "review.png"))
        click('[data-cmd="/confirm"]')
        assert "Заявка" in page.locator(".message").last.inner_text()
        op = browser.new_page()
        op.on("pageerror", lambda err: errors.append(str(err)))
        op.set_default_timeout(5000)
        op.goto(host + "/operator")
        op.fill("#password", password)
        op.click("#login button")
        op.locator(".ticket").first.click()
        op.fill("#fee", "850")
        op.click('[data-act="fee"]')
        op.get_by_text("Ожидаем согласие клиента на тариф.").wait_for()
        op.click("#close")
        page.reload()
        page.get_by_text("Согласен с доставкой", exact=False).last.wait_for()
        say("Согласен с доставкой")
        op.reload()
        op.locator(".ticket").first.click()
        op.on("dialog", lambda d: d.accept())
        op.click('[data-act="confirmed"]')
        op.locator("#detail").wait_for(state="hidden")
        op.screenshot(path=str(out / "operator.png"))
        op.click('[data-tab="stats"]')
        op.screenshot(path=str(out / "stats.png"))
        page.set_viewport_size({"width": 390, "height": 844})
        click('[data-do="new"]')
        click('[data-cmd="/new"]')
        click('[data-cmd="/kk"]')
        say("маган еки адамга бирдене")
        assert "2 адам" in page.locator(".message").last.inner_text()
        page.screenshot(path=str(out / "mobile.png"))
        click('[data-cmd="/bundle"]')
        click('[data-do="basket"]')
        assert page.locator(".cartrows").is_visible()
        assert not errors, errors
        browser.close()
    print(
        "Desktop checkout, operator fee and confirmation, analytics, mobile KK and bundle passed."
    )


if __name__ == "__main__":
    dest = Path("var/screens")
    dest.mkdir(exist_ok=True, parents=True)
    smoke("http://127.0.0.1:3000", getpass("Пароль оператора: "), dest)
