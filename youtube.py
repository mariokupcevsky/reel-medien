"""Lädt ein Video als YouTube Short hoch.

  youtube.py anmelden        einmalig: zeigt einen Code für google.com/device, legt den Zugang verschlüsselt ab
  youtube.py pruefen         prüft Zugang und Kanal, lädt nichts hoch

Braucht die GitHub-Secrets YT_CLIENT_ID und YT_CLIENT_SECRET. Aus posten.py: hochladen(video, titel, text).
Die Protokolle sind öffentlich: hier werden nie Schlüssel, Texte oder der Kanalname ausgegeben. Der Anmeldecode
ist öffentlich sichtbar, taugt aber nur für einen Zugang zum erwarteten Kanal, jeder andere wird verworfen.
"""
import hashlib, json, os, pathlib, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

KONTO = os.environ.get("YT_KONTO", "https://oauth2.googleapis.com")
API = os.environ.get("YT_API", "https://www.googleapis.com")
BEREICH = "https://www.googleapis.com/auth/youtube"
KANAL_HASH = os.environ.get("YT_KANAL_HASH", "f14c997138bdef711da0fd89eb7e74407e97984d5d194402cb2ee31abd6a5b94")  # sha256 des Handles ohne @
DATEI = pathlib.Path(os.environ.get("ARBEITSORDNER", ".")) / "zustand/youtube.enc"
PAUSE = float(os.environ.get("YT_PAUSE", "1"))


class Fehler(Exception):
    pass


