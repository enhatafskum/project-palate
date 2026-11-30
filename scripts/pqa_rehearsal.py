"""Exercise sync, conflict detection, retry and publication in a disposable Git repository."""

import csv
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Thread
from pqa_registration import FILES, SNAPSHOT, git, prepare, stock_path
from pqa_public import verify


def change(path, mutate):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
        fields = reader.fieldnames
    mutate(rows)
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fields)
        writer.writeheader()
        writer.writerows(rows)
    version = int(os.getxattr(path, "user.library-file-version")) + 1
    os.setxattr(path, "user.library-file-version", str(version).encode())


def reject(action, expected):
    try:
        action()
    except ValueError as exc:
        if expected not in str(exc):
            raise
    else:
        raise AssertionError(f"Expected rejection: {expected}")


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def rehearse(tmp):
    root = tmp / "repo"
    subprocess.run(
        ["git", "clone", "-q", "--no-hardlinks", str(Path.cwd()), str(root)], check=True
    )
    git(root, "config", "user.name", "PALATE rehearsal")
    git(root, "config", "user.email", "test@example.invalid")
    source = tmp / "mock-library"
    source.mkdir()
    snapshot = json.loads((root / SNAPSHOT).read_text())
    for name, file_id in FILES.items():
        path = source / f"Project_PALATE_{name}.csv"
        shutil.copyfile(root / stock_path(name), path)
        os.setxattr(path, "user.library-file-id", file_id.encode())
        os.setxattr(
            path, "user.library-file-version", str(snapshot[name]["version"]).encode()
        )
    inventory = source / "Project_PALATE_Lager.csv"
    tasting = source / "Project_PALATE_Smagninger.csv"

    def purchase(rows):
        rows.append(dict(rows[0], Vin="PQA prøvevin", Antal="2"))

    def drink(rows):
        rows[-1]["Antal"] = "1"

    def rate(rows):
        rows.append(
            dict(
                rows[-1],
                Vin="PQA prøvevin",
                Smagning_ID=str(max(int(r["Smagning_ID"]) for r in rows) + 1),
            )
        )

    def sync(label):
        out = tmp / label
        base, paths = prepare(root, source, out)
        assert base == git(root, "rev-parse", "HEAD").decode().strip()
        for rel in paths:
            shutil.copyfile(out / rel, root / rel)
        if paths:
            git(root, "add", "--", *paths)
            git(root, "commit", "-qm", label)
        return set(paths)

    assert not sync("no-change")
    change(inventory, purchase)
    assert sync("purchase") == {stock_path("Lager"), SNAPSHOT}
    change(tasting, rate)
    change(inventory, drink)
    assert sync("tasting-and-deduction") == {stock_path(n) for n in FILES} | {SNAPSHOT}
    assert not sync("retry")
    # A later tasting of the same wine is legitimate; historic rows must still survive.
    change(tasting, rate)
    assert sync("second-tasting") == {stock_path("Smagninger"), SNAPSHOT}
    assert not sync("second-retry")
    change(tasting, lambda rows: rows[0].update(Note="uautoriseret"))
    reject(lambda: sync("history"), "Historical tastings")
    # Restore the last recorded readback and simulate a stale inventory version.
    shutil.copyfile(root / stock_path("Smagninger"), tasting)
    os.setxattr(
        inventory,
        "user.library-file-version",
        str(snapshot["Lager"]["version"]).encode(),
    )
    reject(lambda: sync("stale"), "newer verified")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=root))
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        verify(root, f"http://127.0.0.1:{server.server_port}/", 0)
        (root / stock_path("Lager")).write_text("wrong public export")
        # Use an independent checkout as the expected public version.
        expected = tmp / "expected"
        subprocess.run(["git", "clone", "-q", str(root), str(expected)], check=True)
        reject(
            lambda: verify(expected, f"http://127.0.0.1:{server.server_port}/", 0),
            "Published content differs",
        )
    finally:
        server.shutdown()
        server.server_close()
    print(
        "PASS purchase, tasting + deduction, idempotent retry, history/stale rejection, publication and stale public data"
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        rehearse(Path(tmp))
