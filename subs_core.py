"""Подписки на команды — общее ядро.

Хранилище (subscriptions.json, атомарная запись), каталог команд по годам и
группам (из файлов, которые бот уже ведёт), отправка в Telegram с лимитами.

Хранится только chat_id и выбранные команды по годам. Имён людей, ников и
текстов сообщений не храним и в лог не пишем (в логе только количества).
Флаг SUBSCRIPTIONS в config.py (по умолчанию False).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

try:
    import fcntl  # macOS / Linux
except ImportError:  # pragma: no cover
    fcntl = None

BASE = Path(os.environ.get("SUBS_BOT_ROOT") or Path(__file__).resolve().parent)

SUBS_FILE_NAME = "subscriptions.json"
SENT_FILE_NAME = "subscriptions_sent.json"
LOCK_FILE_NAME = ".subscriptions.lock"

CHANNEL_USERNAME = "vsesylki_spb"
AGES = ["2009", "2010", "2011", "2012", "2013", "2014", "2015", "2016", "2017", "2018"]
MOSCOW = "Europe/Moscow"

# Копия настроек турниров из post_schedule.py / post_standings.py (только чтение).
# Если на Mac ID другие — возраст всё равно берётся из live_snapshot ("age").
CUP_TIDS = {"6565": "2010", "6566": "2011", "6567": "2012", "6568": "2013", "6569": "2014",
            "6570": "2015", "6583": "2016", "6584": "2017", "6585": "2018"}
CHAMP_TIDS = {"6571": ("2009", ""), "6572": ("2010", ""),
              "6573": ("2011", "А"), "6574": ("2011", "Б"), "6575": ("2012", "А"), "6576": ("2012", "Б"),
              "6577": ("2013", "А"), "6578": ("2013", "Б"), "6579": ("2014", "А"), "6580": ("2014", "Б"),
              "6581": ("2015", "А"), "6582": ("2015", "Б")}
JUNIOR_KEYS = {"kubokrossii": ("2011", "Кубок России"),
               "territoriya15": ("2012", "Территория хоккея U15"),
               "territoriya14": ("2013", "Территория хоккея U14")}
PERV_SLUG = "pervenstvo-spb-24813508"
FED_SLUG = "kubok-federatsii-spb-24813588"
STANDINGS_YEAR_IDS = {"24813510": "2009", "24813512": "2010", "24813519": "2011", "24813565": "2012",
                      "24813568": "2013", "24813569": "2014", "24813584": "2015",
                      "24813589": "2016", "24813590": "2017", "24813594": "2018"}


def safe_err(e, token: str = "") -> str:
    """Текст ошибки без токена."""
    s = str(e)
    if token:
        s = s.replace(token, "***")
    return re.sub(r"bot\d+:[\w-]+", "bot***", s)[:300]


def log(msg: str) -> None:
    print(f"[subs] {msg}", flush=True)


# ------------------------- флаг и настройки -------------------------

def _config_text(base: Path = None) -> str:
    try:
        return ((base or BASE) / "config.py").read_text(encoding="utf-8")
    except OSError:
        return ""


def flag_on(base: Path = None) -> bool:
    """SUBSCRIPTIONS = True в config.py. Читается из текста — без перезапуска."""
    if os.environ.get("SUBS_FORCE_FLAG") in ("0", "1"):
        return os.environ["SUBS_FORCE_FLAG"] == "1"
    m = re.search(r"^SUBSCRIPTIONS\s*=\s*(True|False)\b", _config_text(base), re.M)
    return bool(m and m.group(1) == "True")


def setting_int(name: str, default: int, lo: int, hi: int, base: Path = None) -> int:
    m = re.search(rf"^{name}\s*=\s*(\d+)", _config_text(base), re.M)
    try:
        v = int(m.group(1)) if m else default
    except ValueError:
        v = default
    return v if lo <= v <= hi else default


NOTIFY_MODES = ("evening", "07", "08", "09", "10")


def default_notify_mode(base: Path = None) -> str:
    """SUBSCRIPTIONS_DEFAULT_MODE в config.py (по умолчанию evening)."""
    m = re.search(r"^SUBSCRIPTIONS_DEFAULT_MODE\s*=\s*['\"]?(evening|07|08|09|10)",
                  _config_text(base), re.M)
    return m.group(1) if m else "evening"


def migrate_chat(c: dict, default: str = "evening") -> dict:
    """Старый формат {on, subs, draft} дополняем notify и kickoff. Без персональных данных."""
    if not isinstance(c, dict):
        return c
    c.setdefault("on", True)
    c.setdefault("subs", {})
    n = c.get("notify")
    if n in (7, 8, 9, 10) or (isinstance(n, str) and n.isdigit() and int(n) in (7, 8, 9, 10)):
        n = f"{int(n):02d}"
    if n not in NOTIFY_MODES:
        n = default if default in NOTIFY_MODES else "evening"
    c["notify"] = n
    c["kickoff"] = c.get("kickoff", True) is not False
    return c


def chat_notify(c: dict, default: str = "evening") -> str:
    return migrate_chat(dict(c or {}), default)["notify"]


def chat_kickoff(c: dict) -> bool:
    return migrate_chat(dict(c or {}))["kickoff"] is not False


def moscow_now() -> dt.datetime:
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo(MOSCOW)).replace(tzinfo=None)
    except Exception:
        return dt.datetime.utcnow() + dt.timedelta(hours=3)


# ------------------------- файлы -------------------------

_TLOCK = threading.RLock()


class _Locked:
    """Блокировка и между потоками, и между процессами (fcntl)."""

    def __init__(self, base: Path):
        self.path = base / LOCK_FILE_NAME

    def __enter__(self):
        _TLOCK.acquire()
        self.fh = open(self.path, "a+")
        if fcntl:
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *a):
        try:
            if fcntl:
                fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
        finally:
            _TLOCK.release()


def read_json(path: Path, default):
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, type(default)) else default
    except (OSError, ValueError):
        return default


def write_json_atomic(path: Path, data) -> None:
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class Store:
    """subscriptions.json: {"version": 1, "chats": {"<chat_id>": {
         "on": true, "subs": {"2011": {"<ключ команды>": "Название"}},
         "notify": "evening"|"07"|"08"|"09"|"10", "kickoff": true, "draft": {...}}}}
    Старые записи без notify/kickoff при чтении дополняются (evening, True)."""

    def __init__(self, base: Path = None):
        self.base = Path(base or BASE)
        self.path = self.base / SUBS_FILE_NAME

    def _load(self) -> dict:
        d = read_json(self.path, {})
        d.setdefault("version", 1)
        d.setdefault("chats", {})
        default = default_notify_mode(self.base)
        for c in d["chats"].values():
            if isinstance(c, dict):
                migrate_chat(c, default)
        return d

    def read(self) -> dict:
        return self._load()

    def update(self, fn):
        with _Locked(self.base):
            d = self._load()
            r = fn(d)
            write_json_atomic(self.path, d)
            return r

    def chat(self, chat_id) -> dict:
        return dict(self._load()["chats"].get(str(chat_id)) or {})

    def mutate_chat(self, chat_id, fn):
        def _f(d):
            c = d["chats"].setdefault(str(chat_id), {"on": True, "subs": {}})
            c.setdefault("subs", {})
            migrate_chat(c, default_notify_mode(self.base))
            r = fn(c)
            if not c.get("subs") and not c.get("draft") and not c.get("on", True):
                d["chats"].pop(str(chat_id), None)       # нечего хранить
            return r
        return self.update(_f)

    def set_inactive(self, chat_id) -> None:
        def _f(d):
            c = d["chats"].get(str(chat_id))
            if c is not None:
                c["on"] = False
                c.pop("draft", None)
        self.update(_f)

    def active_chats(self) -> dict:
        return {k: v for k, v in self._load()["chats"].items() if v.get("on", True) and v.get("subs")}


class SentState:
    """subscriptions_sent.json: что уже отправлено (дедуп) + file_id картинок."""
    KEEP_DAYS = 4

    def __init__(self, base: Path = None):
        self.base = Path(base or BASE)
        self.path = self.base / SENT_FILE_NAME

    def load(self) -> dict:
        d = read_json(self.path, {})
        for k in ("day", "kick", "fid"):
            d.setdefault(k, {})
        return d

    def save(self, d: dict, today: dt.date = None) -> None:
        today = today or moscow_now().date()
        for k in ("day", "kick"):
            keep = {}
            for key, v in d[k].items():
                try:
                    day = dt.date.fromisoformat(str(v)[:10])
                except ValueError:
                    continue
                if (today - day).days <= self.KEEP_DAYS:
                    keep[key] = v
            d[k] = keep
        if len(d["fid"]) > 300:
            d["fid"] = dict(list(d["fid"].items())[-200:])
        with _Locked(self.base):
            write_json_atomic(self.path, d)


# ------------------------- команды: названия -------------------------

AGE_SUFFIX_RE = re.compile(r'\s+\d{2}(-\d{2})?(\s+(\d+))?$')
FULL_YEAR_SUFFIX_RE = re.compile(r'\s+(19|20)\d{2}(\s+(\d+))?$')
KEEP_UPPER = {"СКА", "ХКД", "ЖХК", "СШ", "СШОР", "МАХ", "ЦСКА", "ВВС"}


def _strip_suffix(name: str, pattern) -> str:
    m = pattern.search(name)
    if not m:
        return name
    squad = m.groups()[-1] if m.groups() else None
    base = name[:m.start()].rstrip()
    return f"{base} {squad}" if squad else base


def normalize(name: str) -> str:
    """Тот же ключ команды, что normalize_team_name в post_schedule.py."""
    if not name:
        return ""
    name = name.strip()
    original = name
    stripped = _strip_suffix(name, FULL_YEAR_SUFFIX_RE)
    name = stripped if stripped != name else _strip_suffix(name, AGE_SUFFIX_RE)
    if name.endswith('№'):
        name = original
    name = re.sub(r'^ЖХК\s*', '', name, flags=re.IGNORECASE)
    name = re.sub(r'^ХК\s*', '', name, flags=re.IGNORECASE)
    name = name.replace('«', '').replace('»', '').replace('"', '')
    name = name.replace('-', ' ')
    name = re.sub(r'\s+', ' ', name).strip()
    return name.lower()


def normalize_rossii(name: str) -> str:
    return re.sub(r'^динамо\s+(спб|мск|москва|питер)$', 'динамо', normalize(name)).strip()


def spb_to_fhspb(name: str, age2: str) -> str:
    """'СКА-СЕРЕБРЯНЫЕ ЛЬВЫ' -> 'СКА Серебряные Львы 11' (как _spb_display_name)."""
    n = re.sub(r'[\"«»]', " ", name or "")
    n = re.sub(r"(?<![А-ЯЁA-Zа-яёa-z])ХК(?![А-ЯЁA-Zа-яёa-z])", " ", n)
    n = re.sub(r"\b(?:19|20)\d{2}\b", " ", n)
    n = re.sub(r"№\s*(\d+)", r"№\1", n)
    squad = re.search(r"\s-\s*(\d)\s*$|\s(\d)\s*$", n)
    if squad:
        n = n[:squad.start()]
        squad = squad.group(1) or squad.group(2)
    n = re.sub(r"(?<=\w)-(?=\w)", " ", n)
    words = []
    for w in n.split():
        if w in KEEP_UPPER or len(w) <= 3 and w.isupper():
            words.append(w)
        elif w.isupper() or w.islower():
            words.append(w.capitalize())
        else:
            words.append(w)
    return " ".join(words) + f" {age2}" + (f" {squad}" if squad else "")


def display(name: str) -> str:
    """'Варяги 11' -> 'Варяги', 'СКА Звезда 12 2' -> 'СКА Звезда 2'."""
    n = (name or "").strip()
    s = _strip_suffix(n, FULL_YEAR_SUFFIX_RE)
    n = s if s != n else _strip_suffix(n, AGE_SUFFIX_RE)
    return re.sub(r"\s+", " ", n).strip()


def norm_group(g) -> str:
    g = str(g or "").strip()
    if g in ("None", "null"):
        return ""
    g = re.sub(r"(?i)^группа\s*", "", g)
    return {"A": "А", "B": "Б", "C": "С"}.get(g.upper(), g.upper())


# ------------------------- каталог команд -------------------------

def tournament_of(state_key: str, entry: dict = None):
    """(возраст, группа, название турнира) по ключу поста дня."""
    head = str(state_key).split("_", 1)[0]
    age = None
    if entry and entry.get("age"):
        age = "20" + str(entry["age"])[-2:]
    if head in CHAMP_TIDS:
        a, g = CHAMP_TIDS[head]
        return age or a, g, "Первенство СПб" + (f", группа {g}" if g else "")
    if head in CUP_TIDS:
        a = CUP_TIDS[head]
        return age or a, "", ("Кубок Федерации" if a in ("2016", "2017", "2018") else "Кубок СПб")
    for key, (a, label) in JUNIOR_KEYS.items():
        if str(state_key).startswith(key + "_"):
            return age or a, "", label
    return age, "", ""


def load_snapshot(base: Path = None) -> dict:
    return read_json(Path(base or BASE) / "live_snapshot.json", {})


def load_posted(base: Path = None) -> dict:
    return read_json(Path(base or BASE) / "posted_days.json", {})


class Catalog:
    """Команды по годам и группам. Источники по порядку:
    standings_state.json (таблицы — полный состав групп), live_snapshot.json
    (расписание), teams.json (справочник). Названия — как на fhspb.ru."""

    TTL = 300

    def __init__(self, base: Path = None):
        self.base = Path(base or BASE)
        self._cache = None
        self._ts = 0.0

    def data(self) -> dict:
        if self._cache is None or time.time() - self._ts > self.TTL:
            self._cache = self._build()
            self._ts = time.time()
        return self._cache

    def _build(self) -> dict:
        nice = {}            # возраст -> ключ -> красивое имя (fhspb)
        groups = {}          # возраст -> группа -> {ключ: имя}
        source = {}

        def add(age, grp, raw_name, fhspb_name=None, src=""):
            key = normalize(fhspb_name or raw_name)
            if not key or not age:
                return
            name = display(fhspb_name or raw_name)
            groups.setdefault(age, {}).setdefault(grp, {}).setdefault(key, name)
            source.setdefault(age, src)

        # 1) расписание: красивые имена + группы Первенства
        snap = load_snapshot(self.base)
        snap_groups = {}
        for sk, e in snap.items():
            age, grp, _label = tournament_of(sk, e)
            if not age or str(sk).split("_", 1)[0] not in CHAMP_TIDS and str(sk).split("_", 1)[0] not in CUP_TIDS:
                continue                                   # юниорские турниры — соперники из других регионов
            for m in e.get("matches") or []:
                for t in (m.get("team1"), m.get("team2")):
                    if t:
                        nice.setdefault(age, {}).setdefault(normalize(t), display(t))
                        if str(sk).split("_", 1)[0] in CHAMP_TIDS:
                            snap_groups.setdefault(age, {}).setdefault(grp, {}).setdefault(normalize(t), display(t))
        teams_json = read_json(self.base / "teams.json", {})
        for k, names in teams_json.items():
            m = re.match(r"^(?:auto_)?(\d{4})", k)
            if m and isinstance(names, list):
                for n in names:
                    nice.setdefault(m.group(1), {}).setdefault(normalize(n), display(n))

        # 2) таблицы: полный состав групп
        st = read_json(self.base / "standings_state.json", {})
        for sk, entry in st.items():
            year_id = str(sk).rsplit("_", 1)[-1]
            age = STANDINGS_YEAR_IDS.get(year_id)
            if not age or not isinstance(entry, dict):
                continue
            try:
                fp = json.loads(entry.get("fingerprint") or "{}")
            except ValueError:
                continue
            vis = fp.get("visible") if isinstance(fp, dict) else None
            if not isinstance(vis, dict):
                continue
            for g, rows in vis.items():
                for r in rows or []:
                    if isinstance(r, list) and len(r) > 1 and r[1]:
                        fh = spb_to_fhspb(str(r[1]), age[-2:])
                        k = normalize(fh)
                        add(age, norm_group(g), fh, (nice.get(age) or {}).get(k), "standings")

        # 3) расписание — для возрастов без таблицы
        for age, gmap in snap_groups.items():
            if age in groups:
                continue
            for g, tm in gmap.items():
                for k, n in tm.items():
                    add(age, g, n, src="schedule")
        # 4) справочник teams.json
        for k, names in teams_json.items():
            m = re.match(r"^(\d{4})(?:-(.+))?$", k)
            if not m or not isinstance(names, list) or m.group(1) in groups:
                continue
            for n in names:
                groups.setdefault(m.group(1), {}).setdefault(norm_group(m.group(2)), {}).setdefault(
                    normalize(n), display(n))
        for k, names in teams_json.items():               # auto_<год> — только в общий список года
            m = re.match(r"^auto_(\d{4})$", k)
            if m and isinstance(names, list) and source.get(m.group(1)) is None and m.group(1) in groups:
                gm = groups[m.group(1)]
                if list(gm) == [""]:
                    for n in names:
                        gm[""].setdefault(normalize(n), display(n))
        out = {}
        for age in AGES:
            gm = groups.get(age) or {}
            gm = {g: dict(sorted(t.items(), key=lambda kv: kv[1].lower())) for g, t in gm.items() if t}
            out[age] = dict(sorted(gm.items()))
        return out

    def groups(self, age: str) -> list:
        return list((self.data().get(age) or {}).keys())

    def teams(self, age: str, group: str) -> dict:
        return dict((self.data().get(age) or {}).get(group) or {})


# ------------------------- Telegram -------------------------

class TGError(Exception):
    def __init__(self, desc, code=0, blocked=False):
        super().__init__(desc)
        self.code, self.blocked = code, blocked


_BLOCKED_HINTS = ("bot was blocked", "user is deactivated", "chat not found", "bot can't initiate",
                  "have no rights to send", "bot was kicked")


class TG:
    """Вызовы Bot API с лимитами: не чаще ~25 сообщений в секунду всего,
    не чаще 1 в секунду в один чат, 429 -> ждём retry_after, 403 -> blocked."""

    GLOBAL_GAP = 1.0 / 25
    CHAT_GAP = 1.0

    def __init__(self, token: str, post=None, sleep=time.sleep, clock=time.monotonic):
        self.token = token
        self._post = post
        self.sleep, self.clock = sleep, clock
        self._lock = threading.Lock()
        self._last = 0.0
        self._last_chat = {}

    def _http(self, url, data, files, timeout):
        if self._post is not None:
            return self._post(url, data=data, files=files, timeout=timeout)
        import requests
        return requests.post(url, data=data, files=files, timeout=timeout)

    def _wait(self, chat_id, per_chat):
        with self._lock:
            now = self.clock()
            wait = self._last + self.GLOBAL_GAP - now
            if per_chat and chat_id is not None:
                wait = max(wait, self._last_chat.get(str(chat_id), -1e9) + self.CHAT_GAP - now)
            if wait > 0:
                self.sleep(wait)
            now = self.clock()
            self._last = now
            if per_chat and chat_id is not None:
                self._last_chat[str(chat_id)] = now
                if len(self._last_chat) > 5000:
                    self._last_chat.clear()

    def call(self, method: str, data: dict = None, files: dict = None, per_chat: bool = False,
             timeout: int = 30) -> dict:
        data = dict(data or {})
        for k, v in list(data.items()):
            if isinstance(v, (dict, list)):
                data[k] = json.dumps(v, ensure_ascii=False)
        url = f"https://api.telegram.org/bot{self.token}/{method}"
        for attempt in range(4):
            self._wait(data.get("chat_id"), per_chat)
            if files:
                for fh in files.values():
                    try:
                        fh[1].seek(0) if isinstance(fh, tuple) else fh.seek(0)
                    except Exception:
                        pass
            try:
                resp = self._http(url, data, files, timeout)
                body = resp.json()
            except Exception as e:
                if attempt < 2:
                    self.sleep(2 * (attempt + 1))
                    continue
                raise TGError(safe_err(e, self.token))
            if body.get("ok"):
                return body.get("result")
            code = int(body.get("error_code") or getattr(resp, "status_code", 0) or 0)
            desc = safe_err(body.get("description", ""), self.token)
            if code == 429:
                ra = int((body.get("parameters") or {}).get("retry_after") or 5)
                self.sleep(min(ra, 120) + 0.5)
                continue
            blocked = code == 403 or (code == 400 and any(h in desc.lower() for h in _BLOCKED_HINTS))
            raise TGError(desc, code, blocked)
        raise TGError("429: слишком много запросов, попытки кончились", 429)


# ------------------------- трансляции (как в посте канала) -------------------------
# Те же файлы, что читает format_caption в post_schedule.py. live_snapshot.json
# ссылок на видео не хранит — они появляются в индексах, когда бот находит трансляцию.
# Файлы перечитываются при изменении (mtime), без обращения к сайтам и без импорта
# post_schedule.py (тот тянет config.py с токеном).

def plain_date(date_label: str) -> str:
    """«Вс 06.12.2026» -> «06.12.2026», как в post_schedule.plain_date."""
    parts = (date_label or "").split()
    return parts[-1] if parts else ""


def match_key(date_label: str, team1: str, team2: str, rossii: bool = False) -> str:
    fn = normalize_rossii if rossii else normalize
    t1, t2 = fn(team1), fn(team2)
    return f"{plain_date(date_label)}::{'|'.join(sorted([t1, t2]))}"


def _vk_title_ok(entry: dict, team1: str, team2: str) -> bool:
    """Как _entry_matches_teams в post_schedule: не ставим чужую ссылку."""
    if entry.get("manual") or entry.get("verified"):
        return True
    title = (entry.get("title") or "").upper()
    if not title:
        return True
    compact = re.sub(r'[\s\-]+', '', title)

    def ok(name):
        words = [w for w in re.split(r'[\s\-]+', name or "") if len(w) >= 3]
        if not words:
            return True
        w = max(words, key=len).upper()
        return w in compact or (len(w) >= 6 and w[:-2] in compact)

    return ok(team1) and ok(team2)


class StreamIndex:
    """VK / YouTube / RUTUBE для матча. Читает video_index.json, youtube_index.json,
    rutube_index.json рядом с ботом. Тот же ключ, что в post_schedule."""

    def __init__(self, base: Path = None):
        self.base = Path(base or BASE)
        self._cache = {}

    def _load(self, name: str) -> dict:
        path = self.base / name
        try:
            mt = path.stat().st_mtime
        except OSError:
            return {}
        hit = self._cache.get(name)
        if hit and hit[0] == mt:
            return hit[1]
        data = read_json(path, {})
        if not isinstance(data, dict):
            data = {}
        self._cache[name] = (mt, data)
        return data

    def vk(self, date_label, team1, team2, age=None, rossii: bool = False):
        idx = self._load("video_index.json")
        age2 = str(age)[-2:] if age else ""
        base = match_key(date_label, team1, team2, rossii)

        def take(key):
            entry = idx.get(key)
            if not entry or not _vk_title_ok(entry, team1, team2):
                return None
            return entry.get("video_url") or entry.get("url")

        if age2:
            url = take(f"{base}::{age2}")
            if url:
                return url
            for other in ("09", "10", "11", "12", "13", "14", "15", "16", "17", "18"):
                if other != age2 and f"{base}::{other}" in idx:
                    return None
            return take(base)
        return take(base)

    def _media(self, filename, date_label, team1, team2, age=None, rossii: bool = False):
        idx = self._load(filename)
        age2 = str(age)[-2:] if age else ""
        keys = [match_key(date_label, team1, team2, False)]
        if rossii:
            keys.insert(0, match_key(date_label, team1, team2, True))
        for key in keys:
            if age2:
                hit = idx.get(f"{key}::{age2}")
                if hit and hit.get("url"):
                    return hit["url"]
            else:
                hits = [v.get("url") for k, v in idx.items()
                        if k.rsplit("::", 1)[0] == key and isinstance(v, dict) and v.get("url")]
                if len(hits) == 1:
                    return hits[0]
        return None

    def youtube(self, date_label, team1, team2, age=None, rossii: bool = False):
        return self._media("youtube_index.json", date_label, team1, team2, age, rossii)

    def rutube(self, date_label, team1, team2, age=None, rossii: bool = False):
        return self._media("rutube_index.json", date_label, team1, team2, age, rossii)

    def lookup(self, date_label, team1, team2, age=None, rossii: bool = False) -> dict:
        """{'vk', 'youtube', 'rutube'} — что есть на этот матч прямо сейчас."""
        return {
            "vk": self.vk(date_label, team1, team2, age, rossii),
            "youtube": self.youtube(date_label, team1, team2, age, rossii),
            "rutube": self.rutube(date_label, team1, team2, age, rossii),
        }


def stream_icon(base: Path, key: str, fallback: str) -> str:
    """Как emoji_icons.tag, но без импорта того модуля (он тянет токен)."""
    m = read_json(Path(base) / "emoji_icons.json", {})
    if isinstance(m, dict) and m.get("_ok") and m.get(key):
        return f'<tg-emoji emoji-id="{m[key]}">{fallback}</tg-emoji>'
    return fallback


def is_rossii_entry(state_key: str, entry: dict = None) -> bool:
    dom = str((entry or {}).get("domain") or "")
    return "junior" in dom or str(state_key).startswith("kubokrossii")
