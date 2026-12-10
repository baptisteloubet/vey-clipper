"""Juge des lives avant montage.

Le montage est l'étape chère (un passage de GitHub Actions, une place parmi les
montages du jour). Avant de le lancer, l'IA lit les titres que les spectateurs
ont donnés à leurs clips Twitch et note chaque live : un inconnu qui scrolle
comprendra-t-il, y a-t-il une réaction forte, est-ce un sujet du jour (foot,
buzz, actu) ? Le seul clip qui a percé sur TikTok (le 28/11) était une réaction
de streamer à un but de foot du moment, pas un moment de jeu.

Un appel Gemini par recherche, pour les `judge.max_candidates` lives les mieux
classés par les vues. En cas d'échec, le classement par les vues est gardé.
"""
import json
import re

import requests

from .writer import GEMINI_API, DEFAULT_MODEL

PROMPT = """Tu choisis quels lives Twitch FR transformer en vidéos courtes (TikTok, Shorts, Reels)
pour un compte de clips qui veut toucher un public LARGE, qui ne connaît ni le streamer ni le jeu.

Pour chaque live : le streamer, la catégorie Twitch et les titres que les spectateurs ont donnés
à leurs clips, avec leurs vues.

{lives}

Rends UNIQUEMENT un tableau JSON, un objet par live, "id" étant le numéro du live :
[{{"id": 1, "note": 0-10, "actu": true/false}}]

- "note" : potentiel viral auprès d'un public large.
  Haut : réaction forte, humour, clash, moment absurde ou émouvant, compréhensible sans contexte,
  réaction à un sujet que tout le monde suit (match de foot, buzz, annonce, polémique).
  Bas : moment de jeu technique, blague interne à la communauté, il faut connaître le contexte.
- "actu" : true seulement si les titres parlent d'un événement réel et récent (match, résultat,
  annonce, buzz, polémique du moment). Un moment de jeu vidéo n'est pas de l'actu.
- Juge uniquement sur ces titres. N'invente rien.
"""


def _lives(candidates):
    lines = []
    for number, cand in enumerate(candidates, 1):
        top = sorted(cand.pool or cand.clips or [], key=lambda c: -c.get("views", 0))[:6]
        titles = "; ".join(f"« {c.get('title') or '?'} » ({c.get('views', 0)} vues)" for c in top)
        lines.append(f"- live {number} | {cand.channel} | {cand.game or '?'} | {titles or cand.title}")
    return "\n".join(lines)


class Judge:
    def __init__(self, env, settings, model="", session=None):
        self.key = env.get("GEMINI_API_KEY") or ""
        self.settings = settings or {}
        self.model = model or env.get("GEMINI_MODEL") or DEFAULT_MODEL
        self.http = session or requests.Session()

    @property
    def configured(self):
        return bool(self.settings.get("enabled")) and bool(self.key)

    def ask(self, candidates):
        """{rang du live (0, 1…): {"note", "actu"}} ; lève une erreur si la réponse est illisible."""
        resp = self.http.post(
            GEMINI_API.format(model=self.model), timeout=60,
            headers={"x-goog-api-key": self.key, "Content-Type": "application/json"},
            json={"contents": [{"parts": [{"text": PROMPT.format(lives=_lives(candidates))}]}],
                  "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2}})
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini {resp.status_code} : {resp.text[:200]}")
        try:
            raw = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip())
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError(f"réponse Gemini illisible ({exc})")
        if isinstance(data, dict):   # {"lives": [...]} : le tableau est rangé sous une clé
            data = next((v for v in data.values() if isinstance(v, list)), [])
        out = {}
        for position, item in enumerate(data if isinstance(data, list) else []):
            if not isinstance(item, dict):
                continue
            try:
                note = max(0.0, min(10.0, float(item["note"])))
            except (KeyError, TypeError, ValueError):
                continue
            digits = re.sub(r"\D", "", str(item.get("id", "")))
            rank = int(digits) - 1 if digits else position   # sans numéro : l'ordre de la liste
            if 0 <= rank < len(candidates):
                out[rank] = {"note": note, "actu": str(item.get("actu")).lower() == "true"}
        return out

    def rank(self, candidates, log=print):
        """Les candidats reclassés : vues × (0,25 + note/10), × bonus si sujet du jour.

        Seuls les `max_candidates` premiers sont notés ; les autres gardent leur rang derrière.
        """
        if not self.configured or not candidates:
            return candidates
        head = sorted(candidates, key=lambda c: -c.score)[:self.settings.get("max_candidates") or 12]
        try:
            notes = self.ask(head)
        except Exception as exc:
            log(f"[juge] classement par les vues gardé ({exc})")
            return candidates
        bonus = float(self.settings.get("topical_bonus") or 1)
        for rank, cand in enumerate(head):
            verdict = notes.get(rank)
            if not verdict:
                continue
            cand.appeal, cand.topical = verdict["note"], verdict["actu"]
            cand.score *= (0.25 + verdict["note"] / 10) * (bonus if verdict["actu"] else 1)
        log(f"[juge] {len(notes)} live(s) noté(s) sur {len(head)}, dont "
            f"{sum(1 for v in notes.values() if v['actu'])} sur un sujet du jour")
        chosen = {id(c) for c in head}
        rest = [c for c in candidates if id(c) not in chosen]
        return sorted(head, key=lambda c: -c.score) + rest
