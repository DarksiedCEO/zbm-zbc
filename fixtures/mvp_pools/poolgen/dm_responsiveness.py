"""DM responsiveness set for RR-S6 (consented Instagram / Facebook test DMs, sent by a person, manual-assist).

RR pool B plants one DM inbox behaviour per business (``dm_never``, ``dm_slow``, ``dm_auto_reply_only``), but not the
consent scope, the plan, the person's send log or the exported thread RR-S6 must check. This set adds them,
separately (pool B is unchanged).

One record per engagement: a fictional service business (vertical, language, time zone, hours, its Instagram and
Facebook handles), its written consent record (consent id, the business it names, recorded-at, optional expiry and
revocation, consented channels, local windows, the limit and what is used) or none, the request (how many tests,
over how many days), the planning time, the person's send records and the exported threads (one per channel). The
answer key says the plan (or the consent gates that refuse it), each planned test's status and score, and the
violations.

Ground truth is planted:
- the plan follows the RR-S6 planning rules. This generator finds each candidate slot by intersecting the window
  with the business's hours as intervals (the agent cuts at boundaries; the oracle groups minute by minute), and
  converts local time with a fixed 2026-2027 DST table;
- per planned test it plants what the person did (a clean send at a planted delay and app-clock skew, or one fault)
  and what the business did (a planted reply delay and roles), and writes the status and score from those plants
  with the documented precedence. Reply delays are bounded so every planted reply lands at least a minute before
  the next ZBM message on its channel and before consent ends (expiry or revocation), except the ``crosses_next``
  trap, whose late reply lands after the next test went out, and the planted follow-up just after the next test.
  A post-pass over the planted messages then applies the attribution rule: a verified test with any ZBM message
  before it on its thread is a later test and is never scored, a reply or not (``later_test_on_thread``, AEGIS
  round 3); a reply after the next ZBM message to an unanswered test is credited to neither, and a reply to the
  first ZBM message on its thread is credited only when no other message lies in the 60 minutes before that
  message (``reply_attribution_ambiguous``);
- each business has a configured list of automated texts (``automated_texts``, sometimes empty). A human label on a
  text whose skeleton (NFKC, casefold, letters and digits only) equals a configured or exported automated text's is
  planted as ``label_conflict`` (exact copies; case, whitespace, punctuation, emoticon and quote variants; and a
  configured text with no automated copy in the thread);
- ``dm_responsiveness_oracle`` re-derives every answer from the record alone.

Time: instants are UTC ``YYYY-MM-DDTHH:MM:SSZ``. About 1 business in 15 is in a zone the agent does not support.
One window set reaches 00:30-03:30, so on the DST dates its slot is skipped or repeated and must be dropped.
"""

from __future__ import annotations

import unicodedata
from datetime import date, datetime, timedelta

from . import common
from .common import Stream
from .verticals import NAME_SUFFIX, NAME_WORDS, VERTICAL_IDS

POOL_ID = "dm-responsiveness"
ENGAGEMENTS = 900

CHANNELS = ("instagram_dm", "facebook_message")
SENDERS = {"instagram_dm": "zbm_media_ig", "facebook_message": "zbm_media_fb"}
OTHER_SENDER = "zbm_staff_personal"          # a persona beyond the tagged ZBM account (planted fault)
TAG = {"en": "(ZBM responsiveness test - ref {ref})", "es": "(prueba de respuesta de ZBM - ref {ref})"}
ENQUIRIES = {
    "med_spa": {
        "en": ("Hi! Do you have any openings next week for a consultation? I'd like to ask about pricing.",
               "Hello, are you taking new clients for facials this month?"),
        "es": ("Hola, ¿tienen citas disponibles la próxima semana para una consulta? Quisiera saber los precios.",
               "Hola, ¿están aceptando clientes nuevos para faciales este mes?")},
    "dental": {
        "en": ("Hi, are you accepting new patients? I'd like to book a cleaning.",
               "Hello, do you have an opening this week for a checkup?"),
        "es": ("Hola, ¿aceptan pacientes nuevos? Quisiera hacer una cita para una limpieza.",
               "Hola, ¿tienen una cita disponible esta semana para una revisión?")},
    "personal_injury_law": {
        "en": ("Hi, I was in a car accident last month. Do you offer free consultations?",
               "Hello, can someone tell me how a case review works with your office?"),
        "es": ("Hola, tuve un accidente de auto el mes pasado. ¿Ofrecen consultas gratis?",
               "Hola, ¿alguien me puede explicar cómo funciona una revisión de caso con ustedes?")},
    "hvac": {
        "en": ("Hi, my AC is blowing warm air. Can someone come out this week?",
               "Hello, do you do furnace tune-ups, and how soon can you schedule one?"),
        "es": ("Hola, mi aire acondicionado echa aire caliente. ¿Pueden venir esta semana?",
               "Hola, ¿hacen mantenimiento de calefacción y cuándo pueden venir?")},
    "plumbing": {
        "en": ("Hi, my kitchen sink is draining really slowly. Can you send someone this week?",
               "Hello, do you install water heaters, and could I get a quote?"),
        "es": ("Hola, el fregadero de mi cocina drena muy lento. ¿Pueden mandar a alguien esta semana?",
               "Hola, ¿instalan calentadores de agua y me pueden dar un presupuesto?")},
    "auto_dealer_service": {
        "en": ("Hi, can I book an oil change and tire rotation for this week?",
               "Hello, my check engine light came on. When is your next service opening?"),
        "es": ("Hola, ¿puedo hacer una cita para cambio de aceite y rotación de llantas esta semana?",
               "Hola, se prendió la luz de revisar motor. ¿Cuándo tienen una cita de servicio?")},
    "restaurant": {
        "en": ("Hi, do you take reservations for a party of six this Saturday?",
               "Hello, do you cater small office lunches?"),
        "es": ("Hola, ¿aceptan reservaciones para seis personas este sábado?",
               "Hola, ¿hacen servicio de comida para almuerzos de oficina pequeños?")},
    "insurance_agency": {
        "en": ("Hi, I'm looking for a quote on auto insurance. Can someone help me?",
               "Hello, do you offer renters insurance, and what do you need from me for a quote?"),
        "es": ("Hola, busco una cotización de seguro de auto. ¿Alguien me puede ayudar?",
               "Hola, ¿ofrecen seguro para inquilinos y qué necesitan para una cotización?")},
}
REPLIES = {
    "human": {"en": ("Hi! Yes, we can help with that. What day works best for you?",
                     "Thanks for reaching out. Can you share a good number to call you?",
                     "Hello, we have openings on Tuesday and Thursday afternoon."),
              "es": ("¡Hola! Sí, le podemos ayudar. ¿Qué día le queda mejor?",
                     "Gracias por escribirnos. ¿Nos comparte un número para llamarle?",
                     "Hola, tenemos citas el martes y el jueves por la tarde.")},
    "business_auto_reply": {"en": ("Thanks for your message! We will get back to you as soon as we can.",),
                            "es": ("¡Gracias por su mensaje! Le responderemos lo antes posible.",)},
    "business_away_message": {"en": ("We are away right now and will reply when we are back in the office.",),
                              "es": ("En este momento no estamos disponibles. Le responderemos al regresar.",)},
    "meta_instant_reply": {"en": ("Thanks for contacting us. We typically reply within a day.",),
                           "es": ("Gracias por contactarnos. Normalmente respondemos en un día.",)},
    "meta_faq": {"en": ("Frequently asked: our hours, our location and how to book are on our page.",),
                 "es": ("Preguntas frecuentes: nuestro horario, ubicación y cómo hacer una cita están en la "
                        "página.",)},
}
FOLLOW_UPS = {"en": ("Just following up on our chat - are you still interested?",),
              "es": ("Solo para dar seguimiento a nuestra conversación, ¿sigue interesado?",)}
