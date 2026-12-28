"""Veröffentlicht zur geplanten Zeit das nächste verschlüsselte Paket über die Instagram-Schnittstelle.

  posten.py einrichten   erzeugt das Schlüsselpaar für die Pakete (einmalig, prüft auch das Konto)
  posten.py posten       veröffentlicht fällige Kommentare und höchstens ein fälliges Video
  posten.py zahlen       legt die Statistik der letzten Beiträge verschlüsselt in zustand/zahlen/ ab

Braucht IG_TOKEN (GitHub-Secret). Die Protokolle dieses Projekts sind öffentlich:
hier wird deshalb nie ein Schlüssel, eine Bildunterschrift oder ein Kontoname ausgegeben.
"""
import datetime as dt
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

import youtube

API = os.environ.get("IG_API", "https://graph.facebook.com")
VERSION = os.environ.get("IG_VERSION", "v26.0")
KONTO_HASH = os.environ.get("KONTO_HASH", "f14c997138bdef711da0fd89eb7e74407e97984d5d194402cb2ee31abd6a5b94")  # sha256 des Kontonamens
REPO = os.environ.get("GITHUB_REPOSITORY", "")
ROH = os.environ.get("ROH_URL", f"https://raw.githubusercontent.com/{REPO}")
WARTEN = float(os.environ.get("WARTEN", "60"))
SPAETESTENS = dt.timedelta(hours=20)  # ältere Termine nicht nachholen, sonst kippt die Reihenfolge
YT_SPAETESTENS = dt.timedelta(hours=48)
W = pathlib.Path(os.environ.get("ARBEITSORDNER", "."))
Z = W / "zustand"
GEHEIM = os.environ.get("IG_TOKEN", "").strip()


class Fehler(Exception):
    pass


def jetzt():
    f = os.environ.get("JETZT")
    return dt.datetime.fromisoformat(f) if f else dt.datetime.now(dt.timezone.utc)


def lauf(*a, **k):
    r = subprocess.run(a, capture_output=True, **k)
    if r.returncode:
        raise Fehler(f"{a[0]} {a[1]} fehlgeschlagen")
    return r.stdout


def aes(daten, passwort, auf=False):
    return lauf("openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", *(["-d"] if auf else ["-salt"]),
                "-pass", "env:PW", input=daten, env={**os.environ, "PW": passwort})


def git(*a):
    return lauf("git", "-C", str(W), *a).decode().strip()


def sichern(text):
    git("add", "-A")
    if git("status", "--porcelain"):
        git("commit", "-m", text)
        for versuch in range(3):
            try:
                git("push", "origin", "HEAD:main")
                return
            except Fehler:
                time.sleep(2)
                git("pull", "--rebase", "origin", "main")
        raise Fehler("git push fehlgeschlagen")


