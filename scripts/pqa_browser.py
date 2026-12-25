from playwright.sync_api import sync_playwright, expect
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from threading import Thread
from urllib.parse import urlsplit
from shutil import which
import os
import re
import json
from pathlib import Path
from pqa_sources import csv_records, stocked_tasted_count

_, tastings = csv_records(Path("data/smagninger.csv"))
_, stock = csv_records(Path("data/lager.csv"))
candidates = json.loads(Path("sweetspot.json").read_text())
wine_ids = {(row["Vin"], row["Årgang"]) for row in tastings}
sweet_ids = {
    (row["Vin"], row["Årgang"]) for row in tastings if "Sweet spot" in row["Status"]
}


def bottles(kind=None):
    return sum(
        int(row["Antal"]) for row in stock if kind is None or row["Type"] == kind
    )


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}/"
with sync_playwright() as pw:
    b = pw.chromium.launch(
        executable_path=os.environ.get("PALATE_CHROME")
        or which("google-chrome")
        or which("chromium"),
        args=["--no-sandbox"],
    )
    print("Chromium", b.version, flush=True)
    for width, height in [(1440, 900), (390, 844)]:
        for entry in ["sandbox/dashboard.html", "sandbox/index.html", "index.html"]:
            c = b.new_context(
                viewport=dict(width=width, height=height),
                is_mobile=width < 500,
                has_touch=width < 500,
                service_workers="block",
            )
            p = c.new_page()
            p.set_default_timeout(10000)
            errors = []
            requests = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("request", lambda req: requests.append(req.url))
            p.goto(base + entry)
            L = p.locator
            expect(L("#kpiStock")).to_have_text(str(bottles()))
            expect(L("#kpiTasted")).to_have_text(str(len(tastings)))
            latest = {(r["Vin"], r["Årgang"]): r for r in tastings}
            sweet_count = (
                sum("Sweet spot" in row["Status"] for row in latest.values())
                if "dashboard" in entry
                else len(sweet_ids)
            )
            expect(L("#kpiSweet")).to_have_text(str(sweet_count))
            expect(L("#kpiBoth")).to_have_text(str(stocked_tasted_count(stock, tastings)))
            # Duplicates, separate years, zero stock, unknown year and stale labels.
            assert p.evaluate("""() => {
                const item = (vintage, qty=1) => ({name:"Test", vintage, qty, status:"Ikke smagt"});
                const stock = [item("2022"), item("2022"), item("2023"), item("2024",0), item("")];
                const tasted = [item("2022.0"), item("2022"), item("2023"), item("2024"), item("2025")];
                return [countStockedTasted(stock, tasted),
                        countStockedTasted(stock, [...tasted, item("")]),
                        countStockedTasted([{...item("2021"),status:"Smagt"}], tasted)];
            }""") == [2, 3, 0]
            assert p.evaluate("document.documentElement.scrollWidth<=innerWidth")
            L('[data-type="Hvid"]').click()
            assert L("#trackFilters button").count() == 5
            L("#trackFilters button").last.click()
            assert L("#chart .point").count() > 0
            if "dashboard" in entry:
                L("#chart .point").last.click()
                expect(L("#detail h3").first).to_be_visible()
                assert L("#stockBody tr").count() == len(stock)
                L('[data-stock="Hvid"]').click()
                assert sum(
                    map(int, L("#stockBody .qty").all_text_contents())
                ) == bottles("Hvid")
            else:
                L("#nav-smagninger").click()
                assert L(".tasting-row").count() == len(wine_ids)
                L("#tastingSearch").fill("Rudi Rüttger Neuleininger")
                n_events = sum(
                    r["Vin"]
                    == "Rudi Rüttger Neuleininger Sonnenberg Spätburgunder Réserve"
                    and r["Årgang"] == "2022"
                    for r in tastings
                )
                expect(L(".tasting-row").filter(has_text="2022")).to_contain_text(
                    f"{n_events} smagninger"
                )
                L("#tastingSearch").fill("")
                L("#tastingType").select_option("Hvid")
                L("#tastingMinScore").select_option("9")
                L("#tastingSort").select_option("score")
                scores = [
                    float(v.split("/")[0].replace(",", "."))
                    for v in L(".tasting-row strong").all_text_contents()
                ]
                assert (
                    scores
                    and scores == sorted(scores, reverse=True)
                    and min(scores) >= 9
                )
                L("#nav-lager").click()
                assert L("#stockBody tr").count() == len(stock)
                L('[data-stock="Rød"]').click()
                assert sum(
                    map(int, L("#stockBody tr td:last-child").all_text_contents())
                ) == bottles("Rød")
                L("#nav-sweetspot").click()
                for kind in ("red", "white", "rebuy"):
                    L('[data-sweet-kind="' + kind + '"]').click()
                    assert L("#sweetspotList details").count() == len(candidates[kind])
                    titles = L(".palate-sweet-heading strong").all_text_contents()
                    ranks = L(".palate-sweet-rank").all_text_contents()
                    assert dict(
                        zip(titles, [int(rank[1:]) for rank in ranks], strict=True)
                    ) == {row["name"]: row["rank"] for row in candidates[kind]}
                L('[data-sweet-kind="white"]').click()
                prices = L(".palate-sweet-price").all_text_contents()
                assert "89 kr." in prices[0] and "99–149" in prices[1]
                L('[data-sweet-kind="rebuy"]').click()
                L("#sweetspotSearch").fill("Kendall")
                expect(L("#sweetspotList summary")).to_contain_text("#3")
                L("#sweetspotList summary").click()
                L(".palate-rebuy-profile-button").click()
                expect(L("dialog[open]")).to_contain_text("Kendall")
                p.keyboard.press("Escape")
                L("#nav-smagninger").click()
                L("#radarType").select_option("Hvid")
                L("#radarSort").select_option("name")
                for i in range(5):
                    L("#radarListDropdown summary").click()
                    L("#radarChoices button:enabled").first.click()
                expect(L("#radarSelectionStatus")).to_have_text("5 af 5 valgt")
                assert (
                    L("#radarProfile circle").count() > 20
                    and L("#radarScales").is_visible()
                )
                L(".palate-profile-chip").first.click()
                expect(L(".palate-profile-chip").first).to_have_attribute(
                    "aria-pressed", "true"
                )
                L(".palate-profile-details summary").click()
                expect(L("#radarExactScores table")).to_be_visible()
                L(".palate-profile-remove").first.click()
                expect(L("#radarSelectionStatus")).to_have_text("4 af 5 valgt")
                L("#nav-overblik").click()
                L("#openPalateSweetSpots").click()
                expect(L("#palateSweetSpotsDialog")).to_be_visible()
                p.keyboard.press("Escape")
                L("#kpiStock").click()
                L("#palateOpenOccasion").select_option("elegant")
                L("#palateOpenType").select_option("Rød")
                L("#palateOpenSuggest").click()
                expect(L("#palateOpenResults")).not_to_have_text("")
                L("#nav-registrer").click()
                L("#copyRegistration").click()
                expect(L("#registrationStatus")).to_contain_text("navn")
                L('[name="Vin"]').fill("Lokal PQA-kladde")
                for slider in L("input[type=range]").all():
                    slider.press("ArrowRight")
                L('[name="Note"]').fill("Kun i browserens testprofil")
                L("#copyRegistration").click()
                expect(L("#registrationStatus")).to_contain_text(
                    "kopieret", ignore_case=True
                )
                p.reload()
                L("#nav-registrer").click()
                expect(L('[name="Vin"]')).to_have_value("Lokal PQA-kladde")
                # Simulate a newer build being detected without changing any server file.
                updated = re.sub(
                    r'(<meta name="palate-build" content=")[^"]+',
                    r"\g<1>pqa-next",
                    Path(entry).read_text(),
                )
                p.route(
                    "**/*_palate_check=*",
                    lambda route: route.fulfill(content_type="text/html", body=updated),
                )
                L("#nav-overblik").click()
                expect(L("#palateVersionNotice")).to_contain_text(
                    "igangværende registrering"
                )
                p.unroute("**/*_palate_check=*")
                L("#nav-registrer").click()
                L("#clearRegistrationDraft").click()
                expect(L('[name="Vin"]')).to_have_value("")
                L("#nav-overblik").click()
            paths = [urlsplit(u).path for u in requests]
            assert (
                "/data/smagninger.csv" in paths
                and "/data/lager.csv" in paths
                and all(u.startswith(base) for u in requests)
            ), requests
            if "dashboard" not in entry:
                assert (
                    "/sandbox/sweetspot.json"
                    if entry.startswith("sandbox")
                    else "/sweetspot.json"
                ) in paths
            assert not errors, errors
            p.route(
                "**/data/smagninger.csv*",
                lambda r: r.fulfill(status=503, body="unavailable"),
            )
            if "dashboard" not in entry:
                p.route("**/sweetspot.json", lambda r: r.fulfill(status=200, body="{}"))
            p.reload()
            if "dashboard" in entry:
                expect(L("footer")).to_contain_text("DATAFEJL")
            else:
                expect(L("#palateDataAlert")).to_contain_text("kunne ikke")
                expect(L("#sweetspotSourceStatus")).to_contain_text("kunne ikke")
            p.unroute_all()
            p.reload()
            expect(L("#kpiTasted")).to_have_text(str(len(tastings)))
            print("PASS", entry, width, height, "UI, error and recovery", flush=True)
            c.close()
    # Separate online navigation with the installed sandbox service worker.
    c = b.new_context()
    p = c.new_page()
    p.goto(base + "sandbox/index.html")
    p.evaluate("navigator.serviceWorker.ready")
    p.reload()
    p.wait_for_function("navigator.serviceWorker.controller !== null")
    p.goto(base + "sandbox/dashboard.html")
    expect(p.locator("#kpiStock")).to_have_text(str(bottles()))
    p.goto(base + "sandbox/index.html")
    expect(p.locator("#nav-smagninger")).to_be_visible()
    assert p.evaluate("navigator.serviceWorker.controller.scriptURL").endswith(
        "/sandbox/sw.js"
    )
    print("PASS sandbox service worker scope and online navigation", flush=True)
    c.close()
    b.close()