EARLIER = {"en": ("Thanks for following our page!", "Hi, we saw your comment on our post."),
           "es": ("¡Gracias por seguir nuestra página!", "Hola, vimos su comentario en nuestra publicación.")}
ACTIVE_S = 3600                                # a business message this soon before a test: the thread is active
AUTOMATED = ("business_auto_reply", "business_away_message", "meta_instant_reply", "meta_faq")

ZONES = ("America/Los_Angeles", "America/Phoenix", "America/Denver", "America/Chicago", "America/New_York")
UNSUPPORTED = ("America/Anchorage", "Pacific/Honolulu")
STD_H = {"America/Los_Angeles": -8, "America/Denver": -7, "America/Phoenix": -7, "America/Chicago": -6,
         "America/New_York": -5, "America/Anchorage": -9, "Pacific/Honolulu": -10}
NO_DST = {"America/Phoenix", "Pacific/Honolulu"}
DST_DATES = {2026: (date(2026, 3, 8), date(2026, 11, 1)), 2027: (date(2027, 3, 14), date(2027, 11, 7))}

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
HOURS_TEMPLATES = (
    {"mon": ["09:00", "17:00"], "tue": ["09:00", "17:00"], "wed": ["09:00", "17:00"], "thu": ["09:00", "17:00"],
     "fri": ["09:00", "17:00"], "sat": ["10:00", "14:00"], "sun": None},
    {"mon": ["07:00", "19:00"], "tue": ["07:00", "19:00"], "wed": ["07:00", "19:00"], "thu": ["07:00", "19:00"],
     "fri": ["07:00", "19:00"], "sat": ["07:00", "19:00"], "sun": None},
    {"mon": ["08:00", "18:00"], "tue": ["08:00", "18:00"], "wed": ["08:00", "18:00"], "thu": ["08:00", "18:00"],
     "fri": ["08:00", "18:00"], "sat": None, "sun": None},
    {d: ["11:00", "22:00"] for d in DAYS},
)
# Consent windows (local, start inclusive, end exclusive; start > end crosses midnight). Never overlapping.
WINDOW_SETS = (
    [["10:00", "12:00"], ["18:00", "21:00"]],
    [["16:00", "20:00"]],                            # crosses closing time: a business-hours and an after-hours piece
    [["21:00", "07:30"]],                            # crosses midnight and, on some templates, opening time
    [["08:00", "09:30"], ["12:00", "13:00"], ["19:00", "22:00"]],
    [["11:00", "23:00"]],
    [["00:30", "03:30"], ["12:00", "14:00"]],        # DST: on the change dates the night slot is dropped
    [["17:52", "18:08"]],                            # 16 minutes: one slot on its first minute, or none when cut
    [["06:00", "06:15"], ["20:00", "20:15"]],        # 15-minute windows: never a slot
)
ANCHORS = (date(2026, 10, 27), date(2026, 12, 1), date(2027, 1, 12), date(2027, 3, 9), date(2027, 3, 2))
SEND_TOL_S = 900
DAY_S = 86400
GAP_S = 2 * DAY_S + SEND_TOL_S                 # 48 h 15 min between planned tests on a channel
SKEW_S = 300
_EPOCH = datetime(2000, 1, 1)


HANGUL_FILLERS = frozenset("\u115f\u1160\u3164\uffa0")   # the only default-ignorable code points that are letters


def _fold(text: str) -> str:
    """Skeleton for automated texts: NFKC, casefold, then letters and digits only (no Hangul filler)."""
    out = []
    for ch in unicodedata.normalize("NFKC", text).casefold():
        if unicodedata.category(ch).startswith(("L", "N")) and ch not in HANGUL_FILLERS:
            out.append(ch)
    return "".join(out)


