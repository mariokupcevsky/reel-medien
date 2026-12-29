"""Veröffentlicht eigene Reels auf der Facebook-Seite des Kanals und liest deren Zahlen.

Braucht FB_TOKEN (GitHub-Secret, Systemnutzer mit Zugriff auf genau diese Seite).
Protokolle sind öffentlich: kein Schlüssel, kein Text, keine Kennung und kein Seitenname in der Ausgabe.
"""
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

API = os.environ.get("FB_API", "https://graph.facebook.com")
HOCH = os.environ.get("FB_HOCH", "https://rupload.facebook.com")
VERSION = os.environ.get("FB_VERSION", "v26.0")
SEITE_HASH = os.environ.get("SEITE_HASH", "5f5f0d630cdb38bf88a93a3fc6faca25742e1611dbe64458ba129d60c0165131")  # sha256 des Seitennamens, klein, gerades Hochkomma
WARTEN = float(os.environ.get("WARTEN", "60"))
WERTE = ["blue_reels_play_count", "fb_reels_total_plays", "post_total_media_view_unique", "post_media_view", "post_video_views_unique", "post_video_view_time", "post_video_avg_time_watched", "post_video_social_actions"]


class Fehler(Exception):
    pass


def bereit():
    return bool(os.environ.get("FB_TOKEN", "").strip())


def ruf(methode, url, token, daten=None, kopf=None, art="Bearer"):
    anfrage = urllib.request.Request(url, daten, {"Authorization": f"{art} {token}", **(kopf or {})}, method=methode)
    try:
        with urllib.request.urlopen(anfrage, timeout=300) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            f = json.load(e).get("error", {})
        except (ValueError, AttributeError):
            f = {}
        raise Fehler(f"HTTP {e.code}, Code {f.get('code')}, Untercode {f.get('error_subcode')}") from None
    except (OSError, ValueError):
        raise Fehler("Schnittstelle nicht erreichbar oder Antwort unlesbar") from None


def api(methode, pfad, token, **felder):
    return ruf(methode, f"{API}/{VERSION}/{pfad}?{urllib.parse.urlencode(felder)}", token)


def seite():
    """Kennung und Seitenschlüssel der erwarteten Seite. Andere Seiten werden nie benutzt."""
    token = os.environ["FB_TOKEN"].strip()
    for s in api("GET", "me/accounts", token, fields="id,name,access_token", limit="100").get("data", []):
        name = s.get("name", "").strip().lower().replace("’", "'")
        if hashlib.sha256(name.encode()).hexdigest() == SEITE_HASH and s.get("access_token"):
            return s["id"], s["access_token"]
    raise Fehler("Der Schlüssel sieht die erwartete Seite nicht")


def pruefen():
    """Zeilen ohne Namen und Kennungen: was der Schlüssel darf und ob er nur die erwartete Seite sieht."""
    token = os.environ["FB_TOKEN"].strip()
    aus = []
    for name, frage in (("Seiten", lambda: len(api("GET", "me/accounts", token, fields="id", limit="100")["data"])),
                        ("Erwartete Seite", lambda: "ja" if seite() else "nein"),
                        ("Rechte", lambda: ", ".join(sorted(r["permission"] for r in api("GET", "me/permissions", token)["data"] if r["status"] == "granted"))),
                        ("Ablauf", lambda: api("GET", "debug_token", token, input_token=token)["data"].get("expires_at") or "keiner"),
                        ("Rechte laut Prüfung", lambda: ", ".join(sorted(api("GET", "debug_token", token, input_token=token)["data"].get("scopes", []))))):
        try:
            aus.append(f"{name}: {frage()}")
        except (Fehler, KeyError) as e:
            aus.append(f"{name}: Fehler, {e}")
    return aus


def reels(ich, token, felder="id,description", limit="25"):
    return api("GET", f"{ich}/video_reels", token, fields=felder, limit=limit).get("data", [])


def hochladen(video, text):
    """Gibt True zurück, wenn neu veröffentlicht wurde, False, wenn das Reel schon da war."""
    ich, token = seite()
    text = text.strip()
    if any((r.get("description") or "").strip() == text for r in reels(ich, token)):
        return False
    kennung = api("POST", f"{ich}/video_reels", token, upload_phase="start")["video_id"]
    antwort = ruf("POST", f"{HOCH}/video-upload/{VERSION}/{kennung}", token, video,
                  {"offset": "0", "file_size": str(len(video)), "Content-Type": "application/octet-stream"}, art="OAuth")
    if not antwort.get("success"):
        raise Fehler("Das Video wurde nicht angenommen")
    api("POST", f"{ich}/video_reels", token, upload_phase="finish", video_id=kennung, video_state="PUBLISHED", description=text)
    for _ in range(10):
        try:
            s = api("GET", kennung, token, fields="status").get("status", {})
        except Fehler:  # direkt nach dem Veröffentlichen kennt Facebook das Video manchmal kurz nicht (Code 100/33)
            s = {}
        if (s.get("publishing_phase") or {}).get("status") == "complete":
            return True
        if s.get("video_status") == "error" or any((s.get(p) or {}).get("status") == "error" for p in ("processing_phase", "publishing_phase")):
            raise Fehler("Facebook konnte das Video nicht verarbeiten")
        time.sleep(WARTEN / 2)
    raise Fehler("Facebook ist mit dem Video nicht rechtzeitig fertig geworden")


def statistik():
    ich, token = seite()
    fehlend, aus = {}, []
    for r in reels(ich, token, "id,description,created_time,permalink_url", "50"):
        werte = {}
        for w in WERTE:  # einzeln, damit ein nicht unterstützter Wert die anderen nicht mitreißt
            if w in fehlend:
                continue
            try:
                d = api("GET", f"{r['id']}/video_insights", token, metric=w).get("data", [])
                werte[w] = d[0]["values"][0]["value"] if d else None
            except (Fehler, KeyError, IndexError) as e:
                fehlend[w] = str(e)
        for w in ("likes", "comments"):
            try:
                werte[w] = api("GET", f"{r['id']}/{w}", token, summary="true", limit="0")["summary"]["total_count"]
            except (Fehler, KeyError) as e:
                fehlend[w] = str(e)
        aus.append({**r, "werte": werte})
    return {"reels": aus, "fehlend": fehlend}
