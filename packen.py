"""Verschlüsselt ein Video samt Bildunterschrift: packen.py <kennung> <video.mp4> <text.txt> [youtube.json]
youtube.json: {"yt_titel": ..., "yt_text": ...}, dann in plan.json "youtube": true setzen.
Für einen Kommentar statt eines Videos: - als <video.mp4>, in plan.json dazu "art": "kommentar" und "nach": "<kennung des Beitrags>".
Braucht nur zustand/oeffentlich.pem. Lesen kann das Paket erst der Ablauf mit dem Secret."""
import hashlib, json, os, pathlib, secrets, subprocess, sys
W = pathlib.Path(os.environ.get("ARBEITSORDNER", "."))
kennung, video, text = sys.argv[1], b"" if sys.argv[2] == "-" else pathlib.Path(sys.argv[2]).read_bytes(), pathlib.Path(sys.argv[3]).read_text()
zusatz = json.loads(pathlib.Path(sys.argv[4]).read_text()) if len(sys.argv) > 4 else {}
kopf = json.dumps({**zusatz, "text": text.strip(), "sha256": hashlib.sha256(video).hexdigest()}).encode()
pw = secrets.token_hex(32)
schluessel = subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", str(W / "zustand/oeffentlich.pem"), "-pkeyopt",
                             "rsa_padding_mode:oaep", "-pkeyopt", "rsa_oaep_md:sha256"], input=pw.encode(), capture_output=True, check=True).stdout
assert len(schluessel) == 384
inhalt = subprocess.run(["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-salt", "-pass", "env:PW"],
                        input=len(kopf).to_bytes(4, "big") + kopf + video, env={**os.environ, "PW": pw}, capture_output=True, check=True).stdout
(W / "pakete").mkdir(exist_ok=True)
(W / "pakete" / f"{kennung}.bin").write_bytes(schluessel + inhalt)