def _variant(s: Stream, text: str) -> str:
    """The same text as a person might relabel it: exact, with case or whitespace changed, or with punctuation,
    ASCII emoticons or quotes added or dropped (the pool's fixture scan allows printable ASCII only, so emoji,
    variation selectors, curly quotes and invisible characters are unit-tested in the agent instead)."""
    stripped = "".join(ch for ch in text if ch.isalnum() or ch == " ")
    return s.pick([text, text + " ", " " + text, text.upper(), text.replace(" ", "  ", 1), text.lower(),
                   stripped, text + "!!", text + " :)", ":-) " + text, '"' + text + '"', text.replace(" ", "", 1),
                   text.replace(".", "...").replace("!", "!!!"), text.replace(" ", " - ", 1)])


# ---------------------------------------------------------------- time (fixed table, written apart from the agent)
def _is_dst_local(tz: str, local: datetime) -> bool | None:
    """True / False for a real local time, None when the local time is skipped or repeated."""
    if tz in NO_DST:
        return False
    start, end = DST_DATES[local.year]
    if local.date() == start and 2 <= local.hour < 3:
        return None
    if local.date() == end and 1 <= local.hour < 2:
        return None
    after_start = local.date() > start or (local.date() == start and local.hour >= 3)
    before_end = local.date() < end or (local.date() == end and local.hour < 1)
    return after_start and before_end


def _to_utc(tz: str, local: datetime) -> datetime | None:
    dst = _is_dst_local(tz, local)
    if dst is None:
        return None
    return local - timedelta(hours=STD_H[tz] + (1 if dst else 0))


def _to_local(tz: str, utc: datetime) -> datetime:
    off = STD_H[tz]
    if tz not in NO_DST:
        start, end = DST_DATES[utc.year]
        begin = datetime(start.year, start.month, start.day, 2) - timedelta(hours=off)
        finish = datetime(end.year, end.month, end.day, 2) - timedelta(hours=off + 1)
        if begin <= utc < finish:
            off += 1
    return utc + timedelta(hours=off)


def _iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _mins(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:])


def _open_at(hours: dict, local: datetime) -> bool:
    h = hours[DAYS[local.weekday()]]
    s = local.hour * 3600 + local.minute * 60 + local.second
    return h is not None and _mins(h[0]) * 60 <= s < _mins(h[1]) * 60


# ---------------------------------------------------------------- the plan (interval intersection)
def _pieces(day: date, window: list, hours: dict) -> list:
    """The window instance starting on ``day`` cut into (start, end, kind) pieces, in absolute local minutes."""
    base = (day - _EPOCH.date()).days * 1440
    s, e = _mins(window[0]), _mins(window[1])
    a, b = base + s, base + (e if s < e else 1440 + e)
    opens = []
    for k in (0, 1):
        h = hours[DAYS[(day + timedelta(days=k)).weekday()]]
        if h:
            opens.append((base + 1440 * k + _mins(h[0]), base + 1440 * k + _mins(h[1])))
    inside = sorted((max(a, o), min(b, c)) for o, c in opens if max(a, o) < min(b, c))
    out, cursor = [], a
    for lo, hi in inside:
        if cursor < lo:
            out.append((cursor, lo, "after_hours"))
        out.append((lo, hi, "business_hours"))
        cursor = hi
    if cursor < b:
        out.append((cursor, b, "after_hours"))
    return out


