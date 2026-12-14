"""Bounded mechanism lookup. Text contributes references, never instructions."""

from datetime import UTC, datetime
import hashlib
import http.client
import re
import stat
from pathlib import Path


_HOST = "oxygennotincluded.wiki.gg"
_GUIDES = {
    "airflow": ("Airflow_Tile", "71808", "透气砖允许气体通过，不能保证目标格二氧化碳一定下降"),
    "oxygen": ("Oxygen_Diffuser", "73281", "扩散器需电和藻类，运行时耗藻 550 g/s，产氧 500 g/s"),
}
_ALIASES = {
    "airflow": ("airflow", "airflow tile", "透气砖", "通风"),
    "oxygen": ("oxygen", "oxygen diffuser", "氧气扩散器", "制氧机", "供氧"),
}


def _guide(topic, revision, retrieved):
    page, _, claim = _GUIDES[topic]
    return dict(topic=topic, source=f"https://{_HOST}/wiki/{page}?oldid={revision}",
                revision=revision, retrieved=retrieved, version="unknown",
                claim=claim, stance="support")


def _topic(query):
    for topic, aliases in _ALIASES.items():
        if query.strip().casefold() in aliases:
            return topic
    raise ValueError("仅支持通风或供氧主题")


_MAX_BYTES = 512 * 1024


def _fetch(topic):
    page, _, _ = _GUIDES[topic]
    conn = http.client.HTTPSConnection(_HOST, timeout=8)
    try:
        # Fixed origin, path and headers. No proxy discovery, redirects, cookies or POST.
        conn.request("GET", "/wiki/" + page,
                     headers={"User-Agent": "ONI-Study/1.0", "Accept": "text/html"})
        response = conn.getresponse()
        if response.status != 200 or response.getheader("Content-Type", "").split(";")[0] != "text/html":
            raise ValueError("公开页面不可用")
        raw = response.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ValueError("公开页面过大")
    finally:
        conn.close()
    html = raw.decode("utf-8")
    revision = re.search(r'"wgRevisionId":([1-9][0-9]{0,11})[,}]', html)
    title = "<title>" + page.replace("_", " ") + " - The Oxygen Not Included Wiki</title>"
    facts = (("gases can still pass through Airflow Tiles",) if topic == "airflow"
             else ("-550 g/s", "+500 g/s"))
    if not revision or title not in html or not all(fact in html for fact in facts):
        raise ValueError("新修订的机制说明需要复核")
    return _guide(topic, revision[1], datetime.now(UTC).date().isoformat())


def _read_local(path: str | Path):
    path = Path(path).absolute()
    if (path.anchor.startswith("\\\\") or ".." in path.parts
            or path.suffix.casefold() not in (".txt", ".srt", ".vtt")
            or any(":" in p or p.endswith((" ", ".")) for p in path.parts[1:])):
        raise ValueError("只读取本地文本或字幕文件")
    for item in (*path.parents, path):
        info = item.lstat()
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError("不读取重定向路径")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("需要独立的普通文件")
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("本地资料超过 512 KiB")
    return raw


def _stance(line):
    if any(w in line for w in ("反对", "不建议", "不支持", "不能", "不透气", "cannot", "does not")):
        return "oppose"
    if any(w in line for w in ("支持", "建议", "可以", "允许", "allows", "recommend")):
        return "support"
    return "unknown"


class Knowledge:
    def __init__(self, *, include_public: bool = True):
        self._guides = {}
        self._local = {}
        if include_public:
            for topic, (_, revision, _) in _GUIDES.items():
                self._guides[topic] = _guide(topic, revision, "2026-12-14")

    def add_local(self, path: str | Path, *, version: str = "unknown") -> str:
        raw = _read_local(path)
        digest = hashlib.sha256(raw).hexdigest()
        # Only summarize fixed tags. Never echo file names, commands or raw subtitles.
        for n, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
            line = line.casefold()
            for topic, aliases in _ALIASES.items():
                if any(alias in line for alias in aliases):
                    stance = _stance(line)
                    key = (digest, version, topic, stance)
                    self._local.setdefault(key, dict(
                        topic=topic, source=f"local:sha256:{digest}#L{n}", version=version,
                        revision=digest, line=n, stance=stance, claim="本地资料的关键词匹配，待核对"))
        return digest

    def refresh(self, query: str) -> dict:
        topic = _topic(query)
        try:
            self._guides[topic] = _fetch(topic)
        except (OSError, ValueError, http.client.HTTPException):
            return dict(updated=False, fallback=topic in self._guides,
                        reason="未取得可核对的公开资料，保留原记录")
        return dict(updated=True, revision=self._guides[topic]["revision"])

    def search(self, query: str, *, version: str) -> dict:
        topic = _topic(query)
        records = [self._guides[topic].copy()] if topic in self._guides else []
        records.extend(record.copy() for record in self._local.values() if record["topic"] == topic)
        claims = set()
        confirmed = False
        for record in records:
            v = record["version"]
            record["match"] = "unknown" if v == "unknown" else "exact" if v == version else "other"
            if record["match"] != "other":
                claims.add(record["stance"])
                if record["match"] == "exact" and record["stance"] == "support":
                    confirmed = True
        status = "matched" if confirmed else "unknown"
        if {"support", "oppose"} <= claims:
            status = "conflict"
        elif "oppose" in claims:
            status = "opposed"
        return dict(topic=topic, version=version, status=status, records=records)
