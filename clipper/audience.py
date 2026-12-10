"""Abonnés des comptes de clips, relevés une fois par jour.

L'objectif du compte, ce sont les abonnés. Buffer ne les donne pas (ni par
post pour TikTok et YouTube, ni par compte) : on les lit à la source quand
c'est possible.

- YouTube : nombre d'abonnés de la chaîne (YouTube Data API, clé YOUTUBE_API_KEY),
  la chaîne étant celle que Buffer publie (identifiant lu dans Buffer).
- Instagram : `followers_count` du compte (jeton INSTAGRAM_ACCESS_TOKEN, s'il est valide).
- TikTok : aucune API ouverte ; la colonne reste vide.

Relevé : `_agent/abonnes-comptes.csv` (une ligne par jour).
"""
import csv
import io

import requests

REPORT_NAME = "abonnes-comptes.csv"
PLATFORMS = ("instagram", "tiktok", "youtube")
YT = "https://www.googleapis.com/youtube/v3"
INSTAGRAM_API = "https://graph.instagram.com/v26.0"


def read_counts(env, publisher, session=None):
    """{réseau: abonnés} pour les réseaux lisibles ; un réseau illisible est absent."""
    http = session or requests.Session()
    counts, errors = {}, []
    buffer = getattr(publisher, "buffer", None)
    channel_id = ""
    if buffer is not None and buffer.configured:
        try:
            buffer.channels()
            channel_id = buffer.service_ids.get("youtube", "")
        except Exception as exc:
            errors.append(f"Buffer : {exc}")
    if channel_id and env.get("YOUTUBE_API_KEY"):
        try:
            resp = http.get(f"{YT}/channels", timeout=30,
                            params={"part": "statistics", "id": channel_id, "key": env["YOUTUBE_API_KEY"]})
            resp.raise_for_status()
            items = resp.json().get("items") or []
            stats = (items[0].get("statistics") or {}) if items else {}
            if stats.get("subscriberCount") is not None:
                counts["youtube"] = int(stats["subscriberCount"])
        except Exception as exc:
            errors.append(f"YouTube : {type(exc).__name__}")
    token = env.get("INSTAGRAM_ACCESS_TOKEN") or ""
    if token:
        try:
            resp = http.get(f"{INSTAGRAM_API}/me", params={"fields": "followers_count"}, timeout=30,
                            headers={"Authorization": f"Bearer {token}"})
            resp.raise_for_status()
            if resp.json().get("followers_count") is not None:
                counts["instagram"] = int(resp.json()["followers_count"])
        except Exception as exc:
            errors.append(f"Instagram : {type(exc).__name__}")
    return counts, errors


def snapshot(state, env, publisher, now, log=print, session=None):
    """Relevé du jour (une fois par jour). Renvoie True si une ligne a été ajoutée."""
    day = f"{now:%Y-%m-%d}"
    rows = state.setdefault("audience", [])
    if rows and rows[-1].get("date") == day:
        return False
    counts, errors = read_counts(env, publisher, session)
    for error in errors:
        log(f"[abonnés] {error}")
    if not counts:
        return False
    rows.append({"date": day, **counts})
    log("[abonnés] " + ", ".join(f"{p} {n}" for p, n in counts.items()))
    return True


def to_csv(state):
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["date"] + [f"{p} abonnés" for p in PLATFORMS])
    for row in state.get("audience") or []:
        writer.writerow([row["date"]] + [row.get(p, "") for p in PLATFORMS])
    return out.getvalue()
