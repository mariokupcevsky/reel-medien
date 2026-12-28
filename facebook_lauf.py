"""Eigener Ablauf für die Facebook-Seite, getrennt von posten.py. Ohne FB_TOKEN passiert nichts.

  facebook_lauf.py posten   veröffentlicht höchstens ein Reel, das vor kurzem auf Instagram erschienen ist
  facebook_lauf.py pruefen  zeigt Rechte des Schlüssels als Hinweis am Lauf und holt die Zahlen, postet nichts
  facebook_lauf.py zahlen   legt die Zahlen der Seite verschlüsselt in zustand/zahlen_facebook/ ab

Eigener Stand in zustand/facebook.json, damit sich die Abläufe nicht in die Quere kommen. Protokolle sind öffentlich.
"""
import datetime as dt
import json
import os
import sys

import facebook
import posten as p

SPAETESTENS = dt.timedelta(hours=6)  # ältere Reels werden nicht nachgereicht


def posten():
    stand = p.lies("facebook.json", {})
    erledigt = p.lies("erledigt.json", {})
    for e in json.loads((p.W / "plan.json").read_text()):
        fertig = erledigt.get(e["id"], {}).get("fertig")
        if e.get("art") or not fertig or e["id"] in stand or p.jetzt() - dt.datetime.fromisoformat(fertig) > SPAETESTENS:
            continue
        kopf, video = p.auspacken(e["id"])
        text = kopf.get("yt_text")  # die Lösung steht dort unten im Text, auf Facebook gibt es keinen Lösungskommentar
        if not text:
            continue
        neu = facebook.hochladen(video, text.replace(" #shorts", ""))
        stand[e["id"]] = p.jetzt().isoformat()
        p.schreib("facebook.json", stand)
        p.sichern("Stand Facebook")
        print("Auf Facebook veröffentlicht." if neu else "War schon auf Facebook, Stand nachgetragen.")
        return
    print("Nichts fällig.")


def zahlen():
    daten = json.dumps({"zeit": p.jetzt().isoformat(), **facebook.statistik()}, ensure_ascii=False).encode()
    pw = os.urandom(32).hex()
    kopf = p.lauf("openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(p.Z / "zahlen_oeffentlich.pem"), "-pkeyopt",
                  "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256", input=pw.encode())
    ziel = p.Z / "zahlen_facebook"
    ziel.mkdir(exist_ok=True)
    (ziel / f"{p.jetzt():%Y-%m-%dT%H%M}.bin").write_bytes(kopf + p.aes(daten, pw))
    p.sichern("Zahlen Facebook")
    print("Zahlen gespeichert.")


def pruefen():
    for zeile in facebook.pruefen():
        print(f"::notice::{zeile}")
    zahlen()


if __name__ == "__main__":
    if not facebook.bereit():
        print("FB_TOKEN ist nicht eingetragen, es passiert nichts.")
        sys.exit()
    try:
        {"posten": posten, "zahlen": zahlen, "pruefen": pruefen}[sys.argv[1]]()
    except (p.Fehler, facebook.Fehler) as e:
        print(f"::error::{e}")
        sys.exit(1)