def api(methode, pfad, token, **felder):
    url = f"{API}/{VERSION}/{pfad}"
    daten = None
    if methode == "GET":
        url += "?" + urllib.parse.urlencode(felder)
    else:
        daten = json.dumps(felder).encode()
    anfrage = urllib.request.Request(url, daten, {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}, method=methode)
    try:
        with urllib.request.urlopen(anfrage, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            f = json.load(e).get("error", {})
        except ValueError:
            f = {}
        raise Fehler(f"Schnittstelle meldet HTTP {e.code}, Code {f.get('code')}, Untercode {f.get('error_subcode')}, Art {f.get('type')}") from None
    except urllib.error.URLError:
        raise Fehler("Schnittstelle nicht erreichbar") from None


def konto(token):
    """Kennung des erwarteten Kontos. Andere Konten, die der Schlüssel sieht, werden nie benutzt."""
    for k in api("GET", "me/assigned_instagram_accounts", token, fields="id,username", limit="100").get("data", []):
        if hashlib.sha256(k.get("username", "").lower().encode()).hexdigest() == KONTO_HASH:
            return k["id"]
    raise Fehler("Der Schlüssel sieht das erwartete Konto nicht. Es wird nichts veröffentlicht.")


def lies(name, sonst):
    p = Z / name
    return json.loads(p.read_text()) if p.exists() else sonst


def schreib(name, wert):
    (Z / name).write_text(json.dumps(wert, indent=1) + "\n")


def token_holen():
    if not GEHEIM:
        raise Fehler("IG_TOKEN fehlt in den Secrets")
    return GEHEIM


def einrichten():
    konto(token_holen())
    print("Konto geprüft.")
    Z.mkdir(exist_ok=True)
    try:
        privat()
        print("Schlüsselpaar ist schon da.")
    except Fehler:
        pem = lauf("openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:3072")
        (Z / "privat.enc").write_bytes(aes(pem, GEHEIM))
        (Z / "oeffentlich.pem").write_bytes(lauf("openssl", "pkey", "-pubout", input=pem))
        print("Schlüsselpaar erzeugt.")
    sichern("Einrichtung")


def privat():
    p = Z / "privat.enc"
    if not p.exists():
        raise Fehler("Noch nicht eingerichtet")
    pem = aes(p.read_bytes(), GEHEIM, auf=True)
    if b"PRIVATE KEY" not in pem:
        raise Fehler("Schlüsselpaar passt nicht zum Secret")
    return pem


def auspacken(kennung):
    """Paket: 384 Byte RSA-OAEP(Passwort) + AES(4 Byte Länge + JSON + Video)."""
    roh = (W / "pakete" / f"{kennung}.bin").read_bytes()
    with tempfile.TemporaryDirectory() as d:
        k = pathlib.Path(d) / "k"
        k.touch(mode=0o600)
        k.write_bytes(privat())
        pw = lauf("openssl", "pkeyutl", "-decrypt", "-inkey", str(k), "-pkeyopt", "rsa_padding_mode:oaep",
                  "-pkeyopt", "rsa_oaep_md:sha256", input=roh[:384]).decode()
    klar = aes(roh[384:], pw, auf=True)
    n = int.from_bytes(klar[:4], "big")
    kopf = json.loads(klar[4:4 + n])
    video = klar[4 + n:]
    if hashlib.sha256(video).hexdigest() != kopf["sha256"]:
        raise Fehler("Paket ist beschädigt")
    return kopf, video


def erreichbar(url, laenge):
    for _ in range(20):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                if len(r.read()) == laenge:
                    return
        except urllib.error.URLError:
            pass
        time.sleep(WARTEN / 6)
    raise Fehler("Video ist unter der öffentlichen Adresse nicht erreichbar")


def schon_da(ich, token, text):
    medien = api("GET", f"{ich}/media", token, fields="caption,timestamp", limit="10")
    return any((m.get("caption") or "").strip() == text.strip() for m in medien.get("data", []))


def kommentieren(p, ich, token, erledigt):
    """Schreibt den Text des Pakets als Kommentar unter den Beitrag, zu dem p["nach"] gehört."""
    text = auspacken(p["id"])[0]["text"].strip()
    beitrag = auspacken(p["nach"])[0]["text"].strip()
    medien = api("GET", f"{ich}/media", token, fields="id,caption", limit="50").get("data", [])
    ziel = next((m["id"] for m in medien if (m.get("caption") or "").strip() == beitrag), None)
    if not ziel:
        raise Fehler("Der Beitrag zum Kommentar wurde nicht gefunden")
    if p["id"] in erledigt:  # ein früherer Lauf brach ab: nicht doppelt schreiben
        da = api("GET", f"{ziel}/comments", token, fields="text", limit="50").get("data", [])
    else:
        da = []
        erledigt[p["id"]] = {"versucht": jetzt().isoformat()}
        schreib("erledigt.json", erledigt)
        sichern("Versuch")
    if not any(k.get("text", "").strip() == text for k in da):
        api("POST", f"{ziel}/comments", token, message=text)
    erledigt[p["id"]] = {"fertig": jetzt().isoformat()}
    schreib("erledigt.json", erledigt)
    print("Kommentar geschrieben.")


def posten():
    erledigt = lies("erledigt.json", {})
    for rest in (W / "oeffentlich").glob("*.mp4"):  # Überbleibsel eines abgebrochenen Laufs
        rest.unlink()
    faellig = []
    for p in json.loads((W / "plan.json").read_text()):
        seit = jetzt() - dt.datetime.fromisoformat(p["zeit"])
        if dt.timedelta(0) <= seit <= SPAETESTENS and "fertig" not in erledigt.get(p["id"], {}):
            if "nach" in p and "fertig" not in erledigt.get(p["nach"], {}):
                print("Ausgelassen: Der zugehörige erste Teil ist nicht erschienen.")
                continue
            faellig.append(p)
    fehler = None
    if faellig:
        try:
            fehler = instagram(faellig, erledigt)
        except Fehler as e:
            fehler = e
    else:
        print("Nichts fällig.")
    try:
        auf_youtube(erledigt)
    except (Fehler, youtube.Fehler) as e:  # YouTube hält Instagram nie auf
        print(f"::warning::YouTube: {e}")
        fehler = fehler or Fehler("YouTube-Upload fehlgeschlagen, nächster Lauf versucht es wieder")
    sichern("Stand")
    if fehler:
        raise fehler


def auf_youtube(erledigt):
    """Lädt höchstens ein Reel hoch, das auf Instagram schon erschienen ist. Ohne Anmeldung passiert nichts."""
    if not (Z / "youtube.enc").exists():
        return
    for p in json.loads((W / "plan.json").read_text()):
        stand = erledigt.get(p["id"], {})
        if not p.get("youtube") or "fertig" not in stand or "youtube" in stand:
            continue
        if jetzt() - dt.datetime.fromisoformat(stand["fertig"]) > YT_SPAETESTENS:
            continue
        kopf, video = auspacken(p["id"])
        youtube.hochladen(video, kopf["yt_titel"], kopf["yt_text"])
        stand["youtube"] = jetzt().isoformat()
        schreib("erledigt.json", erledigt)
        print("Auf YouTube hochgeladen.")
        return


def instagram(faellig, erledigt):
    """Fällige Kommentare und höchstens ein Video. Gibt einen Kommentarfehler zurück, statt ihn zu werfen."""
    token = token_holen()
    ich = konto(token)
    fehler = None
    for p in faellig:
        if p.get("art") == "kommentar":
            try:
                kommentieren(p, ich, token, erledigt)
            except Fehler as e:  # ein Kommentar darf das nächste Video nicht aufhalten
                fehler = e
    videos = [p["id"] for p in faellig if p.get("art") != "kommentar"]
    if videos:
        veroeffentlichen(videos[0], ich, token, erledigt)
    return fehler


def veroeffentlichen(kennung, ich, token, erledigt):
    kopf, video = auspacken(kennung)
    fertig = lambda: (erledigt.__setitem__(kennung, {"fertig": jetzt().isoformat()}), schreib("erledigt.json", erledigt))
    if kennung in erledigt and schon_da(ich, token, kopf["text"]):
        fertig()
        print("War schon veröffentlicht, Stand nachgetragen.")
        return
    datei = W / "oeffentlich" / f"{kennung}.mp4"
    datei.parent.mkdir(exist_ok=True)
    datei.write_bytes(video)
    sichern("Video")
    url = f"{ROH}/{git('rev-parse', 'HEAD')}/oeffentlich/{kennung}.mp4"
    erreichbar(url, len(video))
    behaelter = api("POST", f"{ich}/media", token, media_type="REELS", video_url=url, caption=kopf["text"])["id"]
    for _ in range(10):
        stand = api("GET", behaelter, token, fields="status_code")["status_code"]
        if stand == "FINISHED":
            break
        if stand in ("ERROR", "EXPIRED"):
            raise Fehler(f"Instagram konnte das Video nicht verarbeiten: {stand}")
        time.sleep(WARTEN / 2)
    else:
        raise Fehler("Instagram ist mit dem Video nicht rechtzeitig fertig geworden")
    # Vor dem Veröffentlichen vermerken: bricht der Lauf danach ab, prüft der nächste erst das Konto
    erledigt[kennung] = {"versucht": jetzt().isoformat()}
    schreib("erledigt.json", erledigt)
    sichern("Versuch")
    api("POST", f"{ich}/media_publish", token, creation_id=behaelter)
    fertig()
    datei.unlink()
    print("Veröffentlicht.")


WERTE = ["views", "reach", "likes", "comments", "shares", "saved", "total_interactions",
         "ig_reels_avg_watch_time", "ig_reels_video_view_total_time", "reels_skip_rate"]


def zahlen():
    token = token_holen()
    ich = konto(token)
    ergebnis = {"zeit": jetzt().isoformat(), "konto": api("GET", ich, token, fields="followers_count,media_count"), "beitraege": [], "fehlend": {}}
    for m in api("GET", f"{ich}/media", token, fields="id,caption,timestamp,permalink", limit="60").get("data", []):
        werte = {}
        for w in WERTE:  # einzeln, damit ein nicht unterstützter Wert die anderen nicht mitreißt
            if w in ergebnis["fehlend"]:
                continue
            try:
                d = api("GET", f"{m['id']}/insights", token, metric=w)["data"]
                werte[w] = d[0]["values"][0]["value"] if d else None
            except (Fehler, KeyError, IndexError) as e:
                ergebnis["fehlend"][w] = str(e)
        ergebnis["beitraege"].append({**m, "werte": werte})
    if (Z / "youtube.enc").exists():
        try:
            ergebnis["youtube"] = youtube.statistik()
        except youtube.Fehler as e:
            ergebnis["fehlend"]["youtube"] = str(e)
    pw = os.urandom(32).hex()
    kopf = lauf("openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(Z / "zahlen_oeffentlich.pem"), "-pkeyopt",
                "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256", input=pw.encode())
    (Z / "zahlen").mkdir(exist_ok=True)
    (Z / "zahlen" / f"{jetzt():%Y-%m-%dT%H%M}.bin").write_bytes(kopf + aes(json.dumps(ergebnis, ensure_ascii=False).encode(), pw))
    print("Zahlen gespeichert.")
    sichern("Zahlen")


if __name__ == "__main__":
    try:
        {"einrichten": einrichten, "posten": posten, "zahlen": zahlen}[sys.argv[1]]()
    except Fehler as e:
        print(f"::error::{e}")
        sys.exit(1)
