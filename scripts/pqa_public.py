"""Verify the served release and the data actually fetched by a fresh browser."""

import argparse
import hashlib
import os
from pathlib import Path
from shutil import which
import time
from urllib.error import URLError
from urllib.request import Request, urlopen
from urllib.parse import urljoin
from playwright.sync_api import sync_playwright, expect
from pqa_sources import csv_records, stocked_tasted_count

PUBLIC = "https://enhatafskum.github.io/project-palate/"
ASSETS = (
    "index.html",
    "data/lager.csv",
    "data/smagninger.csv",
    "sweetspot.json",
    "sw.js",
    "manifest.webmanifest",
)


def verify(root, base, seconds):
    expected = {path: (root / path).read_bytes() for path in ASSETS}
    deadline = time.monotonic() + seconds
    while True:
        try:
            for path, raw in expected.items():
                request = Request(
                    urljoin(base, path) + f"?pqa={time.time_ns()}",
                    headers={"Cache-Control": "no-cache"},
                )
                with urlopen(request, timeout=15) as response:
                    if response.read() != raw:
                        raise ValueError(f"Published content differs: {path}")
            break
        except (OSError, URLError, ValueError) as error:
            if time.monotonic() >= deadline:
                raise
            print(f"Waiting for publication: {error}", flush=True)
            time.sleep(5)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=os.getenv("PALATE_CHROME")
            or which("google-chrome")
            or which("chromium")
        )
        page = browser.new_page(service_workers="block")
        # CDP may transcode text/csv without a charset. Hash the actual Fetch response bytes.
        page.add_init_script("""
          window.pqaResponses = new Map();
          const original = window.fetch;
          window.fetch = async (...args) => {
            const response = await original(...args);
            const url = response.url;
            const body = response.clone();
            window.pqaResponses.set(url, body.arrayBuffer().then(b => crypto.subtle.digest("SHA-256", b))
              .then(b => Array.from(new Uint8Array(b), x => x.toString(16).padStart(2,"0")).join("")));
            return response;
          };
        """)
        failures = []
        page.on("pageerror", lambda exc: failures.append(str(exc)))
        page.goto(base, wait_until="networkidle", timeout=60000)
        stock = csv_records(root / "data/lager.csv")[1]
        tastings = csv_records(root / "data/smagninger.csv")[1]
        expect(page.locator("#kpiStock")).to_have_text(
            str(sum(int(r["Antal"]) for r in stock))
        )
        expect(page.locator("#kpiTasted")).to_have_text(str(len(tastings)))
        both = stocked_tasted_count(stock, tastings)
        expect(page.locator("#kpiBoth")).to_have_text(str(both))
        expect(page.locator("#palateDataAlert")).to_be_hidden()
        page.locator("#nav-sweetspot").click()
        expect(page.locator("#sweetspotSourceStatus")).to_have_text("")
        for path in ("data/lager.csv", "data/smagninger.csv", "sweetspot.json"):
            observed = page.evaluate(
                "url => window.pqaResponses.get(url)", urljoin(base, path)
            )
            if observed != hashlib.sha256(expected[path]).hexdigest():
                raise ValueError(f"Browser received wrong data: {path}")
        if failures:
            raise ValueError(failures)
        browser.close()
    print(
        f"PASS published files, browser data and KPIs: {len(stock)} stock rows, {len(tastings)} tastings, {both} stocked and tasted"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default=PUBLIC)
    parser.add_argument("--wait", type=int, default=540)
    args = parser.parse_args()
    verify(Path.cwd(), args.base, args.wait)