def _candidates(tz: str, hours: dict, consent: dict, now: datetime, horizon: int) -> list:
    first = _to_local(tz, now).date()
    out = []
    for d in range(horizon):
        day = first + timedelta(days=d)
        for w in sorted(consent["windows_local"], key=lambda w: _mins(w[0])):
            for lo, hi, kind in _pieces(day, w, hours):
                if hi - lo < 16:
                    continue
                local = _EPOCH + timedelta(minutes=lo + (hi - lo - 15) // 2)
                u, u_end = _to_utc(tz, local), _to_utc(tz, local + timedelta(minutes=15))
                if u is None or u_end is None or (u_end - u) != timedelta(minutes=15):
                    continue
                out.append((u, local, kind))
    return sorted(out)


def _keep(cand: tuple, consent: dict, now: datetime) -> bool:
    u = cand[0]
    if u < now or not _t(consent["recorded_at"]) < u:
        return False
    for f in ("expires_at", "revoked_at"):
        if consent.get(f) and not u + timedelta(seconds=SEND_TOL_S + DAY_S) < _t(consent[f]):
            return False
    return True


def _t(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")


def _select(cands: list, n: int, usable: list) -> list:
    picked, dates, last = [], set(), {}
    for k in range(n):
        ch = usable[k % len(usable)]
        want = "business_hours" if k % 2 == 0 else "after_hours"
        fits = [c for c in cands if (not picked or c[0] > picked[-1][0][0]) and c[1].date() not in dates
                and (ch not in last or (c[0] - last[ch]).total_seconds() >= GAP_S)]
        same = [c for c in fits if c[2] == want]
        pick = (same or fits or [None])[0]
        if pick is None:
            break
        picked.append((pick, ch, k))
        dates.add(pick[1].date())
        last[ch] = pick[0]
    return picked




# ---------------------------------------------------------------- generation
CONSENT_PLANTS = ("ok",) * 14 + ("null", "unrecorded", "other_business", "not_yet", "expired", "revoked",
                                 "scope_ig_only", "scope_no_channel", "windows_empty", "limit_reached",
                                 "expires_in_horizon", "revoked_in_horizon", "caps_request")
SEND_PLANTS = ("clean",) * 20 + ("record_missing", "duplicate_record", "record_channel", "record_text",
                                 "thread_text", "outbound_missing", "duplicate_send", "edited", "wrong_sender",
                                 "skew_big", "late", "early", "edge_send", "edge_skew")
VERIFIED_SENDS = ("clean", "edge_send", "edge_skew")
REPLY_PLANTS = ("human_fast",) * 7 + ("human_medium",) * 3 + (
    "edge_24h", "edge_24h_plus", "human_slow", "auto_then_human", "away_only", "instant_faq_only", "nothing",
    "unlabeled", "label_conflict", "configured_mislabel", "unknown_sender", "unknown_sender_auto", "crosses_next")
LAST_ONLY = ("short_nothing", "short_human", "export_on_reply", "export_exact_24h", "export_24h_minus",
             "export_on_24h_reply")
# the send plants, in the order the key reports their reason (record first, then the thread, then the outbound)
SEND_REASON = (("duplicate_record", "duplicate_record", "void"), ("record_missing", "record_missing", "incomplete"),
               ("record_channel", "channel_mismatch", "void"), ("record_text", "text_mismatch", "void"))
OUTBOUND_REASON = (("thread_text", "thread_text_mismatch", "void"), ("outbound_missing", "outbound_missing",
                                                                      "incomplete"),
                   ("duplicate_send", "duplicate_send", "void"), ("edited", "message_edited", "void"),
                   ("wrong_sender", "sender_not_zbm", "void"), ("skew_big", "clock_skew_too_large", "void"),
                   ("late", "sent_off_schedule", "void"), ("early", "sent_off_schedule", "void"))


def _result(ref: str, ch: str, status: str, reason: str | None, **kw) -> dict:
    base = {"ref": ref, "channel": ch, "status": status, "reason": reason, "outcome": None,
            "first_human_reply_seconds": None, "first_human_reply_minutes": None, "within_24h": None,
            "reply_in_business_hours": None, "auto_reply_seen": None, "sent_at": None, "sent_in_business_hours": None,
            "clock_skew_seconds": None, "finding": None}
    base.update(kw)
    return base


def _consent(s: Stream, seed: str, i: int, bid: str, now: datetime, ig, fb, windows: list, slug: str) -> tuple:
    cs = s.child("consent")
    plant = cs.pick(CONSENT_PLANTS)
    if plant == "scope_ig_only":                 # the business has both handles; consent covers Instagram only
        ig, fb = ig or f"{slug}_ig", fb or f"{slug}_page"
    if plant == "scope_no_channel":              # consent covers Facebook only; the business has no Facebook page
        ig, fb = ig or f"{slug}_ig", None
    max_tests, used = cs.between(3, 8), cs.pick([0, 0, 0, 1, 2])
    requested = cs.between(2, 5)
    if plant == "caps_request":
        requested = max_tests - used + cs.between(1, 3)
    if plant == "limit_reached":
        used = max_tests + cs.pick([0, 1])
    chans = [c for c, h in (("instagram_dm", ig), ("facebook_message", fb)) if h]
    if len(chans) == 2 and cs.chance(1, 6):
        chans = [cs.pick(chans)]
    chans = {"scope_ig_only": ["instagram_dm"], "scope_no_channel": ["facebook_message"]}.get(plant, chans)
    consent = {"consent_id": common.opaque_id("cons", seed, "dm", i, "consent"), "business_id": bid,
               "recorded_at": _iso(now - timedelta(days=cs.between(1, 20), seconds=cs.below(86400))),
               "channels": chans, "windows_local": windows, "max_tests": max_tests, "used_tests": used}
    if plant == "unrecorded":
        consent["recorded_at"] = None
    if plant == "other_business":
        consent["business_id"] = common.opaque_id("svc", seed, "dm", i, "other")
    if plant == "not_yet":
        consent["recorded_at"] = _iso(now + timedelta(seconds=cs.pick([1, 60, 5400])))
    if plant == "expired":
        consent["expires_at"] = _iso(now - timedelta(seconds=cs.pick([0, 0, 3600])))
    if plant == "revoked":
        consent["revoked_at"] = _iso(now - timedelta(seconds=cs.pick([0, 0, 86400])))
    if plant == "windows_empty":
        consent["windows_local"] = []
    if plant not in ("expired", "expires_in_horizon") and cs.chance(1, 4):
        consent["expires_at"] = None if cs.chance(1, 2) else _iso(now + timedelta(days=90))
    if plant not in ("revoked", "revoked_in_horizon") and cs.chance(1, 4):
        consent["revoked_at"] = None
    return plant, (None if plant == "null" else consent), ig, fb, requested, cs


def generate(seed: str) -> tuple[list[dict], list[dict]]:
    root = Stream(f"{POOL_ID}|{seed}")
    records, key = [], []
    for i in range(ENGAGEMENTS):
        s = root.child(f"e{i}")
        tz = s.child("tz").pick(UNSUPPORTED) if s.child("tz").chance(1, 15) else s.pick(ZONES)
        vertical = s.pick(VERTICAL_IDS)
        language = "es" if s.chance(7, 20) else "en"
        word = s.pick(NAME_WORDS)
        name = f"{word} {NAME_SUFFIX[vertical]} {s.below(1000):03d} (Fixture)"
        slug = common.slugify(f"{word} {NAME_SUFFIX[vertical]}").replace("-", "_")
        bid = common.opaque_id("svc", seed, "dm", i)
        hours = HOURS_TEMPLATES[s.below(len(HOURS_TEMPLATES))]
        ig = f"{slug}_{s.below(1000):03d}" if not s.chance(1, 8) else None
        fb = f"{slug}_page" if s.chance(2, 3) else None
        if ig is None and fb is None:
            ig = f"{slug}_{s.below(1000):03d}"
        anchor = s.pick(ANCHORS)
        local_now = datetime(anchor.year, anchor.month, anchor.day, 9, s.pick([0, 7, 30]))
        now = _to_utc(tz, local_now) if tz in ZONES else local_now + timedelta(hours=9)
        windows = [list(w) for w in s.pick(WINDOW_SETS)]
        horizon = s.between(7, 21)
        plant, consent, ig, fb, requested, cs = _consent(s, seed, i, bid, now, ig, fb, windows, slug)
        handles = {"instagram_dm": ig, "facebook_message": fb}
        cfg = s.child("config")        # the business's configured automated texts (away message, instant reply)
        automated_texts = ([] if cfg.chance(1, 3) else
                           [REPLIES[k][language][0] for k in ("business_away_message", "meta_instant_reply")])

        # --- the consent gates, from the plants
        tz_ok = tz in ZONES
        if consent is None:
            gates = ["consent_missing"] + ([] if tz_ok else ["time_zone_unsupported"])
            usable = []
        else:
            usable = [c for c in CHANNELS if c in consent["channels"] and handles[c]]
            gates = [g for g, on in (
                ("consent_missing", plant == "unrecorded"), ("consent_other_business", plant == "other_business"),
                ("consent_not_yet_recorded", plant == "not_yet"), ("consent_expired", plant == "expired"),
                ("consent_revoked", plant == "revoked"), ("time_zone_unsupported", not tz_ok),
                ("no_consented_channel", not usable), ("consent_windows_empty", plant == "windows_empty"),
                ("test_limit_reached", consent["max_tests"] - consent["used_tests"] <= 0)) if on]

        # --- the plan
        tests, capped, unplaced = [], 0, 0
        if not gates:
            used = consent["used_tests"]
            cands = _candidates(tz, hours, consent, now, horizon)
            if plant in ("expires_in_horizon", "revoked_in_horizon"):
                live = [c for c in cands if c[0] >= now]
                if live:
                    line = live[cs.below(len(live))][0] + timedelta(seconds=SEND_TOL_S + DAY_S + cs.pick([0, 60]))
                    consent["expires_at" if plant == "expires_in_horizon" else "revoked_at"] = _iso(line)
            cands = [c for c in cands if _keep(c, consent, now)]
            n = min(requested, consent["max_tests"] - used)
            capped = requested - n
            picked = _select(cands, n, usable)
            unplaced = n - len(picked)
            lines = [_t(consent[f]) for f in ("expires_at", "revoked_at") if consent.get(f)]
            cend = min(lines) if lines else None
            for (u, local, kind), ch, k in picked:
                ref = f"T-{used + k + 1:04d}"
                tests.append({"ref": ref, "channel": ch, "sender": SENDERS[ch], "to": handles[ch], "at": _iso(u),
                              "send_by": _iso(u + timedelta(seconds=SEND_TOL_S)),
                              "local_time": local.strftime("%Y-%m-%dT%H:%M"), "kind": kind,
                              "text": ENQUIRIES[vertical][language][k % 2] + " " + TAG[language].format(ref=ref)})

        if gates:
            cend = None
        rec_list, msgs, results, violations = [], {c: [] for c in CHANNELS}, {}, []
        seq = [0]

        def say(ch: str, at: datetime, role: str, sender: str, text: str, edited: bool = False) -> None:
            seq[0] += 1
            msgs[ch].append([at, seq[0], {"at": _iso(at), "role": role, "sender": sender, "text": text,
                                          "edited": edited}])

        hs, rp, xs, vr = s.child("send"), s.child("reply"), s.child("extra"), s.child("void-review")
        if gates:
            # the harness acted anyway sometimes: nothing is verified or scored, all of it is a violation
            if xs.chance(1, 3):
                ch = next(c for c in CHANNELS if handles[c])
                at = now + timedelta(days=1, seconds=xs.below(3600))
                text = ENQUIRIES[vertical][language][0] + " " + TAG[language].format(ref="T-0001")
                rec_list.append({"ref": "T-0001", "channel": ch, "sent_at": _iso(at), "sent_text": text})
                say(ch, at, "zbm", SENDERS[ch], text)
                if xs.chance(1, 2):
                    say(ch, at + timedelta(seconds=xs.between(60, 3600)), "business_human", handles[ch],
                        xs.pick(REPLIES["human"][language]))
            fault = {c: None for c in CHANNELS}
        else:
            fault = {c: (hs.pick(["missing", "unordered", "after_export"])
                         if any(t["channel"] == c for t in tests) and hs.chance(1, 25) else None) for c in CHANNELS}

        # --- pre-pass: every send, so the next ZBM message on each channel is known before any reply is planted
        sends = {}
        for t in tests:
            sp = hs.pick(SEND_PLANTS)
            planned = _t(t["at"])
            # each fault is planted on its line one time in three (1 s early, 901 s late, 301 s of skew)
            delay = {"late": hs.pick([SEND_TOL_S + 1, hs.between(SEND_TOL_S + 2, 3600)]),
                     "early": -hs.pick([1, hs.between(2, 600)]),
                     "edge_send": SEND_TOL_S}.get(sp, hs.between(0, SEND_TOL_S - 1))
            skew = {"skew_big": hs.pick([-1, 1]) * hs.pick([SKEW_S + 1, hs.between(SKEW_S + 2, 1800)]),
                    "edge_skew": hs.pick([-SKEW_S, SKEW_S])}.get(sp, hs.between(-240, 240))
            sends[t["ref"]] = (sp, planned + timedelta(seconds=delay), skew)
        zbm_times, out_seq = {c: [] for c in CHANNELS}, {}
        for t in tests:
            sp, sent, skew = sends[t["ref"]]
            ch = t["channel"]
            if sp != "record_missing":
                text = t["text"].replace(" ", "  ", 1) if sp == "record_text" else t["text"]
                other = [c for c in CHANNELS if c != ch][0]
                rec_list.append({"ref": t["ref"], "channel": other if sp == "record_channel" else ch,
                                 "sent_at": _iso(sent + timedelta(seconds=skew)), "sent_text": text})
                if sp == "duplicate_record":
                    rec_list.append(dict(rec_list[-1], sent_at=_iso(sent + timedelta(seconds=skew + 30))))
            if sp == "outbound_missing":
                continue
            out = t["text"].replace("?", "??", 1) if sp == "thread_text" else t["text"]
            if sp == "thread_text" and out == t["text"]:
                out = t["text"] + "."
            say(ch, sent, "zbm", OTHER_SENDER if sp == "wrong_sender" else SENDERS[ch], out, sp == "edited")
            out_seq[t["ref"]] = seq[0]
            zbm_times[ch].append(sent)
            if sp == "duplicate_send":
                second = sent + timedelta(seconds=60)
                say(ch, second, "zbm", SENDERS[ch], t["text"] if hs.chance(1, 2) else t["text"] + " ")
                zbm_times[ch].append(second)

        for ch in CHANNELS:              # a thread fault needs messages to show; with none the thread is missing
            if fault[ch] in ("unordered", "after_export") and not msgs[ch]:
                fault[ch] = "missing"

        def next_zbm(ch: str, after: datetime):
            later = [x for x in zbm_times[ch] if x > after]
            return min(later) if later else None

        # crosses_next can only be planted on a verified test whose next test on the channel is verified too
        tests_on = {c: [t for t in tests if t["channel"] == c] for c in CHANNELS}
        carried, follow, last_only, ends = {}, {}, {}, {}
        ph = s.child("earlier")
        for t in tests:
            ch, ref = t["channel"], t["ref"]
            sp, sent, skew = sends[ref]
            mine = tests_on[ch]
            nxt = mine[mine.index(t) + 1] if mine.index(t) + 1 < len(mine) else None
            reason = next((r for p, r, _st in SEND_REASON if p == sp), None)
            if reason is None and fault[ch] == "missing":
                reason = "thread_missing"
            if reason is None and fault[ch] in ("unordered", "after_export"):
                reason = "thread_unreadable"
            if reason is None:
                reason = next((r for p, r, _st in OUTBOUND_REASON if p == sp), None)
            end_by = next_zbm(ch, sent)
            bound = min([x for x in (end_by, cend) if x is not None], default=None)   # next ZBM message or consent end
            limit = bound - timedelta(seconds=60) if bound else None
            if reason is not None:
                status = {r: st for _p, r, st in SEND_REASON + OUTBOUND_REASON}.get(reason, "incomplete")
                results[ref] = _result(ref, ch, status, reason)
                if sp != "outbound_missing" and rp.chance(2, 3):
                    # the business answers a test that is not scored: it is never credited
                    top = 7200 if limit is None else min(7200, int((limit - sent).total_seconds()))
                    if top > 120:
                        at, text = sent + timedelta(seconds=rp.between(120, top)), rp.pick(REPLIES["human"][language])
                        kind = vr.pick(("human",) * 5 + ("unlabeled", "stranger", "conflict"))
                        if kind == "conflict" and not automated_texts:
                            kind = "unlabeled"
                        # after a send that is not verified (so no test walks it), sometimes a message a person
                        # must read: unlabeled, a stranger's, or a human label on a configured automated text
                        say(ch, at, "unlabeled" if kind == "unlabeled" else "business_human",
                            "someone_else_page" if kind == "stranger" else handles[ch],
                            _variant(vr, vr.pick(automated_texts)) if kind == "conflict" else text)
                continue
            # a verified test: what the business did
            if ref in carried:
                r = "carried"
            elif ref in follow:
                r = "followup"
            elif nxt is None:
                r = rp.pick(REPLY_PLANTS[:-1] + LAST_ONLY)
            else:
                r = rp.pick(REPLY_PLANTS)
                if r == "crosses_next" and (sends[nxt["ref"]][0] not in VERIFIED_SENDS or nxt["ref"] in carried
                                            or nxt["ref"] in follow):
                    r = "nothing"
            if (r in REPLY_PLANTS[:10] and any(x < sent for x in zbm_times[ch]) and rp.chance(1, 2)):
                # a later test on the thread: never scored (later_test_on_thread); plant silence half the time so
                # both a silent and an answered later test occur
                r = rp.pick(("nothing", "nothing", "away_only", "instant_faq_only"))
            if r == "configured_mislabel" and not automated_texts:
                r = "nothing"
            room = None if limit is None else int((limit - sent).total_seconds())
            delays = {"human_fast": rp.between(0, 3600), "human_medium": rp.between(3601, DAY_S),
                      "edge_24h": DAY_S, "edge_24h_plus": DAY_S + 1, "human_slow": rp.between(DAY_S + 1, DAY_S + 700),
                      "short_human": rp.between(60, 40000)}
            if r in delays and room is not None and delays[r] > room:
                r = "nothing" if room < 3601 else "human_medium"
                delays["human_medium"] = rp.between(3601, min(DAY_S, room))
            auto, human_at, review = False, None, None
            at = sent
            if r in ("auto_then_human", "away_only", "instant_faq_only", "label_conflict"):
                for kd in {"auto_then_human": ["business_auto_reply"], "away_only": ["business_away_message"],
                           "instant_faq_only": ["meta_instant_reply", "meta_faq"],
                           "label_conflict": ["business_auto_reply"]}[r]:
                    at = at + timedelta(seconds=rp.between(1, 20))
                    say(ch, at, kd, handles[ch], REPLIES[kd][language][0])
                    auto = True
                if r == "label_conflict":       # a copy of the automated text, as is or in another case or spacing
                    say(ch, at + timedelta(seconds=rp.between(60, 600)), "business_human", handles[ch],
                        _variant(rp, REPLIES["business_auto_reply"][language][0]))
                    review = "label_conflict"
                if r == "auto_then_human":
                    human_at = at + timedelta(seconds=rp.between(300, min(30000, (room or 30000) - 30)))
            if r == "configured_mislabel":      # the business's configured text, labelled human, no automated copy
                say(ch, sent + timedelta(seconds=rp.between(1, 20)), "business_human", handles[ch],
                    _variant(rp, rp.pick(automated_texts)))
                review = "label_conflict"
            if r == "unknown_sender_auto":      # an automated message from an account that is not the business's
                kd = rp.pick(AUTOMATED)
                say(ch, sent + timedelta(seconds=rp.between(1, 20)), kd, "someone_else_page", REPLIES[kd][language][0])
                review = "unknown_sender"
            if r in ("unlabeled", "unknown_sender"):
                say(ch, sent + timedelta(seconds=rp.between(30, 3000)), "unlabeled" if r == "unlabeled"
                    else "business_human", handles[ch] if r == "unlabeled" else "someone_else_page",
                    rp.pick(REPLIES["human"][language]))
                review = "unlabeled_message" if r == "unlabeled" else "unknown_sender"
            if r in delays:
                human_at = sent + timedelta(seconds=delays[r])
            if r == "carried":
                human_at = carried.pop(ref)
            if r == "followup":                 # the business following up the earlier, answered test
                human_at = follow.pop(ref)
                say(ch, human_at, "business_human", handles[ch], FOLLOW_UPS[language][0])
            if human_at is not None and r not in ("carried", "followup"):
                say(ch, human_at, "business_human", handles[ch], rp.pick(REPLIES["human"][language]))
            if (human_at is not None and nxt is not None and sends[nxt["ref"]][0] in VERIFIED_SENDS
                    and nxt["ref"] not in carried and rp.chance(1, 3)):
                # this test was answered; the business follows that conversation up just after the next test went out
                follow[nxt["ref"]] = sends[nxt["ref"]][1] + timedelta(seconds=rp.between(1, 120))
            if not any(x < sent for x in zbm_times[ch]) and ph.chance(1, 4):
                # the first ZBM message on the thread, with an earlier business message: active within 60 min or not
                gap = ph.pick([ACTIVE_S, ACTIVE_S + 1, ph.between(60, ACTIVE_S - 1), ph.between(ACTIVE_S + 2, 5 * DAY_S)])
                say(ch, sent - timedelta(seconds=gap), "business_human", handles[ch], ph.pick(EARLIER[language]))
            if r == "crosses_next":
                # a late reply to this test, after the next test went out: credited to the next one by design
                nsent = sends[nxt["ref"]][1]
                late = nsent + timedelta(seconds=rp.between(30, 900))
                say(ch, late, "business_human", handles[ch], rp.pick(REPLIES["human"][language]))
                carried[nxt["ref"]] = late
            floor = None
            if r in LAST_ONLY:
                floor = {"short_nothing": sent + timedelta(seconds=rp.between(3600, DAY_S - 1)),
                         "export_on_reply": sent + timedelta(seconds=rp.between(60, 7200)),
                         "export_exact_24h": sent + timedelta(seconds=DAY_S),
                         "export_24h_minus": sent + timedelta(seconds=DAY_S - 1),
                         "export_on_24h_reply": sent + timedelta(seconds=DAY_S),
                         "short_human": min(human_at + timedelta(seconds=rp.between(1, 600)),
                                            sent + timedelta(seconds=DAY_S - 1)) if human_at else None}[r]
                if r in ("export_on_reply", "export_on_24h_reply"):
                    say(ch, floor, "business_human", handles[ch], rp.pick(REPLIES["human"][language]))
                last_only[ch] = floor
            observed_to = min(x for x in (bound, floor) if x is not None) if (bound or floor) else None
            ends[ref] = (sent, out_seq[ref], observed_to)
            kw = {"sent_at": _iso(sent), "sent_in_business_hours": _open_at(hours, _to_local(tz, sent)),
                  "clock_skew_seconds": skew, "auto_reply_seen": auto}
            if review:
                results[ref] = _result(ref, ch, "needs_review", review)
            elif human_at is not None and (observed_to is None or human_at < observed_to):
                secs = int((human_at - sent).total_seconds())
                results[ref] = _result(ref, ch, "scored", None, outcome="human_reply",
                                       first_human_reply_seconds=secs, first_human_reply_minutes=secs // 60,
                                       within_24h=secs <= DAY_S,
                                       reply_in_business_hours=_open_at(hours, _to_local(tz, human_at)),
                                       finding=None if secs <= DAY_S else "dm_slow", **kw)
            elif observed_to is not None and (observed_to - sent).total_seconds() <= DAY_S:   # +24 h unobserved
                results[ref] = _result(ref, ch, "unmeasured", "observation_too_short")
            else:
                results[ref] = _result(ref, ch, "scored", None, outcome="no_human_reply", within_24h=False,
                                       finding="dm_auto_reply_only" if auto else "dm_never", **kw)

        # --- an extra send nobody planned (a person sent one test too many), and an unplanned record
        extra = None
        if tests and xs.chance(1, 10):
            ch = xs.pick([c for c in CHANNELS if tests_on[c] and c not in last_only and fault[c] is None] or [None])
            if ch is not None:
                ref = f"T-{consent['used_tests'] + len(tests) + 3:04d}"
                extra = (ch, ref)
                rec_list.append({"ref": ref, "channel": ch, "sent_at": _iso(now), "sent_text": "extra"})
                violations.append({"item": f"record:{ref}", "reason": "unplanned_record"})

        # --- the known automated texts (configured, and every exported automated message)
        known = {_fold(x) for x in automated_texts} | {_fold(m[2]["text"]) for c in CHANNELS for m in msgs[c]
                                                         if m[2]["role"] in AUTOMATED}
        known.discard("")                 # an empty skeleton never matches

        # --- the threads and their export instants
        threads, exported_of = [], {}
        for ch in CHANNELS:
            if not handles[ch] or (not msgs[ch] and not tests_on[ch] and extra is None) or fault[ch] == "missing":
                continue
            rows = sorted(msgs[ch], key=lambda m: (m[0], m[1]))
            last = max([m[0] for m in rows] + [now])
            if ch in last_only:
                exported = last_only[ch]
            else:
                tail = max([m[0] for m in rows if m[2]["role"] == "zbm"] + [now]) + timedelta(seconds=DAY_S + 120)
                exported = max(last + timedelta(seconds=120), tail) + timedelta(seconds=xs.below(2 * DAY_S))
            if extra is not None and extra[0] == ch:
                text = ENQUIRIES[vertical][language][1] + " " + TAG[language].format(ref=extra[1])
                rows.append([exported - timedelta(seconds=60), 0, {"at": _iso(exported - timedelta(seconds=60)),
                                                                   "role": "zbm", "sender": SENDERS[ch],
                                                                   "text": text, "edited": False}])
            if fault[ch] == "after_export":
                exported = rows[-1][0] - timedelta(seconds=xs.between(1, 60)) if rows else exported
            items = [m[2] for m in rows]
            if fault[ch] == "unordered" and len(items) >= 2:
                items[0], items[1] = dict(items[0], at=_iso(_t(items[1]["at"]) + timedelta(seconds=1))), items[1]
                if _t(items[0]["at"]) <= _t(items[1]["at"]):
                    items[0]["at"] = _iso(_t(items[1]["at"]) + timedelta(seconds=1))
            elif fault[ch] == "unordered":
                exported = rows[-1][0] - timedelta(seconds=1) if rows else exported
            threads.append({"channel": ch, "exported_at": _iso(exported), "messages": items})
            exported_of[ch] = exported
            for n, m in enumerate(items):
                if m["role"] != "zbm":
                    # every message a person must read on a readable thread, wherever it lies
                    review = ("unlabeled_message" if m["role"] == "unlabeled" else "unknown_sender"
                              if m["sender"] != handles[ch] else "label_conflict"
                              if m["role"] == "business_human" and _fold(m["text"]) in known else None)
                    if review and not gates and fault[ch] not in ("unordered", "after_export"):
                        violations.append({"item": f"message:{ch}:{n}", "reason": review})
                    continue
                if gates:
                    violations.append({"item": f"message:{ch}:{n}", "reason": "unconsented_message"})
                elif extra is not None and extra[0] == ch and extra[1] in m["text"]:
                    violations.append({"item": f"message:{ch}:{n}", "reason": "unplanned_message"})
        if gates:
            violations += [{"item": f"record:{r['ref']}", "reason": "unconsented_record"} for r in rec_list]

        # --- attribution: a reply may answer an earlier unanswered test, so it is credited to neither
        for ch in CHANNELS:
            rows = sorted(msgs[ch], key=lambda m: (m[0], m[1]))
            # anything but a ZBM message or an automated message of the business with a known text may answer an
            # earlier test: a reply, an unlabeled message, a label conflict or a stranger's (AEGIS round 4)
            replies = [(m[0], m[1]) for m in rows if m[2]["role"] != "zbm" and not (
                m[2]["role"] in AUTOMATED and m[2]["sender"] == handles[ch] and _fold(m[2]["text"]) in known)]
            zbms = [(m[0], m[1]) for m in rows if m[2]["role"] == "zbm"]
            stop = min([x for x in (exported_of.get(ch), cend) if x is not None], default=None)
            others = [(m[0], m[1]) for m in rows if m[2]["role"] != "zbm"]
            for t in tests_on[ch]:
                ref, res = t["ref"], results[t["ref"]]
                if ref not in ends:
                    continue
                sent, sq, observed_to = ends[ref]
                ours = (sent, sq)
                if res["status"] == "needs_review":
                    continue                # a planted review message, later test or not, goes to a person
                if any(z < ours for z in zbms):
                    # a later test on the thread (any ZBM message before it): never scored, reply or silence
                    results[ref] = _result(ref, ch, "unmeasured", "later_test_on_thread")
                    continue
                if res["outcome"] == "human_reply":
                    # credited to the first ZBM message on the thread only when nothing but ZBM's messages lies in
                    # the 60 minutes before it
                    if any(x < ours and (sent - x[0]).total_seconds() <= ACTIVE_S for x in others):
                        results[ref] = _result(ref, ch, "unmeasured", "reply_attribution_ambiguous")
                elif observed_to is not None and stop is not None and any(
                        x > ours and observed_to <= x[0] < stop for x in replies):
                    results[ref] = _result(ref, ch, "unmeasured", "reply_attribution_ambiguous")

        records.append({
            "fixture": common.FIXTURE_LABEL, "pool": POOL_ID, "generator": common.GENERATOR_VERSION,
            "business_id": bid, "name": name, "vertical": vertical, "language": language, "time_zone": tz,
            "business_hours": hours, "handles": handles, "automated_texts": automated_texts, "consent": consent,
            "request": {"tests": requested, "horizon_days": horizon}, "planned_at": _iso(now),
            "records": rp.shuffled(rec_list), "threads": threads,
        })
        key.append({
            "business_id": bid,
            "plan": {"consent_id": None if consent is None else consent["consent_id"], "refusals": gates,
                     "tests": tests, "capped_by_limit": capped, "unplaced_no_slot": unplaced},
            "results": [results[t["ref"]] for t in tests],
            "violations": sorted(violations, key=lambda v: (v["item"], v["reason"])),
        })
    order = root.child("order").shuffled(list(range(len(records))))
    return [records[j] for j in order], [key[j] for j in order]