def ruf(methode, url, daten=None, kopf=None):
    """(Status, Kopfzeilen, JSON). Fehlertexte bleiben draußen, nur der kurze Grund kommt mit."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url, daten, kopf or {}, method=methode), timeout=300) as r:
            roh = r.read()
            return r.status, r.headers, json.loads(roh) if roh else {}
    except urllib.error.HTTPError as e:
        try:
            j = json.load(e)
        except ValueError:
            j = {}
        return e.code, e.headers, j
    except (urllib.error.URLError, TimeoutError):
        return 0, {}, {}


def grund(j):
    f = j.get("error")
    return f if isinstance(f, str) else ((f or {}).get("errors") or [{}])[0].get("reason", "unbekannt")


def kunde():
    a, b = os.environ.get("YT_CLIENT_ID", "").strip(), os.environ.get("YT_CLIENT_SECRET", "").strip()
    if not (a and b):
        raise Fehler("YT_CLIENT_ID oder YT_CLIENT_SECRET fehlt in den Secrets")
    return {"client_id": a, "client_secret": b}


def aes(daten, auf=False):
    r = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-d" if auf else "-salt", "-pass", "env:PW"],
                       input=daten, capture_output=True, env={**os.environ, "PW": kunde()["client_secret"]})
    if r.returncode:
        raise Fehler("Zugang lässt sich nicht lesen. Wurde das Secret geändert? Dann neu anmelden.")
    return r.stdout


def form(pfad, **felder):
    return ruf("POST", f"{KONTO}/{pfad}", urllib.parse.urlencode(felder).encode())


def kanal_pruefen(token):
    s, _, j = ruf("GET", f"{API}/youtube/v3/channels?part=snippet,contentDetails&mine=true", kopf={"Authorization": f"Bearer {token}"})
    if s != 200:
        raise Fehler(f"Kanal nicht lesbar: HTTP {s}, {grund(j)}")
    for k in j.get("items", []):
        name = k["snippet"].get("customUrl", "").lstrip("@").lower()
        if hashlib.sha256(name.encode()).hexdigest() == KANAL_HASH:
            return k["contentDetails"]["relatedPlaylists"]["uploads"]
    raise Fehler("Der Zugang gehört nicht zum erwarteten Kanal. Es wird nichts hochgeladen.")


def anmelden():
    k = kunde()
    s, _, j = form("device/code", client_id=k["client_id"], scope=BEREICH)
    if s != 200:
        raise Fehler(f"Anmeldung nicht gestartet: HTTP {s}, {grund(j)}")
    print(f"Code: {j['user_code']}   eingeben auf {j.get('verification_url', 'https://www.google.com/device')}", flush=True)
    ende, takt = time.time() + j["expires_in"], j.get("interval", 5)
    while time.time() < ende:
        time.sleep(takt * PAUSE)
        s, _, t = form("token", **k, device_code=j["device_code"], grant_type="urn:ietf:params:oauth:grant-type:device_code")
        if s == 200:
            kanal_pruefen(t["access_token"])
            DATEI.parent.mkdir(exist_ok=True)
            DATEI.write_bytes(aes(t["refresh_token"].encode()))
            print("Zugang gespeichert, Kanal stimmt.")
            return
        if grund(t) == "slow_down":
            takt += 5
        elif grund(t) != "authorization_pending" and s:
            raise Fehler(f"Anmeldung abgebrochen: {grund(t)}")
    raise Fehler("Der Code ist abgelaufen, bitte neu starten")


def zugang():
    if not DATEI.exists():
        raise Fehler("YouTube ist noch nicht angemeldet")
    s, _, j = form("token", **kunde(), refresh_token=aes(DATEI.read_bytes(), auf=True).decode(), grant_type="refresh_token")
    if s != 200:
        raise Fehler(f"Zugang abgelehnt: HTTP {s}, {grund(j)}")
    return j["access_token"]


def statistik():
    """Öffentliche Zähler der letzten 50 eigenen Videos: Aufrufe, Likes, Kommentare."""
    token = zugang()
    auth = {"Authorization": f"Bearer {token}"}
    liste = kanal_pruefen(token)
    s, _, j = ruf("GET", f"{API}/youtube/v3/playlistItems?part=contentDetails&maxResults=50&playlistId={liste}", kopf=auth)
    if s != 200:
        raise Fehler(f"Uploads nicht lesbar: HTTP {s}, {grund(j)}")
    ids = ",".join(i["contentDetails"]["videoId"] for i in j.get("items", []))
    if not ids:
        return []
    s, _, j = ruf("GET", f"{API}/youtube/v3/videos?part=snippet,statistics,status&id={ids}", kopf=auth)
    if s != 200:
        raise Fehler(f"Zahlen nicht lesbar: HTTP {s}, {grund(j)}")
    return [{"id": v["id"], "titel": v["snippet"]["title"], "zeit": v["snippet"]["publishedAt"], "sichtbar": v["status"]["privacyStatus"], "werte": v["statistics"]}
            for v in j.get("items", [])]


def hochladen(video, titel, text):
    """Lädt öffentlich hoch und gibt die Kennung zurück. Liegt der Titel schon unter den letzten Uploads, passiert nichts."""
    titel = titel.strip()
    if not titel or len(titel) > 100 or len(text.encode()) > 5000 or any(z in titel + text for z in "<>"):
        raise Fehler("Titel oder Beschreibung passt nicht zu YouTubes Grenzen")
    token = zugang()
    auth = {"Authorization": f"Bearer {token}"}
    liste = kanal_pruefen(token)

    def schon_da():
        s, _, j = ruf("GET", f"{API}/youtube/v3/playlistItems?part=snippet&maxResults=20&playlistId={liste}", kopf=auth)
        if s == 404:  # ein leerer Kanal hat noch keine Liste
            return None
        if s != 200:
            raise Fehler(f"Uploads nicht lesbar: HTTP {s}, {grund(j)}")
        return next((i["snippet"]["resourceId"]["videoId"] for i in j.get("items", []) if i["snippet"]["title"] == titel), None)

    if da := schon_da():
        return da
    meta = {"snippet": {"title": titel, "description": text, "categoryId": "24", "defaultLanguage": "de", "defaultAudioLanguage": "de"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    s, k, j = ruf("POST", f"{API}/upload/youtube/v3/videos?uploadType=resumable&part=snippet%2Cstatus", json.dumps(meta).encode(),
                  {**auth, "Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Length": str(len(video)), "X-Upload-Content-Type": "video/mp4"})
    if s != 200:
        raise Fehler(f"Hochladen nicht gestartet: HTTP {s}, {grund(j)}")
    ziel, ab = k["Location"], 0
    for versuch in range(6):
        teil = {**auth, "Content-Type": "video/mp4"}
        if ab:
            teil["Content-Range"] = f"bytes {ab}-{len(video) - 1}/{len(video)}"
        s, _, j = ruf("PUT", ziel, video[ab:], teil)
        while s not in (200, 201):
            if s and s not in (308, 500, 502, 503, 504):
                raise Fehler(f"Hochladen fehlgeschlagen: HTTP {s}, {grund(j)}")
            time.sleep(PAUSE * 2 ** versuch)
            s, k, j = ruf("PUT", ziel, b"", {**auth, "Content-Range": f"bytes */{len(video)}"})
            if s == 308:
                ab = int(k["Range"].split("-")[1]) + 1 if k.get("Range") else 0
                break
            versuch += 1
            if versuch > 6:
                raise Fehler("YouTube antwortet nicht")
        if s in (200, 201):
            if j.get("status", {}).get("privacyStatus") != "public":
                print("::warning::YouTube hat das Video nicht öffentlich gestellt")
            return j["id"]
    raise Fehler("Hochladen nach mehreren Versuchen abgebrochen")


if __name__ == "__main__":
    try:
        {"anmelden": anmelden, "pruefen": lambda: (kanal_pruefen(zugang()), print("Zugang und Kanal stimmen."))}[sys.argv[1]]()
    except Fehler as e:
        print(f"::error::{e}")
        sys.exit(1)
